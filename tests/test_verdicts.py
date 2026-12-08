import pytest

from parent_check import audit, reference
from conftest import EXPECTED


def test_reference_matches_expected(fixture_csv):
    assert reference.audit(fixture_csv) == EXPECTED


def test_cypher_matches_expected(conn):
    assert audit.verdicts(conn) == EXPECTED


@pytest.mark.parametrize("pair,want", sorted(EXPECTED.items()))
def test_explain_matches_verdict(conn, pair, want):
    r = audit.rows(conn, "check", lei=pair[0])[0]
    got, reason = audit.explain(r)
    assert got == want, reason
    assert reason


def test_group_chain_vs_field(conn):
    r = audit.rows(conn, "group", lei="A3")[0]
    assert sorted(r["onlyChain"]) == []
    assert r["chainCount"] == 2 and r["fieldCount"] == 2
    r = audit.rows(conn, "group", lei="C9")[0]
    # C9 is named as ultimate by C1 and C2, but no direct chain reaches it
    assert r["chainCount"] == 0 and sorted(r["onlyField"]) == ["C1", "C2"]


def test_search(conn):
    hits = audit.rows(conn, "search", q="Gamma", text="gamma", pool=50, limit=5)
    assert {h["lei"] for h in hits} >= {"C1", "C2", "C9"}


def test_whatif_remove_and_rollback(fixture_store):
    from parent_check import whatif

    r = whatif.remove_parent(fixture_store, "A2")
    assert r["entities_below"] == 1
    assert r["lose_direct_parent"] == 1
    # A1 had a full chain to A3; without A2 it reports no direct parent at all
    assert r["changed"] == {"A1->A3": ["OK", None]}
    c = audit.connect(fixture_store)
    assert audit.verdicts(c) == EXPECTED  # store untouched
    c.close()


def test_sanitize_query():
    assert audit.sanitize_query("Barclays (UK)") == ["Barclays", "UK"]
    assert audit.sanitize_query("+tata: sons") == ["tata", "sons"]
    assert audit.sanitize_query("tata AND OR NOT sons") == ["tata", "sons"]
    assert audit.sanitize_query("bank and trust") == ["bank", "and", "trust"]  # lower case is a word
    assert audit.sanitize_query("Österreich") == ["Österreich"]
    for bad in ("", "   ", "AND", "[]", "!!", None):
        with pytest.raises(audit.PCError, match="empty search"):
            audit.sanitize_query(bad)


def test_clamp_limit():
    assert audit.clamp_limit(-1) == 1 and audit.clamp_limit(0) == 1
    assert audit.clamp_limit(10**9) == audit.MAX_LIMIT
    assert audit.clamp_limit("7") == 7 and audit.clamp_limit(None, 10) == 10


def test_search_fuzzy_only_when_exact_is_empty(conn):
    hits, fuzzy = audit.search_ex(conn, "Gamma", 5)
    assert hits and not fuzzy
    hits, fuzzy = audit.search_ex(conn, "Gamna Sbu", 5)
    assert fuzzy and "C1" in {h["lei"] for h in hits}
    assert audit.search(conn, "zzzzzzzz") == []


def test_accent_folding(conn):
    assert [h["lei"] for h in audit.search(conn, "osterreich")] == ["C9"]
    assert [h["lei"] for h in audit.search(conn, "ÖSTERREICH")] == ["C9"]


def test_lei_is_unique_constraint(fixture_store, tmp_path):
    import shutil
    import relate

    copy = tmp_path / "c.rl"
    shutil.copytree(fixture_store, copy) if fixture_store.is_dir() else shutil.copy(fixture_store, copy)
    c = relate.connect(str(copy))
    with pytest.raises(Exception):
        c.execute("CREATE (:Entity {lei: 'A1', name: 'dup'})")
    c.close()


def test_whatif_unknown_lei(fixture_store):
    from parent_check import whatif

    with pytest.raises(audit.PCError, match="not in the ownership graph"):
        whatif.remove_parent(fixture_store, "NOPE")
    assert audit.verdicts(audit.connect(fixture_store)) == EXPECTED


def test_whatif_removed_ultimate_parent(fixture_store):
    from parent_check import whatif

    r = whatif.remove_parent(fixture_store, "C9")
    gone = whatif.REMOVED
    assert (r["entities_below"], r["field_only_children"], r["affected"]) == (0, 2, 2)
    assert r["changed"] == {"C1->C9": ["BENIGN_GAP", gone]}
    assert r["verdicts_before"] == {"BENIGN_GAP": 1} and r["verdicts_after"] == {gone: 1}
    assert r["lose_direct_parent"] == 0


def test_connect_path_common_owner(conn):
    r = audit.connect_path(conn, "A1", "A3")
    assert r["common_owner"]["lei"] == "A3" and r["hops"] == 2
    r = audit.connect_path(conn, "A3", "A1")  # direction of the question does not matter
    assert r["common_owner"]["lei"] == "A3"
    assert audit.connect_path(conn, "A1", "G1")["connected"] is False
    r = audit.connect_path(conn, "G1", "G2")  # two-cycle: the path is one link, either end can own the other
    assert r["connected"] and r["hops"] == 1


def test_explain_sees_lapsed_node_off_the_shortest_branch(tmp_path):
    """Diamond: X has two direct parents; the lapsed node Q sits on the longer branch to the top T.
    verdicts.cypher looks at every chain member; explain() must agree (STALE, not LIVE_CONFLICT)."""
    from conftest import write_fixture_csvs
    from parent_check.build import import_store

    ents = {k: (k.lower(), "LAPSED" if k == "Q" else "ISSUED", "") for k in ("X", "P1", "P2", "Q", "T", "U", "Z")}
    csv_dir = write_fixture_csvs(tmp_path / "csv", ents,
                                 direct=[("X", "P1"), ("P1", "T"), ("X", "P2"), ("P2", "Q"), ("Q", "T")],
                                 ultimate=[("X", "U")], branch=[("Z", "U")])  # import rejects an empty file
    store = tmp_path / "diamond.rl"
    import_store(csv_dir, store)
    c = audit.connect(store)
    try:
        assert audit.verdicts(c) == {("X", "U"): "STALE"}
        assert reference.audit(csv_dir) == {("X", "U"): "STALE"}
        row = audit.rows(c, "check", lei="X")[0]
        assert audit.explain(row)[0] == "STALE"
        assert audit.explain({**row, "chainNodes": None})[0] == "LIVE_CONFLICT"  # the old shortest-path-only view
    finally:
        c.close()
