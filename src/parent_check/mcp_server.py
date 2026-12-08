"""Parent Check MCP server (stdio).

Tools an agent can call, each backed by a Cypher file in queries/:
  search_entity      fulltext search on legal names
  check_parent       verdict + direct-parent chain + reported ultimate parent
  group_members      group by walking chains vs by the reported field
  what_if_remove     remove a parent in a transaction, diff verdicts, roll back
  audit_summary      verdict counts for the whole register
  connect_entities   how are two entities connected? shortest ownership link + common owner
  run_cypher         read-only Cypher for anything else

Relate connections are thread-affine and a .rl store has one opener, so the server
works on two private copies of the store, each owned by one worker thread:
read-only (every read tool, run_cypher) and writable (what_if_remove).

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

from . import audit, history, suggest, whatif  # noqa: E402

WRITE_RE = re.compile(
    r"\b(CREATE|MERGE|INSERT|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|FOREACH"
    r"|CALL\s*\{[^}]*IN\s+TRANSACTIONS)\b", re.I)
DB_WRITE_CALL_RE = re.compile(r"\bCALL\s+db\s*\.\s*(?:create|drop|set|clear|index|constraint)\w*", re.I)
# string literals, `quoted names` and comments: removed before the write check so
# `WHERE e.name CONTAINS 'SET'` is not a false positive
_QUOTED = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|/\*.*?\*/|//[^\n]*", re.S)
_ALIAS = re.compile(r"(?:\bAS\s+|\.)\w+", re.I)  # `AS remove`, `e.set` are names, not clauses
RUN_CYPHER_TIMEOUT_S = 2


def looks_like_write(statement: str) -> bool:
    bare = _QUOTED.sub(" ", statement)
    return bool(DB_WRITE_CALL_RE.search(bare) or WRITE_RE.search(_ALIAS.sub(" ", bare)))


def jsonable(v):
    """Make a Cypher value safe to return: nodes, relationships and paths become dicts."""
    if hasattr(v, "to_dict"):
        return jsonable(v.to_dict())
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


class Graph:
    """Two private copies of the store, each with its own worker thread (connections are thread-affine):
    a read-only one for every read tool (the engine itself rejects writes, so run_cypher cannot
    change anything) and a writable one, opened on first use, for what_if_remove."""

    def __init__(self, store: Path):
        self.store = store
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.conn = self._open(self.pool, store, True)
        self._wpool: ThreadPoolExecutor | None = None
        self._wconn = None

    @staticmethod
    def _open(pool: ThreadPoolExecutor, store: Path, read_only: bool):
        # copy here (signal handlers can only be set from the main thread); open on the worker
        scratch = audit.scratch_copy(store)
        return pool.submit(audit.connect, scratch, read_only).result()

    def run(self, fn, *args):
        return self.pool.submit(fn, self.conn, *args).result()

    def run_rw(self, fn, *args):
        if self._wpool is None:
            self._wpool = ThreadPoolExecutor(max_workers=1)
            self._wconn = self._open(self._wpool, self.store, False)
        return self._wpool.submit(fn, self._wconn, *args).result()

    def run_hist(self, fn, *args):
        """Run on a read-only copy of the history store (several publishes), opened on first use."""
        if getattr(self, "_hpool", None) is None:
            hstore = history.DEFAULT_STORE
            if not Path(hstore).exists():
                raise audit.PCError(f"history store not found: {hstore} (build it with `pc history build`)")
            self._hpool = ThreadPoolExecutor(max_workers=1)
            self._hconn = self._open(self._hpool, hstore, True)
        return self._hpool.submit(fn, self._hconn, *args).result()

    def close(self):
        self.run(lambda c: c.close())
        if self._wpool is not None:
            self._wpool.submit(self._wconn.close).result()
        if getattr(self, "_hpool", None) is not None:
            self._hpool.submit(self._hconn.close).result()


mcp = MCPServer("parent-check")
G: Graph | None = None


def _g() -> Graph:
    global G
    if G is None:
        G = Graph(audit.DEFAULT_STORE)
    return G


def _clean(fn):
    """Run fn; a PCError (bad input, missing store) becomes {"error": ...} instead of a stack trace."""
    try:
        return fn()
    except audit.PCError as e:
        return {"error": str(e)}


@mcp.tool()
def search_entity(name: str, limit: int = 10) -> list[dict]:
    """Find legal entities by name (fulltext, accent-insensitive, tolerates one typo per word).
    Returns LEI, name, country, registration status."""
    r = _clean(lambda: _g().run(lambda c: audit.search(c, name, limit)))
    return [r] if isinstance(r, dict) else r


@mcp.tool()
def check_parent(lei: str) -> dict:
    """Check one entity (by 20-character LEI): walk its direct-parent chain, compare with the reported
    ultimate parent, and return a verdict (OK, OVERSHOOT, BENIGN_GAP, BRANCH_GAP, STALE, LIVE_CONFLICT,
    CYCLE, NO_DIRECT, NO_ULTIMATE) with the reason and the chain as evidence."""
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
    below it lose their direct parent and how their verdicts change. Children that only name `lei` as
    their ultimate parent are counted too; their pair shows "no longer audited (parent record removed)".
    Rolled back; nothing is saved."""
    return _clean(lambda: _g().run_rw(whatif.remove_parent_conn, lei.upper()))


