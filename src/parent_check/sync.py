"""Central registry -> offline analyst -> push back.

A bank keeps the full GLEIF ownership register in Neo4j/Aura (the "registry").
An analyst pulls ONE corporate group into a local `.rl` file, runs Parent Check
offline, and pushes the verdicts back as findings:

    pull_group(lei, dest)      relate pull    registry -> dest.rl (one group)
    check_offline(dest)        Parent Check on dest.rl, writes (:Finding)-[:ABOUT]->(:Entity)
    push_findings(dest, ...)   relate push    dest.rl -> registry (dry run first)

Registry credentials come from the environment: NEO4J_URI (http(s) Query API
origin), NEO4J_USERNAME, NEO4J_PASSWORD, optional NEO4J_DATABASE. Nothing is
written to disk. The registry can be Aura, a Neo4j >= 5.19 container (see
neo4j/README.md) or `relate serve --http` on a copy of store/gleif.rl.

Group of a head entity H (what the pull copies):
  members  = H, every entity whose direct-parent chain reaches H (<= hops),
             every entity that reports H as its ultimate parent
  chain    = members plus all their direct-parent ancestors, plus the head offices
             of the chain's international branches (BRANCH_OF) and their direct-parent
             ancestors (upward closed, so every verdict, BRANCH_GAP too, can be
             computed offline)
  edges    = DIRECT_PARENT, ULTIMATE_PARENT and BRANCH_OF edges that start at a chain node
The pull query uses plain variable-length paths so it also runs on Neo4j 5.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("DO_NOT_TRACK", "1")

from . import audit  # noqa: E402

LEI_RE = re.compile(r"^[A-Z0-9]{1,20}$")  # real LEIs are 20 chars; short ids allowed for test graphs
TOOL = "parent-check"
PULL_RE = re.compile(
    r"pulled (\d+) new / (\d+) reused nodes, (\d+) new / (\d+) reused rels"
    r"(?: \(\+ (\d+) constraints, (\d+) indexes; (\d+) schema skipped\))?")

# Source query (Neo4j dialect). Shared prefix computes the chain nodes `x`.
_CHAIN = """
MATCH (h:Entity {{lei: $lei}})
OPTIONAL MATCH (a:Entity)-[:DIRECT_PARENT*1..{hops}]->(h)
WITH h, collect(DISTINCT a) AS byChain
OPTIONAL MATCH (b:Entity)-[:ULTIMATE_PARENT]->(h)
WITH h, byChain, collect(DISTINCT b) AS byField
WITH byChain + byField + [h] AS ms
UNWIND ms AS m
MATCH (m)-[:DIRECT_PARENT*0..{hops}]->(x:Entity)
WITH collect(DISTINCT x) AS xs
UNWIND xs AS x0
OPTIONAL MATCH (x0)-[:BRANCH_OF]->(b:Entity)
WITH xs, collect(DISTINCT b) AS bs
UNWIND xs + bs AS m2
MATCH (m2)-[:DIRECT_PARENT*0..{hops}]->(x:Entity)
WITH DISTINCT x
"""
_EDGES = {
    "DIRECT_PARENT": "MATCH (x)-[r:DIRECT_PARENT]->(p:Entity) RETURN x, r, p",
    "ULTIMATE_PARENT": "MATCH (x)-[r:ULTIMATE_PARENT]->(p:Entity) RETURN x, r, p",
    "BRANCH_OF": "MATCH (x)-[r:BRANCH_OF]->(p:Entity) RETURN x, r, p",
}

LOCAL_SCHEMA = [
    "CREATE CONSTRAINT entity_lei IF NOT EXISTS FOR (e:Entity) REQUIRE e.lei IS UNIQUE",
    "CREATE CONSTRAINT finding_id IF NOT EXISTS FOR (f:Finding) REQUIRE f.id IS UNIQUE",
    "CREATE FULLTEXT INDEX entity_name IF NOT EXISTS FOR (e:Entity) ON EACH [e.name]",
    "CREATE INDEX entity_country IF NOT EXISTS FOR (e:Entity) ON (e.country)",
]


class SyncError(RuntimeError):
    pass


def pull_query(hops: int = 50) -> str:
    """The `;`-separated statements handed to `relate pull --query` (param: $lei)."""
    hops = int(hops)
    if not 1 <= hops <= 500:
        raise ValueError("hops must be 1..500")
    chain = _CHAIN.format(hops=hops).strip()
    return ";\n".join(f"{chain}\n{e}" for e in _EDGES.values())


def _env(extra: dict | None = None) -> dict:
    return {**os.environ, "DO_NOT_TRACK": "1", **(extra or {})}


def _relate(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["relate", *args], capture_output=True, text=True, env=_env(env))
    except FileNotFoundError:
        raise SyncError("`relate` CLI not found on PATH (https://relatedb.ai/docs/get-started/install/)")


def _need_registry_env(env: dict | None) -> None:
    e = _env(env)
    missing = [k for k in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD") if not e.get(k)]
    if missing:
        raise SyncError("registry credentials missing from environment: " + ", ".join(missing))


def _need_store(path: Path | str, what: str = "file") -> Path:
    """The pulled file must already exist. Opening a typo would silently create an empty store."""
    p = Path(path)
    if not p.exists():
        raise SyncError(f"{p} not found: {what} must be an existing .rl made by `sync pull`")
    return p


def _check_lei(lei: str) -> str:
    lei = lei.strip().upper()
    if not LEI_RE.match(lei):
        raise ValueError(f"not a valid LEI: {lei!r}")
    return lei


# --- pull ---------------------------------------------------------------------

def pull_group(lei: str, dest: Path | str, hops: int = 50, env: dict | None = None,
               allow_plaintext: bool = False) -> dict:
    """Copy the group of `lei` from the registry into the new file `dest`.

    Recreates what `relate pull` skips (uniqueness constraints, fulltext index),
    records the head in a (:PullMeta) node and asserts the pull is not empty.
    """
    import relate

    lei = _check_lei(lei)
    dest = Path(dest)
    _need_registry_env(env)
    if dest.exists():
        raise SyncError(f"{dest} exists; pull needs a new, empty destination")
    dest.parent.mkdir(parents=True, exist_ok=True)

    cmd = ["pull", "--query", pull_query(hops), "--param", f"lei={json.dumps(lei)}",
           "--database", str(dest)]
    if allow_plaintext:
        cmd.append("--allow-plaintext")
    t0 = time.perf_counter()
    res = _relate(cmd, env)
    pull_s = time.perf_counter() - t0
    if res.returncode != 0:
        dest.unlink(missing_ok=True)
        raise SyncError(f"relate pull failed ({res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
    m = PULL_RE.search(res.stdout)
    if not m:
        raise SyncError(f"could not read the pull summary: {res.stdout!r}")
    # "reused" counts nodes the second statement met again: only "new" is the distinct count
    nodes, rels = int(m[1]), int(m[3])

    conn = relate.connect(str(dest))
    ok = False
    try:
        head = list(conn.execute("MATCH (h:Entity {lei: $l}) RETURN h.name AS name", {"l": lei}))
        if nodes == 0 or rels == 0 or not head:
            raise SyncError(
                f"empty pull: {lei} has no ownership group in the registry "
                f"({nodes} nodes, {rels} rels). Wrong LEI, or the registry is empty.")
        local = next(iter(conn.execute("MATCH (e:Entity) RETURN count(e) AS n")))["n"]
        if local != nodes:
            raise SyncError(f"pulled {nodes} nodes but dest holds {local} Entity nodes")
        for q in LOCAL_SCHEMA:
            conn.execute(q)
        conn.execute("CREATE (:PullMeta {head: $l, name: $n, hops: $h, pulledAt: $t, source: $s})",
                     {"l": lei, "n": head[0]["name"], "h": int(hops),
                      "t": _now(), "s": _env(env).get("NEO4J_URI", "")})
        members = len(group_leis(conn, lei))
        ok = True
    finally:
        conn.close()
        if not ok:
            dest.unlink(missing_ok=True)
    return {"head": lei, "name": head[0]["name"], "dest": str(dest), "nodes": nodes, "rels": rels,
            "members": members, "schema_skipped": int(m[7] or 0), "pull_seconds": round(pull_s, 2),
            "summary": res.stdout.strip()}


# --- offline check --------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def group_leis(conn, head: str) -> list[str]:
    """Members of the group: head, chain descendants, entities reporting head as ultimate parent."""
    chain = audit.rows(conn, "descendants", lei=head)[0]["leis"] or []
    field = next(iter(conn.execute(
        "MATCH (m:Entity)-[:ULTIMATE_PARENT]->(:Entity {lei: $l}) RETURN collect(DISTINCT m.lei) AS leis",
        {"l": head})))["leis"]
    return sorted({head, *chain, *field})


def group_verdicts(conn, head: str) -> dict[tuple[str, str], str]:
    """{(child, ultimate): verdict} for the group's members. Same call works on the full store."""
    return audit.verdicts(conn, group_leis(conn, head))


