"""MCP stdio server over the public GLEIF REST API (arm A of the agent eval).

This is the real-world baseline: https://api.gleif.org/api/v1 is keyless and
returns one record per call (a record, its direct parent, its ultimate parent,
or one page of children). No graph walking, no group counts: an agent has to
make many calls to follow a chain or count a group.

Tools: search_by_name, get_lei_record, get_direct_parent, get_ultimate_parent,
get_direct_children, get_ultimate_children, get_reporting_exception.

Every response is compacted and cached on disk (eval/agent/cache/) so reruns
cost no network calls. Live calls are spaced by a lock file shared across
processes (GLEIF_MIN_INTERVAL seconds, default 0.6) and retried on 429/5xx.

Run: python eval/agent/gleif_api_mcp.py
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://api.gleif.org/api/v1"
USER_AGENT = "parent-check-agent-eval/0.1 (hackathon research; keyless, low rate)"
CACHE_DIR = Path(os.environ.get("GLEIF_CACHE_DIR", Path(__file__).resolve().parent / "cache"))
MIN_INTERVAL = float(os.environ.get("GLEIF_MIN_INTERVAL", "0.6"))
MAX_PAGE_SIZE = 200  # the live API accepts page[size] 1 to 200 (round 1 capped it at 100)
STATS = {"live": 0, "cached": 0}


# ---------------------------------------------------------------- HTTP + cache

def _throttle() -> None:
    """Space live calls across all processes with a lock file holding the last call time."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(CACHE_DIR / ".ratelimit", "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        try:
            last = float(f.read().strip() or 0)
        except ValueError:
            last = 0.0
        wait = last + MIN_INTERVAL - time.time()
        if wait > 0:
            time.sleep(wait)
        f.seek(0)
        f.truncate()
        f.write(str(time.time()))
        f.flush()
        fcntl.flock(f, fcntl.LOCK_UN)


def _cache_path(url: str) -> Path:
    return CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".json")


def _fetch(url: str) -> tuple[int, dict | None]:
    """GET with retries. Returns (status, json). 404 is a normal answer."""
    delay = 2.0
    for attempt in range(6):
        _throttle()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.api+json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, None
            if e.code == 429 or e.code >= 500:
                try:
                    delay = max(delay, float(e.headers.get("Retry-After", 0)))
                except ValueError:
                    pass
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            return e.code, None
        except (urllib.error.URLError, TimeoutError):
            time.sleep(delay)
            delay = min(delay * 2, 60)
    return 599, None


def get(path: str, params: dict | None = None, compact=None) -> tuple[int, object]:
    """Cached GET. `compact(json)` shrinks the body before it is cached."""
    url = f"{BASE}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(sorted(params.items()))
    cp = _cache_path(url)
    if cp.exists():
        STATS["cached"] += 1
        d = json.loads(cp.read_text())
        return d["status"], d["body"]
    status, body = _fetch(url)
    out = compact(body) if (body is not None and compact) else body
    if status in (200, 404):  # never cache transient failures
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = cp.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"url": url, "status": status, "body": out}))
        tmp.replace(cp)
    STATS["live"] += 1
    return status, out


# ---------------------------------------------------------------- compaction

def rec(d: dict | None) -> dict | None:
    """One JSON:API lei-record -> a few fields."""
    if not d:
        return None
    a = d.get("attributes", {})
    e = a.get("entity", {})
    return {
        "lei": a.get("lei") or d.get("id"),
        "name": (e.get("legalName") or {}).get("name"),
        "country": (e.get("legalAddress") or {}).get("country"),
        "city": (e.get("legalAddress") or {}).get("city"),
        "jurisdiction": e.get("jurisdiction"),
        "category": e.get("category"),
        "entity_status": e.get("status"),
        "registration_status": (a.get("registration") or {}).get("status"),
    }


def _slim(r: dict) -> dict:
    return {k: r[k] for k in ("lei", "name", "country", "registration_status")}


def _single(body: dict) -> dict:
    return {"record": rec(body.get("data"))}


def _many(body: dict) -> dict:
    p = (body.get("meta") or {}).get("pagination") or {}
    return {"total": p.get("total"), "page": p.get("currentPage"), "last_page": p.get("lastPage"),
            "records": [_slim(rec(x)) for x in body.get("data", [])]}


def _exception(body: dict) -> dict:
    a = (body.get("data") or {}).get("attributes", {})
    return {"category": a.get("category"), "reason": a.get("reason"), "reference": a.get("reference")}


def _fuzzy(body: dict) -> dict:
    out = []
    for x in body.get("data", []):
        rel = ((x.get("relationships") or {}).get("lei-records") or {}).get("data") or {}
        out.append({"name": x["attributes"].get("value"), "lei": rel.get("id")})
    return {"records": out}


# ---------------------------------------------------------------- operations (plain functions)

