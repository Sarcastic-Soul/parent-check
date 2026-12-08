"""Suggested fixes: shortlist of missing parent links and the transactional what-if.

Fixture graph (own, built here). Group of GU: GM -> GU, GK -> GM, all report GU.
Conflict: X1, X3 -> X2 (top, no parent), both report GU; X4 -> X2 reports a different
ultimate GV. Traps for the shortlist: W (below X2 and also under GM: linking X2 to it would
loop), S (lapsed record in GU's group), and Q (reports GU but does not chain to it).
"""

import csv
import shutil
import tempfile
from pathlib import Path

import pytest

from parent_check import audit, suggest
from parent_check.build import ENTITY_FIELDS, REL_FIELDS, import_store

ENT = {  # lei: (name, regStatus)
    "GU": ("Group Ultimate", "ISSUED"), "GM": ("Group Mid", "ISSUED"), "GK": ("Group Kid", "ISSUED"),
    "GV": ("Other Ultimate", "ISSUED"), "GVM": ("Other Mid", "ISSUED"),
    "X1": ("Lonely Child", "ISSUED"), "X2": ("Lonely Top", "ISSUED"),
    "X3": ("Lonely Child Two", "ISSUED"), "X4": ("Lonely Child Three", "ISSUED"),
    "W": ("Loop Trap", "ISSUED"), "S": ("Lapsed Member", "LAPSED"), "Q": ("No Chain Member", "ISSUED"),
}
DIRECT = [("GM", "GU"), ("GK", "GM"), ("GVM", "GV"), ("X1", "X2"), ("X3", "X2"), ("X4", "X2"),
          ("W", "X2"), ("W", "GM"), ("S", "GU")]
ULTIMATE = [("GM", "GU"), ("GK", "GU"), ("GVM", "GV"), ("X1", "GU"), ("X3", "GU"), ("X4", "GV"),
            ("W", "GU"), ("S", "GU"), ("Q", "GU")]
GU = "GU"


