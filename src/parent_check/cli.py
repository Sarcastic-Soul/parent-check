"""pc: Parent Check command line.

  pc check <LEI or name>     verdict + evidence chain for one entity
  pc audit                   verdict counts over the whole store
  pc group <LEI or name>     group members by chain vs by reported field
  pc search <text>           fulltext name search (typo tolerant)
  pc connect <A> <B>         how are two entities connected? shortest ownership link + common owner
  pc whatif <LEI or name>    remove that parent in a transaction, diff verdicts, roll back
  pc whatif --add-link TOP PARENT
                             add a direct-parent link in a transaction, diff verdicts, roll back
  pc suggest <LEI or name>   likely missing links for an unexplained conflict (shortlist, not a ranking)
  pc report [--out reports/] [--format md,csv]
                             analyst export of every unexplained conflict: chain, suggested link, source evidence
  pc history diff|entity|audit|snapshots|build
                             three GLEIF publishes in one store: what changed and when
                             (see `pc history --help`)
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
    if LEI_RE.match(text.upper()) or audit.entity_exists(conn, text.upper()):
        return text.upper()
    hits, fuzzy = audit.search_ex(conn, text, limit=5)
    if not hits:
        raise SystemExit(f"no entity matches {text!r}")
    if fuzzy:
        print(f"no exact match for {text!r}; using the closest name: {hits[0]['name']}", file=sys.stderr)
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
    res = audit.rows(conn, "group", lei=lei)
    if not res:
        raise SystemExit(f"{lei} is not in the ownership graph")
    r = res[0]
    if not a.json:
        print(fmt(r["group"]))
        print(f"  members by walking direct-parent chains: {r['chainCount']}")
        print(f"  members by reported ultimate-parent field: {r['fieldCount']}")
        print(f"  found only by the chain: {len(r['onlyChain'])}")
        print(f"  found only by the field: {len(r['onlyField'])}")
    return r


def cmd_search(conn, a) -> list:
    hits = audit.search(conn, " ".join(a.text), limit=a.limit)
    if not a.json:
        for h in hits:
            print(f"{h['lei']}  {h['name']}  ({h['country']}, {h['regStatus']})")
    return hits


def cmd_connect(conn, a) -> dict:
    x, y = resolve(conn, a.a), resolve(conn, a.b)
    r = audit.connect_path(conn, x, y)
    if not a.json:
        if not r["connected"]:
            print(f"{x} and {y} are not connected: {r['reason']}")
        else:
            print(f"{fmt(r['path'][0])}\n  to {fmt(r['path'][-1])}\n  in {r['hops']} link(s):")
            for st in r["steps"]:
                print(f"  {st['from']['name'] or st['from']['lei']}  --{st['link']}-->  {st['to']['name'] or st['to']['lei']}")
            print(f"common owner: {fmt(r['common_owner']) if r['common_owner'] else 'none (path goes up and down more than once)'}")
    return r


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
        if r["field_only_children"]:
            print(f"  also name it as ultimate parent but are not on its chain: {r['field_only_children']}"
                  f" (affected in total: {r['affected']})")
        print(f"  pairs whose verdict changes: {len(r['changed'])}")
    return r


def cmd_whatif_add(conn, a) -> dict:
    from . import suggest

    top, parent = resolve(conn, a.add_link[0]), resolve(conn, a.add_link[1])
    try:
        r = suggest.add_link_conn(conn, top, parent)
    except ValueError as e:
        raise audit.PCError(str(e))
    if not a.json:
        print(f"add {top} -[:DIRECT_PARENT]-> {parent} (inside a transaction, rolled back afterwards)")
        print(f"  unexplained conflicts below {top}: {r['conflicts_before']} -> {r['conflicts_after']}"
              f"  (resolved {r['conflicts_resolved']}, new {len(r['new_conflicts'])})")
        if r.get("remaining_conflicts_by_ultimate"):
            print(f"  still unexplained, by the ultimate parent they name: {r['remaining_conflicts_by_ultimate']}")
        print(f"  pairs whose verdict changes: {len(r['changed'])}   rolled back: {r['rolled_back']}")
    return r


def cmd_suggest(conn, a) -> dict:
    from . import suggest

    r = suggest.suggest(conn, resolve(conn, a.entity))
    if not a.json:
        print(f"{r['child']}  verdict: {r['verdict'] or 'not checked'}")
        if r.get("note"):
            print(f"  {r['note']}")
        for s in r.get("suggestions", []):
            print(f"  chain stops at {s.get('top_name') or s['top']} [{s['top']}]; "
                  f"reported ultimate parent {s.get('ultimate_name') or s['ultimate']} [{s['ultimate']}]")
            for c in s["candidates"]:
                print(f"    link to {c['name']} [{c['lei']}] {c.get('country') or ''}: {c['reason']}")
        if r.get("order_note") and r.get("suggestions"):
            print(f"  ({r['order_note']})")
        if r.get("suggestions"):
            s = r["suggestions"][0]
            if s["candidates"]:
                print(f"  test one: pc whatif --add-link {s['top']} {s['candidates'][0]['lei']}")
    return r


def cmd_report(conn, a) -> dict:
    from . import report

    r = report.run(a.store, a.out, report.parse_formats(a.format), conn=conn)
    if not a.json:
        print(f"{r['rows']} unexplained conflicts in {r['groups']} groups; {r['with_evidence']} have public-source evidence")
        for f in r["files"]:
            print(f"  wrote {f}")
    return r


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "sync":
        from . import sync

        raise SystemExit(sync.main(argv[1:]))
    if argv and argv[0] == "history":
        from . import history

        raise SystemExit(history.main(argv[1:]))
    ap = argparse.ArgumentParser(prog="pc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=Path, default=audit.DEFAULT_STORE)
    ap.add_argument("--json", action="store_true", help="print JSON")
    # same flags after the subcommand (`pc check X --json`); SUPPRESS keeps the top-level value when absent
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--store", type=Path, default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", parents=[common]); p.add_argument("entity")
    sub.add_parser("audit", parents=[common])
    p = sub.add_parser("group", parents=[common]); p.add_argument("entity")
    p = sub.add_parser("search", parents=[common]); p.add_argument("text", nargs="+"); p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("connect", parents=[common]); p.add_argument("a"); p.add_argument("b")
    p = sub.add_parser("whatif", parents=[common]); p.add_argument("entity", nargs="?")
    p.add_argument("--add-link", nargs=2, metavar=("TOP", "PARENT"),
                   help="add TOP -[:DIRECT_PARENT]-> PARENT instead of removing an entity")
    p = sub.add_parser("suggest", parents=[common]); p.add_argument("entity")
    p = sub.add_parser("report", parents=[common], help="analyst export of the unexplained conflicts")
    p.add_argument("--out", type=Path, default=Path("reports"), help="output folder (default reports/)")
    p.add_argument("--format", default="md,csv", help="md, csv or md,csv (default both)")
    sub.add_parser("sync", help="central registry pull/check/push (pc sync --help)")
    sub.add_parser("history", help="what changed between GLEIF publishes (pc history --help)")
    a = ap.parse_args(argv)
    conn = None
    try:
        if a.cmd == "whatif":
            conn = audit.connect(audit.scratch_copy(a.store), read_only=False)
        else:
            conn = audit.connect(a.store)
        if a.cmd == "whatif" and not (a.entity or a.add_link):
            raise audit.PCError("whatif needs an entity to remove, or --add-link TOP PARENT")
        cmd = cmd_whatif_add if a.cmd == "whatif" and a.add_link else None
        out = (cmd or {"check": cmd_check, "audit": cmd_audit, "group": cmd_group, "search": cmd_search,
                       "connect": cmd_connect, "whatif": cmd_whatif, "suggest": cmd_suggest, "report": cmd_report}[a.cmd])(conn, a)
    except audit.PCError as e:
        raise SystemExit(f"pc: {e}")
    finally:
        if conn is not None:
            conn.close()
    if a.json:
        print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
