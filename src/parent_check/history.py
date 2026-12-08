"""Time travel: several GLEIF publishes in one Relate store, audited as of any date.

  data/csv/<stamp>/{entities,direct,ultimate,branch}.csv   (one folder per publish, from build.py)
    -> store/history.rl

Graph (one node per LEI, one edge per (child, parent) pair, over all publishes):
  (:Entity {lei, name, country, ..., snaps: string[],
            reg_<snap>, dex_<snap>, ultimate-exception uex_<snap>})   per-publish regStatus / exceptions
  (:Entity)-[:DIRECT_PARENT   {snaps: string[], regStatus, start, validatedBy, lastUpdate}]->(:Entity)
  (:Entity)-[:ULTIMATE_PARENT {snaps: ...}]->(:Entity)
  (:Entity)-[:BRANCH_OF       {snaps: ...}]->(:Entity)
  (:Snapshot {key, date, stamp, hasBranch, entities, direct, ultimate, branch})

`snaps` lists the snapshot keys (the YYYYMMDD of the CSV folder stamp) the node or edge
appears in. Plain properties (name, regStatus, ...) hold the value from the newest
publish that has the entity. Statuses and exceptions are judged on that date's values.

Branch data: GLEIF branch links exist only in the newest publish here, so BRANCH_GAP
can only be judged as of that date. Older dates never return BRANCH_GAP (the chains that
would carry it show up as STALE or LIVE_CONFLICT instead, exactly as reference.py does on
the same CSVs).

CLI (wired as `pc history ...` later):
  python -m parent_check.history build [--csv DIR ...] [--store store/history.rl] [--force]
  python -m parent_check.history snapshots
  python -m parent_check.history audit --as-of 2026-09-09
  python -m parent_check.history diff <lei|name> --from 2026-09-09 --to 2026-12-08
  python -m parent_check.history entity <lei|name>
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import audit
from .audit import FLAGGED, LIVE, rows
from .build import ENTITY_FIELDS, REL_FIELDS

csv.field_size_limit(10**8)

def _default_store() -> Path:
    env = os.environ.get("PARENT_CHECK_HISTORY_STORE")
    if env:
        return Path(env)
    rel = Path("store/history.rl")
    return rel if rel.exists() else audit.REPO_ROOT / rel


DEFAULT_STORE = _default_store()
CSV_ROOT = Path("data/csv")
PER_SNAP = {"reg": "regStatus", "dex": "directException", "uex": "ultimateException"}
STATIC = [f for f in ENTITY_FIELDS if f not in PER_SNAP.values()]
RELS = {"direct": "DIRECT_PARENT", "ultimate": "ULTIMATE_PARENT", "branch": "BRANCH_OF"}


# ---------------------------------------------------------------- snapshots

def snap_key(stamp: str) -> str:
    """'20260909-1600' -> '20260909'."""
    return stamp.split("-")[0]


def snap_date(key: str) -> str:
    return f"{key[:4]}-{key[4:6]}-{key[6:8]}"


def snap_params(key: str, live: list[str] | None = None) -> dict:
    """Query parameters for one snapshot: the key and the names of its per-date properties."""
    return {"snap": key, "reg": f"reg_{key}", "dex": f"dex_{key}", "uex": f"uex_{key}",
            "live": LIVE if live is None else live}


def snapshots(conn) -> list[dict]:
    """Snapshots in the store, oldest first: key, date, stamp, hasBranch and counts."""
    return rows(conn, "history_snapshots")


def resolve_snap(conn_or_list, text: str | None, default: str = "last") -> str:
    """Map '2026-09-09', '20260909', 'first' or 'latest' to a snapshot key."""
    snaps = conn_or_list if isinstance(conn_or_list, list) else snapshots(conn_or_list)
    keys = [s["key"] for s in snaps]
    if not keys:
        raise audit.PCError("no snapshots in the history store")
    t = (text or default).strip().lower()
    if t in ("last", "latest", "newest"):
        return keys[-1]
    if t in ("first", "oldest"):
        return keys[0]
    t = t.replace("-", "")
    hits = [k for k in keys if k == t or k.endswith(t) and len(t) >= 4]
    if len(hits) != 1:
        raise audit.PCError(f"no snapshot {text!r}; have {', '.join(snap_date(k) for k in keys)}")
    return hits[0]


# -------------------------------------------------------------------- build

def _read_snapshot(d: Path) -> dict:
    """One CSV folder -> entities {lei: row dict} and edge sets, same shapes build.py writes."""
    ent: dict[str, dict] = {}
    with open(d / "entities.csv", newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        head = [h.split(":")[0] for h in next(r)]
        for row in r:
            x = dict(zip(head, row))
            ent[x["lei"]] = x
    edges: dict[str, dict[tuple[str, str], list[str]]] = {}
    for kind in RELS:
        p = d / f"{kind}.csv"
        edges[kind] = {}
        if not p.exists():
            continue
        with open(p, newline="", encoding="utf-8") as f:
            r = csv.reader(f)
            next(r)
            for row in r:
                edges[kind][(row[0], row[1])] = row[2:2 + len(REL_FIELDS)]
    return {"ent": ent, "edges": edges}


def write_history_csvs(csv_dirs: list[Path], out: Path) -> dict:
    """Merge snapshot CSV folders (any order) into entities/direct/ultimate/branch/snapshots CSVs."""
    out.mkdir(parents=True, exist_ok=True)
    dirs = sorted(csv_dirs, key=lambda p: p.name)
    keys = [snap_key(d.name) for d in dirs]
    if len(set(keys)) != len(keys):
        raise SystemExit(f"two CSV folders share a snapshot date: {[d.name for d in dirs]}")
    ents: dict[str, dict] = {}
    edges: dict[str, dict[tuple[str, str], dict]] = {k: {} for k in RELS}
    meta = []
    for d, key in zip(dirs, keys):
        s = _read_snapshot(d)
        for lei, x in s["ent"].items():
            e = ents.setdefault(lei, {"snaps": []})
            e["snaps"].append(key)
            for c in STATIC + list(PER_SNAP.values()):
                if x.get(c):  # newest non-empty value wins
                    e[c] = x[c]
                else:
                    e.setdefault(c, "")
            for pfx, col in PER_SNAP.items():
                e[f"{pfx}_{key}"] = x.get(col, "")
        for kind in RELS:
            for pair, props in s["edges"][kind].items():
                m = edges[kind].setdefault(pair, {"snaps": []})
                m["snaps"].append(key)
                m["props"] = props
        meta.append({"key": key, "date": snap_date(key), "stamp": d.name,
                     "hasBranch": (d / "branch.csv").exists(), "entities": len(s["ent"]),
                     **{k: len(s["edges"][k]) for k in RELS}})

    cols = STATIC + list(PER_SNAP.values())
    per = [f"{p}_{k}" for k in keys for p in PER_SNAP]
    with open(out / "entities.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lei:ID(Entity)", "snaps:string[]"] + [f"{c}:string" for c in cols + per])
        for lei in sorted(ents):
            e = ents[lei]
            w.writerow([lei, ";".join(e["snaps"])] + [e.get(c, "") for c in cols + per])
    for kind in RELS:
        with open(out / f"{kind}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([":START_ID(Entity)", ":END_ID(Entity)", "snaps:string[]"]
                       + [f"{c}:string" for c in REL_FIELDS])
            for (s, t), m in sorted(edges[kind].items()):
                w.writerow([s, t, ";".join(m["snaps"])] + m["props"])
    with open(out / "snapshots.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sid:ID(Snapshot)", "key:string", "date:string", "stamp:string", "hasBranch:boolean",
                    "entities:int", "direct:int", "ultimate:int", "branch:int"])
        for m in meta:
            w.writerow([f"snap-{m['key']}", m["key"], m["date"], m["stamp"], str(m["hasBranch"]).lower(),
                        m["entities"], m["direct"], m["ultimate"], m["branch"]])
    return {"entities": len(ents), "snapshots": meta,
            **{k: len(edges[k]) for k in RELS}}


POST_IMPORT = [
    "CREATE FULLTEXT INDEX entity_name IF NOT EXISTS FOR (e:Entity) ON EACH [e.name]",
    "CREATE INDEX entity_country IF NOT EXISTS FOR (e:Entity) ON (e.country)",
]


def import_history(csv_dir: Path, store: Path, force: bool = False) -> dict:
    """relate import into a temp path next to `store`, then swap it in with one rename."""
    if store.exists() and not force:
        raise SystemExit(f"{store} exists (use --force)")
    store.parent.mkdir(parents=True, exist_ok=True)
    final, tmp = store, store.with_name(f".{store.stem}.building{store.suffix}")
    if tmp.exists():
        shutil.rmtree(tmp) if tmp.is_dir() else tmp.unlink()
    cmd = ["relate", "import", "--database", str(tmp),
           "--nodes", f"Entity={csv_dir / 'entities.csv'}",
           "--nodes", f"Snapshot={csv_dir / 'snapshots.csv'}",
           "--relationships", f"DIRECT_PARENT={csv_dir / 'direct.csv'}",
           "--relationships", f"ULTIMATE_PARENT={csv_dir / 'ultimate.csv'}",
           "--relationships", f"BRANCH_OF={csv_dir / 'branch.csv'}", "--json"]
    res = subprocess.run(cmd, capture_output=True, text=True, env=os.environ | {"DO_NOT_TRACK": "1"})
    if res.returncode != 0:
        raise SystemExit(f"relate import failed ({res.returncode}): {res.stdout}\n{res.stderr}")
    report = json.loads(res.stdout)
    import relate

    conn = relate.connect(str(tmp))
    for q in POST_IMPORT:
        conn.execute(q)
    conn.close()
    if final.is_dir() and not tmp.is_dir():
        shutil.rmtree(final)
    os.replace(tmp, final)
    return report


def build(csv_dirs: list[Path], store: Path = DEFAULT_STORE, force: bool = False) -> dict:
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="parent-check-history-") as tmp:
        stats = write_history_csvs(csv_dirs, Path(tmp))
        t_csv = time.time() - t0
        report = import_history(Path(tmp), store, force=force)
    info = {"snapshots": stats.pop("snapshots"), "stats": stats,
            "import": {k: report.get(k) for k in ("nodes", "relationships", "elapsed_ms") if k in report},
            "csv_seconds": round(t_csv, 1), "store_bytes": _size(store),
            "note": "BRANCH_OF links exist only in snapshots with hasBranch=true; "
                    "BRANCH_GAP can only be judged as of those dates."}
    store.with_suffix(".json").write_text(json.dumps(info, indent=2))
    return info


def _size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size


# ------------------------------------------------------------------- audits

def verdicts(conn, snap: str, leis: list[str] | None = None) -> dict[tuple[str, str], str]:
    """{(child, ultimate): verdict} as of snapshot key `snap`."""
    return {(r["child"], r["ultimate"]): r["verdict"]
            for r in rows(conn, "history_verdicts", leis=leis, **snap_params(snap))}


def summary(conn, snap: str) -> dict:
    v = verdicts(conn, snap)
    cnt = Counter(v.values())
    return {"as_of": snap_date(snap), "checked": len(v), "flagged": sum(cnt[k] for k in FLAGGED), **dict(cnt)}


# ------------------------------------------------------------ entity history

def entity_history(conn, lei: str) -> dict:
    """Parent links, ultimate claim, status and verdict of one entity at every snapshot,
    plus a list of what changed between consecutive snapshots."""
    snaps = snapshots(conn)
    per = []
    for s in snaps:
        p = snap_params(s["key"])
        r = rows(conn, "history_entity", lei=lei, **p)
        v = rows(conn, "history_verdicts", leis=[lei], **p)
        if not r:
            per.append({"snap": s["key"], "date": s["date"], "present": False})
            continue
        e = r[0]
        per.append({
            "snap": s["key"], "date": s["date"], "present": True,
            "name": e["name"], "regStatus": e["regStatus"],
            "directException": e["directException"], "ultimateException": e["ultimateException"],
            "directParents": e["directParents"], "ultimateParents": e["ultimateParents"],
            "branchOf": e["branchOf"], "tops": e["tops"], "chainSize": e["chainSize"],
            "verdicts": {x["ultimate"]: x["verdict"] for x in v},
        })
    changes = []
    for a, b in zip(per, per[1:]):
        ch: dict = {"from": a["date"], "to": b["date"]}
        if a["present"] != b["present"]:
            ch["presence"] = "appeared" if b["present"] else "disappeared"
        if a["present"] and b["present"]:
            for fld, label in (("directParents", "direct_parents"), ("ultimateParents", "ultimate_parents")):
                x, y = {p["lei"] for p in a[fld]}, {p["lei"] for p in b[fld]}
                if x != y:
                    ch[label] = {"added": sorted(y - x), "removed": sorted(x - y)}
            for fld in ("regStatus", "directException", "ultimateException"):
                if a[fld] != b[fld]:
                    ch[fld] = [a[fld], b[fld]]
            if a["verdicts"] != b["verdicts"]:
                ch["verdicts"] = [a["verdicts"], b["verdicts"]]
            if {t["lei"] for t in a["tops"]} != {t["lei"] for t in b["tops"]}:
                ch["tops"] = [[t["lei"] for t in a["tops"]], [t["lei"] for t in b["tops"]]]
        if len(ch) > 2:
            changes.append(ch)
    name = next((p["name"] for p in reversed(per) if p.get("present")), None)
    return {"lei": lei, "name": name, "snapshots": per, "changes": changes}


# ---------------------------------------------------------------- group diff

def group_diff(conn, ultimate_lei: str, from_snap: str, to_snap: str) -> dict:
    """What changed in the group of `ultimate_lei` between two snapshots (keys).

    members       chain: entities whose direct-parent chain reaches the group top
    claimants     field: entities that name it as ultimate parent
    links         DIRECT_PARENT links of group members added/removed
    verdict_changes  (child, ultimate) pairs of members whose verdict differs; a move to
                     BRANCH_GAP is flagged branch_data_only when the earlier date has no branch data
    """
    r = rows(conn, "history_group_diff", lei=ultimate_lei, **{"from": from_snap, "to": to_snap})
    if not r:
        raise audit.PCError(f"{ultimate_lei} not in the history store")
    g = r[0]
    members = sorted(set(g["chainFrom"]) | set(g["chainTo"]) | set(g["fieldFrom"]) | set(g["fieldTo"]))
    vf = verdicts(conn, from_snap, members)
    vt = verdicts(conn, to_snap, members)
    changes = []
    for pair in sorted(set(vf) | set(vt)):
        if vf.get(pair) != vt.get(pair):
            changes.append({"child": pair[0], "ultimate": pair[1], "from": vf.get(pair), "to": vt.get(pair)})
    names = {x["lei"]: x["name"] for x in g["names"]}
    label = lambda l: {"lei": l, "name": names.get(l)}  # noqa: E731
    cf, ct, ff, ft = (set(g[k]) for k in ("chainFrom", "chainTo", "fieldFrom", "fieldTo"))
    has_branch = {x["key"]: x["hasBranch"] for x in snapshots(conn)}
    for c in changes:
        c["name"] = names.get(c["child"])
        c["ultimate_name"] = names.get(c["ultimate"])
        if c["to"] == "BRANCH_GAP" and not has_branch.get(from_snap):
            c["branch_data_only"] = True  # no branch links at the earlier date: not a real change
    return {
        "group": g["group"], "from": snap_date(from_snap), "to": snap_date(to_snap),
        "members_from": len(cf), "members_to": len(ct),
        "claimants_from": len(ff), "claimants_to": len(ft),
        "added": [label(x) for x in sorted(ct - cf)],
        "removed": [label(x) for x in sorted(cf - ct)],
        "claimants_added": [label(x) for x in sorted(ft - ff)],
        "claimants_removed": [label(x) for x in sorted(ff - ft)],
        "links_added": [x for x in g["links"] if x["change"] == "added"],
        "links_removed": [x for x in g["links"] if x["change"] == "removed"],
        "verdict_changes": changes,
        "verdict_counts_from": dict(Counter(v for (c, u), v in vf.items() if u == ultimate_lei)),
        "verdict_counts_to": dict(Counter(v for (c, u), v in vt.items() if u == ultimate_lei)),
    }


# ----------------------------------------------------------------------- CLI

STAMP_RE = re.compile(r"^\d{8}-\d{4}$")  # publish folders only; skips e.g. data/csv/store-export
LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


def resolve(conn, text: str) -> str:
    if LEI_RE.match(text.upper()):
        return text.upper()
    hits = rows(conn, "search", q=text, limit=5)
    if not hits:
        raise audit.PCError(f"no entity matches {text!r}")
    if len(hits) > 1 and sys.stderr.isatty():
        for h in hits:
            print(f"  {h['lei']}  {h['name']} ({h['country']})", file=sys.stderr)
        print("using first match", file=sys.stderr)
    return hits[0]["lei"]


def _nm(x: dict) -> str:
    return f"{x.get('name') or '(no name)'} [{x['lei']}]"


def format_group_diff(d: dict) -> str:
    g = d["group"]
    out = [f"{g['name']} [{g['lei']}]  {d['from']} -> {d['to']}",
           f"  members by chain: {d['members_from']} -> {d['members_to']}   "
           f"naming it ultimate: {d['claimants_from']} -> {d['claimants_to']}",
           f"  verdicts of claimants, {d['from']}: {d['verdict_counts_from']}",
           f"  verdicts of claimants, {d['to']}: {d['verdict_counts_to']}"]
    lim = 25
    for title, key in (("left the chain", "removed"), ("joined the chain", "added"),
                       ("stopped naming it ultimate", "claimants_removed"),
                       ("started naming it ultimate", "claimants_added")):
        xs = d[key]
        if xs:
            out.append(f"  {title} ({len(xs)}):")
            out += [f"    {_nm(x)}" for x in xs[:lim]] + ([f"    ... {len(xs) - lim} more"] if len(xs) > lim else [])
    for title, key in (("direct-parent links REMOVED", "links_removed"), ("direct-parent links ADDED", "links_added")):
        xs = d[key]
        if xs:
            out.append(f"  {title} ({len(xs)}):")
            out += [f"    {x['childName']} [{x['child']}] -> {x['parentName']} [{x['parent']}]"
                    for x in xs[:lim]] + ([f"    ... {len(xs) - lim} more"] if len(xs) > lim else [])
    vc = d["verdict_changes"]
    if vc:
        out.append(f"  verdict changes ({len(vc)}):")
        for c in vc[:lim]:
            out.append(f"    {c['name'] or c['child']} [{c['child']}]: {c['from'] or 'absent'} -> {c['to'] or 'absent'}"
                       + ("  (branch links only exist at the later date)" if c.get("branch_data_only") else ""))
        if len(vc) > lim:
            out.append(f"    ... {len(vc) - lim} more")
    return "\n".join(out)


def format_entity(h: dict) -> str:
    out = [f"{h['name']} [{h['lei']}]"]
    for s in h["snapshots"]:
        if not s["present"]:
            out.append(f"  {s['date']}  not in this publish")
            continue
        par = ", ".join(_nm(p) + (f" ({p['regStatus']})" if p.get("regStatus") not in (None, "ISSUED") else "")
                        for p in s["directParents"]) or "none"
        ult = ", ".join(_nm(p) for p in s["ultimateParents"]) or "none"
        vs = ", ".join(f"{v}" + (f" (vs {u})" if len(s["verdicts"]) > 1 else "")
                       for u, v in s["verdicts"].items()) or "n/a (needs both a direct and an ultimate parent)"
        out.append(f"  {s['date']}  status {s['regStatus'] or '-'}"
                   + (f"  directException {s['directException']}" if s["directException"] else "")
                   + f"\n      direct parents: {par}\n      ultimate parent: {ult}\n"
                   f"      chain: {s['chainSize']} above; verdict: {vs}")
    if h["changes"]:
        out.append("  changes:")
        for c in h["changes"]:
            bits = [f"{k}: {json.dumps(v)}" for k, v in c.items() if k not in ("from", "to")]
            out.append(f"    {c['from']} -> {c['to']}: " + "; ".join(bits))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pc history", description=__doc__.split("\n")[0])
    common = argparse.ArgumentParser(add_help=False)  # --store / --json work before or after the subcommand
    common.add_argument("--store", type=Path, default=argparse.SUPPRESS, help=f"default {DEFAULT_STORE}")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
    ap.add_argument("--store", type=Path, default=DEFAULT_STORE)
    ap.add_argument("--json", action="store_true", help="print JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", parents=[common], help="merge CSV folders into one history store")
    b.add_argument("--csv", type=Path, nargs="+", help="data/csv/<stamp> folders (default: all of data/csv)")
    b.add_argument("--force", action="store_true")
    sub.add_parser("snapshots", parents=[common], help="list the publishes in the store")
    a_ = sub.add_parser("audit", parents=[common], help="verdict counts as of a date")
    a_.add_argument("--as-of", default="latest")
    d_ = sub.add_parser("diff", parents=[common], help="group changes between two dates")
    d_.add_argument("entity", help="LEI or name of the group's top entity")
    d_.add_argument("--from", dest="from_", default="first")
    d_.add_argument("--to", default="latest")
    e_ = sub.add_parser("entity", parents=[common], help="one entity at every date")
    e_.add_argument("entity")
    a = ap.parse_args(argv)

    def emit(obj, text: str) -> None:
        print(json.dumps(obj, indent=2) if a.json else text)

    if a.cmd == "build":
        dirs = a.csv or sorted(p for p in CSV_ROOT.glob("*")
                               if STAMP_RE.match(p.name) and (p / "entities.csv").exists())
        emit(info := build(dirs, a.store, a.force),
             f"built {a.store}: {info['stats']['entities']} entities, {len(info['snapshots'])} snapshots, "
             f"{info['store_bytes'] / 1e6:.1f} MB, import {info['import'].get('elapsed_ms')} ms")
        return 0
    try:
        conn = audit.connect(a.store)
    except audit.PCError as e:
        print(f"pc history: {e}", file=sys.stderr)
        return 1
    try:
        if a.cmd == "snapshots":
            ss = snapshots(conn)
            emit(ss, "\n".join(f"{s['date']}  {s['stamp']}  entities {s['entities']}  direct {s['direct']}  "
                               f"ultimate {s['ultimate']}  branch {s['branch']}" for s in ss))
        elif a.cmd == "audit":
            s = summary(conn, resolve_snap(conn, a.as_of))
            emit(s, "\n".join(f"{k}: {v}" for k, v in s.items()))
        elif a.cmd == "diff":
            lei = resolve(conn, a.entity)
            ss = snapshots(conn)
            d = group_diff(conn, lei, resolve_snap(ss, a.from_), resolve_snap(ss, a.to))
            emit(d, format_group_diff(d))
        elif a.cmd == "entity":
            h = entity_history(conn, resolve(conn, a.entity))
            emit(h, format_entity(h))
    except audit.PCError as e:
        print(f"pc history: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