def _write(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "entities.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lei:ID(Entity)"] + [f"{c}:string" for c in ENTITY_FIELDS])
        for lei, (name, reg) in ENT.items():
            vals = {"name": name, "country": "GB", "regStatus": reg}
            w.writerow([lei] + [vals.get(c, "") for c in ENTITY_FIELDS])
    for fname, edges in (("direct", DIRECT), ("ultimate", ULTIMATE)):
        with open(d / f"{fname}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([":START_ID(Entity)", ":END_ID(Entity)"] + [f"{c}:string" for c in REL_FIELDS])
            for s, e in edges:
                w.writerow([s, e, "PUBLISHED", "2020-01-01", "FULLY_CORROBORATED", "2026-01-01"])
    return d


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    d = _write(tmp_path_factory.mktemp("sugcsv"))
    s = tmp_path_factory.mktemp("sugstore") / "s.rl"
    import_store(d, s)
    return s


@pytest.fixture(scope="module")
def rw(store):
    c = audit.connect(store, read_only=False)
    yield c
    c.close()


def _leis(r):
    return [c["lei"] for c in r["candidates"]]


def test_fixture_has_the_conflicts(rw):
    v = audit.verdicts(rw)
    assert v[("X1", "GU")] == v[("X3", "GU")] == v[("X4", "GV")] == "LIVE_CONFLICT"
    assert v[("GM", "GU")] == "OK"


def test_candidates_are_group_members_in_stable_order(rw):
    r = suggest.suggest(rw, "X1")
    assert (r["verdict"], r["top"], r["ultimate"]) == ("LIVE_CONFLICT", "X2", "GU")
    assert _leis(r) == ["GU", "GM", "GK"]
    assert [c["depth_to_U"] for c in r["candidates"]] == [0, 1, 2]
    assert all(c["reason"] and c["name"] and c["country"] == "GB" for c in r["candidates"])
    assert "not a ranking" in r["order_note"]
    # same answer twice
    assert suggest.suggest(rw, "X1") == r


def test_traps_are_left_out(rw):
    got = set(_leis(suggest.suggest(rw, "X1")))
    assert "W" not in got      # below the top: linking would loop
    assert "S" not in got      # lapsed record
    assert "Q" not in got      # reports GU but its chain does not reach GU
    assert not got & {"X1", "X2", "X3", "X4", "GV", "GVM"}


def test_cap_keeps_total(rw):
    r = suggest.suggest(rw, "X1", cap=1)
    assert _leis(r) == ["GU"]
    assert r["suggestions"][0]["total_candidates"] == 3


def test_other_ultimate_gets_its_own_shortlist(rw):
    r = suggest.suggest(rw, "X4")
    assert (r["top"], r["ultimate"]) == ("X2", "GV")
    assert _leis(r) == ["GV", "GVM"]


def test_no_suggestion_when_not_a_live_conflict(rw):
    r = suggest.suggest(rw, "GM")
    assert r["verdict"] == "OK" and r["candidates"] == [] and r["top"] is None and r["note"]
    r = suggest.suggest(rw, "GU")   # no parents at all
    assert r["candidates"] == [] and r["verdict"] is None


def _edges(conn):
    return sorted((r["a"], r["b"]) for r in conn.execute(
        "MATCH (a:Entity)-[:DIRECT_PARENT]->(b:Entity) RETURN a.lei AS a, b.lei AS b"))


@pytest.mark.parametrize("parent", ["GU", "GM"])
def test_add_link_resolves_and_rolls_back(rw, parent):
    edges, verdicts = _edges(rw), audit.verdicts(rw)
    r = suggest.add_link_conn(rw, "X2", parent)
    assert r["conflicts_before"] == 3
    assert r["conflicts_resolved"] == 2
    assert r["resolved"] == ["X1->GU", "X3->GU"]
    assert r["conflicts_after"] == 1 and r["remaining_conflicts_by_ultimate"] == {"GV": 1}
    assert r["new_conflicts"] == [] and r["rolled_back"] is True
    assert r["verdicts_after"]["OK"] >= 2
    assert _edges(rw) == edges            # edge is gone
    assert audit.verdicts(rw) == verdicts  # nothing else moved
    assert rw.autocommit is True


def test_add_link_wrong_parent_resolves_nothing(rw):
    r = suggest.add_link_conn(rw, "X2", "GVM")
    assert r["conflicts_resolved"] == 1 and r["resolved"] == ["X4->GV"]
    assert r["remaining_conflicts_by_ultimate"] == {"GU": 2}


def test_add_link_loop_is_reported_not_kept(rw):
    r = suggest.add_link_conn(rw, "X2", "W")     # W is below X2: X2 -> W -> X2
    assert r["verdicts_after"].get("CYCLE", 0) >= 1
    assert ("X2", "W") not in _edges(rw)


def test_add_link_rejects_bad_input(rw):
    with pytest.raises(ValueError):
        suggest.add_link_conn(rw, "X2", "X2")
    with pytest.raises(ValueError):
        suggest.add_link_conn(rw, "X2", "NOPE")


def test_add_link_wrapper_uses_a_scratch_copy(tmp_path):
    # own store: the shared one is held open by the `rw` fixture (one opener per .rl)
    store = tmp_path / "w.rl"
    import_store(_write(tmp_path / "csv"), store)
    before = {p.name for p in Path(tempfile.gettempdir()).glob(f"{audit.SCRATCH_PREFIX}*")}
    r = suggest.add_link(store, "X2", "GU")
    assert r["conflicts_resolved"] == 2
    after = {p.name for p in Path(tempfile.gettempdir()).glob(f"{audit.SCRATCH_PREFIX}*")}
    assert after <= before                 # our scratch dir is already gone


# ---- committed store (read through a scratch copy so nothing else needs the file) ----

STORE = Path("store/gleif.rl")
GLENKERIE, FINCO, LUX = "21380018R31CY58TNW27", "8945002Q8CO1BE22YD65", "9845009C87FD8753EC91"


@pytest.fixture(scope="module")
def real():
    if not STORE.exists():
        pytest.skip("store/gleif.rl not built")
    scratch = audit.scratch_copy(STORE)
    c = audit.connect(scratch, read_only=False)
    yield c
    c.close()
    shutil.rmtree(scratch.parent, ignore_errors=True)


def test_real_glenkerie_shortlist(real):
    r = suggest.suggest(real, GLENKERIE)
    assert (r["verdict"], r["top"], r["ultimate"]) == ("LIVE_CONFLICT", FINCO, LUX)
    assert r["candidates"][0]["lei"] == LUX and r["candidates"][0]["depth_to_U"] == 0
    assert 1 < len(r["candidates"]) <= suggest.DEFAULT_CAP
    assert r["suggestions"][0]["top_exception"] == "NON_PUBLIC"
    assert FINCO not in _leis(r)


def test_real_glenkerie_add_link(real):
    edges = next(iter(real.execute("MATCH ()-[r:DIRECT_PARENT]->() RETURN count(r) AS n")))["n"]
    r = suggest.add_link_conn(real, FINCO, LUX)
    assert f"{GLENKERIE}->{LUX}" in r["resolved"]
    assert r["conflicts_resolved"] >= 1 and r["conflicts_after"] < r["conflicts_before"]
    assert next(iter(real.execute("MATCH ()-[r:DIRECT_PARENT]->() RETURN count(r) AS n")))["n"] == edges
    assert audit.verdicts(real, [GLENKERIE])[(GLENKERIE, LUX)] == "LIVE_CONFLICT"
