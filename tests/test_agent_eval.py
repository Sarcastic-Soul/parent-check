"""Agent eval: answer parsing, grading, question generation, run helpers, API cache. No network, no claude calls."""

import json
import random
import sys
from pathlib import Path

import pytest

AG = Path(__file__).resolve().parent.parent / "eval" / "agent"
sys.path.insert(0, str(AG))
import gleif_api_mcp as api  # noqa: E402
import grade  # noqa: E402
import questions as Q  # noqa: E402
import questions_big as QB  # noqa: E402
import run  # noqa: E402


# ---------------------------------------------------------------- parse + grade

def test_parse_answer_basic_and_last_wins():
    t = 'blah\nANSWER: {"count": 3}\nmore\nANSWER: {"count": 14}'
    assert grade.parse_answer(t) == {"count": 14}


def test_parse_answer_fences_nested_and_garbage():
    assert grade.parse_answer('ANSWER: ```json\n{"a": {"b": 1}, "c": 2}\n```') == {"a": {"b": 1}, "c": 2}
    assert grade.parse_answer("no answer here") is None
    assert grade.parse_answer('ANSWER: {"count": ') is None
    assert grade.parse_answer(None) is None
    # a broken last answer falls back to an earlier valid one
    assert grade.parse_answer('ANSWER: {"count": 1}\nANSWER: {oops}') == {"count": 1}


def test_grade_types():
    ok, d = grade.grade("chain_top", {"top_lei": "AB", "hops": 3}, {"top_lei": " ab ", "hops": "3"})
    assert ok and d["top_ok"]
    ok, d = grade.grade("chain_top", {"top_lei": "AB", "hops": 3}, {"top_lei": "AB", "hops": 2})
    assert not ok and d["top_ok"] and not d["hops"]
    assert grade.grade("reaches", {"reaches_ultimate": False, "top_lei": "X"}, {"reaches_ultimate": "false", "top_lei": "x"})[0]
    assert not grade.grade("reaches", {"reaches_ultimate": False, "top_lei": "X"}, {"reaches_ultimate": 0, "top_lei": "X"})[0]
    assert grade.grade("group_count", {"count": 1200}, {"count": "1,200"})[0]
    assert not grade.grade("group_count", {"count": 5}, {"count": 5.5})[0]
    assert not grade.grade("group_count", {"count": 1}, {"count": True})[0]  # bool is not an int answer
    assert grade.grade("whatif", {"below": 6, "orphaned": 1}, {"below": 6, "orphaned": 1})[0]
    assert not grade.grade("whatif", {"below": 6, "orphaned": 1}, {"below": 6})[0]
    assert grade.grade("whatif", {"below": 6, "orphaned": 1}, None) == (False, {"parsed": False})


def test_wilson_interval():
    lo, hi = grade.wilson(0, 0)
    assert (lo, hi) == (0.0, 0.0)
    lo, hi = grade.wilson(5, 10)
    assert 0.23 < lo < 0.24 and 0.76 < hi < 0.77
    lo, hi = grade.wilson(10, 10)
    assert hi == pytest.approx(1.0) and lo > 0.69
    assert grade.pct(0, 0) == "n/a"


# ---------------------------------------------------------------- question generation

def make_graph(seed=1, n=3000) -> Q.Graph:
    """Random forest with some groups, names (some duplicated), a few ultimate parents that disagree."""
    rng = random.Random(seed)
    leis = [f"L{i:019d}" for i in range(n)]
    ent = {l: {"name": f"Company {i % 2500}", "country": "XX", "regStatus": "ISSUED",
               "directException": ""} for i, l in enumerate(leis)}
    D, U = {}, {}
    for i, l in enumerate(leis):
        if i > 20 and rng.random() < 0.9:
            D[l] = {leis[rng.randrange(max(0, i - 40), i)]}
    g = Q.Graph.from_maps(ent, D, U)
    for c in g.D:
        ch, _ = Q.chain_of(g, c)
        # mostly consistent ultimate parent; every 4th disagrees
        g.U[c] = ch[-1] if rng.random() < 0.75 else leis[rng.randrange(len(leis))]
    return g


