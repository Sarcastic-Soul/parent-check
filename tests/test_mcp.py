"""MCP tools against the fixture store, called in-process."""

import pytest

from parent_check import mcp_server


@pytest.fixture()
def graph(fixture_store):
    g = mcp_server.Graph(fixture_store)
    mcp_server.G = g
    yield g
    g.close()
    mcp_server.G = None


def test_tools_registered():
    import asyncio
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert names == {"search_entity", "check_parent", "group_members", "what_if_remove",
                     "audit_summary", "run_cypher", "connect_entities", "entity_history", "group_diff",
                     "suggest_fix", "what_if_add_link"}


def test_check_parent(graph):
    r = mcp_server.check_parent("f1")
    assert r["verdict"] == "LIVE_CONFLICT"
    assert mcp_server.check_parent("ZZZZZZZZZZZZZZZZZZ00")["verdict"] == "NOT_IN_GRAPH"


def test_check_and_group_accept_names_and_reject_junk(graph):
    r = mcp_server.check_parent("Phi Sub")
    assert r["lei"] == "F1" and r["matchedName"] == "Phi Sub" and r["verdict"] == "LIVE_CONFLICT"
    g = mcp_server.group_members("Alpha Top")
    assert g["matchedName"] == "Alpha Top" and g["chainCount"] == 2
    assert "empty" in mcp_server.check_parent("  ")["error"]
    assert "no company name matches" in mcp_server.check_parent("qqqqxxxx")["error"]
    assert "no company name matches" in mcp_server.group_members("qqqqxxxx")["error"]


def test_search_and_group(graph):
    assert mcp_server.search_entity("Alpha")[0]["lei"].startswith("A")
    assert mcp_server.group_members("A3")["chainCount"] == 2


def test_what_if_then_store_unchanged(graph):
    r = mcp_server.what_if_remove("A2")
    assert r["lose_direct_parent"] == 1
    assert mcp_server.audit_summary()["OK"] == 2


def test_run_cypher_read_only(graph):
    assert mcp_server.run_cypher("MATCH (e:Entity) RETURN count(e) AS n")[0]["n"] == 32
    assert "error" in mcp_server.run_cypher("MATCH (e:Entity) DETACH DELETE e")[0]
    assert "error" in mcp_server.run_cypher("MATCH (e:Entity RETURN e")[0]


def test_write_guard_blocks_gql_insert_and_catalog_calls(graph):
    for stmt in ("INSERT (:Entity {lei: 'X'})", "insert (:Evil)", "CALL db.createLabel('X')",
                 "MATCH (e:Entity) SET e.name = 'x'", "MATCH (e:Entity) REMOVE e.name"):
        out = mcp_server.run_cypher(stmt)
        assert "read-only" in out[0]["error"], stmt
    assert mcp_server.run_cypher("MATCH (e:Entity) RETURN count(e) AS n")[0]["n"] == 32


def test_engine_rejects_writes_even_if_regex_is_bypassed(graph):
    """The read-only connection is the real guard; the regex is only a friendly early message."""
    for stmt in ("INSERT (:Entity {lei: 'X'})", "MATCH (e:Entity {lei: 'A1'}) SET e.name = 'x'",
                 "CREATE INDEX evil FOR (e:Entity) ON (e.city)"):
        with pytest.raises(Exception, match="(?i)read.?only|WriteOnReadOnly"):
            graph.run(lambda c, s=stmt: list(c.execute(s)))
    assert mcp_server.run_cypher("MATCH (e:Entity {lei: 'A1'}) RETURN e.name AS n")[0]["n"] == "Alpha Sub"


def test_write_words_in_strings_and_aliases_are_not_blocked(graph):
    ok = [
        "MATCH (e:Entity) WHERE e.name CONTAINS 'SET' RETURN count(e) AS n",
        'MATCH (e:Entity) WHERE e.name CONTAINS "CREATE it" RETURN count(e) AS n',
        "MATCH (e:Entity) RETURN count(e) AS remove",
        "MATCH (e:Entity) RETURN count(e) AS `set` // DELETE everything",
        "MATCH (e:Entity {lei: 'A1'}) RETURN e.name AS insert",
    ]
    for stmt in ok:
        out = mcp_server.run_cypher(stmt)
        assert "error" not in out[0], (stmt, out)


def test_run_cypher_returns_nodes_relationships_paths_as_dicts(graph):
    n = mcp_server.run_cypher("MATCH (e:Entity {lei: 'A1'}) RETURN e")[0]["e"]
    assert n["labels"] == ["Entity"] and n["properties"]["name"] == "Alpha Sub"
    r = mcp_server.run_cypher("MATCH (:Entity {lei: 'A1'})-[r:DIRECT_PARENT]->() RETURN r")[0]["r"]
    assert r["type"] == "DIRECT_PARENT"
    p = mcp_server.run_cypher("MATCH p = (:Entity {lei: 'A1'})-[:DIRECT_PARENT]->() RETURN p")[0]["p"]
    assert len(p["nodes"]) == 2
    import json
    json.dumps(mcp_server.run_cypher("MATCH (e:Entity {lei: 'A1'}) RETURN e, [e] AS l, date('2020-01-01') AS d"))


def test_run_cypher_times_out_and_stays_usable(graph):
    out = mcp_server.run_cypher("UNWIND range(1, 2000000000) AS x RETURN count(x) AS n")
    assert "timed out" in out[0]["error"]
    assert graph.run(lambda c: c.statement_timeout) is None  # reset after each call
    assert mcp_server.run_cypher("MATCH (e:Entity) RETURN count(e) AS n")[0]["n"] == 32
    assert mcp_server.audit_summary()["checked"] == 11  # other tools are not under the 2 s limit


