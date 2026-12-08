"""Independent pure-Python audit, used as the oracle for the Cypher audit.

Reads the same CSVs that `relate import` loads (data/csv/<stamp>/) and applies
the verdict rules with plain dicts and BFS. It shares no code with audit.py.

Verdict rules, for every entity C that reports both a direct parent and an
ultimate parent U (both ACTIVE):

  chain(C) = every entity reachable from C by following DIRECT_PARENT upward
  tops(C)  = entities in chain(C) that report no direct parent

  CYCLE         C is reachable from itself
  OK            U is in chain(C) and U reports no direct parent
  OVERSHOOT     U is in chain(C) but the chain continues above U
  -- U is NOT in chain(C) ("flagged" by a naive check) --
  BENIGN_GAP    a top T has a direct-parent reporting exception (e.g. NO_LEI,
                NON_PUBLIC) and T itself reports U as its ultimate parent:
                the chain breaks at an owner with no LEI, but agrees on U
  BRANCH_GAP    a top T is an international branch (BRANCH_OF) whose head office
                is U, or whose head office's direct-parent chain reaches U
  STALE         C, U or any entity in chain(C) has a lapsed/retired LEI
  LIVE_CONFLICT none of the above: every record is live, nothing explains it
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

LIVE = {"ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL", ""}
FLAGGED = ("BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT")


def load(csv_dir: Path):
    ent: dict[str, dict] = {}
    with open(csv_dir / "entities.csv", newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        head = [h.split(":")[0] for h in next(r)]
        for row in r:
            d = dict(zip(head, row))
            ent[d["lei"]] = d
    D: dict[str, set[str]] = defaultdict(set)
    U: dict[str, set[str]] = defaultdict(set)
    B: dict[str, set[str]] = defaultdict(set)
    for name, tgt in (("direct", D), ("ultimate", U), ("branch", B)):
        if not (csv_dir / f"{name}.csv").exists():  # older snapshots have no branch.csv
            continue
        with open(csv_dir / f"{name}.csv", newline="", encoding="utf-8") as f:
            r = csv.reader(f)
            next(r)
            for row in r:
                tgt[row[0]].add(row[1])
    ent["__branch__"] = B  # kept inside ent so load() still returns (ent, D, U)
    return ent, D, U


def chain(c: str, D: dict[str, set[str]]) -> tuple[list[str], bool]:
    seen = {c}
    order: list[str] = []
    frontier = [c]
    cycle = False
    while frontier:
        nxt = []
        for x in frontier:
            for p in D.get(x, ()):
                if p == c:
                    cycle = True
                if p not in seen:
                    seen.add(p)
                    order.append(p)
                    nxt.append(p)
        frontier = nxt
    return order, cycle


def verdict(c: str, u: str, ent, D, U) -> str:
    ch, cyc = chain(c, D)
    if cyc:
        return "CYCLE"
    on = set(ch)
    if u in on:
        return "OVERSHOOT" if D.get(u) else "OK"
    tops = [t for t in ch if not D.get(t)]
    for t in tops:
        if ent.get(t, {}).get("directException") and u in U.get(t, ()):
            return "BENIGN_GAP"
    B = ent.get("__branch__", {})
    for t in tops:
        for h in B.get(t, ()):
            if h == u or u in chain(h, D)[0]:
                return "BRANCH_GAP"
    for x in [c, u, *ch]:
        if ent.get(x, {}).get("regStatus", "") not in LIVE:
            return "STALE"
    return "LIVE_CONFLICT"


def audit(csv_dir: Path) -> dict[tuple[str, str], str]:
    ent, D, U = load(csv_dir)
    out = {}
    for c, ups in U.items():
        if c not in D:
            continue
        for u in ups:
            out[(c, u)] = verdict(c, u, ent, D, U)
    return out


if __name__ == "__main__":
    import json
    import sys

    from .build import latest_raw

    d = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/csv") / latest_raw().name
    res = audit(d)
    cnt = Counter(res.values())
    print(json.dumps({"checked": len(res), "flagged": sum(cnt[k] for k in FLAGGED), **dict(cnt)}, indent=2))