def test_chain_below_and_cycles():
    g = Q.Graph.from_maps({}, {"b": {"a"}, "c": {"b"}, "d": {"c"}, "x": {"y"}, "y": {"x"}}, {})
    assert Q.chain_of(g, "d") == (["c", "b", "a"], False)
    assert Q.chain_of(g, "x")[1] is True
    assert Q.below(g, "a") == {"b", "c", "d"}
    assert Q.below(g, "x") == {"y"}  # loop: x itself is excluded


def test_candidates_deterministic_and_valid():
    g = make_graph()
    a = Q.candidates(g, seed=7)
    b = Q.candidates(g, seed=7)
    assert a == b
    assert a != Q.candidates(g, seed=8)
    for (typ, by), items in a.items():
        assert items, (typ, by)
        for it in items:
            if typ in ("chain_top", "reaches"):
                ch, cyc = Q.chain_of(g, it["lei"])
                lo = 2 if typ == "chain_top" else 1  # a reaches "no" case may be one hop
                assert not cyc and lo <= len(ch) <= 6 and it["top"] == ch[-1] and it["hops"] == len(ch)
            else:
                assert 5 <= it["below"] <= 300 and it["below"] == len(Q.below(g, it["lei"]))
                assert it["orphaned"] == len(g.K[it["lei"]])
    counts = Q.name_counts(g)
    for typ in Q.TYPES:
        for it in a[(typ, "name")]:
            assert Q.usable_name(g, it["lei"], counts)


def test_reaches_items_match_truth_and_are_balanced():
    g = make_graph()
    items = Q.candidates(g)[("reaches", "lei")]
    for it in items:
        ch, _ = Q.chain_of(g, it["lei"])
        assert (g.U[it["lei"]] in ch) == it["reaches"]
    assert {it["reaches"] for it in items} == {True, False}


def test_render_and_answer_shapes():
    g = make_graph()
    lei = next(iter(Q.candidates(g)[("chain_top", "name")]))["lei"]
    s = Q.render(g, "chain_top", "name", lei)
    assert g.ent[lei]["name"] in s and lei not in s  # a name question must not leak the LEI
    assert lei in Q.render(g, "chain_top", "lei", lei)
    for typ in Q.TYPES:
        assert json.loads(Q.SCHEMAS[typ].replace("<20-character LEI>", "X").replace("<integer>", "1")
                          .replace("<true or false>", "true"))
    assert Q.answer_for("group_count", {"below": 9}) == {"count": 9}


def test_quota_adds_up():
    assert sum(Q.QUOTA.values()) >= 60
    assert {t for t, _ in Q.QUOTA} == set(Q.TYPES)


def test_committed_questions_file_if_present():
    f = AG / "questions.jsonl"
    if not f.exists():
        pytest.skip("questions.jsonl not generated yet")
    qs = [json.loads(l) for l in f.read_text().splitlines()]
    assert len(qs) >= 60 and len({q["id"] for q in qs}) == len(qs)
    assert {q["type"] for q in qs} == set(Q.TYPES) and {q["by"] for q in qs} == {"lei", "name"}
    for q in qs:
        assert set(q["answer"]) == set(grade.FIELDS[q["type"]])
        if q["by"] == "name":
            assert q["meta"]["lei"] not in q["question"]


# ---------------------------------------------------------------- run helpers

def test_subset_stratified_and_deterministic():
    qs = [{"id": f"{t}-{b}-{i:02d}", "type": t, "by": b}
          for t in Q.TYPES for b in ("lei", "name") for i in range(1, 10)]
    s = run.subset(qs, 30)
    assert len(s) == 30 == len({q["id"] for q in s})
    assert s == run.subset(qs, 30)
    assert {(q["type"], q["by"]) for q in s} == {(t, b) for t in Q.TYPES for b in ("lei", "name")}
    assert [q["id"] for q in s] == sorted((q["id"] for q in s), key=[x["id"] for x in qs].index)


def test_prompt_has_schema_and_no_tool_names():
    p = run.build_prompt({"question": "Q?", "schema": '{"count": <integer>}'})
    assert "Q?" in p and 'ANSWER: {"count": <integer>}' in p
    assert "mcp" not in p and "GLEIF" not in p and "Parent Check" not in p  # same prompt for both arms


