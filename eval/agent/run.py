"""Run the agent eval: question x arm x model through `claude -p`, one subprocess per run.

Arms
  A  GLEIF REST API tools   (eval/agent/gleif_api_mcp.py)
  B  Parent Check graph     (python -m parent_check.mcp_server --store store/gleif.rl)

Isolation: every run uses `--tools ""` (no built-in tools: no Bash, Read, WebFetch, WebSearch ...),
`--strict-mcp-config` with only that arm's server, `--setting-sources ""` (no user or project settings, hooks,
CLAUDE.md or AGENTS.md), `--disable-slash-commands`, and an empty temp directory as cwd. The init event in the
transcript lists the tools the model really had; a run whose tools are not all from its own arm is marked
`invalid` and not graded.

Each run writes eval/agent/runs/<model>/<arm>/<question id>.json. Finished runs are skipped on a rerun;
runs that failed to start (status infra_error) are retried.

Usage
  .venv/bin/python eval/agent/run.py --models haiku --ids chain_top-lei-01,group_count-lei-01 --arms A,B
  .venv/bin/python eval/agent/run.py --models haiku                      # all questions, both arms
  .venv/bin/python eval/agent/run.py --models sonnet --subset 30         # stratified subset
  .venv/bin/python eval/agent/run.py --models haiku --questions eval/agent/questions_big.jsonl   # round 2: large groups
  --limit N caps the number of new runs; --concurrency defaults to 3; --dry-run lists the jobs.
Run files are masked on write (home path -> `~`, session_id and uuid values -> "x").
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
from grade import grade, parse_answer  # noqa: E402

RUNS = HERE / "runs"
TMP = HERE / "tmp"
PY = ROOT / ".venv" / "bin" / "python"
SERVER = {"A": "gleif", "B": "parentcheck"}
BUDGET_USD = {"haiku": 0.60, "sonnet": 1.50}
TIMEOUT_S = 900
DENY = "Bash Read Edit Write NotebookEdit Glob Grep WebFetch WebSearch Task Agent TodoWrite"

PREFACE = ("You are answering a question about corporate ownership (who owns whom) using only the tools you "
           "have been given. Do not answer from memory; use the tools to look things up. You may make as "
           "many tool calls as you need.\n\n")
SUFFIX = ("\n\nWhen you are done, end your reply with one final line of exactly this form (valid JSON after "
          "`ANSWER: `):\nANSWER: {schema}\nUse exact 20-character LEIs and plain integers. If you cannot be "
          "sure, still give your best answer in that form.")


def build_prompt(q: dict) -> str:
    return PREFACE + q["question"] + SUFFIX.replace("{schema}", q["schema"])


def subset(questions: list[dict], n: int) -> list[dict]:
    """Stratified, deterministic subset: spread n over (type, by) buckets, taking evenly spaced items."""
    buckets: dict[tuple, list[dict]] = {}
    for q in questions:
        buckets.setdefault((q["type"], q["by"]), []).append(q)
    keys = sorted(buckets)
    total = sum(len(v) for v in buckets.values())
    quota = {k: max(1, round(n * len(buckets[k]) / total)) for k in keys}
    # fix rounding so the sum is exactly n
    while sum(quota.values()) > n:
        k = max(keys, key=lambda k: quota[k])
        quota[k] -= 1
    while sum(quota.values()) < n:
        k = max(keys, key=lambda k: len(buckets[k]) - quota[k])
        quota[k] += 1
    out = []
    for k in keys:
        b, m = buckets[k], quota[k]
        out += [b[int(i * len(b) / m)] for i in range(m)]
    order = {q["id"]: i for i, q in enumerate(questions)}
    return sorted(out, key=lambda q: order[q["id"]])


def write_configs() -> dict[str, Path]:
    TMP.mkdir(exist_ok=True)
    env = {"DO_NOT_TRACK": "1"}
    cfg = {
        "A": {"mcpServers": {"gleif": {"command": str(PY), "args": [str(HERE / "gleif_api_mcp.py")], "env": env}}},
        "B": {"mcpServers": {"parentcheck": {"command": str(PY), "args": [
            "-m", "parent_check.mcp_server", "--store", str(ROOT / "store" / "gleif.rl")], "env": env}}},
    }
    paths = {}
    for a, c in cfg.items():
        p = TMP / f"arm_{a.lower()}.json"
        p.write_text(json.dumps(c, indent=1))
        paths[a] = p
    return paths


def summarize_events(events: list[dict]) -> dict:
    calls, errors, init_tools = {}, 0, None
    result = None
    for e in events:
        t = e.get("type")
        if t == "system" and e.get("subtype") == "init":
            init_tools = e.get("tools")
        elif t == "assistant":
            for b in e["message"]["content"]:
                if b.get("type") == "tool_use":
                    calls[b["id"]] = b["name"]
        elif t == "user":
            for b in e["message"]["content"] if isinstance(e["message"]["content"], list) else []:
                if b.get("type") == "tool_result" and b.get("is_error"):
                    errors += 1
        elif t == "result":
            result = e
    return {"tool_calls": len(calls), "tool_names": sorted(set(calls.values())), "tool_errors": errors,
            "init_tools": init_tools, "result": result}


def strip(events: list[dict]) -> list[dict]:
    for e in events:
        if e.get("type") == "assistant":
            for b in e["message"]["content"]:
                if b.get("type") == "thinking":
                    b.pop("signature", None)
    return events


def run_one(job: dict, cfgs: dict[str, Path]) -> dict:
    q, model, arm = job["q"], job["model"], job["arm"]
    prompt = build_prompt(q)
    cmd = ["claude", "-p", prompt, "--model", model, "--tools", "",
           "--mcp-config", str(cfgs[arm]), "--strict-mcp-config",
           "--allowedTools", f"mcp__{SERVER[arm]}", "--disallowedTools", *DENY.split(),
           "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
           "--max-budget-usd", str(BUDGET_USD[model]),
           "--output-format", "stream-json", "--verbose"]
    cwd = Path(tempfile.mkdtemp(prefix="agent-eval-"))
    env = os.environ | {"DO_NOT_TRACK": "1"}
    t0 = time.time()
    status, out, err = "ok", "", ""
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = p.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, err = p.communicate()
        status = "timeout"
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    wall = time.time() - t0
    events = []
    for line in out.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    s = summarize_events(events)
    res = s["result"] or {}
    if status != "timeout":
        if not res:
            status = "infra_error"
        elif res.get("subtype") == "error_max_budget_usd":
            status = "budget"
        elif res.get("is_error"):
            status = "infra_error" if res.get("api_error_status") else "error"
    allowed_prefix = f"mcp__{SERVER[arm]}__"
    tools = s["init_tools"] or []
    if tools and not all(t.startswith(allowed_prefix) for t in tools):
        status = "invalid"  # a built-in tool leaked in
    elif not tools and status in ("ok", "budget"):
        status = "infra_error"  # the MCP server did not start (for example disk full): retried on rerun
    text = res.get("result")
    got = parse_answer(text)
    correct, detail = grade(q["type"], q["answer"], got)
    mu = res.get("modelUsage") or {}
    return {
        "qid": q["id"], "model": model, "arm": arm, "status": status,
        "actual_model": sorted(mu), "answer_text": text, "answer": got, "correct": correct, "detail": detail,
        "tool_calls": s["tool_calls"], "tool_names": s["tool_names"], "tool_errors": s["tool_errors"],
        "turns": res.get("num_turns"), "wall_s": round(wall, 1), "api_ms": res.get("duration_api_ms"),
        "cost_usd": res.get("total_cost_usd"), "usage": res.get("usage") or {},
        "init_tools": s["init_tools"], "exit_code": p.returncode, "stderr_tail": err[-500:],
        "expected": q["answer"], "events": strip(events),
    }


HOME = os.path.expanduser("~")
MASK_KEYS = ("session_id", "uuid")


def mask(x):
    """Remove private details from a run record before it is written: the home path becomes `~`, and
    session_id / uuid values become "x". Returns a new structure."""
    if isinstance(x, dict):
        return {k: ("x" if k in MASK_KEYS and isinstance(v, str) else mask(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [mask(v) for v in x]
    if isinstance(x, str):
        return x.replace(HOME, "~")
    return x


def path_for(job: dict) -> Path:
    return RUNS / job["model"] / job["arm"] / f"{job['q']['id']}.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="haiku")
    ap.add_argument("--arms", default="A,B")
    ap.add_argument("--questions", type=Path, default=HERE / "questions.jsonl")
    ap.add_argument("--ids", help="comma-separated question ids")
    ap.add_argument("--subset", type=int, help="stratified subset of this many questions")
    ap.add_argument("--limit", type=int, help="max new runs this invocation")
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    qs = [json.loads(l) for l in a.questions.read_text().splitlines()]
    if a.ids:
        want = set(a.ids.split(","))
        qs = [q for q in qs if q["id"] in want]
    if a.subset:
        qs = subset(qs, a.subset)
    jobs = [{"q": q, "model": m, "arm": arm} for q in qs for m in a.models.split(",") for arm in a.arms.split(",")]
    todo = []
    for j in jobs:
        f = path_for(j)
        if f.exists():
            old = json.loads(f.read_text())
            if old.get("status") != "infra_error" and old.get("init_tools"):
                continue
        todo.append(j)
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(jobs)} jobs, {len(jobs) - len(todo)} done or skipped, {len(todo)} to run", flush=True)
    if a.dry_run:
        for j in todo:
            print(j["model"], j["arm"], j["q"]["id"])
        return
    cfgs = write_configs()
    done = ok = 0
    with ThreadPoolExecutor(max_workers=a.concurrency) as ex:
        futs = {ex.submit(run_one, j, cfgs): j for j in todo}
        for fu in as_completed(futs):
            j = futs[fu]
            try:
                r = fu.result()
            except Exception as e:  # keep going; the job is retried on the next invocation
                print(f"FAIL {j['model']} {j['arm']} {j['q']['id']}: {e}", flush=True)
                continue
            f = path_for(j)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(mask(r), ensure_ascii=False))
            done += 1
            ok += r["correct"]
            print(f"[{done}/{len(todo)}] {r['model']} {r['arm']} {r['qid']} {r['status']} "
                  f"correct={r['correct']} calls={r['tool_calls']} {r['wall_s']}s ${r['cost_usd']}", flush=True)
    print(f"finished {done} runs, {ok} correct")


if __name__ == "__main__":
    main()
