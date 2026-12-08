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


def remove_parent_conn(conn, lei: str) -> dict:
    """Same as remove_parent, on an open read-write connection (left in autocommit mode)."""
    affected = audit.rows(conn, "descendants", lei=lei)[0]["leis"]
    before = audit.verdicts(conn, affected)
    conn.autocommit = False
    try:
        conn.execute("MATCH (p:Entity {lei: $lei}) DETACH DELETE p", {"lei": lei})
        after = audit.verdicts(conn, affected)
        orphaned = [c for c in affected
                    if not list(conn.execute("MATCH (c:Entity {lei:$c})-[:DIRECT_PARENT]->() RETURN 1 LIMIT 1",
                                             {"c": c}))]
    finally:
        conn.rollback()
        conn.autocommit = True
    still = conn.execute("MATCH (p:Entity {lei: $lei}) RETURN count(p) AS n", {"lei": lei})
    assert next(iter(still))["n"] == 1, "rollback failed"
    changed = {f"{c}->{u}": [before.get((c, u)), after.get((c, u))]
               for (c, u) in set(before) | set(after) if before.get((c, u)) != after.get((c, u))}
    return {
        "removed": lei,
        "entities_below": len(affected),
        "lose_direct_parent": len(orphaned),
        "verdicts_before": dict(Counter(before.values())),
        "verdicts_after": dict(Counter(after.values())),
        "changed": changed,
    }
