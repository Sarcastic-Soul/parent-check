"""What-if: remove one parent inside a transaction, re-run the verdicts, roll back.

Relate transactions from Python: autocommit=False, then rollback(). Nothing is
written to the store; the before/after diff is the answer.
"""

from __future__ import annotations

from collections import Counter

from . import audit


def remove_parent(store, lei: str) -> dict:
    conn = audit.connect(store, read_only=False)
    try:
        return remove_parent_conn(conn, lei)
    finally:
        conn.close()


REMOVED = "no longer audited (parent record removed)"


def remove_parent_conn(conn, lei: str) -> dict:
    """Same as remove_parent, on an open read-write connection (left in autocommit mode).

    entities_below = entities whose direct-parent chain passes through `lei`.
    affected = those plus entities that only report `lei` as their ultimate parent (not on its chain). A pair (child, lei)
    cannot be checked once `lei` is gone, so it is reported as REMOVED, not as null."""
    if not audit.entity_exists(conn, lei):
        raise audit.PCError(f"{lei} is not in the ownership graph")
    below = audit.rows(conn, "descendants", lei=lei)[0]["leis"]
    on_chain = set(below)
    field_only = [x for x in audit.rows(conn, "group", lei=lei)[0]["onlyField"] if x not in on_chain]
    affected = below + field_only
    before = audit.verdicts(conn, affected)
    conn.autocommit = False
    try:
        conn.execute("MATCH (p:Entity {lei: $lei}) DETACH DELETE p", {"lei": lei})
        after = audit.verdicts(conn, affected)
        orphaned = [c for c in below
                    if not list(conn.execute("MATCH (c:Entity {lei:$c})-[:DIRECT_PARENT]->() RETURN 1 LIMIT 1",
                                             {"c": c}))]
    finally:
        conn.rollback()
        conn.autocommit = True
    if not audit.entity_exists(conn, lei):
        raise RuntimeError("rollback failed: the removed entity is gone from the store")
    gone = {k: REMOVED for k in before if k[1] == lei}
    after_all = after | gone
    changed = {f"{c}->{u}": [before.get((c, u)), after_all.get((c, u))]
               for (c, u) in set(before) | set(after_all) if before.get((c, u)) != after_all.get((c, u))}
    return {
        "removed": lei,
        "entities_below": len(below),
        "field_only_children": len(field_only),
        "affected": len(affected),
        "lose_direct_parent": len(orphaned),
        "verdicts_before": dict(Counter(before.values())),
        "verdicts_after": dict(Counter(after_all.values())),
        "changed": changed,
    }
