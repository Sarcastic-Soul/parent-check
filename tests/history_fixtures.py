"""Synthetic three-publish fixture for tests/test_history.py.

Writes data/csv-shaped folders (same CSV shapes build.py writes) for three dates.
Only the newest has branch.csv, like the real data. One case per kind of change:

  A1 -> A2 -> A3        ultimate A3                    OK on every date
  L1 -> L2 -> L3        ultimate L3 (L1, L2 both)      link L2->L3 removed on date 2, L2->L4 added:
                                                       OK, then LIVE_CONFLICT
  M1 -> M2              ultimate M9                    LIVE_CONFLICT, then link M2->M9 added: OK
  S1 -> S2              ultimate S9 (never linked)     LIVE_CONFLICT, then S2 LAPSED: STALE
  C1 -> C2              ultimate C9, C2 also says C9   exception NO_LEI on date 2 only:
                                                       LIVE_CONFLICT, BENIGN_GAP, LIVE_CONFLICT
  J1 -> J2              ultimate J9; J2 branch of J9   branch link only on date 3:
                                                       LIVE_CONFLICT, LIVE_CONFLICT, BRANCH_GAP
  N1 -> N2              ultimate N2                    entities appear on date 3 only: OK
"""

from __future__ import annotations

import csv
from pathlib import Path

from parent_check.build import ENTITY_FIELDS, REL_FIELDS

STAMPS = ["20260101-0000", "20260201-0000", "20260301-0000"]
KEYS = ["20260101", "20260201", "20260301"]
DATES = ["2026-01-01", "2026-02-01", "2026-03-01"]

NAMES = {
    "A1": "Alpha Sub", "A2": "Alpha Mid", "A3": "Alpha Top",
    "L1": "Lima Sub", "L2": "Lima Funds", "L3": "Lima Group", "L4": "Lima Holding",
    "M1": "Mike Sub", "M2": "Mike Mid", "M9": "Mike Group",
    "S1": "Sierra Sub", "S2": "Sierra Mid", "S9": "Sierra Elsewhere",
    "C1": "Charlie Sub", "C2": "Charlie Hold", "C9": "Charlie Group",
    "J1": "Juliet Sub", "J2": "Juliet Branch", "J9": "Juliet Group",
    "N1": "November Sub", "N2": "November Top",
}

# per date: entities {lei: (regStatus, directException)}, direct, ultimate, branch
_BASE = ["A1", "A2", "A3", "L1", "L2", "L3", "L4", "M1", "M2", "M9", "S1", "S2", "S9",
         "C1", "C2", "C9", "J1", "J2", "J9"]
_D = {
    0: dict(
        direct=[("A1", "A2"), ("A2", "A3"), ("L1", "L2"), ("L2", "L3"), ("M1", "M2"), ("S1", "S2"),
                ("C1", "C2"), ("J1", "J2")],
    ),
}
_D[1] = dict(direct=[("A1", "A2"), ("A2", "A3"), ("L1", "L2"), ("L2", "L4"), ("M1", "M2"), ("M2", "M9"),
                     ("S1", "S2"), ("C1", "C2"), ("J1", "J2")])
_D[2] = dict(direct=_D[1]["direct"] + [("N1", "N2")])

_ULT = [("A1", "A3"), ("A2", "A3"), ("L1", "L3"), ("L2", "L3"), ("M1", "M9"), ("S1", "S9"),
        ("C1", "C9"), ("C2", "C9"), ("J1", "J9")]
ULTIMATE = [_ULT, _ULT, _ULT + [("N1", "N2")]]
BRANCH = [[], [], [("J2", "J9")]]

# (lei, date index) -> (regStatus, directException) overrides of ("ISSUED", "")
OVERRIDE = {("S2", 1): ("LAPSED", ""), ("S2", 2): ("LAPSED", ""), ("C2", 1): ("ISSUED", "NO_LEI")}

# verdicts per (child, ultimate) per date; None = not checked on that date
EXPECTED = {
    ("A1", "A3"): ["OK", "OK", "OK"],
    ("A2", "A3"): ["OK", "OK", "OK"],
    ("L1", "L3"): ["OK", "LIVE_CONFLICT", "LIVE_CONFLICT"],
    ("L2", "L3"): ["OK", "LIVE_CONFLICT", "LIVE_CONFLICT"],
    ("M1", "M9"): ["LIVE_CONFLICT", "OK", "OK"],
    ("S1", "S9"): ["LIVE_CONFLICT", "STALE", "STALE"],
    ("C1", "C9"): ["LIVE_CONFLICT", "BENIGN_GAP", "LIVE_CONFLICT"],
    ("J1", "J9"): ["LIVE_CONFLICT", "LIVE_CONFLICT", "BRANCH_GAP"],
    ("N1", "N2"): [None, None, "OK"],
}


def _write(path: Path, head: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)


def write_history_fixture(root: Path) -> list[Path]:
    """Create three snapshot folders under `root`; return them oldest first."""
    dirs = []
    for i, stamp in enumerate(STAMPS):
        d = root / stamp
        d.mkdir(parents=True, exist_ok=True)
        leis = _BASE + (["N1", "N2"] if i == 2 else [])
        rows = []
        for lei in leis:
            reg, dex = OVERRIDE.get((lei, i), ("ISSUED", ""))
            vals = {"name": NAMES[lei], "country": "US", "regStatus": reg, "directException": dex}
            rows.append([lei] + [vals.get(c, "") for c in ENTITY_FIELDS])
        _write(d / "entities.csv", ["lei:ID(Entity)"] + [f"{c}:string" for c in ENTITY_FIELDS], rows)
        rel_head = [":START_ID(Entity)", ":END_ID(Entity)"] + [f"{c}:string" for c in REL_FIELDS]
        props = ["PUBLISHED", "2020-01-01", "FULLY_CORROBORATED", f"{DATES[i]}"]
        _write(d / "direct.csv", rel_head, [[s, t, *props] for s, t in _D[i]["direct"]])
        _write(d / "ultimate.csv", rel_head, [[s, t, *props] for s, t in ULTIMATE[i]])
        if i == 2:  # only the newest publish has branch links
            _write(d / "branch.csv", rel_head, [[s, t, *props] for s, t in BRANCH[i]])
        dirs.append(d)
    return dirs