def test_run_cypher_limit_is_clamped(graph):
    assert len(mcp_server.run_cypher("MATCH (e:Entity) RETURN e.lei AS l", limit=-5)) <= 2
    assert mcp_server.run_cypher("MATCH (e:Entity) RETURN e.lei AS l", limit=3)[-1].get("truncated")


@pytest.mark.parametrize("text", ["Alpha (", "+alpha", "alpha: sub", "[x]", "alpha AND", "AND", "OR NOT", "a\\b", '"alpha'])
def test_search_survives_odd_input(graph, text):
    out = mcp_server.search_entity(text, limit=-1)
    assert isinstance(out, list) and len(out) <= 1000
    if text == "+alpha":
        assert out and out[0]["lei"].startswith("A")


def test_search_empty_is_a_clear_error(graph):
    assert "empty search" in mcp_server.search_entity("")[0]["error"]
    assert "empty search" in mcp_server.search_entity("AND")[0]["error"]


def test_search_typo_and_accent(graph):
    assert mcp_server.search_entity("Alpah")[0]["lei"].startswith("A")  # fuzzy retry
    assert mcp_server.search_entity("osterreich")[0]["lei"] == "C9"  # accent folding


def test_what_if_unknown_lei_is_an_error_message(graph):
    out = mcp_server.what_if_remove("ZZZZZZZZZZZZZZZZZZ00")
    assert "not in the ownership graph" in out["error"]
    assert mcp_server.what_if_remove("a2")["lose_direct_parent"] == 1  # still works afterwards


def test_what_if_removed_ultimate_parent_is_labelled(graph):
    r = mcp_server.what_if_remove("C9")  # C1 and C2 name C9 as ultimate parent but are not below it
    assert r["entities_below"] == 0 and r["field_only_children"] == 2 and r["affected"] == 2
    gone = "no longer audited (parent record removed)"
    assert r["changed"]["C1->C9"] == ["BENIGN_GAP", gone]
    assert r["verdicts_after"] == {gone: 1}  # C2 reports a parent? no: only C1 has a direct parent
    assert mcp_server.check_parent("c1")["verdict"] == "BENIGN_GAP"  # rolled back


def test_connect_entities(graph):
    r = mcp_server.connect_entities("a1", "A3")
    assert r["connected"] and r["hops"] == 2
    assert [n["lei"] for n in r["path"]] == ["A1", "A2", "A3"]
    assert r["common_owner"]["lei"] == "A3"
    # through a branch link: J1 -> J2 -(branch)-> J8 -> J9
    r = mcp_server.connect_entities("J1", "J9")
    assert [s["link"] for s in r["steps"]] == ["DIRECT_PARENT", "BRANCH_OF", "DIRECT_PARENT"]
    assert r["common_owner"]["lei"] == "J9"
    # unrelated groups
    r = mcp_server.connect_entities("A1", "F1")
    assert r["connected"] is False and r["common_owner"] is None
    assert "not in the ownership graph" in mcp_server.connect_entities("A1", "ZZ")["error"]
    assert "different" in mcp_server.connect_entities("A1", "A1")["error"]


def test_check_parent_doc_lists_branch_gap():
    assert "BRANCH_GAP" in mcp_server.check_parent.__doc__


@pytest.fixture()
def hist_graph(graph, tmp_path, monkeypatch):
    from history_fixtures import write_history_fixture

    from parent_check import history
    store = tmp_path / "history.rl"
    history.build(write_history_fixture(tmp_path / "csv"), store)
    monkeypatch.setattr(history, "DEFAULT_STORE", store)
    return graph


def test_history_tools(hist_graph):
    d = mcp_server.group_diff("L3", "2026-01-01", "latest")
    assert [(x["child"], x["parent"]) for x in d["links_removed"]] == [("L2", "L3")]
    assert {(c["child"], c["to"]) for c in d["verdict_changes"]} == {("L1", "LIVE_CONFLICT"), ("L2", "LIVE_CONFLICT")}
    h = mcp_server.entity_history("S1")
    assert [s["verdicts"] for s in h["snapshots"]][-1] == {"S9": "STALE"}


def test_history_tools_bad_input_is_an_error_message(hist_graph):
    assert "error" in mcp_server.group_diff("ZZ")
    assert "error" in mcp_server.group_diff("L3", "1999-01-01")


def test_history_tool_without_history_store(graph, tmp_path, monkeypatch):
    from parent_check import history
    monkeypatch.setattr(history, "DEFAULT_STORE", tmp_path / "missing.rl")
    assert "pc history build" in mcp_server.entity_history("S1")["error"]


def test_suggest_fix_and_add_link(graph):
    s = mcp_server.suggest_fix("F1")
    first = s["suggestions"][0]
    assert first["top"] == "F2" and first["candidates"][0]["lei"] == "F9"
    r = mcp_server.what_if_add_link("F2", "F9")
    assert r["conflicts_resolved"] >= 1 and r["rolled_back"]
    assert mcp_server.check_parent("F1")["verdict"] == "LIVE_CONFLICT"  # read side never saw the write


def test_suggest_tools_bad_input(graph):
    assert mcp_server.suggest_fix("A1")["suggestions"] == []
    assert "error" in mcp_server.what_if_add_link("F2", "ZZ")
    assert "error" in mcp_server.what_if_add_link("F2", "F2")
