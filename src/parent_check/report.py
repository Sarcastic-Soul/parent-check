"""Analyst report: every LIVE_CONFLICT record with its chain, a suggested link and any public-source evidence.

build(conn, scratch_conn, evidence_csv) -> list of rows (dicts), grouped by chain top
write(rows, out_dir, stamp, formats) -> list of files written
run(store, out_dir, formats) -> builds on a read-only connection to the store and ONE scratch copy
    (opened once, every what-if rolled back), then writes the files.

The suggested link comes from suggest.suggest (first candidate, a tie-break order, not a ranking); the
"resolves" numbers come from suggest.add_link_conn (the link is added in a transaction and rolled back).
"""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from . import audit, suggest

DEFAULT_EVIDENCE = audit.REPO_ROOT / "eval" / "adjudication" / "sample.csv"
DEFAULT_OUT = Path("reports")
FORMATS = ("md", "csv")

LABELS = {
    "MISSING_LINK": "public sources show an owner link that GLEIF's chain is missing",
    "STALE_CLAIM": "the reported ultimate parent claim looks out of date",
    "LEGIT_STRUCTURE": "the structure looks legitimate",
    "UNCLEAR": "sources could not settle it",
}

CSV_COLUMNS = [
    "group", "group_size", "chain_top_lei", "chain_top_name", "lei", "name", "country",
    "reported_ultimate_lei", "reported_ultimate_name", "chain_leis", "chain_names",
    "stops_at_lei", "stops_at_name", "stops_at_exception",
    "suggested_link_lei", "suggested_link_name", "suggested_link_reason", "candidates_total",
    "link_resolves_this_row", "link_resolves_total", "link_conflicts_below_top", "link_new_conflicts",
    "source_label", "source_reason", "source_urls",
]


def load_evidence(path: Path | str | None) -> dict[tuple[str, str], dict]:
    """sample.csv rows keyed by (child LEI, reported ultimate LEI). Missing file -> no evidence."""
    if not path or not Path(path).exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {(r["lei"], r["ultimate"]): r for r in csv.DictReader(f)}


def _node(n: dict) -> str:
    return f"{n.get('name') or '(no name)'} [{n['lei']}]"


def _conflict_pairs(conn) -> list[tuple[str, str]]:
    return sorted(k for k, v in audit.verdicts(conn).items() if v == "LIVE_CONFLICT")


def _what_if(scratch, cache: dict, top: str, parent: str) -> dict:
    key = (top, parent)
    if key not in cache:
        cache[key] = suggest.add_link_conn(scratch, top, parent)
    return cache[key]


def _row(conn, scratch, cache: dict, evidence: dict, child: str, ultimate: str) -> dict:
    res = [r for r in audit.rows(conn, "check", lei=child)
           if (r["ultimate"] or {}).get("lei") == ultimate]
    r = res[0]
    paths = [p for p in r["paths"] if p]
    tops = sorted({p[-1]["lei"] for p in paths})
    stop = next((p[-1] for p in paths if p[-1]["lei"] == tops[0]), {}) if tops else {}
    chain = max(paths, key=len) if paths else []
    sug = suggest.suggest(conn, child)
    mine = [s for s in sug["suggestions"] if s["ultimate"] == ultimate]
    link = {}
    if mine and mine[0]["candidates"]:
        s0 = mine[0]
        cand = s0["candidates"][0]
        wi = _what_if(scratch, cache, s0["top"], cand["lei"])
        link = {
            "lei": cand["lei"], "name": cand.get("name") or "", "reason": cand["reason"],
            "candidates_total": s0["total_candidates"], "top": s0["top"],
            "resolves_this_row": f"{child}->{ultimate}" in wi["resolved"],
            "resolves_total": wi["conflicts_resolved"], "below_top": wi["conflicts_before"],
            "new_conflicts": len(wi["new_conflicts"]),
        }
    ev = evidence.get((child, ultimate))
    return {
        "chain_top_lei": tops[0] if tops else "", "tops": tops,
        "lei": child, "name": r["entity"]["name"] or "", "country": r["entity"].get("country") or "",
        "ultimate_lei": ultimate, "ultimate_name": r["ultimate"]["name"] or "",
        "chain": chain, "paths": paths,
        "stops_at": stop, "link": link,
        "evidence": ev and {"label": ev["label"], "reason": ev["reason"], "sources": ev["sources"].split()},
    }


