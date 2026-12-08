"""Shared fixtures: a tiny hand-made GLEIF-shaped graph with one case per verdict."""

import csv
from pathlib import Path

import pytest

from parent_check.build import ENTITY_FIELDS, REL_FIELDS, import_store

# lei -> (name, regStatus, directException)
ENTITIES = {
    # OK: A1 -> A2 -> A3, ultimate A3
    "A1": ("Alpha Sub", "ISSUED", ""), "A2": ("Alpha Mid", "ISSUED", ""), "A3": ("Alpha Top", "ISSUED", ""),
    # OVERSHOOT: B1 -> B2 -> B3, ultimate B2
    "B1": ("Beta Sub", "ISSUED", ""), "B2": ("Beta Mid", "ISSUED", ""), "B3": ("Beta Top", "ISSUED", ""),
    # BENIGN_GAP: C1 -> C2 (NO_LEI above it), ultimate C9; C2 also reports C9
    "C1": ("Gamma Sub", "ISSUED", ""), "C2": ("Gamma Hold", "ISSUED", "NO_LEI"), "C9": ("Gamma Österreich Ultimate", "ISSUED", ""),
    # STALE: D1 (LAPSED) -> D2, ultimate D9
    "D1": ("Delta Sub", "LAPSED", ""), "D2": ("Delta Top", "ISSUED", ""), "D9": ("Delta Elsewhere", "ISSUED", ""),
    # STALE via intermediate: E1 -> E2 (RETIRED) -> E3, ultimate E9
    "E1": ("Eps Sub", "ISSUED", ""), "E2": ("Eps Mid", "RETIRED", ""), "E3": ("Eps Top", "ISSUED", ""),
    "E9": ("Eps Elsewhere", "ISSUED", ""),
    # LIVE_CONFLICT: F1 -> F2, ultimate F9, all live, F2 has no exception
    "F1": ("Phi Sub", "ISSUED", ""), "F2": ("Phi Top", "ISSUED", ""), "F9": ("Phi Elsewhere", "ISSUED", ""),
    # CYCLE: G1 -> G2 -> G1, ultimate G2
    "G1": ("Gee One", "ISSUED", ""), "G2": ("Gee Two", "ISSUED", ""),
    # gap but top names a different ultimate -> not benign -> LIVE_CONFLICT
    "H1": ("Eta Sub", "ISSUED", ""), "H2": ("Eta Hold", "ISSUED", "NON_PUBLIC"), "H8": ("Eta Other", "ISSUED", ""),
    "H9": ("Eta Ultimate", "ISSUED", ""),
    # BRANCH_GAP: J1 -> J2 (a branch of J8), J8 -> J9, ultimate J9
    "J1": ("Iota Sub", "ISSUED", ""), "J2": ("Iota Bank London Branch", "ISSUED", ""),
    "J8": ("Iota Bank", "ISSUED", ""), "J9": ("Iota Group", "ISSUED", ""),
    # BRANCH_GAP, head office is the ultimate itself: K1 -> K2 (branch of K9), ultimate K9
    "K1": ("Kappa Sub", "ISSUED", ""), "K2": ("Kappa Branch", "ISSUED", ""), "K9": ("Kappa Head", "ISSUED", ""),
}
BRANCH = [("J2", "J8"), ("K2", "K9")]
DIRECT = [("A1", "A2"), ("A2", "A3"), ("B1", "B2"), ("B2", "B3"), ("C1", "C2"), ("D1", "D2"),
          ("E1", "E2"), ("E2", "E3"), ("F1", "F2"), ("G1", "G2"), ("G2", "G1"), ("H1", "H2"),
          ("J1", "J2"), ("J8", "J9"), ("K1", "K2")]
ULTIMATE = [("A1", "A3"), ("A2", "A3"), ("B1", "B2"), ("C1", "C9"), ("C2", "C9"), ("D1", "D9"),
            ("E1", "E9"), ("F1", "F9"), ("G1", "G2"), ("H1", "H9"), ("H2", "H8"), ("J1", "J9"),
            ("K1", "K9")]
EXPECTED = {
    ("A1", "A3"): "OK", ("A2", "A3"): "OK", ("B1", "B2"): "OVERSHOOT", ("C1", "C9"): "BENIGN_GAP",
    ("D1", "D9"): "STALE", ("E1", "E9"): "STALE", ("F1", "F9"): "LIVE_CONFLICT", ("G1", "G2"): "CYCLE",
    ("H1", "H9"): "LIVE_CONFLICT", ("J1", "J9"): "BRANCH_GAP", ("K1", "K9"): "BRANCH_GAP",
}


def write_fixture_csvs(d: Path, entities=None, direct=None, ultimate=None, branch=None) -> Path:
    """CSVs for a tiny graph (default: the verdict-per-case fixture above)."""
    entities = ENTITIES if entities is None else entities
    direct = DIRECT if direct is None else direct
    ultimate = ULTIMATE if ultimate is None else ultimate
    branch = BRANCH if branch is None else branch
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "entities.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lei:ID(Entity)"] + [f"{c}:string" for c in ENTITY_FIELDS])
        for lei, (name, reg, dexc) in entities.items():
            vals = {"name": name, "country": "IN" if lei.startswith("A") else "US",
                    "regStatus": reg, "directException": dexc}
            w.writerow([lei] + [vals.get(c, "") for c in ENTITY_FIELDS])
    for fname, edges in (("direct", direct), ("ultimate", ultimate), ("branch", branch)):
        with open(d / f"{fname}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([":START_ID(Entity)", ":END_ID(Entity)"] + [f"{c}:string" for c in REL_FIELDS])
            for s, e in edges:
                w.writerow([s, e, "PUBLISHED", "2020-01-01", "FULLY_CORROBORATED", "2026-01-01"])
    return d


@pytest.fixture(scope="session")
def fixture_csv(tmp_path_factory) -> Path:
    return write_fixture_csvs(tmp_path_factory.mktemp("csv"))


@pytest.fixture(scope="session")
def fixture_store(fixture_csv, tmp_path_factory) -> Path:
    store = tmp_path_factory.mktemp("store") / "fixture.rl"
    import_store(fixture_csv, store)
    return store


@pytest.fixture()
def conn(fixture_store):
    from parent_check.audit import connect

    c = connect(fixture_store)
    yield c
    c.close()