def read_head(conn) -> str:
    rows = list(conn.execute("MATCH (m:PullMeta) RETURN m.head AS head"))
    if not rows:
        raise SyncError("no (:PullMeta) node: this file was not made by pull_group; pass head=")
    return rows[0]["head"]


def check_offline(dest: Path | str, head: str | None = None, conn=None) -> dict:
    """Run Parent Check on the pulled file; write a Finding for every non-OK verdict.

    Finding: (:Finding {id, verdict, reason, checkedAt, tool, group, ultimate})-[:ABOUT]->(:Entity).
    Old findings of this group are replaced, so a re-run reflects the data now.
    """
    own = conn is None
    if own:
        conn = audit.connect(_need_store(dest), read_only=False)  # writes the Findings: not read-only
    try:
        head = _check_lei(head) if head else read_head(conn)
        verdicts = group_verdicts(conn, head)
        counts: dict[str, int] = {}
        for v in verdicts.values():
            counts[v] = counts.get(v, 0) + 1
        checked_at = _now()
        rows = []
        for (child, ult), verdict in sorted(verdicts.items()):
            if verdict == "OK":
                continue
            r = audit.rows(conn, "check", lei=child)[0]
            v2, reason = audit.explain(r)
            if v2 != verdict:  # verdicts.cypher is the source of truth
                reason = f"{reason} (detail query says {v2})"
            rows.append({"id": f"{TOOL}:{child}:{ult}", "lei": child, "ultimate": ult,
                         "verdict": verdict, "reason": reason, "checkedAt": checked_at,
                         "tool": TOOL, "group": head})
        conn.execute("MATCH (f:Finding {group: $g, tool: $t}) DETACH DELETE f", {"g": head, "t": TOOL})
        conn.execute("MATCH (m:PullMeta {head: $g}) SET m.checkedAt = $t", {"g": head, "t": checked_at})
        if rows:
            conn.execute(
                "UNWIND $rows AS r "
                "MATCH (e:Entity {lei: r.lei}) "
                "CREATE (f:Finding {id: r.id, verdict: r.verdict, reason: r.reason, checkedAt: r.checkedAt, "
                "tool: r.tool, group: r.group, ultimate: r.ultimate})-[:ABOUT]->(e)", {"rows": rows})
    finally:
        if own:
            conn.close()
    return {"head": head, "checked": len(verdicts), "verdicts": counts, "findings": len(rows)}


