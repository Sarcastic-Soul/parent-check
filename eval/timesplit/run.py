"""Time split: do the problems Parent Check flags get fixed upstream?

For an older GLEIF publish (T_old) and a newer one (T_new):
  1. classify every (child, reported ultimate parent) pair at T_old
  2. look the same child up at T_new
  3. per verdict class at T_old, count what happened:
       fixed      the pair is now OK/OVERSHOOT (chain and field agree)
       reparented the child now reports other ultimate parents, not this one
       dropped    the child no longer reports both a direct and an ultimate parent
       broke      the pair was OK/OVERSHOOT and is now flagged
       same       the pair is still there and still on the same side (agree / not agree)
OK pairs at T_old are the control: how often does any pair change anyway?
Also reported: the exact verdict each pair has at T_new, and a two-proportion
test of each class's change rate against the control.

Usage:
  python eval/timesplit/run.py --old data/csv/<stamp_old> --new data/csv/<stamp_new>
Writes eval/timesplit/<old>_vs_<new>.json and prints tables.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from parent_check import reference

AGREE = {"OK", "OVERSHOOT"}
ORDER = ("LIVE_CONFLICT", "STALE", "BENIGN_GAP", "CYCLE", "OVERSHOOT", "OK")
CONTROL = "OK"


def _by_child(new: dict) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for (c, u), v in new.items():
        out[c][u] = v
    return out


def outcome_of(old_verdict: str, child: str, ultimate: str, new_by_child: dict) -> str:
    """One pair's outcome: fixed / reparented / dropped / broke / same."""
    now = new_by_child.get(child)
    if not now:
        return "dropped"
    if ultimate not in now:
        return "reparented"
    if now[ultimate] in AGREE and old_verdict not in AGREE:
        return "fixed"
    if now[ultimate] not in AGREE and old_verdict in AGREE:
        return "broke"
    return "same"


def outcomes(old: dict, new: dict) -> dict[str, Counter]:
    nb = _by_child(new)
    res: dict[str, Counter] = defaultdict(Counter)
    for (c, u), v in old.items():
        res[v][outcome_of(v, c, u, nb)] += 1
    return res


def now_verdicts(old: dict, new: dict) -> dict[str, Counter]:
    """For each verdict at T_old: the verdict at T_new, or 'reparented' / 'dropped'."""
    nb = _by_child(new)
    res: dict[str, Counter] = defaultdict(Counter)
    for (c, u), v in old.items():
        now = nb.get(c)
        if not now:
            res[v]["dropped"] += 1
        elif u not in now:
            res[v]["reparented"] += 1
        else:
            res[v][now[u]] += 1
    return res


# ---- statistics (stdlib only) ----

Z95 = 1.959964


