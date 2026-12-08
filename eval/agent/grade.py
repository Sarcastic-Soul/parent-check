"""Parse and grade agent answers, then summarise runs into results.md.

Library (no network, used by run.py and tests):
  parse_answer(text)       last `ANSWER: {json}` line -> dict or None
  grade(qtype, expected, got) -> (correct, detail)

CLI:
  python eval/agent/grade.py [--runs eval/agent/runs] [--out eval/agent/results.md]
Reads every run file, regrades it from the saved answer text (so grading rules can change without rerunning
the agent), and writes results.md.

Grading is strict. An answer is correct only if every field is right:
  chain_top    top_lei and hops
  reaches      reaches_ultimate and top_lei
  group_count  count
  whatif       below and orphaned
  big_group, big_group_diff   count
  big_group_ev   count, and `examples`: exactly 3 different LEIs, every one a real member of the group
`top_ok` (only the LEI, for chain_top and reaches) is reported as a looser second number.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TYPES = ("chain_top", "reaches", "group_count", "whatif")
BIG_TYPES = ("big_group", "big_group_diff", "big_group_ev")  # round 2: large groups (questions_big.jsonl)
FIELDS = {
    "chain_top": ("top_lei", "hops"),
    "reaches": ("reaches_ultimate", "top_lei"),
    "group_count": ("count",),
    "whatif": ("below", "orphaned"),
    "big_group": ("count",),
    "big_group_diff": ("count",),
    "big_group_ev": ("count", "examples"),
}
ANSWER_RE = re.compile(r"ANSWER:\s*(\{.*\})", re.S)


def parse_answer(text: str | None) -> dict | None:
    """Take the last `ANSWER: {...}` in the text. Tolerates code fences and trailing text."""
    if not text:
        return None
    hits = list(re.finditer(r"ANSWER:\s*`{0,3}(?:json)?\s*(\{)", text))
    for m in reversed(hits):
        start = m.start(1)
        depth = 0
        for i in range(start, len(text)):
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        d = json.loads(text[start:i + 1])
                    except ValueError:
                        break
                    return d if isinstance(d, dict) else None
    return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float) and x.is_integer():
        return int(x)
    if isinstance(x, str) and re.fullmatch(r"\s*-?\d+\s*", x.replace(",", "")):
        return int(x.replace(",", ""))
    return None


def _bool(x):
    if isinstance(x, bool):
        return x
    if isinstance(x, str) and x.strip().lower() in ("true", "false"):
        return x.strip().lower() == "true"
    return None


def _lei(x):
    return x.strip().upper() if isinstance(x, str) else None


def grade(qtype: str, expected: dict, got: dict | None) -> tuple[bool, dict]:
    """Strict grade. detail has one bool per field (and top_ok where it applies)."""
    if got is None:
        return False, {"parsed": False}
    conv = {"top_lei": _lei, "hops": _int, "count": _int, "below": _int, "orphaned": _int,
            "reaches_ultimate": _bool}
    detail = {"parsed": True}
    for f in FIELDS[qtype]:
        if f == "examples":  # expected holds every real member; the answer must name 3 different ones
            ex = got.get(f)
            ex = [_lei(x) for x in ex] if isinstance(ex, list) else []
            detail[f] = len(ex) == 3 and len(set(ex)) == 3 and set(ex) <= set(expected[f])
        else:
            detail[f] = conv[f](got.get(f)) == expected[f]
    ok = all(detail[f] for f in FIELDS[qtype])
    if "top_lei" in FIELDS[qtype]:
        detail["top_ok"] = detail["top_lei"]
    return ok, detail


# ------------------------------------------------------------------ statistics

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - m) / d, (c + m) / d)


def pct(k: int, n: int) -> str:
    if n == 0:
        return "n/a"
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.0f}% ({k}/{n}; {100 * lo:.0f} to {100 * hi:.0f})"


def med(xs, fmt="{:.0f}"):
    xs = [x for x in xs if x is not None]
    return fmt.format(statistics.median(xs)) if xs else "n/a"


# ------------------------------------------------------------------ report

def load_runs(runs: Path, questions: dict[str, dict]) -> list[dict]:
    out = []
    for f in sorted(runs.glob("*/*/*.json")):
        r = json.loads(f.read_text())
        if r.get("status") in ("infra_error", "invalid") or not r.get("init_tools") or r["qid"] not in questions:
            continue
        q = questions[r["qid"]]
        r["correct"], r["detail"] = grade(q["type"], q["answer"], parse_answer(r.get("answer_text")))
        r["type"], r["by"] = q["type"], q["by"]
        out.append(r)
    return out


def excerpt(r: dict, limit: int = 1400) -> str:
    """Short readable view of a run's transcript: tool calls (inputs) and the final text."""
    lines = []
    for e in r.get("events", []):
        if e.get("type") == "assistant":
            for b in e["message"]["content"]:
                if b.get("type") == "tool_use":
                    lines.append(f"- call `{b['name'].split('__')[-1]}` {json.dumps(b['input'], ensure_ascii=False)}")
                elif b.get("type") == "text" and b["text"].strip():
                    lines.append(f"- says: {b['text'].strip()[:500]}")
    if len(lines) > 12:
        lines = lines[:6] + [f"- ... {len(lines) - 10} more steps ..."] + lines[-4:]
    s = "\n".join(lines)
    return s[:limit]