def test_summarize_events_counts_calls_and_errors():
    ev = [
        {"type": "system", "subtype": "init", "tools": ["mcp__gleif__get_lei_record"]},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "mcp__gleif__get_lei_record", "input": {}},
                                                       {"type": "thinking", "thinking": "", "signature": "zzz"}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "mcp__gleif__get_lei_record", "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "2", "name": "mcp__gleif__search_by_name", "input": {}}]}},
        {"type": "result", "subtype": "success", "result": "ANSWER: {}"},
    ]
    s = run.summarize_events(ev)
    assert s["tool_calls"] == 2 and s["tool_errors"] == 1 and s["init_tools"] == ["mcp__gleif__get_lei_record"]
    run.strip(ev)
    assert "signature" not in ev[1]["message"]["content"][1]


# ---------------------------------------------------------------- GLEIF API tool: compaction + cache

REC = {"id": "L1", "attributes": {"lei": "L1", "entity": {
    "legalName": {"name": "Acme"}, "legalAddress": {"country": "DE", "city": "Berlin"}, "jurisdiction": "DE",
    "category": "GENERAL", "status": "ACTIVE"}, "registration": {"status": "ISSUED"}}}


@pytest.fixture()
def fake_api(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "CACHE_DIR", tmp_path)
    calls = []

    def fetch(url):
        calls.append(url)
        if url.endswith("/direct-parent"):
            return 404, None
        if "direct-children" in url:
            return 200, {"meta": {"pagination": {"total": 2, "currentPage": 1, "lastPage": 1}},
                         "data": [REC, {**REC, "id": "L2", "attributes": {**REC["attributes"], "lei": "L2"}}]}
        return 200, {"data": REC}

    monkeypatch.setattr(api, "_fetch", fetch)
    monkeypatch.setattr(api, "STATS", {"live": 0, "cached": 0})
    return calls


def test_api_compact_record_and_cache(fake_api):
    r = api.get_lei_record("l1")
    assert r["record"] == {"lei": "L1", "name": "Acme", "country": "DE", "city": "Berlin", "jurisdiction": "DE",
                           "category": "GENERAL", "entity_status": "ACTIVE", "registration_status": "ISSUED"}
    assert api.get_lei_record("L1") == r
    assert len(fake_api) == 1 and api.STATS == {"live": 1, "cached": 1}
    assert list(api.CACHE_DIR.glob("*.json"))


def test_api_missing_parent_and_children(fake_api):
    p = api.get_direct_parent("L1")
    assert p["direct_parent"] is None and "get_reporting_exception" in p["note"]
    c = api.get_direct_children("L1", page=1, page_size=500)
    assert c["total"] == 2 and [x["lei"] for x in c["records"]] == ["L1", "L2"]
    assert set(c["records"][0]) == {"lei", "name", "country", "registration_status"}
    assert "page%5Bsize%5D=200" in fake_api[-1]  # page size is capped at the live API maximum


def test_api_server_registers_seven_tools():
    import asyncio
    names = {t.name for t in asyncio.run(api.build_server().list_tools())}
    assert names == {"search_by_name", "get_lei_record", "get_direct_parent", "get_ultimate_parent",
                     "get_direct_children", "get_ultimate_children", "get_reporting_exception"}


# ---------------------------------------------------------------- round 2: large groups

def test_grade_big_group_types():
    assert grade.grade("big_group", {"count": 775}, {"count": "775"})[0]
    assert not grade.grade("big_group", {"count": 775}, {"count": 774})[0]
    assert grade.grade("big_group_diff", {"count": 244}, {"count": 244.0})[0]
    exp = {"count": 4, "examples": ["A", "B", "C", "D"]}
    ok, d = grade.grade("big_group_ev", exp, {"count": 4, "examples": ["a", "B", "D"]})
    assert ok and d["examples"]
    # right count, but an invented member, a duplicate, too few, or the wrong shape
    for ex in (["A", "B", "Z"], ["A", "A", "B"], ["A", "B"], ["A", "B", "C", "D"], "A,B,C", None):
        ok, d = grade.grade("big_group_ev", exp, {"count": 4, "examples": ex})
        assert not ok and d["count"] and not d["examples"], ex
    ok, d = grade.grade("big_group_ev", exp, {"count": 5, "examples": ["A", "B", "C"]})
    assert not ok and d["examples"] and not d["count"]


