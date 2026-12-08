"""Re-check the frozen flags against a newer GLEIF publish.

Freeze (done once, on 2026-12-08):
  python eval/timesplit/recheck.py --freeze data/csv/20261208-0000
    writes frozen-20261208.csv (child, ultimate, verdict; LIVE_CONFLICT + STALE, sorted)
    and frozen-20261208.sha256

Re-check (on a newer publish, e.g. Dec 11):
  python eval/timesplit/recheck.py --new data/csv/<newer_stamp> [--old data/csv/20261208-0000]
    1. verifies the frozen file still matches its sha256
    2. for each frozen pair, finds its outcome in the newer publish:
         same / fixed / moved (now another flagged verdict) / reparented / dropped
    3. with --old (the snapshot the freeze came from), also gives the OK-pair control
Writes eval/timesplit/recheck_<stamp>.json.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

def _load_run():
    """Load the sibling run.py under a unique name (eval/agent also has a run.py)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("timesplit_run", Path(__file__).parent / "run.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["timesplit_run"] = mod
    spec.loader.exec_module(mod)
    return mod


_run = _load_run()
AGREE, CONTROL, _by_child, compare, outcomes, wilson = (
    _run.AGREE, _run.CONTROL, _run._by_child, _run.compare, _run.outcomes, _run.wilson)

HERE = Path(__file__).parent
FROZEN_VERDICTS = ("LIVE_CONFLICT", "STALE")
DEFAULT_FROZEN = HERE / "frozen-20261208.csv"
HEADER = ["child", "ultimate", "verdict"]


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_rows(audit: dict, verdicts=FROZEN_VERDICTS) -> list[tuple[str, str, str]]:
    return sorted((c, u, v) for (c, u), v in audit.items() if v in verdicts)


def write_frozen(rows: list[tuple[str, str, str]], dest: Path) -> str:
    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(HEADER)
        w.writerows(rows)
    digest = sha256_of(dest)
    dest.with_suffix(".sha256").write_text(f"{digest}  {dest.name}\n")
    return digest


def read_frozen(path: Path, check_hash: bool = True) -> list[tuple[str, str, str]]:
    if check_hash:
        want = path.with_suffix(".sha256").read_text().split()[0]
        got = sha256_of(path)
        if want != got:
            raise SystemExit(f"frozen file changed: sha256 {got} != {want}")
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        if next(r) != HEADER:
            raise SystemExit("unexpected frozen header")
        return [(c, u, v) for c, u, v in r]


def classify(rows: list[tuple[str, str, str]], new: dict) -> dict[str, Counter]:
    """Per frozen verdict: same / fixed / moved / reparented / dropped at the newer publish."""
    nb = _by_child(new)
    res: dict[str, Counter] = {}
    for c, u, v in rows:
        now = nb.get(c)
        if not now:
            o = "dropped"
        elif u not in now:
            o = "reparented"
        elif now[u] in AGREE:
            o = "fixed"
        elif now[u] == v:
            o = "same"
        else:
            o = "moved"
        res.setdefault(v, Counter())[o] += 1
    return res


def recheck(rows, new: dict, old: dict | None = None) -> dict:
    res = classify(rows, new)
    out: dict = {"frozen": len(rows), "by_verdict": {}}
    total = Counter()
    for v, c in sorted(res.items()):
        n = sum(c.values())
        out["by_verdict"][v] = {"n": n, **dict(c), "changed": n - c["same"]}
        total.update(c)
    n = sum(total.values())
    out["total"] = {"n": n, **dict(total), "changed": n - total["same"]}
    if old is not None:
        ctl = outcomes(old, new).get(CONTROL, Counter())
        nc = sum(ctl.values())
        if nc and n:
            ctl_changed = nc - ctl["same"]
            out["control_ok"] = {"n": nc, **dict(ctl), "changed": ctl_changed,
                                 "changed_pct": round(100 * ctl_changed / nc, 3)}
            out["total"]["changed_pct"] = round(100 * out["total"]["changed"] / n, 3)
            out["total"]["changed_ci95_pct"] = [round(100 * t, 3) for t in wilson(out["total"]["changed"], n)]
            out["vs_control"] = compare(out["total"]["changed"], n, ctl_changed, nc)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--freeze", type=Path, help="csv dir to freeze (LIVE_CONFLICT + STALE)")
    ap.add_argument("--new", type=Path, help="newer csv dir to check the frozen flags against")
    ap.add_argument("--old", type=Path, help="csv dir the freeze came from, for the OK-pair control")
    ap.add_argument("--frozen", type=Path, default=DEFAULT_FROZEN)
    a = ap.parse_args()
    from parent_check import reference

    if a.freeze:
        rows = frozen_rows(reference.audit(a.freeze))
        digest = write_frozen(rows, a.frozen)
        print(f"froze {len(rows)} flags from {a.freeze.name}: {a.frozen.name} sha256 {digest}")
        return
    if not a.new:
        ap.error("give --freeze or --new")
    rows = read_frozen(a.frozen)
    print(f"frozen file ok: {len(rows)} flags, sha256 matches")
    new = reference.audit(a.new)
    old = reference.audit(a.old) if a.old else None
    out = recheck(rows, new, old)
    out["frozen_file"] = a.frozen.name
    out["new"] = a.new.name
    print(f"\n{'frozen verdict':<15}{'n':>7}{'same':>7}{'fixed':>7}{'moved':>7}{'repar.':>8}{'dropped':>9}{'changed':>9}")
    for v, r in {**out["by_verdict"], "ALL": out["total"]}.items():
        print(f"{v:<15}{r['n']:>7}{r.get('same', 0):>7}{r.get('fixed', 0):>7}{r.get('moved', 0):>7}"
              f"{r.get('reparented', 0):>8}{r.get('dropped', 0):>9}{r['changed']:>9}")
    if "control_ok" in out:
        c, s = out["control_ok"], out["vs_control"]
        print(f"\ncontrol (OK pairs at freeze): {c['changed']} of {c['n']} changed ({c['changed_pct']}%)")
        print(f"frozen flags changed: {out['total']['changed_pct']}%  ratio {s['ratio']:.2f} "
              f"[{s['ratio_lo']:.2f}, {s['ratio_hi']:.2f}]  p {s['p']:.4g}")
    dest = HERE / f"recheck_{a.new.name}.json"
    dest.write_text(json.dumps(out, indent=2))
    print(f"-> {dest}")


if __name__ == "__main__":
    main()
