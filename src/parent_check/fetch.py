"""Download GLEIF golden copy files (CC0) for one publish date.

Files land in data/raw/<YYYYMMDD-HHMM>/:
  rr.csv      Level 2 relationship records (who owns whom)
  repex.csv   Level 2 reporting exceptions (why a parent is not reported)
  names.csv   Level 1 name/country/status, only for LEIs that appear in rr.csv

The Level 1 file is ~500 MB zipped; it is streamed and filtered, never stored whole.
File URLs always come from the golden copy API JSON (the path holds a numeric id).
"""

from __future__ import annotations

import csv
import io
import json
import sys
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

API = "https://goldencopy.gleif.org/api/v2/golden-copies/publishes"
UA = {"User-Agent": "parent-check/0.1 (open-source research tool)"}
RAW = Path("data/raw")

csv.field_size_limit(10**8)


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=UA | {"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def list_publishes(page: int = 1) -> list[dict]:
    return _get_json(f"{API}?page={page}")["data"]


def find_publish(date: str | None) -> dict:
    """Latest publish, or the first publish on/before `date` (YYYY-MM-DD)."""
    if date is None:
        return list_publishes(1)[0]
    target = datetime.strptime(date, "%Y-%m-%d")
    # ~3 publishes a day, 10 per page: estimate the page, then walk.
    days_back = (datetime.now() - target).days
    page = max(1, days_back * 3 // 10)
    for _ in range(50):
        pubs = list_publishes(page)
        dates = [datetime.strptime(p["publish_date"][:10], "%Y-%m-%d") for p in pubs]
        if dates[-1] > target:
            page += 1
            continue
        if dates[0] < target and page > 1:
            page -= 1
            continue
        for p, d in zip(pubs, dates):
            if d <= target:
                return p
    raise SystemExit(f"no publish found for {date}")


def _download(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.rename(dest)
    return dest


def _unzip_single_csv(zip_path: Path, dest: Path) -> Path:
    if dest.exists():
        return dest
    with zipfile.ZipFile(zip_path) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(name) as src, open(dest, "wb") as out:
            while chunk := src.read(1 << 20):
                out.write(chunk)
    return dest


def _rr_leis(rr_csv: Path) -> set[str]:
    leis: set[str] = set()
    with open(rr_csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            leis.add(r["Relationship.StartNode.NodeID"])
            leis.add(r["Relationship.EndNode.NodeID"])
    return leis


NAME_COLS = {
    "LEI": "lei",
    "Entity.LegalName": "name",
    "Entity.LegalAddress.Country": "country",
    "Entity.LegalAddress.City": "city",
    "Entity.LegalJurisdiction": "jurisdiction",
    "Entity.EntityCategory": "category",
    "Entity.EntityStatus": "entityStatus",
    "Registration.RegistrationStatus": "regStatus",
    "Registration.LastUpdateDate": "lastUpdate",
}


def _stream_names(url: str, leis: set[str], dest: Path) -> int:
    """Stream the Level 1 zip over HTTP, keep only rows whose LEI is in `leis`."""
    if dest.exists():
        return -1
    zpath = dest.parent / "lei2.zip"
    # zipfile needs seek; download to disk (≈500 MB), filter, then delete.
    _download(url, zpath)
    kept = 0
    with zipfile.ZipFile(zpath) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(name) as raw, open(dest, "w", newline="", encoding="utf-8") as out:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            w = csv.writer(out)
            w.writerow(NAME_COLS.values())
            for r in reader:
                if r["LEI"] in leis:
                    w.writerow([r.get(k, "") for k in NAME_COLS])
                    kept += 1
    zpath.unlink()
    return kept


def fetch(date: str | None = None, with_names: bool = True) -> Path:
    pub = find_publish(date)
    stamp = pub["publish_date"][:16].replace("-", "").replace(" ", "-").replace(":", "")
    out = RAW / stamp
    out.mkdir(parents=True, exist_ok=True)
    meta = {"publish_date": pub["publish_date"]}
    for kind in ("rr", "repex"):
        f = pub[kind]["full_file"]["csv"]
        meta[kind] = {"url": f["url"], "record_count": f["record_count"]}
        z = _download(f["url"], out / f"{kind}.zip")
        _unzip_single_csv(z, out / f"{kind}.csv")
        z.unlink()
        print(f"{kind}: {f['record_count']} records", file=sys.stderr)
    if with_names:
        f = pub["lei2"]["full_file"]["csv"]
        meta["lei2"] = {"url": f["url"], "record_count": f["record_count"]}
        leis = _rr_leis(out / "rr.csv")
        kept = _stream_names(f["url"], leis, out / "names.csv")
        print(f"names: kept {kept} of {f['record_count']} Level 1 rows", file=sys.stderr)
    (out / "publish.json").write_text(json.dumps(meta, indent=2))
    return out


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--date", help="YYYY-MM-DD (default: latest publish)")
    ap.add_argument("--no-names", action="store_true", help="skip the Level 1 name file")
    a = ap.parse_args()
    print(fetch(a.date, with_names=not a.no_names))