def wilson(x: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = x / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def compare(x1: int, n1: int, x2: int, n2: int) -> dict:
    """Rate in group 1 (x1/n1) vs group 2 = control (x2/n2).

    Returns rate difference with a Wald 95% CI, a pooled two-sided z-test p-value,
    and the rate ratio with a log-method 95% CI (0.5 added to zero cells).
    """
    p1, p2 = x1 / n1, x2 / n2
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    diff = p1 - p2
    pool = (x1 + x2) / (n1 + n2)
    se0 = math.sqrt(pool * (1 - pool) * (1 / n1 + 1 / n2))
    if se0 == 0:
        z, p = 0.0, 1.0
    else:
        z = diff / se0
        p = math.erfc(abs(z) / math.sqrt(2))
    a, b = (x1, x2) if x1 and x2 else (x1 + 0.5, x2 + 0.5)
    rr = (a / n1) / (b / n2)
    se_log = math.sqrt(1 / a - 1 / n1 + 1 / b - 1 / n2)
    return {
        "diff": diff, "diff_lo": diff - Z95 * se, "diff_hi": diff + Z95 * se,
        "z": z, "p": p,
        "ratio": rr, "ratio_lo": rr * math.exp(-Z95 * se_log), "ratio_hi": rr * math.exp(Z95 * se_log),
    }


MIN_N = 30  # below this, a comparison with the control says nothing


def changed_ultimates(old: dict, new: dict) -> dict[str, tuple[int, int]]:
    """Per old verdict: (distinct ultimates among changed pairs, distinct among all pairs).

    Pairs that share an ultimate parent often change together (one upstream edit fixes
    a whole family), so the pair count overstates the number of independent events.
    """
    nb = _by_child(new)
    ch: dict[str, set] = defaultdict(set)
    allu: dict[str, set] = defaultdict(set)
    for (c, u), v in old.items():
        allu[v].add(u)
        if outcome_of(v, c, u, nb) != "same":
            ch[v].add(u)
    return {v: (len(ch[v]), len(allu[v])) for v in allu}


def summarize(old: dict, new: dict) -> dict:
    res, nv = outcomes(old, new), now_verdicts(old, new)
    cu = changed_ultimates(old, new)
    n_ctl = sum(res[CONTROL].values()) if CONTROL in res else 0
    table = {}
    for v in ORDER:
        c = res.get(v)
        if not c:
            continue
        n = sum(c.values())
        changed = n - c["same"]
        no_drop = changed - c["dropped"]
        row = {"n": n, **dict(c), "changed": changed, "changed_pct": round(100 * changed / n, 2),
               "changed_ci95_pct": [round(100 * t, 2) for t in wilson(changed, n)],
               "changed_not_dropped": no_drop, "now": dict(nv[v]),
               "changed_distinct_ultimates": cu[v][0], "distinct_ultimates": cu[v][1]}
        if v != CONTROL and n_ctl and n >= MIN_N:
            ctl = res[CONTROL]
            ctl_changed = n_ctl - ctl["same"]
            ctl_nodrop = ctl_changed - ctl["dropped"]
            row["vs_control_changed"] = compare(changed, n, ctl_changed, n_ctl)
            row["vs_control_changed_not_dropped"] = compare(no_drop, n, ctl_nodrop, n_ctl)
            # same test with one unit per ultimate parent instead of per pair
            cx, cn = cu[CONTROL]
            row["vs_control_by_ultimate"] = compare(cu[v][0], cu[v][1], cx, cn)
        table[v] = row
    return table


# ---- sanity examples ----

def examples(old_dir: Path, new_dir: Path, old: dict, new: dict, verdict: str, outcome: str, k: int) -> list[dict]:
    """A few pairs with the given old verdict and outcome, with old/new chains."""
    nb = _by_child(new)
    picks = sorted((c, u) for (c, u), v in old.items() if v == verdict and outcome_of(v, c, u, nb) == outcome)
    if not picks:
        return []
    ent_o, D_o, U_o = reference.load(old_dir)
    ent_n, D_n, U_n = reference.load(new_dir)
    step = max(1, len(picks) // k)
    out = []
    for c, u in picks[::step][:k]:
        out.append({
            "child": c, "ultimate": u,
            "old_chain": reference.chain(c, D_o)[0], "new_chain": reference.chain(c, D_n)[0],
            "old_direct": sorted(D_o.get(c, ())), "new_direct": sorted(D_n.get(c, ())),
            "new_ultimate": sorted(U_n.get(c, ())),
            "name": ent_n.get(c, ent_o.get(c, {})).get("name", ""),
        })
    return out


def _pct(x: float) -> str:
    return f"{100 * x:.1f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", type=Path, required=True)
    ap.add_argument("--new", type=Path, required=True)
    ap.add_argument("--examples", type=int, default=0, help="print N 'fixed' LIVE_CONFLICT cases for a manual check")
    a = ap.parse_args()
    old, new = reference.audit(a.old), reference.audit(a.new)
    table = summarize(old, new)
    out = {"old": a.old.name, "new": a.new.name, "pairs_old": len(old), "pairs_new": len(new), "by_verdict": table}
    if a.examples:
        out["examples_fixed_live_conflict"] = examples(a.old, a.new, old, new, "LIVE_CONFLICT", "fixed", a.examples)
    dest = Path(__file__).parent / f"{a.old.name}_vs_{a.new.name}.json"
    dest.write_text(json.dumps(out, indent=2))

    print(f"{a.old.name} -> {a.new.name}   pairs: {len(old)} -> {len(new)}")
    print(f"\n{'verdict at old':<15}{'n':>8}{'fixed':>8}{'repar.':>8}{'dropped':>8}{'broke':>7}{'same':>8}{'changed%':>10}  95% CI")
    for v, r in table.items():
        lo, hi = r["changed_ci95_pct"]
        print(f"{v:<15}{r['n']:>8}{r.get('fixed', 0):>8}{r.get('reparented', 0):>8}{r.get('dropped', 0):>8}"
              f"{r.get('broke', 0):>7}{r.get('same', 0):>8}{r['changed_pct']:>10}  {lo}-{hi}")
    print("\nverdict at new, per verdict at old")
    for v, r in table.items():
        print(f"  {v:<14} " + ", ".join(f"{k} {n}" for k, n in sorted(r["now"].items(), key=lambda kv: -kv[1])))
    print("\nchange rate vs control (OK pairs); 'excl. dropped' leaves out children that left the data; 'per ultimate' counts one unit per ultimate parent")
    print(f"{'verdict':<15}{'metric':<15}{'diff pp [95% CI]':<26}{'ratio [95% CI]':<22}{'p':>10}")
    for v, r in table.items():
        for key, label in (("vs_control_changed", "any change"), ("vs_control_changed_not_dropped", "excl. dropped"),
                           ("vs_control_by_ultimate", "per ultimate")):
            s = r.get(key)
            if not s:
                continue
            p = "<0.0001" if s["p"] < 1e-4 else f"{s['p']:.4f}"
            print(f"{v:<15}{label:<15}{_pct(s['diff']):>6} [{_pct(s['diff_lo'])}, {_pct(s['diff_hi'])}]".ljust(56)
                  + f"{s['ratio']:.2f} [{s['ratio_lo']:.2f}, {s['ratio_hi']:.2f}]".ljust(22) + f"{p:>10}")
    print("\ndistinct ultimate parents among changed pairs (pairs sharing one ultimate tend to change together)")
    for v, r in table.items():
        print(f"  {v:<14} {r['changed']} changed pairs, {r['changed_distinct_ultimates']} distinct ultimates "
              f"(of {r['distinct_ultimates']} in class)")
    small = [v for v, r in table.items() if v != CONTROL and r["n"] < MIN_N]
    if small:
        print(f"\nno control comparison for {', '.join(small)}: fewer than {MIN_N} pairs")
    if a.examples:
        print("\nfixed LIVE_CONFLICT examples:")
        for e in out["examples_fixed_live_conflict"]:
            print(" ", json.dumps(e))
    print(f"-> {dest}")


if __name__ == "__main__":
    main()
