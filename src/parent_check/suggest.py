"""Suggested fixes for LIVE_CONFLICT records, and a "what if this link is added" check.

suggest(conn, child_lei)
    For a LIVE_CONFLICT (child C reports ultimate parent U, but U is not on C's chain),
    list entities the chain top T could plausibly be linked to. Shortlist = U itself plus
    every entity that reports U as its ultimate parent and chains up to U (a real member of
    U's group). The list is capped and ordered deterministically (U first, then fewest hops
    to U, then name). That order is a tie-break, NOT a ranking of how likely each one is.

add_link_conn(conn, child_top_lei, parent_lei) / add_link(store, top, parent)
    Create the DIRECT_PARENT edge top -> parent inside a transaction, recompute the verdicts of
    everything whose chain passes through top, report before/after, roll back, and assert the
    edge is gone. add_link works on a scratch copy of the store.

Both answers come from queries/suggest_candidates.cypher plus the shared verdict and
descendants queries.
"""

from __future__ import annotations

import shutil
import time
from collections import Counter

from . import audit

DEFAULT_CAP = 10
AGREE = ("OK", "OVERSHOOT")
ORDER_NOTE = ("Ordered: the ultimate parent first, then fewest hops to it, then name. "
              "This is a stable tie-break, not a ranking of likelihood.")


def _reason(c: dict, ultimate: str) -> str:
    if c["depth_to_U"] == 0:
        return "is the reported ultimate parent; link the chain top straight to it"
    n = c["depth_to_U"]
    return (f"reports {ultimate} as its ultimate parent and chains up to it in {n} "
            f"hop{'s' if n != 1 else ''} (a member of that group)")


def suggest(conn, child_lei: str, cap: int = DEFAULT_CAP) -> dict:
    """Shortlist of likely missing parent links for one entity.

    Returns {child, verdict, top, ultimate, candidates, ...}. `top` / `ultimate` / `candidates`
    describe the first suggestion; `suggestions` holds one entry per (chain top, ultimate parent)
    when there are several. Anything that is not a LIVE_CONFLICT gets an empty list and a note.
    """
    child_lei = child_lei.upper()
    v = audit.verdicts(conn, [child_lei])
    conflicts = sorted(u for (c, u), x in v.items() if c == child_lei and x == "LIVE_CONFLICT")
    out = {"child": child_lei, "verdict": None, "top": None, "ultimate": None,
           "candidates": [], "suggestions": [], "order_note": ORDER_NOTE}
    if not conflicts:
        verdicts = sorted(set(v.values()))
        out["verdict"] = verdicts[0] if len(verdicts) == 1 else (verdicts or None)
        out["note"] = ("no suggestions: only LIVE_CONFLICT records get them"
                       if v else "no suggestions: entity reports no direct and ultimate parent pair")
        return out
    out["verdict"] = "LIVE_CONFLICT"
    for u in conflicts:
        for r in audit.rows(conn, "suggest_candidates", lei=child_lei, ultimate=u,
                            live=audit.LIVE, cap=cap):
            cands = [{**c, "reason": _reason(c, u)} for c in r["candidates"]]
            out["suggestions"].append({
                "top": r["top"], "top_name": r["topName"], "top_country": r["topCountry"],
                "top_exception": r["topException"], "top_reports_ultimate": bool(r["topReportsU"]),
                "ultimate": r["ultimate"], "ultimate_name": r["ultimateName"],
                "ultimate_country": r["ultimateCountry"],
                "total_candidates": r["total"], "candidates": cands,
            })
    if out["suggestions"]:
        first = out["suggestions"][0]
        out.update(top=first["top"], ultimate=first["ultimate"], candidates=first["candidates"])
    if len(conflicts) > 1:
        out["note"] = ("this entity names several ultimate parents that are all off its chain; "
                       "one link can fit at most one of them")
    return out


def _edge_count(conn, a: str, b: str) -> int:
    q = "MATCH (:Entity {lei:$a})-[r:DIRECT_PARENT]->(:Entity {lei:$b}) RETURN count(r) AS n"
    return next(iter(conn.execute(q, {"a": a, "b": b})))["n"]


def _total_edges(conn) -> int:
    return next(iter(conn.execute("MATCH ()-[r:DIRECT_PARENT]->() RETURN count(r) AS n")))["n"]


def add_link_conn(conn, child_top_lei: str, parent_lei: str) -> dict:
    """What if `child_top_lei` reported `parent_lei` as direct parent?

    Needs an open read-write connection (left in autocommit mode). Nothing is kept: the edge
    is created in a transaction that is rolled back, and the rollback is asserted.
    """
    top, parent = child_top_lei.upper(), parent_lei.upper()
    if top == parent:
        raise ValueError("an entity cannot be its own direct parent")
    for lei in (top, parent):
        if not list(conn.execute("MATCH (e:Entity {lei:$l}) RETURN 1 LIMIT 1", {"l": lei})):
            raise ValueError(f"{lei} is not in the ownership graph")
    below = audit.rows(conn, "descendants", lei=top)[0]["leis"] or []
    scope = [top, *below]
    edges_before = _total_edges(conn)
    already = _edge_count(conn, top, parent) > 0
    before = audit.verdicts(conn, scope)
    t0 = time.perf_counter()
    conn.autocommit = False
    try:
        conn.execute("MATCH (a:Entity {lei:$a}), (b:Entity {lei:$b}) CREATE (a)-[:DIRECT_PARENT]->(b)",
                     {"a": top, "b": parent})
        after = audit.verdicts(conn, scope)
    finally:
        conn.rollback()
        conn.autocommit = True
    elapsed = time.perf_counter() - t0
    assert _total_edges(conn) == edges_before and _edge_count(conn, top, parent) == int(already), \
        "rollback failed: the what-if edge is still there"

    keys = set(before) | set(after)
    changed = {f"{c}->{u}": [before.get((c, u)), after.get((c, u))]
               for (c, u) in sorted(keys) if before.get((c, u)) != after.get((c, u))}
    resolved = sorted(f"{c}->{u}" for (c, u), x in before.items()
                      if x == "LIVE_CONFLICT" and after.get((c, u)) in AGREE)
    remaining = Counter(u for (c, u), x in after.items() if x == "LIVE_CONFLICT")
    new_conflicts = sorted(f"{c}->{u}" for (c, u), x in after.items()
                           if x == "LIVE_CONFLICT" and before.get((c, u)) != "LIVE_CONFLICT")
    cb = sum(1 for x in before.values() if x == "LIVE_CONFLICT")
    ca = sum(remaining.values())
    return {
        "top": top, "parent": parent, "edge_already_existed": already,
        "entities_below": len(below),
        "conflicts_before": cb, "conflicts_after": ca,
        "conflicts_resolved": len(resolved), "resolved": resolved,
        "new_conflicts": new_conflicts,
        "remaining_conflicts_by_ultimate": dict(remaining),
        "verdicts_before": dict(Counter(before.values())),
        "verdicts_after": dict(Counter(after.values())),
        "changed": changed,
        "elapsed_s": round(elapsed, 2),
        "rolled_back": True,
    }


def add_link(store, child_top_lei: str, parent_lei: str) -> dict:
    """Same as add_link_conn, on a throwaway copy of `store` (the store file is not touched)."""
    scratch = audit.scratch_copy(store)
    conn = audit.connect(scratch, read_only=False)
    try:
        return add_link_conn(conn, child_top_lei, parent_lei)
    finally:
        conn.close()
        shutil.rmtree(scratch.parent, ignore_errors=True)
