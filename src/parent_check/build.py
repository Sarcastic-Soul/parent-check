"""Turn a GLEIF golden copy folder into a Relate store.

  data/raw/<stamp>/{rr,repex,names}.csv
    -> data/csv/<stamp>/{entities,direct,ultimate,branch}.csv   (neo4j-admin headers)
    -> relate import -> store/<name>.rl

Graph:
  (:Entity {lei, name, country, city, jurisdiction, category, entityStatus,
            regStatus, directException, ultimateException})
  (:Entity)-[:DIRECT_PARENT   {regStatus, start, validatedBy, lastUpdate}]->(:Entity)
  (:Entity)-[:ULTIMATE_PARENT {regStatus, start, validatedBy, lastUpdate}]->(:Entity)
  (:Entity)-[:BRANCH_OF       {regStatus, start, validatedBy, lastUpdate}]->(:Entity)   (branch -> head office)

Only ACTIVE accounting-consolidation relationships are loaded, plus ACTIVE
international-branch links between entities already in that graph. The reporting
exception (why an entity reports no parent) is kept as a property on the
entity, e.g. directException = "NO_LEI".
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

csv.field_size_limit(10**8)

REL_TYPES = {
    "IS_DIRECTLY_CONSOLIDATED_BY": "direct",
    "IS_ULTIMATELY_CONSOLIDATED_BY": "ultimate",
    "IS_INTERNATIONAL_BRANCH_OF": "branch",
}
EXC_CATS = {
    "DIRECT_ACCOUNTING_CONSOLIDATION_PARENT": "directException",
    "ULTIMATE_ACCOUNTING_CONSOLIDATION_PARENT": "ultimateException",
}
ENTITY_FIELDS = [
    "name", "country", "city", "jurisdiction", "category",
    "entityStatus", "regStatus", "directException", "ultimateException",
]
REL_FIELDS = ["regStatus", "start", "validatedBy", "lastUpdate"]


def read_relationships(rr_csv: Path) -> dict[str, list[tuple]]:
    """Active edges: {'direct': [(child, parent, props...)], 'ultimate': [...], 'branch': [...]}"""
    out: dict[str, list[tuple]] = {"direct": [], "ultimate": [], "branch": []}
    with open(rr_csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            kind = REL_TYPES.get(r["Relationship.RelationshipType"])
            if not kind or r["Relationship.RelationshipStatus"] != "ACTIVE":
                continue
            out[kind].append((
                r["Relationship.StartNode.NodeID"],
                r["Relationship.EndNode.NodeID"],
                r["Registration.RegistrationStatus"],
                r.get("Relationship.Period.1.startDate", "")[:10],
                r.get("Registration.ValidationSources", ""),
                r.get("Registration.LastUpdateDate", "")[:10],
            ))
    return out


def read_exceptions(repex_csv: Path, leis: set[str]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    if not repex_csv.exists():
        return out
    with open(repex_csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            lei = r["LEI"]
            if lei not in leis:
                continue
            col = EXC_CATS.get(r["Exception.Category"])
            if col:
                out.setdefault(lei, {})[col] = r["Exception.Reason.1"]
    return out


def read_names(names_csv: Path) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    if not names_csv.exists():
        return out
    with open(names_csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[r["lei"]] = r
    return out


def write_csvs(raw: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    rels = read_relationships(raw / "rr.csv")
    leis = {x for k in ("direct", "ultimate") for e in rels[k] for x in e[:2]}
    rels["branch"] = [e for e in rels["branch"] if e[0] in leis and e[1] in leis]
    exc = read_exceptions(raw / "repex.csv", leis)
    names = read_names(raw / "names.csv")

    with open(out / "entities.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lei:ID(Entity)"] + [f"{c}:string" for c in ENTITY_FIELDS])
        for lei in sorted(leis):
            n = names.get(lei, {})
            e = exc.get(lei, {})
            w.writerow([lei] + [n.get(c) or e.get(c) or "" for c in ENTITY_FIELDS])

    for kind in ("direct", "ultimate", "branch"):
        with open(out / f"{kind}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([":START_ID(Entity)", ":END_ID(Entity)"] + [f"{c}:string" for c in REL_FIELDS])
            w.writerows(sorted(set(rels[kind])))

    stats = {
        "entities": len(leis),
        "direct": len(set(rels["direct"])),
        "ultimate": len(set(rels["ultimate"])),
        "branch": len(set(rels["branch"])),
        "with_exception": len(exc),
        "with_name": sum(1 for l in leis if l in names),
    }
    (out / "stats.json").write_text(json.dumps(stats, indent=2))
    return stats


# The name index folds accents ("osterreich" finds "Österreich"). CREATE ... IF NOT EXISTS
# silently keeps an existing equivalent index, so drop first to be sure the analyzer applies.
POST_IMPORT = [
    "DROP INDEX entity_name IF EXISTS",
    "CREATE FULLTEXT INDEX entity_name IF NOT EXISTS FOR (e:Entity) ON EACH [e.name] "
    "OPTIONS {indexConfig: {`fulltext.analyzer`: 'standard-folding'}}",
    "CREATE INDEX entity_country IF NOT EXISTS FOR (e:Entity) ON (e.country)",
    "CREATE CONSTRAINT entity_lei IF NOT EXISTS FOR (e:Entity) REQUIRE e.lei IS UNIQUE",
]


def import_store(csv_dir: Path, store: Path, force: bool = False) -> dict:
    """Import into a temp path next to `store`, then swap it in with one rename,
    so a process cloning or reading the old store never sees a half-built file."""
    if store.exists() and not force:
        raise SystemExit(f"{store} exists (use --force)")
    store.parent.mkdir(parents=True, exist_ok=True)
    final, store = store, store.with_name(f".{store.stem}.building{store.suffix}")
    if store.exists():
        shutil.rmtree(store) if store.is_dir() else store.unlink()
    env = os.environ | {"DO_NOT_TRACK": "1"}
    cmd = [
        "relate", "import", "--database", str(store),
        "--nodes", f"Entity={csv_dir / 'entities.csv'}",
        "--relationships", f"DIRECT_PARENT={csv_dir / 'direct.csv'}",
        "--relationships", f"ULTIMATE_PARENT={csv_dir / 'ultimate.csv'}",
        "--json",
    ]
    if (csv_dir / "branch.csv").exists():
        cmd[-1:-1] = ["--relationships", f"BRANCH_OF={csv_dir / 'branch.csv'}"]
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if res.returncode != 0:
        raise SystemExit(f"relate import failed ({res.returncode}): {res.stdout}\n{res.stderr}")
    report = json.loads(res.stdout)

    import relate

    conn = relate.connect(str(store))
    for q in POST_IMPORT:
        conn.execute(q)
    conn.close()
    if final.is_dir() and not store.is_dir():
        shutil.rmtree(final)
    os.replace(store, final)
    return report


def build(raw: Path, store: Path, force: bool = False) -> dict:
    csv_dir = Path("data/csv") / raw.name
    stats = write_csvs(raw, csv_dir)
    print(json.dumps(stats), file=sys.stderr)
    report = import_store(csv_dir, store, force=force)
    meta = json.loads((raw / "publish.json").read_text()) if (raw / "publish.json").exists() else {}
    info = {"source": meta, "stats": stats,
            "import": {k: report.get(k) for k in ("nodes", "relationships", "elapsed_ms") if k in report}}
    store.with_suffix(".json").write_text(json.dumps(info, indent=2))
    return info


def latest_raw() -> Path:
    dirs = sorted(p for p in Path("data/raw").iterdir() if (p / "rr.csv").exists())
    if not dirs:
        raise SystemExit("no data/raw/<stamp>/rr.csv; run `python -m parent_check.fetch` first")
    return dirs[-1]


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw", type=Path, help="data/raw/<stamp> (default: newest)")
    ap.add_argument("--store", type=Path, default=Path("store/gleif.rl"))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--csv-only", action="store_true", help="write data/csv/<stamp>/ but no store")
    a = ap.parse_args()
    raw = a.raw or latest_raw()
    if a.csv_only:
        print(json.dumps(write_csvs(raw, Path("data/csv") / raw.name), indent=2))
    else:
        print(json.dumps(build(raw, a.store, a.force), indent=2))