# --- push -----------------------------------------------------------------------

FINDINGS_QUERY = f"MATCH (f:Finding {{tool: '{TOOL}'}})-[r:ABOUT]->(e:Entity) RETURN f, r, e"


def _local_findings(dest: Path) -> tuple[int, bool]:
    """(number of Finding nodes, whether `check` has run on this file). Opens read-only."""
    import relate

    try:
        conn = relate.connect(str(dest), read_only=True)
    except Exception as e:  # not a relate store, locked, ...
        raise SyncError(f"cannot open {dest} read-only: {e}")
    try:
        n = next(iter(conn.execute("MATCH (f:Finding {tool: $t}) RETURN count(f) AS n", {"t": TOOL})))["n"]
        checked = any(r["c"] for r in conn.execute("MATCH (m:PullMeta) RETURN m.checkedAt IS NOT NULL AS c"))
    finally:
        conn.close()
    return n, checked


def push_findings(dest: Path | str, dry_run: bool = True, env: dict | None = None,
                  allow_plaintext: bool = False) -> dict:
    """Push the Findings (and the entities they are about) to the registry.

    Merge keys: Finding.id, Entity.lei. Entities that exist in the registry are
    left alone (Entity=skip); findings are replaced. Relate never deletes
    remote data. Returns the `relate push --json` report.
    """
    _need_registry_env(env)
    dest = _need_store(dest)  # `relate push` would create an empty store and report 0 rows
    n_findings, checked = _local_findings(dest)
    if n_findings == 0 and not checked:
        raise SyncError(f"{dest} has no Finding nodes and was never checked: run `sync check {dest}` first")
    uri = _env(env)["NEO4J_URI"]
    cmd = ["push", "--to", uri, "--database", str(dest), "--query", FINDINGS_QUERY,
           "--merge-key", "Finding:id", "--merge-key", "Entity:lei",
           "--nodes-update", "Entity=skip,Finding=replace", "--json"]
    if dry_run:
        cmd.append("--dry-run")
    if allow_plaintext:
        cmd.append("--allow-plaintext")
    t0 = time.perf_counter()
    res = _relate(cmd, env)
    if res.returncode != 0:
        raise SyncError(f"relate push failed ({res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
    try:
        report = json.loads(res.stdout)
    except json.JSONDecodeError:
        raise SyncError(f"could not read the push report: {res.stdout[:300]!r}")
    report["seconds"] = round(time.perf_counter() - t0, 2)
    if n_findings == 0:
        report["warning"] = "no findings in the file (every verdict is OK): nothing to push"
    return report


def findings_in_registry(lei: str | None = None, env: dict | None = None) -> list[dict]:
    """Read the findings back over the Query API v2 (read-only; for checks and demos)."""
    import base64
    import urllib.request

    _need_registry_env(env)
    e = _env(env)
    origin = re.sub(r"^(neo4j|bolt)(\+ss?c?)?://", lambda m: "https://" if "+s" in m[0] else "http://", e["NEO4J_URI"])
    url = f"{origin.rstrip('/')}/db/{e.get('NEO4J_DATABASE') or 'neo4j'}/query/v2"
    body = json.dumps({"statement": (
        "MATCH (f:Finding {tool: $t})-[:ABOUT]->(x:Entity) WHERE $lei IS NULL OR x.lei = $lei "
        "RETURN f.id AS id, x.lei AS lei, f.verdict AS verdict, f.reason AS reason, "
        "f.checkedAt AS checkedAt ORDER BY id"),
        "parameters": {"t": TOOL, "lei": lei}}).encode()
    tok = base64.b64encode(f"{e['NEO4J_USERNAME']}:{e['NEO4J_PASSWORD']}".encode()).decode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json",
                                             "Authorization": f"Basic {tok}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)["data"]
    return [dict(zip(data["fields"], v)) for v in data["values"]]


# --- CLI ------------------------------------------------------------------------

def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m parent_check.sync", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull", help="pull one group from the registry into a new .rl file")
    p.add_argument("lei")
    p.add_argument("--dest", type=Path, required=True)
    p.add_argument("--hops", type=int, default=50)
    c = sub.add_parser("check", help="verdicts on the pulled file; write Finding nodes")
    c.add_argument("dest", type=Path)
    c.add_argument("--head")
    u = sub.add_parser("push", help="push findings to the registry (dry run unless --real)")
    u.add_argument("dest", type=Path)
    u.add_argument("--real", action="store_true", help="send for real (default: dry run)")
    r = sub.add_parser("run", help="pull + check + push dry run (+ real push with --real)")
    r.add_argument("lei")
    r.add_argument("--dest", type=Path, required=True)
    r.add_argument("--hops", type=int, default=50)
    r.add_argument("--real", action="store_true")
    for sp in (p, u, r):
        sp.add_argument("--allow-plaintext", action="store_true",
                        help="allow Basic auth over http:// to a non-loopback host")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "pull":
            _print(pull_group(a.lei, a.dest, a.hops, allow_plaintext=a.allow_plaintext))
        elif a.cmd == "check":
            _print(check_offline(a.dest, a.head))
        elif a.cmd == "push":
            _print(push_findings(a.dest, dry_run=not a.real, allow_plaintext=a.allow_plaintext))
        else:
            _print(pull_group(a.lei, a.dest, a.hops, allow_plaintext=a.allow_plaintext))
            _print(check_offline(a.dest))
            _print(push_findings(a.dest, dry_run=True, allow_plaintext=a.allow_plaintext))
            if a.real:
                _print(push_findings(a.dest, dry_run=False, allow_plaintext=a.allow_plaintext))
    except (SyncError, ValueError, audit.PCError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