def search_by_name(name: str, limit: int = 10, mode: str = "fulltext") -> dict:
    limit = max(1, min(int(limit), 25))
    if mode == "fuzzy":
        s, b = get("fuzzycompletions", {"field": "entity.legalName", "q": name}, _fuzzy)
        b = b or {"records": []}
        return {"mode": "fuzzy", "records": b["records"][:limit],
                "note": "names and LEIs only; call get_lei_record for details"}
    s, b = get("lei-records", {"filter[fulltext]": name, "page[size]": limit}, _many)
    return {"mode": "fulltext", **(b or {"records": []})} if s == 200 else {"error": f"HTTP {s}"}


def get_lei_record(lei: str) -> dict:
    lei = lei.strip().upper()
    s, b = get(f"lei-records/{lei}", None, _single)
    return b if s == 200 else {"lei": lei, "found": False, "http_status": s}


def _parent(lei: str, kind: str) -> dict:
    lei = lei.strip().upper()
    s, b = get(f"lei-records/{lei}/{kind}-parent", None, _single)
    if s == 200:
        return {"child": lei, f"{kind}_parent": b["record"]}
    if s == 404:
        return {"child": lei, f"{kind}_parent": None,
                "note": f"no {kind} parent record; the entity may report a reason instead (get_reporting_exception) "
                        "or may not exist"}
    return {"child": lei, "error": f"HTTP {s}"}


def get_direct_parent(lei: str) -> dict:
    return _parent(lei, "direct")


def get_ultimate_parent(lei: str) -> dict:
    return _parent(lei, "ultimate")


def _children(lei: str, kind: str, page: int, page_size: int) -> dict:
    lei = lei.strip().upper()
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    s, b = get(f"lei-records/{lei}/{kind}-children", {"page[number]": max(1, int(page)), "page[size]": page_size}, _many)
    if s != 200 or b is None:
        return {"parent": lei, "error": f"HTTP {s}"}
    return {"parent": lei, **b}


def get_direct_children(lei: str, page: int = 1, page_size: int = 50) -> dict:
    return _children(lei, "direct", page, page_size)


def get_ultimate_children(lei: str, page: int = 1, page_size: int = 50) -> dict:
    return _children(lei, "ultimate", page, page_size)


def get_reporting_exception(lei: str, kind: str = "direct") -> dict:
    lei = lei.strip().upper()
    kind = "ultimate" if kind.lower().startswith("u") else "direct"
    s, b = get(f"lei-records/{lei}/{kind}-parent-reporting-exception", None, _exception)
    if s == 200:
        return {"lei": lei, "kind": kind, "exception": b}
    if s == 404:
        return {"lei": lei, "kind": kind, "exception": None}
    return {"lei": lei, "error": f"HTTP {s}"}


# ---------------------------------------------------------------- MCP server

def build_server():
    from mcp.server.mcpserver import MCPServer

    mcp = MCPServer("gleif-api")

    @mcp.tool(name="search_by_name")
    def search_by_name_tool(name: str, limit: int = 10, mode: str = "fulltext") -> dict:
        """Search legal entities by name in the public GLEIF API. mode 'fulltext' (default) returns
        records with LEI, name, country and status; mode 'fuzzy' returns names and LEIs only."""
        return search_by_name(name, limit, mode)

    @mcp.tool(name="get_lei_record")
    def get_lei_record_tool(lei: str) -> dict:
        """Get one legal entity record (name, country, status) by its 20-character LEI."""
        return get_lei_record(lei)

    @mcp.tool(name="get_direct_parent")
    def get_direct_parent_tool(lei: str) -> dict:
        """Get the record of the direct (accounting consolidation) parent of an entity. One hop only:
        call again on the parent to go higher."""
        return get_direct_parent(lei)

    @mcp.tool(name="get_ultimate_parent")
    def get_ultimate_parent_tool(lei: str) -> dict:
        """Get the record of the ultimate parent the entity itself reports (a reported field, which may or
        may not be reachable by following direct parents)."""
        return get_ultimate_parent(lei)

    @mcp.tool(name="get_direct_children")
    def get_direct_children_tool(lei: str, page: int = 1, page_size: int = 50) -> dict:
        """One page of entities that report `lei` as their direct parent. Returns total, page and last_page;
        request further pages yourself. page_size max 200."""
        return get_direct_children(lei, page, page_size)

    @mcp.tool(name="get_ultimate_children")
    def get_ultimate_children_tool(lei: str, page: int = 1, page_size: int = 50) -> dict:
        """One page of entities that report `lei` as their ultimate parent. Returns total, page and
        last_page; request further pages yourself. page_size max 200."""
        return get_ultimate_children(lei, page, page_size)

    @mcp.tool(name="get_reporting_exception")
    def get_reporting_exception_tool(lei: str, kind: str = "direct") -> dict:
        """The reason an entity gives for not reporting a parent (for example NO_LEI, NATURAL_PERSONS,
        NON_PUBLIC). kind is 'direct' or 'ultimate'. exception is null when none is on file."""
        return get_reporting_exception(lei, kind)

    return mcp


if __name__ == "__main__":
    build_server().run()