def build(conn, scratch, evidence_csv: Path | str | None = DEFAULT_EVIDENCE) -> list[dict]:
    """One dict per LIVE_CONFLICT record, grouped by chain top (biggest group first)."""
    evidence = load_evidence(evidence_csv)
    cache: dict = {}
    rows = [_row(conn, scratch, cache, evidence, c, u) for c, u in _conflict_pairs(conn)]
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault(tuple(r["tops"]), []).append(r)
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    out = []
    for i, (tops, members) in enumerate(ordered, 1):
        members.sort(key=lambda r: (r["name"], r["lei"]))
        for r in members:
            r["group"], r["group_size"] = i, len(members)
            out.append(r)
    return out


def _csv_row(r: dict) -> dict:
    top_name = r["stops_at"].get("name") or ""
    ln, ev = r["link"], r["evidence"] or {}
    return {
        "group": r["group"], "group_size": r["group_size"],
        "chain_top_lei": r["chain_top_lei"], "chain_top_name": top_name,
        "lei": r["lei"], "name": r["name"], "country": r["country"],
        "reported_ultimate_lei": r["ultimate_lei"], "reported_ultimate_name": r["ultimate_name"],
        "chain_leis": " > ".join(n["lei"] for n in r["chain"]),
        "chain_names": " > ".join(n.get("name") or "" for n in r["chain"]),
        "stops_at_lei": r["stops_at"].get("lei", ""), "stops_at_name": top_name,
        "stops_at_exception": r["stops_at"].get("directException") or "",
        "suggested_link_lei": ln.get("lei", ""), "suggested_link_name": ln.get("name", ""),
        "suggested_link_reason": ln.get("reason", ""), "candidates_total": ln.get("candidates_total", ""),
        "link_resolves_this_row": "" if not ln else ("yes" if ln["resolves_this_row"] else "no"),
        "link_resolves_total": ln.get("resolves_total", ""),
        "link_conflicts_below_top": ln.get("below_top", ""),
        "link_new_conflicts": ln.get("new_conflicts", ""),
        "source_label": ev.get("label", ""), "source_reason": ev.get("reason", ""),
        "source_urls": " ".join(ev.get("sources", [])),
    }