ARMS = {"A": "A: GLEIF REST API tools", "B": "B: Parent Check graph tools"}


def outcome(r: dict) -> str:
    """One label per run. A run that hit the cost cap or time limit is its own class, not a wrong answer."""
    if r["correct"]:
        return "correct"
    if r["status"] == "budget":
        return "ran out of budget"
    if r["status"] == "timeout":
        return "ran out of time"
    return "wrong answer" if r["detail"].get("parsed") else "no answer"


PAUSE_S = 900  # the run time limit; a run that took longer was paused by the machine, not by the agent


BIG_NAMES = {"big_group": "count on chain", "big_group_diff": "ultimate-parent but not on chain",
             "big_group_ev": "count plus 3 real examples"}


def report_big(runs: list[dict], questions: dict[str, dict], drift: dict | None) -> list[str]:
    """Round 2 section: large groups."""
    L: list[str] = []
    runs = [r for r in runs if r["type"] in BIG_TYPES]
    if not runs:
        return L
    models = sorted({r["model"] for r in runs})
    arms = ("A", "B")
    cell = defaultdict(list)
    for r in runs:
        cell[(r["model"], r["arm"])].append(r)
        cell[(r["model"], r["arm"], r["type"])].append(r)
    qs = [q for q in questions.values() if q["type"] in BIG_TYPES]
    L.append("# Round 2: large groups\n")
    L.append("Round 1 groups were small (5 to 300 entities). Round 2 asks about the biggest groups in the store: "
             "150 to 1,500 entities, one question per head. Same prompt, same per-run cost cap, same time limit. "
             "Both arms can answer in principle: the live API serves the same data through `direct-children` "
             "(for the chain count, one call per parent that has children) and `ultimate-children` (the "
             "reported field), with `page[size]` up to 200. A run that hits the cost cap or time limit is "
             "reported as \"ran out of budget\" or \"ran out of time\", separately from \"wrong answer\".\n")
    L.append("Questions:\n")
    L.append("| Id | Type | Group head | Entities on chain | Name it as ultimate parent | Answer |")
    L.append("|---|---|---|---:|---:|---|")
    for q in qs:
        m = q["meta"]
        ans = q["answer"]["count"]
        L.append(f"| {q['id']} | {q['type']} | {m['who']} | {m['chain']} | {m['field']} | {ans}"
                 + (" + 3 real members" if q['type'] == 'big_group_ev' else "") + " |")
    L.append("")
    L.append("Types: " + "; ".join(f"`{t}` = {BIG_NAMES[t]}" for t in BIG_TYPES) + ".\n")

    def acc(rs):
        return pct(sum(1 for x in rs if x["correct"]), len(rs))

    L.append("## Round 2 accuracy\n")
    L.append("| Model | Type | " + " | ".join(ARMS[a] for a in arms) + " |")
    L.append("|---|---|" + "---|" * len(arms))
    for m in models:
        L.append(f"| {m} | all | " + " | ".join(acc(cell[(m, a)]) for a in arms) + " |")
        for t in BIG_TYPES:
            if any(cell[(m, a, t)] for a in arms):
                L.append(f"| {m} | {t} | " + " | ".join(acc(cell[(m, a, t)]) for a in arms) + " |")
    L.append("")
    L.append("## Round 2 outcomes\n")
    L.append("| Model | Arm | Correct | Wrong answer | Ran out of budget | Ran out of time | No answer |")
    L.append("|---|---|---:|---:|---:|---:|---:|")
    for m in models:
        for a in arms:
            rs = cell[(m, a)]
            if not rs:
                continue
            c = Counter(outcome(r) for r in rs)
            L.append(f"| {m} | {a} | {c['correct']} | {c['wrong answer']} | {c['ran out of budget']} | "
                     f"{c['ran out of time']} | {c['no answer']} |")
    L.append("")
    L.append("## Round 2 effort\n")
    L.append("Medians over the runs. Cost is the list price reported by Claude Code (a run that hit the cap shows "
             "about the cap).\n")
    L.append("| Model | Arm | Runs | Tool calls (median / max) | Wall time s (median / max) | Cost USD (median / total) |")
    L.append("|---|---|---:|---:|---:|---:|")
    for m in models:
        for a in arms:
            rs = cell[(m, a)]
            if not rs:
                continue
            calls = [r["tool_calls"] for r in rs]
            wall = [r["wall_s"] for r in rs if r["wall_s"] <= PAUSE_S]
            cost = [r["cost_usd"] or 0 for r in rs]
            L.append(f"| {m} | {a} | {len(rs)} | {med(calls)} / {max(calls)} | {med(wall)} / {max(wall):.0f} | "
                     f"{med(cost, '{:.3f}')} / {sum(cost):.2f} |")
    L.append("")
    paused = [r for r in runs if r["wall_s"] > PAUSE_S]
    if paused:
        L.append("Wall time leaves out " + ", ".join(f"{r['model']} {r['arm']} `{r['qid']}` ({r['wall_s']:.0f} s)" for r in paused)
                 + ": longer than the 900 s time limit, so the computer was paused during the run (the agent "
                 "itself made 87 to 318 calls). Their tool calls and cost are counted.\n")
    L.append("## Round 2 in short\n")
    for a in arms:
        rs = [r for r in runs if r["arm"] == a]
        wrong = [r for r in rs if outcome(r) == "wrong answer"]
        rel = []
        for r in wrong:
            got = (parse_answer(r.get("answer_text")) or {}).get("count")
            exp = r["expected"]["count"]
            if _int(got) is not None and exp:
                rel.append(abs(_int(got) - exp) / exp)
        L.append(f"- Arm {a}: {pct(sum(1 for r in rs if r['correct']), len(rs))} correct over both models; median "
                 f"{med([r['tool_calls'] for r in rs])} tool calls and ${statistics.median([r['cost_usd'] or 0 for r in rs]):.3f} "
                 f"per run; {sum(1 for r in rs if outcome(r) == 'ran out of budget')} ran out of budget, "
                 f"{sum(1 for r in rs if outcome(r) == 'ran out of time')} ran out of time, {len(wrong)} wrong answers"
                 + (f" (median miss {100 * statistics.median(rel):.1f}% of the true count)" if rel else "") + ".")
    L.append("")
    L.append("Notes for round 2:\n")
    L.append("- Arm A tool change: `get_direct_children` and `get_ultimate_children` now allow `page_size` up to 200, "
             "the live API maximum (round 1 capped it at 100). Round 1 runs used the old cap. Arm B is unchanged.")
    L.append("- The chain count has no shortcut in the API: the agent must call `direct-children` on every parent "
             "that has children, so a group of 300 to 800 entities takes 200 to 800 calls. The reported-ultimate "
             "count alone would be one call (`ultimate-children` returns a total), so it is not asked here. "
             "`big_group_diff` needs both lists.")
    L.append("- Heads were picked by rule (no parent of their own, status ISSUED, 150 to 1,500 on the chain, unique "
             "name for name questions), then replayed on the live API. Goldman Sachs and Deutsche Bank were dropped "
             "because the live API already lists one extra entity under each that the 2026-12-08 store does not "
             "have (`drift_big.json`); two other heads replaced them. SoftBank (53 on chain) is below the size range. "
             "Morgan Stanley and Bank of America and Allianz appear twice, once as a count and once as a difference.")
    L.append("- API answers are cached on disk (`eval/agent/cache`), so wall time leaves out most live network wait. "
             "Tool calls and cost do not depend on that.")
    L.append("- Every run uses the same limits as round 1: Haiku $0.60 per run, Sonnet $1.50 per run, 900 s. "
             "Both arms, both models.\n")
    L.append("## Round 2 per question\n")
    L.append("Each cell: outcome, tool calls, seconds. `ok` = correct; `wrong` = wrong answer; `budget` = ran out "
             "of budget; `time` = ran out of time; `none` = no answer.\n")
    short = {"correct": "ok", "wrong answer": "wrong", "ran out of budget": "budget", "ran out of time": "time",
             "no answer": "none"}
    cols = [(m, a) for m in models for a in arms]
    L.append("| Question | Head | Expected | " + " | ".join(f"{m} {a}" for m, a in cols) + " |")
    L.append("|---|---|---|" + "---|" * len(cols))
    by_q = {(r["model"], r["arm"], r["qid"]): r for r in runs}
    for q in qs:
        cells = []
        for m, a in cols:
            r = by_q.get((m, a, q["id"]))
            if not r:
                cells.append("not run")
                continue
            got = (parse_answer(r.get("answer_text")) or {}).get("count")
            cells.append(f"{short[outcome(r)]} ({r['tool_calls']} calls, {r['wall_s']:.0f}s"
                         + (f", said {got}" if outcome(r) == "wrong answer" and got is not None else "") + ")")
        L.append(f"| {q['id']} | {q['meta']['who']} | {q['answer']['count']} | " + " | ".join(cells) + " |")
    L.append("")
    ev = [r for r in runs if r["type"] == "big_group_ev"]
    if ev:
        L.append("Evidence check (`big_group_ev`): the count must be right and the 3 example LEIs must all be real "
                 "members of the group.\n")
        L.append("| Model | Arm | Count right | 3 real examples | Both |")
        L.append("|---|---|---:|---:|---:|")
        for m in models:
            for a in arms:
                rs = cell[(m, a, "big_group_ev")]
                if not rs:
                    continue
                L.append(f"| {m} | {a} | {sum(1 for r in rs if r['detail'].get('count'))}/{len(rs)} | "
                         f"{sum(1 for r in rs if r['detail'].get('examples'))}/{len(rs)} | "
                         f"{sum(1 for r in rs if r['correct'])}/{len(rs)} |")
        L.append("")
    return L


