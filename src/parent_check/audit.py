"""Cypher side of Parent Check: every answer comes from a query in queries/*.cypher."""

from __future__ import annotations

import os
from collections import Counter
from functools import cache
from pathlib import Path

import relate

QUERIES = Path(__file__).parent / "queries"
DEFAULT_STORE = Path(os.environ.get("PARENT_CHECK_STORE", "store/gleif.rl"))
LIVE = ["ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL", ""]
FLAGGED = ("BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT")


@cache
def query(name: str) -> str:
    return (QUERIES / f"{name}.cypher").read_text()


def connect(store: Path | str = DEFAULT_STORE, read_only: bool = True):
    return relate.connect(str(store), read_only=read_only)


SCRATCH_PREFIX = "parent-check-scratch-"


def _sweep_stale_copies() -> None:
    """Delete scratch copies left by processes that no longer exist (pid in the dir name)."""
    import shutil
    import tempfile

    for d in Path(tempfile.gettempdir()).glob(f"{SCRATCH_PREFIX}*"):
        try:
            pid = int(d.name[len(SCRATCH_PREFIX):].split("-", 1)[0])
            os.kill(pid, 0)
        except ProcessLookupError:
            shutil.rmtree(d, ignore_errors=True)
        except (ValueError, PermissionError, OSError):
            continue


def scratch_copy(store: Path | str = DEFAULT_STORE) -> Path:
    """A private writable copy of the store (via `relate clone`) in a temp dir.

    Opening a .rl read-write rewrites its bytes even if every transaction is rolled
    back, so anything that writes (what-if) works on a copy and the committed store
    stays byte-identical.
    """
    import atexit
    import shutil
    import signal
    import subprocess
    import tempfile

    _sweep_stale_copies()
    d = Path(tempfile.mkdtemp(prefix=f"{SCRATCH_PREFIX}{os.getpid()}-"))
    atexit.register(shutil.rmtree, d, True)

    # MCP clients usually stop a stdio server with SIGTERM/SIGHUP. A normal exit can
    # hang on the worker thread, so delete the copy here and leave at once.
    # SIGKILL is covered by the sweep on the next start.
    def _bye(*_):
        shutil.rmtree(d, ignore_errors=True)
        os._exit(0)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sig) in (signal.SIG_DFL, None):
            signal.signal(sig, _bye)
    dest = d / "scratch.rl"
    env = os.environ | {"DO_NOT_TRACK": "1"}
    subprocess.run(["relate", "clone", str(store), str(dest)], check=True, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return dest


def rows(conn, name: str, **params) -> list[dict]:
    cur = conn.execute(query(name), params)
    return [dict(r) for r in cur]


def verdicts(conn, leis: list[str] | None = None) -> dict[tuple[str, str], str]:
    return {(r["child"], r["ultimate"]): r["verdict"]
            for r in rows(conn, "verdicts", live=LIVE, leis=leis)}


def summary(conn) -> dict:
    v = verdicts(conn)
    cnt = Counter(v.values())
    return {"checked": len(v), "flagged": sum(cnt[k] for k in FLAGGED), **dict(cnt)}


def explain(r: dict) -> tuple[str, str]:
    """Verdict + one-line reason for a check.cypher row. Mirrors verdicts.cypher."""
    e, u, tops, chain_paths = r["entity"], r["ultimate"], r["tops"], r["paths"]
    if u is None:
        return "NO_ULTIMATE", "No ultimate parent reported" + (
            f" (exception: {e['ultimateException']})" if e.get("ultimateException") else "")
    if r["cycle"]:
        return "CYCLE", "The direct-parent chain loops back to this entity"
    if not r["hasDirect"]:
        return "NO_DIRECT", "No direct parent reported" + (
            f" (exception: {e['directException']})" if e.get("directException") else "")
    if r["ultimateOnChain"]:
        top_leis = {t["lei"] for t in tops}
        if u["lei"] in top_leis:
            return "OK", "The direct-parent chain ends at the reported ultimate parent"
        return "OVERSHOOT", "The chain passes the reported ultimate parent and keeps going up"
    for t in tops:
        if t.get("directException") and u["lei"] in (t.get("ultimate") or []):
            return "BENIGN_GAP", (f"Chain stops at {t['name'] or t['lei']}, which reports no direct parent "
                                  f"({t['directException']}) but names the same ultimate parent")
    for t in tops:
        for h in t.get("branchOf") or []:
            if h.get("reachesUltimate"):
                return "BRANCH_GAP", (f"Chain stops at {t['name'] or t['lei']}, an international branch of "
                                      f"{h['name'] or h['lei']} ({h.get('country') or '?'}), which "
                                      + ("is the reported ultimate parent" if h["lei"] == u["lei"]
                                         else "itself chains up to the reported ultimate parent"))
    stale = [x for x in [e, u] + [n for p in chain_paths for n in p] + tops
             if (x.get("regStatus") or "") not in LIVE]
    if stale:
        s = stale[0]
        return "STALE", f"{s.get('name') or s['lei']} has registration status {s['regStatus']}"
    why = ("All records are live, yet the reported ultimate parent is not on the "
           "direct-parent chain and no exception explains it")
    hints = []
    for t in tops:
        if t.get("directException"):
            hints.append(f"the chain stops at {t['name'] or t['lei']}, which reports {t['directException']} "
                         "for its own parent but does not name the same ultimate parent")
        if t.get("category") == "BRANCH" and not t.get("branchOf"):
            hints.append(f"{t['name'] or t['lei']} is registered as a branch but reports no head office")
    return "LIVE_CONFLICT", why + (f" ({'; '.join(hints)})" if hints else "")
