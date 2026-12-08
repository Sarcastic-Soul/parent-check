"""pc: Parent Check command line.

  pc check <LEI or name>     verdict + evidence chain for one entity
  pc audit                   verdict counts over the whole store
  pc group <LEI or name>     group members by chain vs by reported field
  pc search <text>           fulltext name search
  pc whatif <LEI or name>    remove that parent in a transaction, diff verdicts, roll back
  pc sync pull|check|push|run  central registry -> local group file -> findings back
                             (see `pc sync --help` and neo4j/README.md)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("DO_NOT_TRACK", "1")

from . import audit  # noqa: E402

LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


def resolve(conn, text: str) -> str:
    if LEI_RE.match(text.upper()):
        return text.upper()
    hits = audit.rows(conn, "search", q=text, limit=5)
    if not hits:
        raise SystemExit(f"no entity matches {text!r}")
    if len(hits) > 1 and sys.stderr.isatty():
        for h in hits:
            print(f"  {h['lei']}  {h['name']} ({h['country']})", file=sys.stderr)
        print("using first match", file=sys.stderr)
    return hits[0]["lei"]


def fmt(n: dict | None) -> str:
    if not n:
        return "-"
    bits = [n.get("name") or "(no name)", n["lei"]]
    if n.get("country"):
        bits.append(n["country"])
    if n.get("regStatus") and n["regStatus"] != "ISSUED":
        bits.append(n["regStatus"])
    return "  ".join(bits)


def cmd_check(conn, a) -> dict:
    lei = resolve(conn, a.entity)
    res = audit.rows(conn, "check", lei=lei)
    if not res:
        raise SystemExit(f"{lei} is not in the ownership graph (no reported parent or child)")
    r = res[0]
    v, why = audit.explain(r)
    out = {"lei": lei, "verdict": v, "reason": why, **r}
    if a.json:
        return out
    print(f"{fmt(r['entity'])}\n")
    for p in r["paths"]:
        if not p:
            continue
        print("direct-parent chain:")
        for i, n in enumerate(p):
            exc = f"   [no direct parent: {n['directException']}]" if n.get("directException") else ""
            print(f"  {'  ' * i}{'└─ ' if i else ''}{fmt(n)}{exc}")
    print(f"\nreported ultimate parent: {fmt(r['ultimate'])}")
    print(f"\nverdict: {v}\n  {why}")
    return out


def cmd_audit(conn, a) -> dict:
    s = audit.summary(conn)
    if not a.json:
        for k, v in s.items():
            print(f"{k:>14}  {v}")
    return s


def cmd_group(conn, a) -> dict:
    lei = resolve(conn, a.entity)
    r = audit.rows(conn, "group", lei=lei)[0]
    if not a.json:
        print(fmt(r["group"]))
        print(f"  members by walking direct-parent chains: {r['chainCount']}")
        print(f"  members by reported ultimate-parent field: {r['fieldCount']}")
        print(f"  found only by the chain: {len(r['onlyChain'])}")
        print(f"  found only by the field: {len(r['onlyField'])}")
    return r


def cmd_search(conn, a) -> list:
    hits = audit.rows(conn, "search", q=a.text, limit=a.limit)
    if not a.json:
        for h in hits:
            print(f"{h['lei']}  {h['name']}  ({h['country']}, {h['regStatus']})")
    return hits


def cmd_whatif(conn, a) -> dict:
    from . import whatif

    lei = resolve(conn, a.entity)
    r = whatif.remove_parent_conn(conn, lei)
    if not a.json:
        print(f"remove {lei} (inside a transaction, rolled back afterwards)")
        print(f"  entities below it: {r['entities_below']}")
        print(f"  would lose their direct parent: {r['lose_direct_parent']}")
        print(f"  verdicts before: {r['verdicts_before']}")
        print(f"  verdicts after:  {r['verdicts_after']}")
        print(f"  pairs whose verdict changes: {len(r['changed'])}")
    return r


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "sync":
        from . import sync

        raise SystemExit(sync.main(argv[1:]))
    ap = argparse.ArgumentParser(prog="pc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=Path, default=audit.DEFAULT_STORE)
    ap.add_argument("--json", action="store_true", help="print JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check"); p.add_argument("entity")
    sub.add_parser("audit")
    p = sub.add_parser("group"); p.add_argument("entity")
    p = sub.add_parser("search"); p.add_argument("text"); p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("whatif"); p.add_argument("entity")
    sub.add_parser("sync", help="central registry pull/check/push (pc sync --help)")
    a = ap.parse_args(argv)
    if a.cmd == "whatif":
        conn = audit.connect(audit.scratch_copy(a.store), read_only=False)
    else:
        conn = audit.connect(a.store)
    try:
        out = {"check": cmd_check, "audit": cmd_audit, "group": cmd_group, "search": cmd_search,
               "whatif": cmd_whatif}[a.cmd](conn, a)
    finally:
        conn.close()
    if a.json:
        print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