def report(runs: list[dict], questions: dict[str, dict], drift: dict | None, big_drift: dict | None = None) -> str:
    big_runs = [r for r in runs if r["type"] in BIG_TYPES]
    big_q = {k: q for k, q in questions.items() if q["type"] in BIG_TYPES}
    runs = [r for r in runs if r["type"] not in BIG_TYPES]
    questions = {k: q for k, q in questions.items() if q["type"] not in BIG_TYPES}
    L: list[str] = []
    models = sorted({r["model"] for r in runs})
    arms = ("A", "B")
    cell = defaultdict(list)
    for r in runs:
        cell[(r["model"], r["arm"])].append(r)
        cell[(r["model"], r["arm"], r["type"])].append(r)
        cell[(r["model"], r["arm"], r["by"])].append(r)

    def acc(rs):
        return pct(sum(1 for x in rs if x["correct"]), len(rs))

    L.append("# Agent evaluation: graph tools vs the GLEIF REST API\n")
    L.append("Same question, same model, same prompt. Only the tools differ. Arm A can call the public GLEIF "
             "REST API (one record or one page of children per call). Arm B can call the Parent Check tools "
             "over the Relate graph. Both arms run through Claude Code headless (`claude -p`) with every built-in "
             "tool switched off, so the agent has nothing else to use.\n")
    L.append("## Headline\n")
    L.append("Strict accuracy: every field of the answer must be right. In brackets: correct/total, then the 95% "
             "Wilson interval in percent.\n")
    L.append("| Model | " + " | ".join(ARMS[a] for a in arms) + " |")
    L.append("|---|" + "---|" * len(arms))
    for m in models:
        L.append(f"| {m} | " + " | ".join(acc(cell[(m, a)]) for a in arms) + " |")
    L.append("")
    L.append("## By question type\n")
    L.append("| Model | Type | " + " | ".join(ARMS[a] for a in arms) + " |")
    L.append("|---|---|" + "---|" * len(arms))
    for m in models:
        for t in TYPES:
            L.append(f"| {m} | {t} | " + " | ".join(acc(cell[(m, a, t)]) for a in arms) + " |")
    L.append("")
    L.append("## By how the entity is named in the question\n")
    L.append("`lei` gives the 20-character code. `name` gives the legal name and country, so the agent must "
             "find the right entity first.\n")
    L.append("| Model | Asked by | " + " | ".join(ARMS[a] for a in arms) + " |")
    L.append("|---|---|" + "---|" * len(arms))
    for m in models:
        for b in ("lei", "name"):
            L.append(f"| {m} | {b} | " + " | ".join(acc(cell[(m, a, b)]) for a in arms) + " |")
    L.append("")
    L.append("## Effort per run (medians)\n")
    L.append("| Model | Arm | Runs | Tool calls | Turns | Wall time (s) | Cost (USD) | Output tokens | Context tokens read |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for m in models:
        for a in arms:
            rs = cell[(m, a)]
            if not rs:
                continue
            L.append(f"| {m} | {a} | {len(rs)} | {med([r['tool_calls'] for r in rs])} | "
                     f"{med([r['turns'] for r in rs])} | {med([r['wall_s'] for r in rs])} | "
                     f"{med([r['cost_usd'] for r in rs], '{:.3f}')} | "
                     f"{med([r['usage'].get('output_tokens') for r in rs])} | "
                     f"{med([(r['usage'].get('cache_read_input_tokens') or 0) + (r['usage'].get('input_tokens') or 0) for r in rs])} |")
    L.append("")
    L.append("## Effort by question type\n")
    L.append("Group and what-if questions need the whole set of companies below an entity. The API returns "
             "one page of children per call, so the agent walks the tree call by call; the graph answers "
             "with one traversal.\n")
    L.append("| Model | Type | Arm | Tool calls (median / max) | Wall time s (median / max) |")
    L.append("|---|---|---|---:|---:|")
    for m in models:
        for t in TYPES:
            for a in arms:
                rs = cell[(m, a, t)]
                if not rs:
                    continue
                calls = [r["tool_calls"] for r in rs]
                wall = [r["wall_s"] for r in rs]
                L.append(f"| {m} | {t} | {a} | {med(calls)} / {max(calls)} | {med(wall)} / {max(wall):.0f} |")
    L.append("")
    tot = defaultdict(lambda: [0, 0.0])
    for r in runs:
        tot[(r["model"], r["arm"])][0] += 1
        tot[(r["model"], r["arm"])][1] += r["cost_usd"] or 0
    L.append("Total list-price cost reported by Claude Code: " +
             "; ".join(f"{m} arm {a}: {n} runs, ${c:.2f}" for (m, a), (n, c) in sorted(tot.items())) + ".\n")
    L.append("## How the failures look\n")
    L.append("| Model | Arm | Wrong answer | No parsable answer | Hit cost cap or time limit | Tool errors per run (mean) |")
    L.append("|---|---|---:|---:|---:|---:|")
    for m in models:
        for a in arms:
            rs = cell[(m, a)]
            if not rs:
                continue
            wrong = sum(1 for r in rs if not r["correct"] and r["detail"].get("parsed"))
            noans = sum(1 for r in rs if not r["detail"].get("parsed") and r["status"] not in ("budget", "timeout"))
            cap = sum(1 for r in rs if r["status"] in ("budget", "timeout"))
            errs = statistics.mean(r.get("tool_errors", 0) for r in rs)
            L.append(f"| {m} | {a} | {wrong} | {noans} | {cap} | {errs:.2f} |")
    L.append("")
    # examples
    L.append("## Examples\n")
    L.append("Transcripts are summarised (tool calls and the agent's own words). Full transcripts are in "
             "`eval/agent/runs/`.\n")
    main_model = models[0] if models else None
    for a in arms:
        for want in (True, False):
            pool = [r for r in runs if r["arm"] == a and r["model"] == main_model and r["correct"] == want]
            pool.sort(key=lambda r: (r["tool_calls"], r["qid"]))
            if not pool:
                continue
            r = pool[len(pool) // 2] if want else pool[-1]
            q = questions[r["qid"]]
            L.append(f"### Arm {a}, {'a win' if want else 'a loss'}: `{r['qid']}` ({r['model']})\n")
            L.append(f"Question: {q['question']}\n")
            L.append(f"Expected: `{json.dumps(q['answer'])}`. Agent answered: `{json.dumps(parse_answer(r.get('answer_text')))}`. "
                     f"{r['tool_calls']} tool calls, {r['wall_s']:.0f} s.\n")
            L.append("```\n" + excerpt(r) + "\n```\n")
    L.append("## Limits\n")
    n_q = len(questions)
    L.append(f"- The {n_q} questions were written by us, from our own graph, and the graph tools were built with "
             "these kinds of question in mind (a group count, a what-if). A question set written by someone else "
             "could favour arm A more. The result says what the graph makes easy, not how agents do on any "
             "question about companies.")
    L.append("- Arm A is a fair but plain baseline: seven tools that mirror the public API, one record per call. "
             "A cleverer arm A (own caching, own graph built from the bulk files) would be arm B.")
    if drift:
        c = drift.get("dropped_by_where", {})
        L.append(f"- API drift: the store is the 2026-12-08 golden copy and the live API serves the same publish date. "
                 f"We replayed every candidate question against the API and dropped the ones where the two disagreed "
                 f"({c.get('api', 0)} dropped for API disagreement, {c.get('cypher', 0)} for Cypher/Python "
                 "disagreement). So these results do not measure data drift. They measure effort and accuracy when "
                 "both sources agree. Details in `drift.json`.")
    L.append("- Small n. Each cell is a handful to a few dozen runs, one attempt each. Intervals are wide; "
             "differences under about 20 points inside one question type are not reliable. The model is not "
             "deterministic, so a rerun gives slightly different numbers.")
    L.append("- Per-run cost cap and wall-clock limit: a run that hits either is scored wrong. Large groups "
             "(hundreds of members) cost arm A many calls, so the cap hits arm A more often. That is part of the "
             "real-world cost, but it is a choice we made.")
    L.append("- Strict grading: a count that is off by one is wrong, and so is a right LEI with a wrong hop count.")
    L.append("- Sonnet was run on a 30-question stratified subset only, so its cells are smaller than Haiku's.")
    L.append("- Tools only. Neither arm can browse the web or run code. A real analyst could do more than arm A "
             "does here.")
    L.append("")
    L += report_big(big_runs, big_q, big_drift)
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, default=HERE / "runs")
    ap.add_argument("--questions", type=Path, default=HERE / "questions.jsonl")
    ap.add_argument("--big-questions", type=Path, default=HERE / "questions_big.jsonl",
                    help="round 2 (large groups); skipped when the file does not exist")
    ap.add_argument("--out", type=Path, default=HERE / "results.md")
    a = ap.parse_args()
    qs = {q["id"]: q for q in map(json.loads, a.questions.read_text().splitlines())}
    big_drift = None
    if a.big_questions.exists():
        qs |= {q["id"]: q for q in map(json.loads, a.big_questions.read_text().splitlines())}
        f = HERE / "drift_big.json"
        big_drift = json.loads(f.read_text()) if f.exists() else None
    drift = json.loads((HERE / "drift.json").read_text()) if (HERE / "drift.json").exists() else None
    runs = load_runs(a.runs, qs)
    a.out.write_text(report(runs, qs, drift, big_drift))
    print(f"graded {len(runs)} runs -> {a.out}")


if __name__ == "__main__":
    main()
