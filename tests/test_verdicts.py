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
    hits = audit.rows(conn, "search", q="Gamma", limit=5)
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