@mcp.tool()
def suggest_fix(lei: str) -> dict:
    """For an unexplained conflict (LIVE_CONFLICT), list likely missing direct-parent links: the reported
    ultimate parent itself, then members of its group that chain up to it. A shortlist in a stable order,
    not a ranking of likelihood. Test one with what_if_add_link."""
    return _clean(lambda: _g().run(suggest.suggest, lei.upper()))


@mcp.tool()
def what_if_add_link(top_lei: str, parent_lei: str) -> dict:
    """Add the link top_lei -[:DIRECT_PARENT]-> parent_lei inside a transaction, re-run the verdicts of
    everything below top_lei, report which conflicts it resolves or creates, then roll back."""
    def f():
        try:
            return _g().run_rw(suggest.add_link_conn, top_lei.upper(), parent_lei.upper())
        except ValueError as e:
            raise audit.PCError(str(e))
    return _clean(f)


@mcp.tool()
def connect_entities(a: str, b: str) -> dict:
    """How are entities `a` and `b` (20-character LEIs) connected? Shortest chain of direct-parent and
    international-branch links between them, in either direction, with names, and the common owner
    (the top of that chain). connected=false when they belong to unrelated groups."""
    return _clean(lambda: _g().run(audit.connect_path, a, b))


@mcp.tool()
def entity_history(lei: str) -> dict:
    """How one entity's ownership record changed across the GLEIF publishes in the history store
    (direct parent, reported ultimate parent, status and verdict at each date)."""
    return _clean(lambda: _g().run_hist(history.entity_history, lei.upper()))


@mcp.tool()
def group_diff(lei: str, from_date: str = "first", to_date: str = "latest") -> dict:
    """What changed in the group headed by `lei` between two GLEIF publishes: members who joined or left
    the chain, direct-parent links added or removed, and verdict changes. Dates as YYYY-MM-DD,
    or "first"/"latest"."""
    def f(c):
        snaps = history.snapshots(c)
        return history.group_diff(c, lei.upper(), history.resolve_snap(snaps, from_date, "first"),
                                  history.resolve_snap(snaps, to_date, "last"))
    return _clean(lambda: _g().run_hist(f))


@mcp.tool()
def audit_summary() -> dict:
    """Verdict counts across every entity that reports both a direct and an ultimate parent."""
    return _g().run(audit.summary)


@mcp.tool()
def run_cypher(statement: str, limit: int = 50) -> list[dict]:
    """Run a read-only Cypher statement on the ownership graph (2 second limit per query). Schema:
    (:Entity {lei, name, country, city, jurisdiction, category, entityStatus, regStatus,
              directException, ultimateException})
    (:Entity)-[:DIRECT_PARENT {regStatus, start, validatedBy, lastUpdate}]->(:Entity)
    (:Entity)-[:ULTIMATE_PARENT {...same}]->(:Entity)
    (:Entity)-[:BRANCH_OF {...same}]->(:Entity)   (international branch -> head office)
    Fulltext index `entity_name` on Entity.name. Returned nodes and relationships come back as
    dicts of their properties."""
    if looks_like_write(statement):
        return [{"error": "read-only: write clauses are not allowed"}]
    limit = audit.clamp_limit(limit, 50)

    def f(c):
        c.statement_timeout = RUN_CYPHER_TIMEOUT_S
        try:
            out = []
            for i, r in enumerate(c.execute(statement)):
                if i >= limit:
                    out.append({"truncated": f"more than {limit} rows; add LIMIT or aggregate"})
                    break
                out.append(jsonable(dict(r)))
            return out
        finally:
            c.statement_timeout = None
    try:
        return _g().run(f)
    except Exception as e:  # surface Cypher errors to the agent
        msg = str(e)
        if "timed out" in msg:
            msg += " (limit is 2 s: add a LIMIT, anchor on a LEI, or use the dedicated tools)"
        return [{"error": msg}]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", type=Path, default=audit.DEFAULT_STORE)
    a = ap.parse_args()
    global G
    try:
        G = Graph(a.store)
    except audit.PCError as e:
        raise SystemExit(f"parent-check-mcp: {e}")
    mcp.run()


if __name__ == "__main__":
    main()
