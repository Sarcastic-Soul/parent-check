"""Parent Check MCP server (stdio).

Tools an agent can call, each backed by a Cypher file in queries/:
  search_entity      fulltext search on legal names
  check_parent       verdict + direct-parent chain + reported ultimate parent
  group_members      group by walking chains vs by the reported field
  what_if_remove     remove a parent in a transaction, diff verdicts, roll back
  audit_summary      verdict counts for the whole register
  run_cypher         read-only Cypher for anything else

Relate connections are thread-affine and a .rl store has one opener, so every
call runs on one worker thread that owns one connection.

Run: python -m parent_check.mcp_server [--store store/gleif.rl]
"""

from __future__ import annotations

import argparse
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("DO_NOT_TRACK", "1")

from mcp.server.mcpserver import MCPServer  # noqa: E402

from . import audit, whatif  # noqa: E402

WRITE_RE = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|CALL\s*\{[^}]*IN\s+TRANSACTIONS)\b", re.I)


class Graph:
    def __init__(self, store: Path):
        self.pool = ThreadPoolExecutor(max_workers=1)
        # what_if_remove writes (then rolls back); work on a private copy so the
        # committed store is never rewritten and other readers are not locked out.
        scratch = audit.scratch_copy(store)
        self.conn = self.pool.submit(audit.connect, scratch, False).result()

    def run(self, fn, *args):
        return self.pool.submit(fn, self.conn, *args).result()


mcp = MCPServer("parent-check")
G: Graph | None = None


def _g() -> Graph:
    global G
    if G is None:
        G = Graph(audit.DEFAULT_STORE)
    return G


@mcp.tool()
def search_entity(name: str, limit: int = 10) -> list[dict]:
    """Find legal entities by name (fulltext). Returns LEI, name, country, registration status."""
    return _g().run(lambda c: audit.rows(c, "search", q=name, limit=limit))


@mcp.tool()
def check_parent(lei: str) -> dict:
    """Check one entity (by 20-character LEI): walk its direct-parent chain, compare with the reported
    ultimate parent, and return a verdict (OK, OVERSHOOT, BENIGN_GAP, STALE, LIVE_CONFLICT, CYCLE,
    NO_DIRECT, NO_ULTIMATE) with the reason and the chain as evidence."""
    def f(c):
        res = audit.rows(c, "check", lei=lei.upper())
        if not res:
            return {"lei": lei, "verdict": "NOT_IN_GRAPH",
                    "reason": "This LEI reports no parent and is no one's parent in GLEIF Level 2"}
        v, why = audit.explain(res[0])
        return {"lei": lei, "verdict": v, "reason": why, **res[0]}
    return _g().run(f)


@mcp.tool()
def group_members(lei: str, include_lists: bool = False) -> dict:
    """Members of the group headed by `lei`, two ways: entities whose direct-parent chain reaches it
    (graph walk) vs entities that name it as ultimate parent (flat field). Shows who each way misses."""
    def f(c):
        res = audit.rows(c, "group", lei=lei.upper())
        if not res:
            return {"lei": lei, "error": "not in graph"}
        r = res[0]
        if not include_lists:
            r = {**r, "onlyChain": r["onlyChain"][:25], "onlyField": r["onlyField"][:25],
                 "onlyChainCount": len(r["onlyChain"]), "onlyFieldCount": len(r["onlyField"])}
        return r
    return _g().run(f)


@mcp.tool()
def what_if_remove(lei: str) -> dict:
    """Simulate removing parent `lei` (sold, struck off, sanctioned) inside a transaction: which entities
    below it lose their direct parent and how their verdicts change. Rolled back; nothing is saved."""
    return _g().run(whatif.remove_parent_conn, lei.upper())


@mcp.tool()
def audit_summary() -> dict:
    """Verdict counts across every entity that reports both a direct and an ultimate parent."""
    return _g().run(audit.summary)


@mcp.tool()
def run_cypher(statement: str, limit: int = 50) -> list[dict]:
    """Run a read-only Cypher statement on the ownership graph. Schema:
    (:Entity {lei, name, country, city, jurisdiction, category, entityStatus, regStatus,
              directException, ultimateException})
    (:Entity)-[:DIRECT_PARENT {regStatus, start, validatedBy, lastUpdate}]->(:Entity)
    (:Entity)-[:ULTIMATE_PARENT {...same}]->(:Entity)
    Fulltext index `entity_name` on Entity.name."""
    if WRITE_RE.search(statement):
        return [{"error": "read-only: write clauses are not allowed"}]

    def f(c):
        out = []
        for i, r in enumerate(c.execute(statement)):
            if i >= limit:
                out.append({"truncated": f"more than {limit} rows; add LIMIT or aggregate"})
                break
            out.append(dict(r))
        return out
    try:
        return _g().run(f)
    except Exception as e:  # surface Cypher errors to the agent
        return [{"error": str(e)}]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", type=Path, default=audit.DEFAULT_STORE)
    a = ap.parse_args()
    global G
    G = Graph(a.store)
    mcp.run()


if __name__ == "__main__":
    main()
