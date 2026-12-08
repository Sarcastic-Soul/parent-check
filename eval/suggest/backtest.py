"""Backtest of "suggested fixes" against GLEIF's own later data, plus a look at today's conflicts.

Part 1 (backtest, old data -> new data)
  * Verdicts at the OLD date come from reference.py (plain Python, independent of the Cypher).
  * Shortlists come from the real product code: a temporary store is built from the OLD
    CSVs (`relate import`), and suggest.suggest() runs on it for every LIVE_CONFLICT child.
  * Labels come from the NEW CSVs: did the chain top gain a direct parent it did not have?
    Is that new parent in the shortlist built from the OLD data?
  * One unit = one distinct chain top (a top shared by many conflicts counts once).

Part 2 (today's store, no labels)
  * For every current LIVE_CONFLICT: does it get a non-empty shortlist, and how many
    conflicts would the first candidate resolve through suggest.add_link_conn()
    (transaction on a scratch copy, rolled back)?

Usage:
  DO_NOT_TRACK=1 .venv/bin/python eval/suggest/backtest.py \
      [--old data/csv/20260909-1600] [--new data/csv/<latest>] [--store store/gleif.rl] [--cap 10]
Writes eval/suggest/backtest.json.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import statistics
import sys
import time
import tempfile
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("DO_NOT_TRACK", "1")

from parent_check import audit, reference, suggest  # noqa: E402
from parent_check.build import import_store  # noqa: E402

Z95 = 1.959964


def wilson(x: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = x / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def ci(x: int, n: int) -> dict:
    lo, hi = wilson(x, n)
    return {"x": x, "n": n, "pct": round(100 * x / n, 1) if n else None,
            "ci95_pct": [round(100 * lo, 1), round(100 * hi, 1)]}


# ---------------------------------------------------------------- part 1: backtest

def backtest(old_dir: Path, new_dir: Path, cap: int) -> dict:
    ent_o, D_o, U_o = reference.load(old_dir)
    ent_n, D_n, U_n = reference.load(new_dir)
    old = reference.audit(old_dir)
    new = reference.audit(new_dir)
    conflicts = sorted(k for k, v in old.items() if v == "LIVE_CONFLICT")

    # top -> conflict pairs whose chain ends there (a conflict can have several tops)
    by_top: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for c, u in conflicts:
        for t in reference.chain(c, D_o)[0]:
            if not D_o.get(t):
                by_top[t].append((c, u))

    tmp = Path(tempfile.mkdtemp(prefix="suggest-backtest-"))
    try:
        store = tmp / "old.rl"
        import_store(old_dir, store)
        conn = audit.connect(store)  # freshly built temp store, not store/gleif.rl
        kids = sorted({c for c, _ in conflicts})
        cy = audit.verdicts(conn, kids)   # Cypher must agree with reference.py on these children
        assert all(cy.get(k) == "LIVE_CONFLICT" for k in conflicts), "Cypher and reference disagree"
        capped: dict[str, dict[str, dict]] = defaultdict(dict)   # top -> candidate lei -> candidate
        total: dict[str, set[str]] = defaultdict(set)            # uncapped, for size stats
        pair_short: dict[tuple[str, str], dict[str, set]] = defaultdict(lambda: defaultdict(set))  # (c,u) -> top -> leis
        for i, c in enumerate(kids, 1):
            t0 = time.perf_counter()
            r = suggest.suggest(conn, c, cap=10**6)   # full list; the product cap is applied below
            for s in r["suggestions"]:
                total[s["top"]].update(x["lei"] for x in s["candidates"])
                for x in s["candidates"][:cap]:
                    capped[s["top"]][x["lei"]] = x
                    pair_short[(c, s["ultimate"])][s["top"]].add(x["lei"])
            print(f"  [{i}/{len(kids)}] {c} {time.perf_counter() - t0:.1f}s", file=sys.stderr, flush=True)
        conn.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    rows = []
    for t, pairs in sorted(by_top.items()):
        gained = sorted(D_n.get(t, set()) - D_o.get(t, set()))
        ults = sorted({u for _, u in pairs})
        short = set(capped.get(t, {}))
        row = {
            "top": t, "name": ent_o.get(t, {}).get("name", ""), "conflicts": len(pairs),
            "ultimates": ults, "shortlist_capped": len(short), "shortlist_total": len(total.get(t, ())),
            "gained_parents": gained,
            "hit_capped": bool(gained) and bool(set(gained) & short),
            "hit_uncapped": bool(gained) and bool(set(gained) & total.get(t, set())),
            "straight_to_U": bool(gained) and bool(set(gained) & set(ults)),
            "any_conflict_fixed_now": any(new.get(k) in ("OK", "OVERSHOOT") for k in pairs),
        }
        rows.append(row)

    # pair level: the 17 pairs that GLEIF fixed (same count as eval/timesplit). Pairs that share a
    # top are not independent, so this is a second view, not a second sample.
    fixed_pairs = [k for k in conflicts if new.get(k) in ("OK", "OVERSHOOT")]
    pair_hit = pair_u = 0
    for (c, u) in fixed_pairs:
        for t, short in pair_short[(c, u)].items():
            gained = D_n.get(t, set()) - D_o.get(t, set())
            if gained & short:
                pair_hit += 1
                pair_u += u in gained
                break
    n_top = len(rows)
    labelled = [r for r in rows if r["gained_parents"]]
    n_l = len(labelled)
    hit = sum(r["hit_capped"] for r in labelled)
    hit_un = sum(r["hit_uncapped"] for r in labelled)
    straight = sum(r["straight_to_U"] for r in labelled)
    fixed = sum(r["any_conflict_fixed_now"] for r in labelled)
    sizes_cap = [r["shortlist_capped"] for r in rows]
    sizes_tot = [r["shortlist_total"] for r in rows]
    sizes_hit = [r["shortlist_capped"] for r in labelled if r["hit_capped"]]
    return {
        "old": old_dir.name, "new": new_dir.name, "cap": cap,
        "checked_pairs_old": len(old), "live_conflict_pairs_old": len(conflicts),
        "distinct_tops": n_top,
        "tops_with_nonempty_shortlist": sum(1 for r in rows if r["shortlist_capped"]),
        "tops_gained_parent": ci(n_l, n_top),
        "hit_in_shortlist_capped": ci(hit, n_l),
        "hit_in_shortlist_uncapped": ci(hit_un, n_l),
        "link_straight_to_U": ci(straight, n_l),
        "straight_to_U_among_hits": {"x": sum(r["straight_to_U"] and r["hit_capped"] for r in labelled), "n": hit},
        "gained_parent_and_conflict_now_fixed": ci(fixed, n_l),
        "shortlist_size_capped": {"median_all_tops": statistics.median(sizes_cap),
                                  "median_hits": statistics.median(sizes_hit) if sizes_hit else None,
                                  "max": max(sizes_cap)},
        "shortlist_size_uncapped": {"median_all_tops": statistics.median(sizes_tot), "max": max(sizes_tot)},
        "pairs_fixed_by_gleif": len(fixed_pairs),
        "pairs_fixed_hit_in_shortlist": ci(pair_hit, len(fixed_pairs)),
        "pairs_fixed_straight_to_U": {"x": pair_u, "n": len(fixed_pairs)},
        "rows": rows,
    }


# ---------------------------------------------------------------- part 2: today's conflicts

def current(store: Path, cap: int) -> dict:
    scratch = audit.scratch_copy(store)
    conn = audit.connect(scratch, read_only=False)
    try:
        conflicts = sorted(k for k, v in audit.verdicts(conn).items() if v == "LIVE_CONFLICT")
        children = sorted({c for c, _ in conflicts})
        sug = {c: suggest.suggest(conn, c, cap=cap) for c in children}
        nonempty = [c for c in children if sug[c]["candidates"]]
        pairs = {}  # (top, ultimate) -> first candidate + conflicts
        for c, r in sug.items():
            for s in r["suggestions"]:
                pairs.setdefault((s["top"], s["ultimate"]), {"top_name": s["top_name"], "first": s["candidates"][:1],
                                                             "total": s["total_candidates"], "children": set()})
                pairs[(s["top"], s["ultimate"])]["children"].add(c)
        by_top: dict[str, dict] = defaultdict(dict)
        for (t, u), p in sorted(pairs.items()):
            res = None
            if p["first"]:
                res = suggest.add_link_conn(conn, t, p["first"][0]["lei"])
            by_top[t][u] = {"first_candidate": p["first"][0] if p["first"] else None,
                            "first_is_U": bool(p["first"] and p["first"][0]["depth_to_U"] == 0),
                            "total_candidates": p["total"], "conflict_children": len(p["children"]),
                            "resolved": res["conflicts_resolved"] if res else 0,
                            "conflicts_under_top": res["conflicts_before"] if res else None,
                            "new_conflicts": len(res["new_conflicts"]) if res else None}
        tops = []
        for t, d in sorted(by_top.items()):
            best_u = max(d, key=lambda u: d[u]["resolved"])
            tops.append({"top": t, "ultimates": d, "n_ultimates": len(d), "best_ultimate": best_u,
                         "best_resolved": d[best_u]["resolved"]})
        conflicts_under = sum(max((v["conflicts_under_top"] or 0) for v in t["ultimates"].values()) for t in tops)
        return {
            "live_conflict_pairs": len(conflicts), "conflict_children": len(children),
            "with_nonempty_shortlist": ci(len(nonempty), len(children)),
            "distinct_tops": len(tops),
            "tops_naming_several_ultimates": sum(1 for t in tops if t["n_ultimates"] > 1),
            "first_candidate_is_U": sum(v["first_is_U"] for t in tops for v in t["ultimates"].values()),
            "pairs_top_ultimate": sum(t["n_ultimates"] for t in tops),
            "resolved_by_one_link_per_top_best_choice": sum(t["best_resolved"] for t in tops),
            "resolved_if_every_pair_linked_to_its_first_candidate": sum(v["resolved"] for t in tops for v in t["ultimates"].values()),
            "conflicts_under_all_tops": conflicts_under,
            "tops": tops,
        }
    finally:
        conn.close()
        shutil.rmtree(scratch.parent, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", type=Path, default=Path("data/csv/20260909-1600"))
    ap.add_argument("--new", type=Path, default=None, help="default: newest data/csv/<stamp>")
    ap.add_argument("--store", type=Path, default=Path("store/gleif.rl"))
    ap.add_argument("--cap", type=int, default=suggest.DEFAULT_CAP)
    ap.add_argument("--skip-current", action="store_true")
    a = ap.parse_args()
    new = a.new or sorted(p for p in Path("data/csv").iterdir()
                          if re.fullmatch(r"\d{8}-\d{4}", p.name) and (p / "entities.csv").exists())[-1]
    out = {"backtest": backtest(a.old, new, a.cap)}
    if not a.skip_current:
        out["current"] = current(a.store, a.cap)
    dest = Path(__file__).parent / "backtest.json"
    dest.write_text(json.dumps(out, indent=2, default=list))
    b = out["backtest"]
    print({k: v for k, v in b.items() if k != "rows"})
    if "current" in out:
        print({k: v for k, v in out["current"].items() if k != "tops"})
    print("->", dest)


if __name__ == "__main__":
    main()
