"""Flat field vs graph walk (eval/flatfield/run.py).

1. Fixture graph (conftest.py): every count is worked out by hand in the comments, and the
   Cypher route and the reference.py route must give the same numbers.
2. Real store: the headline numbers in eval/flatfield/results.json are recomputed from the
   committed store and must match. Skipped if the store or the json is absent.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from parent_check import audit

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "eval" / "flatfield" / "run.py"
STORE = ROOT / "store" / "gleif.rl"
RESULTS = ROOT / "eval" / "flatfield" / "results.json"

spec = importlib.util.spec_from_file_location("flatfield_run", RUN)
ff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ff)


@pytest.fixture(scope="module")
def routes(fixture_store, fixture_csv):
    """(Cypher result, reference result, Cypher per-head counts, Python per-head counts, tables)."""
    conn = audit.connect(fixture_store)
    try:
        tc, cypher_counts = ff.cypher_tables(conn)
    finally:
        conn.close()
    tr = ff.reference_tables(fixture_csv, tc["names"])
    rc, gc_c = ff.analyze(tc)
    rr, gc_r = ff.analyze(tr)
    return rc, rr, cypher_counts, gc_c, gc_r, tc, tr


def test_fixture_both_routes_agree(routes):
    rc, rr, cypher_counts, gc_c, gc_r, tc, tr = routes
    assert ff.diff(rc, rr) == []
    assert cypher_counts == gc_c == gc_r
    for k in ("claims", "direct", "chain", "verdict"):
        assert tc[k] == tr[k]


def test_fixture_groups(routes):
    q1 = routes[0]["q1_groups"]
    # heads: A3 B2 C9 D9 E9 F9 G2 H9 H8 J9 K9. Same by field and chain: A3, B2, G2 (a 2-loop, G1 only).
    assert (q1["heads"], q1["groups_same"], q1["groups_differ"]) == (11, 3, 8)
    # H8 differs only because H2 has no direct parent; the other 7 differ for a checkable reason.
    assert q1["groups_differ_only_by_unchecked"] == 1
    assert q1["groups_differ_beyond_unchecked"] == 7
    # field-only: C1 benign, C2 + H2 unchecked, D1 + E1 stale, F1 + H1 live, J1 + K1 branch
    assert q1["field_only_by_reason"] == {"BENIGN_GAP": 1, "BRANCH_GAP": 2, "LIVE_CONFLICT": 2,
                                          "STALE": 2, "UNCHECKED": 2}
    assert q1["field_only_members"] == 9
    # chain-only: J8 reaches J9 and reports no ultimate parent
    assert q1["chain_only_by_class"] == {"NO_CLAIM": 1}
    assert q1["groups_with_chain_only_members"] == 1
    assert q1["groups_with_live_conflict_members"] == 2
    top = {g["lei"]: g for g in q1["top10_by_abs_difference"]}
    assert top["C9"]["field"] == 2 and top["C9"]["chain"] == 0 and top["C9"]["unchecked"] == 1
    assert top["C9"]["explained"] == 1
    # same size, different members: J9 has J1 by field and J8 by chain
    assert routes[2]["J9"] == [1, 1, 1, 1]  # field, chain, field-only, chain-only


def test_fixture_rollup(routes):
    r = routes[0]
    assert r["verdicts"] == {"OK": 2, "OVERSHOOT": 1, "BENIGN_GAP": 1, "BRANCH_GAP": 2, "STALE": 2,
                             "LIVE_CONFLICT": 2, "CYCLE": 1}
    assert (r["register"]["claims"], r["register"]["checked"], r["register"]["unchecked"]) == (13, 11, 2)
    q2 = r["q2_rollup"]
    assert q2["attributed_to_group_chain_does_not_reach"] == 8
    assert q2["by_verdict"]["CYCLE"] == 1
    assert q2["chain_reaches_head_not_named_pairs"] == 1
    assert q2["chain_reaches_head_not_named_companies"] == 1


def test_fixture_hops(routes):
    r = routes[0]
    q3 = r["q3_hops"]
    # depth 2: A1 (A2, A3), B1 (B2, B3), E1 (E2, E3); the other 8 have a top one hop up
    assert q3["chain_length_distribution"] == {"1": 8, "2": 3}
    # A1 reaches A3 in 2 hops; E1 needs the whole 2-hop chain to show E9 is not on it
    assert q3["needed_2_or_more"] == 2 and q3["needed_3_or_more"] == 0
    assert q3["needed_2_or_more_by_verdict"]["OK"] == 1 and q3["needed_2_or_more_by_verdict"]["STALE"] == 1
    q4 = r["q4_other"]
    assert (q4["flagged"], q4["live_conflicts"]) == (7, 2)
    # only C1's parent (C2) names the same ultimate parent; H1's parent H2 names H8
    assert q4["flagged_parent_field_agrees"] == 1 and q4["live_parent_field_agrees"] == 0
    assert q4["live_gap_2_or_more_hops_up"] == 0


def test_diff_finds_changes():
    assert ff.diff({"a": 1, "b": {"c": 2}}, {"a": 1, "b": {"c": 3}}) == ["/b/c: 2 vs 3"]
    assert ff.diff({"a": 1}, {"a": 1}) == []


# ---------------------------------------------------------------- real store

real = pytest.mark.skipif(not (STORE.exists() and RESULTS.exists()),
                          reason="store/gleif.rl or eval/flatfield/results.json missing")


@real
def test_real_store_matches_results_json():
    """Recompute everything from the committed store (about 20 s) and compare with the json."""
    saved = json.loads(RESULTS.read_text())
    conn = audit.connect(STORE)
    try:
        tc, cypher_counts = ff.cypher_tables(conn)
    finally:
        conn.close()
    res, counts = ff.analyze(tc)
    assert cypher_counts == counts
    assert ff.diff({k: v for k, v in saved.items() if k != "source"}, res) == []


@real
def test_real_store_headlines():
    q = json.loads(RESULTS.read_text())
    q1, q2 = q["q1_groups"], q["q2_rollup"]
    assert q["register"]["claims"] == 134_075 and q["register"]["checked"] == 120_366
    assert q["verdicts"]["LIVE_CONFLICT"] == 98 and q["verdicts"]["OVERSHOOT"] == 257
    assert q2["attributed_to_group_chain_does_not_reach"] == sum(q["verdicts"][v] for v in (
        "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT", "CYCLE"))
    sp = q1["spotlight"]
    assert (sp["IGJSJL3JD5P30I6NJZ34"]["field"], sp["IGJSJL3JD5P30I6NJZ34"]["chain"]) == (1017, 775)
    assert (sp["5493003BZYYYCDIO0R13"]["field"], sp["5493003BZYYYCDIO0R13"]["chain"]) == (98, 53)
    assert q1["field_only_by_reason"]["LIVE_CONFLICT"] == 98
    assert q1["groups_differ"] + q1["groups_same"] == q1["heads"]
