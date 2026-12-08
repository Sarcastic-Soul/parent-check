"""Ask the live GLEIF API about each sampled pair and compare with the snapshot.

For each sampled child: its LEI record, direct and ultimate parent relationship, and the
two reporting exceptions; then walk up the direct-parent links (max 12 hops), fetching the
reporting exception of the last company reached. Only public company identifiers are sent.
At most one request per second, every response cached under cache/ (gitignored).

  python eval/adjudication/api_check.py            # sample_pairs.csv -> api_results.json
  python eval/adjudication/api_check.py --lei X    # one child (for ad-hoc looks)
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
CACHE = HERE / "cache"
BASE = "https://api.gleif.org/api/v1/lei-records/"
UA = "parent-check-adjudication/0.1 (research script, 1 request/second)"
_last = [0.0]


def get(path: str) -> dict | None:
    """GET BASE+path; None on 404. Cached forever (delete cache/ to refresh)."""
    CACHE.mkdir(exist_ok=True)
    f = CACHE / (re.sub(r"[^A-Za-z0-9]+", "_", path) + ".json")
    if f.exists():
        return json.loads(f.read_text())["body"]
    wait = 1.05 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(4):
        try:
            _last[0] = time.time()
            with urllib.request.urlopen(req, timeout=30) as r:
                body = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                body = None
                break
            if e.code == 429:
                time.sleep(10 * (attempt + 1))
                continue
            raise
    else:
        raise RuntimeError(f"rate limited on {path}")
    f.write_text(json.dumps({"fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "body": body}))
    return body


def parent_of(lei: str) -> tuple[str | None, dict]:
    b = get(f"{lei}/direct-parent-relationship")
    if not b:
        return None, {}
    rel = b["data"]["attributes"]["relationship"]
    return rel["endNode"]["id"], {"status": rel["status"], "validFrom": b["data"]["attributes"].get("validFrom")}


def exception_of(lei: str, kind: str) -> str:
    b = get(f"{lei}/{kind}-parent-reporting-exception")
    return b["data"]["attributes"]["reason"] if b else ""


def live_view(lei: str) -> dict:
    rec = get(lei)
    a = rec["data"]["attributes"] if rec else {}
    chain, cur, rels = [], lei, []
    for _ in range(12):
        p, info = parent_of(cur)
        if not p or info.get("status") != "ACTIVE" or p in chain or p == lei:
            if p and info.get("status") != "ACTIVE":
                rels.append({"from": cur, "to": p, **info})
            break
        chain.append(p)
        rels.append({"from": cur, "to": p, **info})
        cur = p
    u = get(f"{lei}/ultimate-parent-relationship")
    ult = u["data"]["attributes"]["relationship"]["endNode"]["id"] if u else None
    top = chain[-1] if chain else lei
    return {
        "lei": lei,
        "registration": a.get("registration", {}).get("status"),
        "name": a.get("entity", {}).get("legalName", {}).get("name"),
        "golden_copy": (rec or {}).get("meta", {}).get("goldenCopy", {}).get("publishDate"),
        "chain": chain, "rels": rels, "ultimate": ult,
        "child_direct_exception": exception_of(lei, "direct"),
        "child_ultimate_exception": exception_of(lei, "ultimate"),
        "top": top, "top_direct_exception": exception_of(top, "direct") if top != lei else "",
        "top_ultimate": (lambda t: t["data"]["attributes"]["relationship"]["endNode"]["id"] if t else None)(
            get(f"{top}/ultimate-parent-relationship")),
    }


def snapshot_chain(chain: str) -> list[str]:
    return re.findall(r"\[([A-Z0-9]{18}[0-9]{2})\]", chain)[1:]


def compare(row: dict, live: dict) -> dict:
    snap = snapshot_chain(row["chain"])
    changes = []
    if live["chain"] != snap:
        changes.append(f"chain {snap} -> {live['chain']}")
    if live["ultimate"] != row["ultimate"]:
        changes.append(f"ultimate {row['ultimate']} -> {live['ultimate']}")
    if row["ultimate"] in live["chain"]:
        changes.append("ultimate now on chain")
    if live["top_direct_exception"] != (row["top_exception"] if row["top_exception"] != "NONE" else ""):
        changes.append(f"top exception {row['top_exception']} -> {live['top_direct_exception'] or 'NONE'}")
    if live["registration"] not in ("ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL"):
        changes.append(f"registration {live['registration']}")
    return {"api_changed": "yes" if changes else "no", "changes": changes}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", type=Path, default=HERE / "sample_pairs.csv")
    ap.add_argument("--lei")
    a = ap.parse_args()
    rows = list(csv.DictReader(open(a.inp, newline="", encoding="utf-8")))
    if a.lei:
        rows = [r for r in rows if r["child"] == a.lei]
    out = {}
    for r in rows:
        live = live_view(r["child"])
        out[r["child"]] = {**compare(r, live), "live": live}
        print(r["child"], out[r["child"]]["api_changed"], out[r["child"]]["changes"], flush=True)
    if not a.lei:
        (HERE / "api_results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
