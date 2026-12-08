"""Cypher side of Parent Check: every answer comes from a query in queries/*.cypher."""

from __future__ import annotations

import os
import re
import sys
import shutil
import threading
import unicodedata
from collections import Counter
from functools import cache
from pathlib import Path

import relate

QUERIES = Path(__file__).parent / "queries"
REPO_ROOT = Path(__file__).resolve().parents[2]


class PCError(Exception):
    """A problem the user can fix (missing store, bad input). CLI and MCP print it as one line."""


def _default_store() -> Path:
    env = os.environ.get("PARENT_CHECK_STORE")
    if env:
        return Path(env)
    rel = Path("store/gleif.rl")
    return rel if rel.exists() else REPO_ROOT / rel


DEFAULT_STORE = _default_store()
LIVE = ["ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL", ""]
FLAGGED = ("BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT")


@cache
def query(name: str) -> str:
    return (QUERIES / f"{name}.cypher").read_text()


def connect(store: Path | str = DEFAULT_STORE, read_only: bool = True):
    if not Path(store).exists():
        raise PCError(f"store not found: {store} (set PARENT_CHECK_STORE or pass --store)")
    return relate.connect(str(store), read_only=read_only)


def relate_cli() -> str:
    """Path of the `relate` CLI: on PATH, else ~/.local/bin/relate."""
    found = shutil.which("relate")
    if found:
        return found
    home = Path.home() / ".local" / "bin" / "relate"
    if home.exists():
        return str(home)
    raise PCError("`relate` CLI not found on PATH or in ~/.local/bin (needed to copy the store)")


SCRATCH_PREFIX = "parent-check-scratch-"


