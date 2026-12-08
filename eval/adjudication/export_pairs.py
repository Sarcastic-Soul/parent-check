"""Export every LIVE_CONFLICT (child, ultimate) pair with its chain, as pairs.csv.

Read-only: opens store/gleif.rl read-only and runs the repo's own queries.

  DO_NOT_TRACK=1 .venv/bin/python eval/adjudication/export_pairs.py [--store store/gleif.rl]
"""

from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

os.environ.setdefault("DO_NOT_TRACK", "1")

from parent_check import audit  # noqa: E402

HERE = Path(__file__).parent
HEADER = ["child", "ultimate", "child_name", "child_country", "ultimate_name", "ultimate_country",
          "chain", "chain_top", "chain_top_name", "top_exception", "top_ultimate", "hops", "reason"]


def export(store: Path) -> list[dict]:
    conn = audit.connect(store)
    try:
        v = audit.verdicts(conn)
        pairs = sorted(k for k, x in v.items() if x == "LIVE_CONFLICT")
        out = []
        for child, ult in pairs:
            r = audit.rows(conn, "check", lei=child)[0]
            verdict, why = audit.explain(r)
            assert verdict == "LIVE_CONFLICT", (child, verdict)
            tops = sorted(r["tops"], key=lambda t: t["lei"])
            paths = sorted((p for p in r["paths"] if p), key=lambda p: (len(p), p[-1]["lei"]))
            path = paths[0]
            top = path[-1]
            tinfo = next((t for t in tops if t["lei"] == top["lei"]), top)
            e, u = r["entity"], r["ultimate"]
            out.append({
                "child": child, "ultimate": ult,
                "child_name": e["name"], "child_country": e.get("country") or "",
                "ultimate_name": u["name"], "ultimate_country": u.get("country") or "",
                "chain": " > ".join(f"{n['name']} [{n['lei']}]" for n in path),
                "chain_top": top["lei"], "chain_top_name": top["name"],
                "top_exception": tinfo.get("directException") or "NONE",
                "top_ultimate": ";".join(tinfo.get("ultimate") or []),
                "hops": len(path) - 1, "reason": why,
            })
        return out
    finally:
        conn.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", type=Path, default=audit.DEFAULT_STORE)
    ap.add_argument("--out", type=Path, default=HERE / "pairs.csv")
    a = ap.parse_args()
    rows = export(a.store)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, HEADER, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} pairs -> {a.out}")


if __name__ == "__main__":
    main()
