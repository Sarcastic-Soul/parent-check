"""Rebuild the sample selection and the label summary. Deterministic, standard library only.

  python eval/adjudication/rebuild.py select    # pairs.csv -> sample_pairs.csv (seeded draw)
  python eval/adjudication/rebuild.py summary   # sample.csv -> label counts, Wilson 95% intervals
  python eval/adjudication/rebuild.py check     # sample.csv holds exactly the drawn pairs

Selection rule (method recorded in results.md):
  * population: the 98 LIVE_CONFLICT (child, ultimate) pairs in pairs.csv
  * strata: the exception reported by the top of the chain (NON_PUBLIC, NON_CONSOLIDATING,
    NO_LEI, NONE, NATURAL_PERSONS)
  * a cluster = same chain top and same reported ultimate parent; at most CAP pairs
    from any one chain top
  * stratum quota = min(pairs available under the cap, SMALL_QUOTA); the largest stratum
    (NON_PUBLIC) gets the rest, so the total is 40
  * inside a stratum: clusters in seeded random order, one pair per cluster per round,
    until the quota is filled
"""

from __future__ import annotations

import csv
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
SEED = 20261208
TOTAL = 40
CAP = 3
SMALL_QUOTA = 7
BIG_STRATUM = "NON_PUBLIC"
LABELS = ("MISSING_LINK", "STALE_CLAIM", "LEGIT_STRUCTURE", "UNCLEAR")
SAMPLE_COLUMNS = ["lei", "ultimate", "child_name", "ultimate_name", "label", "reason", "sources", "api_changed"]
API_CHANGED_VALUES = ("no", "yes", "unknown")


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def read_pairs(path: Path = HERE / "pairs.csv") -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def select(pairs: list[dict], seed: int = SEED) -> list[dict]:
    rng = random.Random(seed)
    strata: dict[str, list[dict]] = defaultdict(list)
    for p in sorted(pairs, key=lambda p: (p["child"], p["ultimate"])):
        strata[p["top_exception"]].append(p)

    def capped(rows: list[dict]) -> int:
        per_top = Counter(r["chain_top"] for r in rows)
        return sum(min(n, CAP) for n in per_top.values())

    quota = {s: min(capped(rows), SMALL_QUOTA) for s, rows in strata.items() if s != BIG_STRATUM}
    quota[BIG_STRATUM] = TOTAL - sum(quota.values())
    chosen: list[dict] = []
    for s in sorted(strata):
        clusters: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for r in strata[s]:
            clusters[(r["chain_top"], r["ultimate"])].append(r)
        keys = sorted(clusters)
        rng.shuffle(keys)
        for k in keys:
            rng.shuffle(clusters[k])
        per_top: Counter = Counter()
        got: list[dict] = []
        while len(got) < quota[s]:
            progressed = False
            for k in keys:
                if len(got) >= quota[s]:
                    break
                if clusters[k] and per_top[k[0]] < CAP:
                    got.append(clusters[k].pop())
                    per_top[k[0]] += 1
                    progressed = True
            if not progressed:
                raise SystemExit(f"stratum {s}: cannot reach quota {quota[s]} under cap {CAP}")
        chosen += got
    return sorted(chosen, key=lambda r: (r["top_exception"], r["chain_top"], r["child"]))


def stratum_sizes(pairs: list[dict]) -> Counter:
    return Counter(p["top_exception"] for p in pairs)


def summarize(sample: list[dict], pairs: list[dict]) -> str:
    n = len(sample)
    cnt = Counter(r["label"] for r in sample)
    out = [f"n = {n}", "", "| Label | Count | Share | Wilson 95% interval |", "|---|---:|---:|---|"]
    for lab in LABELS:
        lo, hi = wilson(cnt[lab], n)
        out.append(f"| {lab} | {cnt[lab]} | {cnt[lab] / n:.0%} | {lo:.0%} to {hi:.0%} |")
    exc = {(p["child"], p["ultimate"]): p["top_exception"] for p in pairs}
    size = stratum_sizes(pairs)
    samp_n = Counter(exc[(r["lei"], r["ultimate"])] for r in sample)
    w = {lab: sum(size[exc[(r["lei"], r["ultimate"])]] / samp_n[exc[(r["lei"], r["ultimate"])]]
                  for r in sample if r["label"] == lab) / len(pairs) for lab in LABELS}
    out += ["", "Re-weighted to all 98 pairs (each pair counts as stratum size / stratum sample):", ""]
    out += [f"- {lab}: {w[lab]:.0%}" for lab in LABELS]
    out += ["", "By stratum (top-of-chain exception): label counts", "",
            "| Exception | Pairs in 98 | Sampled | " + " | ".join(LABELS) + " |", "|---|---:|---:|" + "---:|" * len(LABELS)]
    for s in sorted(size):
        sub = Counter(r["label"] for r in sample if exc[(r["lei"], r["ultimate"])] == s)
        out.append(f"| {s} | {size[s]} | {samp_n[s]} | " + " | ".join(str(sub[l]) for l in LABELS) + " |")
    ml = [r for r in sample if r["label"] == "MISSING_LINK"]
    strong = sum(r["reason"].startswith("[strong]") for r in ml)
    lo, hi = wilson(strong, n)
    out += ["", f"MISSING_LINK with strong evidence (primary filing or company's own report): {strong} of {len(ml)}"
            f" ({strong / n:.0%} of the sample, Wilson 95% {lo:.0%} to {hi:.0%}); the other {len(ml) - strong} are tagged [medium]."]
    ac = Counter(r["api_changed"] for r in sample)
    out += ["", "Live GLEIF API differs from the 2026-12-08 snapshot: "
            + ", ".join(f"{k} = {ac[k]}" for k in API_CHANGED_VALUES)]
    return "\n".join(out)


def read_sample(path: Path = HERE / "sample.csv") -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "summary"
    pairs = read_pairs()
    if cmd == "select":
        rows = select(pairs)
        with open(HERE / "sample_pairs.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(f"{len(rows)} pairs -> sample_pairs.csv")
        print(Counter(r["top_exception"] for r in rows))
    elif cmd == "summary":
        print(summarize(read_sample(), pairs))
    elif cmd == "check":
        want = {(r["child"], r["ultimate"]) for r in select(pairs)}
        got = {(r["lei"], r["ultimate"]) for r in read_sample()}
        if want != got:
            print("sample.csv differs from the seeded selection", sorted(want ^ got))
            return 1
        print("sample.csv matches the seeded selection")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