def to_csv(rows: list[dict], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow(_csv_row(r))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


HEADER = """\
# Unexplained ownership conflicts in the GLEIF register ({date})

Generated by `pc report` from the Parent Check store ({store}). Source data: GLEIF Golden Copy (CC0). \
Not endorsed by GLEIF or Neo4j.

**What a LIVE_CONFLICT is.** Every company in the register reports a direct parent (the owner one step up) \
and an ultimate parent (the company at the top of its group). Following direct parents upward should reach \
the reported ultimate parent. A LIVE_CONFLICT is a company where it does not: every record on the way is \
current, the reported ultimate parent is not on the chain, and nothing in the data explains the gap \
(no reporting exception, no branch link, no lapsed record).

**This is not proof of an error.** It means GLEIF's own records disagree with each other and the data cannot \
say why. GLEIF consolidation is accounting-based, not legal or beneficial ownership. A person has to decide \
which record is right.

**How to read it.** Rows are grouped by the company where the chain stops (the chain top). One missing link \
at the top usually fixes every row in its group. "Suggested link" is the first name on a short list (the \
reported ultimate parent itself comes first); the order is a tie-break, not a ranking of likelihood. \
"Adding it resolves N of M" comes from adding the link in a throwaway transaction and re-running the \
verdicts for everything below the chain top. "Public sources" is shown only for the {n_ev} records that were \
checked by hand against public pages ([method](../eval/adjudication/results.md)).

**Summary.** {n_rows} records in {n_groups} groups; {n_ev} have public-source evidence \
({n_missing} of those show a missing link).
"""


def to_markdown(rows: list[dict], date: str, store: str) -> str:
    n_ev = sum(1 for r in rows if r["evidence"])
    n_missing = sum(1 for r in rows if r["evidence"] and r["evidence"]["label"] == "MISSING_LINK")
    n_groups = len({r["group"] for r in rows})
    out = [HEADER.format(date=date, store=store, n_rows=len(rows), n_groups=n_groups,
                         n_ev=n_ev, n_missing=n_missing)]
    by_group: dict[int, list[dict]] = {}
    for r in rows:
        by_group.setdefault(r["group"], []).append(r)
    for g, members in by_group.items():
        stop = members[0]["stops_at"]
        ultimates = sorted({r["ultimate_name"] or r["ultimate_lei"] for r in members})
        exc = stop.get("directException")
        out.append(f"\n## Group {g}: chain stops at {stop.get('name') or stop.get('lei') or 'unknown'}"
                   f" ({_plural(len(members), 'record')})\n")
        if stop.get("lei"):
            out.append(f"- Chain top: {_node(stop)}; reporting exception: {exc or 'none'}")
        out.append(f"- Reported ultimate parent{'s' if len(ultimates) > 1 else ''}: {'; '.join(ultimates)}")
        links = {(r["link"]["lei"], r["link"]["resolves_total"], r["link"]["below_top"])
                 for r in members if r["link"]}
        if links:
            lei, res, below = sorted(links, key=lambda x: -x[1])[0]
            nm = next(r["link"]["name"] for r in members if r["link"] and r["link"]["lei"] == lei)
            out.append(f"- Top suggested link for this group: chain top -> {nm} [{lei}]; "
                       f"adding it resolves {res} of {below} conflicts below the top")
        out.append("")
        for r in members:
            out.append(f"### {r['name'] or '(no name)'} [{r['lei']}] {r['country']}".rstrip())
            out.append(f"- Reports ultimate parent: {r['ultimate_name'] or '(no name)'} [{r['ultimate_lei']}]")
            out.append("- Chain: " + " > ".join(_node(n) for n in r["chain"]))
            if len(r["paths"]) > 1:
                out.append(f"  (and {len(r['paths']) - 1} other chain top"
                           f"{'s' if len(r['paths']) > 2 else ''}: "
                           + ", ".join(_node(p[-1]) for p in r["paths"] if p[-1]["lei"] != r["chain"][-1]["lei"])
                           + ")")
            s = r["stops_at"]
            out.append(f"- Stops at: {_node(s) if s else 'n/a'}; reporting exception: "
                       f"{s.get('directException') or 'none'}")
            ln = r["link"]
            if ln:
                eff = "resolves this record" if ln["resolves_this_row"] else "does not resolve this record"
                out.append(f"- Suggested link: {ln['top']} -> {ln['name'] or ln['lei']} [{ln['lei']}] "
                           f"({ln['reason']}). Adding it resolves {ln['resolves_total']} of "
                           f"{ln['below_top']} conflicts below the top, {ln['new_conflicts']} new; {eff}. "
                           f"{ln['candidates_total']} candidate(s) in all.")
            else:
                out.append("- Suggested link: none (no candidate found)")
            ev = r["evidence"]
            if ev:
                out.append(f"- Public sources: {ev['label']} ({LABELS.get(ev['label'], ev['label'])}). {ev['reason']}")
                out.extend(f"  - {u}" for u in ev["sources"])
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def publish_stamp(store: Path | str) -> tuple[str, str]:
    """(YYYYMMDD, YYYY-MM-DD) from the store's JSON sidecar; ('unknown', 'unknown date') without one."""
    side = Path(store).with_suffix(".json")
    try:
        d = json.loads(side.read_text())["source"]["publish_date"][:10]
        return d.replace("-", ""), d
    except (OSError, KeyError, ValueError, TypeError):
        return "unknown", "unknown date"


def write(rows: list[dict], out_dir: Path | str, stamp: str, date: str, store: str,
          formats=FORMATS) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    if "md" in formats:
        p = out_dir / f"live-conflicts-{stamp}.md"
        p.write_text(to_markdown(rows, date, store), encoding="utf-8")
        written.append(p)
    if "csv" in formats:
        p = out_dir / f"live-conflicts-{stamp}.csv"
        to_csv(rows, p)
        written.append(p)
    return written


def parse_formats(text: str) -> list[str]:
    fmts = [f.strip().lower() for f in text.split(",") if f.strip()]
    bad = [f for f in fmts if f not in FORMATS]
    if bad or not fmts:
        raise audit.PCError(f"--format takes md, csv or md,csv (got {text!r})")
    return fmts


def run(store: Path | str, out_dir: Path | str = DEFAULT_OUT, formats=FORMATS,
        evidence_csv: Path | str | None = DEFAULT_EVIDENCE, conn=None) -> dict:
    """Build and write the report. `conn` is an open read-only connection to `store` (opened here if None)."""
    own = conn is None
    conn = conn or audit.connect(store)
    scratch_path = audit.scratch_copy(store)
    scratch = audit.connect(scratch_path, read_only=False)
    try:
        rows = build(conn, scratch, evidence_csv)
    finally:
        scratch.close()
        shutil.rmtree(scratch_path.parent, ignore_errors=True)
        if own:
            conn.close()
    stamp, date = publish_stamp(store)
    files = write(rows, out_dir, stamp, date, Path(store).name, formats)
    return {"rows": len(rows), "groups": len({r["group"] for r in rows}),
            "with_evidence": sum(1 for r in rows if r["evidence"]),
            "files": [str(p) for p in files]}