def test_outcome_separates_budget_from_wrong():
    base = {"correct": False, "detail": {"parsed": False}, "status": "budget"}
    assert grade.outcome(base) == "ran out of budget"
    assert grade.outcome({**base, "status": "timeout"}) == "ran out of time"
    assert grade.outcome({**base, "status": "ok"}) == "no answer"
    assert grade.outcome({**base, "status": "ok", "detail": {"parsed": True}}) == "wrong answer"
    assert grade.outcome({**base, "status": "ok", "correct": True}) == "correct"


def test_big_truth_and_rules():
    # head h with chain a, b, c; x reports h as ultimate parent but sits under no one (not on chain)
    ent = {k: {"name": k, "country": "XX", "regStatus": "ISSUED"} for k in "habcx"}
    g = Q.Graph.from_maps(ent, {"a": {"h"}, "b": {"a"}, "c": {"b"}}, {"a": {"h"}, "x": {"h"}, "c": {"h"}})
    t = QB.truth(g, "h")
    assert t["chain"] == {"a", "b", "c"} and t["field"] == {"a", "c", "x"} and t["only_field"] == {"x"}
    assert QB.answer_for("big_group", t) == {"count": 3}
    assert QB.answer_for("big_group_diff", t) == {"count": 1}
    assert QB.answer_for("big_group_ev", t) == {"count": 3, "examples": ["a", "b", "c"]}
    counts = Q.name_counts(g)
    assert "outside" in QB.rule_check(g, "lei", "h", counts, t)  # a chain of 3 is not a large group
    assert QB.rule_check(g, "lei", "a", counts, QB.truth(g, "a")) == "head has a direct parent"


def test_big_render_and_schemas():
    ent = {"h": {"name": "Head Corp", "country": "US", "regStatus": "ISSUED"}}
    g = Q.Graph.from_maps(ent, {}, {})
    for typ in QB.BIG_TYPES:
        assert set(QB.SCHEMAS) >= {typ} and set(grade.FIELDS[typ]) <= set(json.loads(
            QB.SCHEMAS[typ].replace("<integer>", "1").replace("<20-character LEI>", "X")))
        by_lei, by_name = QB.render(g, typ, "lei", "h"), QB.render(g, typ, "name", "h")
        assert "LEI h" in by_lei and "Head Corp" in by_name and "LEI h" not in by_name
    assert "3 different example LEIs" in QB.render(g, "big_group_ev", "lei", "h")
    assert "does NOT reach it" in QB.render(g, "big_group_diff", "lei", "h")


def test_committed_big_questions_file_if_present():
    f = AG / "questions_big.jsonl"
    if not f.exists():
        pytest.skip("questions_big.jsonl not generated yet")
    qs = [json.loads(l) for l in f.read_text().splitlines()]
    assert len(qs) >= 8 and len({q["id"] for q in qs}) == len(qs)
    old = {json.loads(l)["id"] for l in (AG / "questions.jsonl").read_text().splitlines()}
    assert not old & {q["id"] for q in qs}
    assert {q["type"] for q in qs} == set(QB.BIG_TYPES)
    for q in qs:
        assert set(q["answer"]) == set(grade.FIELDS[q["type"]])
        assert QB.LOW <= q["meta"]["chain"] <= QB.HIGH
        if q["type"] == "big_group_ev":
            assert len(q["answer"]["examples"]) == q["answer"]["count"]
        if q["by"] == "name":
            assert q["meta"]["lei"] not in q["question"]


def test_mask_removes_home_and_session_ids():
    home = run.HOME
    rec = {"session_id": "abc-123", "events": [{"uuid": "u-1", "cwd": f"{home}/x/y", "n": 3,
                                                "memory": [f"{home}/.claude"]}], "stderr_tail": f"at {home}"}
    m = run.mask(rec)
    assert m["session_id"] == "x" and m["events"][0]["uuid"] == "x"
    assert m["events"][0]["cwd"] == "~/x/y" and m["events"][0]["memory"] == ["~/.claude"]
    assert m["stderr_tail"] == "at ~" and m["events"][0]["n"] == 3
    assert rec["session_id"] == "abc-123"  # the input is not changed
    assert home not in json.dumps(m)