def _sweep_stale_copies() -> None:
    """Delete scratch copies left by processes that no longer exist (pid in the dir name)."""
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
    import signal
    import subprocess
    import tempfile

    if not Path(store).exists():
        raise PCError(f"store not found: {store} (set PARENT_CHECK_STORE or pass --store)")
    exe = relate_cli()
    _sweep_stale_copies()
    d = Path(tempfile.mkdtemp(prefix=f"{SCRATCH_PREFIX}{os.getpid()}-"))
    atexit.register(shutil.rmtree, d, True)

    # MCP clients usually stop a stdio server with SIGTERM/SIGHUP. A normal exit can
    # hang on the worker thread, so delete the copy here and leave at once.
    # SIGKILL is covered by the sweep on the next start.
    clone: list[subprocess.Popen] = []

    def _bye(*_):
        for c in clone:  # a clone still running would re-create files after the delete
            c.kill()
            c.wait()
        shutil.rmtree(d, ignore_errors=True)
        os._exit(0)

    if threading.current_thread() is threading.main_thread():  # signal.signal works only there
        for sig in (signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(sig) in (signal.SIG_DFL, None):
                signal.signal(sig, _bye)
    dest = d / "scratch.rl"
    part = d / "partial" / "scratch.rl"  # clone here, then rename: scratch.rl only ever appears complete
    env = os.environ | {"DO_NOT_TRACK": "1"}
    proc = subprocess.Popen([exe, "clone", str(store), str(part)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    clone.append(proc)
    _, err = proc.communicate()
    clone.clear()
    if proc.returncode != 0 and _format_mismatch(err):
        # An older `relate` CLI cannot read a store written by a newer relate-db.
        print(f"note: this `relate` CLI cannot read {store} (CLI and Python package versions "
              f"differ); using a plain copy", file=sys.stderr)
        shutil.rmtree(part.parent, ignore_errors=True)
        shutil.copyfile(store, dest)
        return dest
    if proc.returncode != 0:
        shutil.rmtree(d, ignore_errors=True)
        detail = (err.strip().splitlines() or ["unknown error"])[0]
        raise PCError(f"relate clone failed for {store}: {detail}")
    os.replace(part, dest)
    shutil.rmtree(part.parent, ignore_errors=True)
    if not _opens(dest):
        # A newer `relate` CLI can write a file format the installed Python package cannot
        # read yet. The committed store is in a format it reads, so a plain byte copy works.
        print(f"note: the `relate clone` copy uses a file format this relate-db cannot read "
              f"(CLI and Python package versions differ); using a plain copy of {store}", file=sys.stderr)
        shutil.copyfile(store, dest)
    return dest


def _format_mismatch(err: str) -> bool:
    return "unsupported snapshot version" in (err or "").lower()


def _opens(path: Path) -> bool:
    try:
        relate.connect(str(path), read_only=True).close()
        return True
    except Exception as e:  # noqa: BLE001
        return not _format_mismatch(str(e))  # only a format mismatch triggers the fallback


MAX_LIMIT = 1000
_LUCENE_JUNK = re.compile(r"[^\w]+", re.UNICODE)
_OPERATORS = {"AND", "OR", "NOT"}


def clamp_limit(limit, default: int = 10) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, MAX_LIMIT))


def sanitize_query(text: str) -> list[str]:
    """User text -> safe fulltext tokens. Lucene special characters become spaces and
    bare AND/OR/NOT are dropped. Raises PCError when nothing searchable is left."""
    tokens = [t for t in _LUCENE_JUNK.sub(" ", text or "").split() if t not in _OPERATORS]
    if not tokens:
        raise PCError("empty search: type part of a company name")
    return tokens


SEARCH_POOL = 500  # fulltext hits ranked by search.cypher before the list is cut to `limit`


def _fold(text: str) -> str:
    """Lower case, accents removed: the same folding the name index uses."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def edit_distance(a: str, b: str) -> int:
    """Edits to turn a into b: insert, delete, replace, or swap two neighbours (each counts 1)."""
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def max_edits(word: str) -> int:
    """Typos allowed in a query word: none up to 3 letters, 1 for 4 to 7 letters, 2 for 8 or more."""
    return 0 if len(word) <= 3 else 1 if len(word) <= 7 else 2


def fuzzy_closeness(tokens: list[str], name: str) -> tuple[int, int] | None:
    """Fuzzy-hit rule. A hit stays only if at least one query word is within its allowed typos
    of some word in the name. Returns (letters in the query words that matched, total edits), or
    None to drop it. Longer matched words count more: they are the more telling part of a name."""
    words = _fold(_LUCENE_JUNK.sub(" ", name or "")).split()
    letters = edits = 0
    for t in map(_fold, tokens):
        best = min((edit_distance(t, w) for w in words), default=99)
        if best <= max_edits(t):
            letters += len(t)
            edits += best
    return (letters, edits) if letters else None


def search_ex(conn, text: str, limit=10) -> tuple[list[dict], bool]:
    """Fulltext name search with safe input, ranked by search.cypher (name equals the query, then
    group heads, then text score). If nothing matches, retry each word as a fuzzy term
    (`wind~`) so one typo does not return an empty list. A fuzzy hit is kept only if one of the
    query words is within a few typos of a word in its name (see fuzzy_closeness). Order: more
    matched letters, fewer typos, bigger group, then the search.cypher order. Returns (hits, fuzzy_used)."""
    tokens = sanitize_query(text)
    n = clamp_limit(limit)
    pool = max(SEARCH_POOL, n)
    plain = " ".join(t.lower() for t in tokens)
    hits = rows(conn, "search", q=" ".join(tokens), text=plain, pool=pool, limit=n)
    if hits:
        return hits, False
    fuzzy = rows(conn, "search", q=" ".join(f"{t}~" if len(t) >= 3 else t for t in tokens), text=plain,
                 pool=pool, limit=pool)
    close = [(c, h) for h in fuzzy if (c := fuzzy_closeness(tokens, h["name"]))]
    close.sort(key=lambda x: (-x[0][0], x[0][1], -(x[1].get("members") or 0)))  # stable
    return [h for _, h in close][:n], True


def search(conn, text: str, limit=10) -> list[dict]:
    return search_ex(conn, text, limit)[0]


def entity_exists(conn, lei: str) -> bool:
    return bool(list(conn.execute("MATCH (e:Entity {lei: $lei}) RETURN 1 LIMIT 1", {"lei": lei})))


def connect_path(conn, a: str, b: str) -> dict:
    """Shortest ownership link between two LEIs (connect.cypher) plus their common owner.

    The common owner is the one entity on the path that every link points into (the
    top of the path). A path that zigzags has several peaks and no common owner."""
    a, b = a.upper(), b.upper()
    for x in (a, b):
        if not entity_exists(conn, x):
            raise PCError(f"{x} is not in the ownership graph")
    if a == b:
        raise PCError("pick two different entities")
    res = rows(conn, "connect", a=a, b=b)
    if not res:
        return {"a": a, "b": b, "connected": False, "path": [], "common_owner": None,
                "reason": "No chain of direct-parent or branch links joins these two entities"}
    r = res[0]
    nodes, froms, types = r["nodes"], r["froms"], r["types"]
    steps = []
    into = [0] * len(nodes)
    for i, (t, f) in enumerate(zip(types, froms)):
        child, owner = (i, i + 1) if nodes[i]["lei"] == f else (i + 1, i)
        into[owner] += 1
        steps.append({"from": nodes[child], "link": t, "to": nodes[owner]})
    peaks = [i for i in range(len(nodes))
             if into[i] == (1 if i in (0, len(nodes) - 1) else 2)]
    owner = nodes[peaks[0]] if len(peaks) == 1 else None
    return {"a": a, "b": b, "connected": True, "hops": len(steps), "path": nodes, "steps": steps,
            "common_owner": owner}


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
    # every chain member counts, not only those on the shortest path to a top (diamonds)
    members = r.get("chainNodes") or [n for p in chain_paths for n in p]
    stale = [x for x in [e, u] + members + tops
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
