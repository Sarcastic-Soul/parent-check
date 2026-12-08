"""Generate the agent-eval question set from store/gleif.rl.

Four question types, each asked by LEI and by company name:
  chain_top    top of the direct-parent chain of X (2 to 6 hops) and the hop count
  reaches      does X's direct chain pass through the ultimate parent X itself reports? plus the top of the chain
  group_count  how many entities have a direct-parent chain that reaches group head G (5 to 300)
  whatif       if parent P were removed: how many entities sit below it, and how many lose their only direct parent

How answers are made:
  1. Candidates come from a pure-Python walk of the same CSVs the store was built from (reference.py loader).
  2. Every chosen question is recomputed with the Cypher files in src/parent_check/queries
     (check, group, descendants, verdicts) and, for what-if, with whatif.remove_parent on a scratch copy.
     A question whose Cypher answer differs from the Python answer is dropped.
  3. Unless --no-api, each question is replayed against the live GLEIF REST API (through the cached tool in
     gleif_api_mcp.py). Questions where the live API disagrees with the store are dropped and written to
     drift.json. This keeps the baseline arm fair: it can in principle find the right answer.

Deterministic: fixed seed, sorted pools. Usage:
  .venv/bin/python eval/agent/questions.py [--seed N] [--no-api] [--out eval/agent/questions.jsonl]
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

SEED = 20261208
TYPES = ("chain_top", "reaches", "group_count", "whatif")
# questions wanted per (type, by). 72 in total.
QUOTA = {
    ("chain_top", "lei"): 10, ("chain_top", "name"): 8,
    ("reaches", "lei"): 14, ("reaches", "name"): 8,
    ("group_count", "lei"): 10, ("group_count", "name"): 6,
    ("whatif", "lei"): 10, ("whatif", "name"): 6,
}
OVERSAMPLE = 1.6
LIVE = {"ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL", ""}


# ------------------------------------------------------------------ pure graph code

@dataclass
class Graph:
    ent: dict[str, dict]          # lei -> {name, country, regStatus, ...}
    D: dict[str, str]             # child -> its one direct parent
    U: dict[str, str]             # child -> its reported ultimate parent
    K: dict[str, set[str]]        # parent -> direct children

    @classmethod
    def from_maps(cls, ent, D, U):
        d1 = {c: sorted(p)[0] for c, p in D.items() if p}
        u1 = {c: sorted(p)[0] for c, p in U.items() if p}
        K: dict[str, set[str]] = defaultdict(set)
        for c, p in d1.items():
            K[p].add(c)
        return cls(ent, d1, u1, dict(K))


def chain_of(g: Graph, lei: str) -> tuple[list[str], bool]:
    """Ancestors of lei in order, and whether the chain loops."""
    out, seen, cur = [], {lei}, lei
    while cur in g.D:
        cur = g.D[cur]
        if cur in seen:
            return out, True
        seen.add(cur)
        out.append(cur)
    return out, False


def below(g: Graph, p: str) -> set[str]:
    """Every entity whose direct-parent chain passes through p (p excluded)."""
    seen, q = set(), deque([p])
    while q:
        for c in g.K.get(q.popleft(), ()):
            if c not in seen and c != p:
                seen.add(c)
                q.append(c)
    return seen


def verdict_reaches(g: Graph, lei: str) -> bool | None:
    ch, cyc = chain_of(g, lei)
    u = g.U.get(lei)
    if cyc or u is None or not ch:
        return None
    return u in ch


def name_counts(g: Graph) -> Counter:
    return Counter((v.get("name") or "").strip().lower() for v in g.ent.values())


def usable_name(g: Graph, lei: str, counts: Counter) -> bool:
    n = (g.ent.get(lei, {}).get("name") or "").strip()
    return bool(n) and counts[n.lower()] == 1 and '"' not in n and "\\" not in n


def _round_robin(buckets: dict, rng: random.Random, n: int) -> list:
    """Take n items cycling through sorted bucket keys; each bucket is shuffled deterministically."""
    keys = sorted(buckets)
    pools = {k: rng.sample(sorted(buckets[k]), len(buckets[k])) for k in keys}
    out = []
    while len(out) < n and any(pools.values()):
        for k in keys:
            if pools[k] and len(out) < n:
                out.append(pools[k].pop())
    return out


def candidates(g: Graph, seed: int = SEED, scale: float = OVERSAMPLE) -> dict[tuple[str, str], list[dict]]:
    """Ordered candidate lists per (type, by). Pure and deterministic for a given graph and seed."""
    rng = random.Random(seed)
    counts = name_counts(g)
    live = lambda x: g.ent.get(x, {}).get("regStatus", "") in LIVE  # noqa: E731
    want = {k: max(1, round(v * scale)) for k, v in QUOTA.items()}
    res: dict[tuple[str, str], list[dict]] = {}

    # --- chain_top and reaches pools, per entity
    by_hops: dict[int, list[str]] = defaultdict(list)
    yes: dict[int, list[str]] = defaultdict(list)
    no: dict[str, list[str]] = defaultdict(list)
    for c in sorted(g.D):
        ch, cyc = chain_of(g, c)
        if cyc or not (2 <= len(ch) <= 6) or g.ent.get(c, {}).get("regStatus") != "ISSUED":
            continue
        by_hops[len(ch)].append(c)
        r = verdict_reaches(g, c)
        if r is True and ch[-1] == g.U[c]:
            yes[len(ch)].append(c)
        elif r is False:
            # why it does not reach: coarse reason so the "no" set is mixed
            top = ch[-1]
            if g.ent.get(top, {}).get("directException"):
                no["BENIGN_GAP"].append(c)
            elif not all(live(x) for x in [c, g.U[c], *ch]):
                no["STALE"].append(c)
            else:
                no["LIVE_CONFLICT"].append(c)
    # LIVE_CONFLICT chains may be short: allow 1 hop for the "no" side
    for c in sorted(g.D):
        ch, cyc = chain_of(g, c)
        if cyc or len(ch) != 1 or g.ent.get(c, {}).get("regStatus") != "ISSUED":
            continue
        if verdict_reaches(g, c) is False and live(g.U[c]) and live(ch[0]) \
                and not g.ent.get(ch[0], {}).get("directException"):
            no["LIVE_CONFLICT"].append(c)

    def as_chain(c):
        ch, _ = chain_of(g, c)
        return {"lei": c, "top": ch[-1], "hops": len(ch)}

    for by in ("lei", "name"):
        n = want[("chain_top", by)]
        pool = {h: [c for c in v if by == "lei" or usable_name(g, c, counts)] for h, v in by_hops.items()}
        res[("chain_top", by)] = [as_chain(c) for c in _round_robin(pool, rng, n)]
        n = want[("reaches", by)]
        half = n // 2
        ypool = {h: [c for c in v if by == "lei" or usable_name(g, c, counts)] for h, v in yes.items()}
        npool = {k: [c for c in v if by == "lei" or usable_name(g, c, counts)] for k, v in no.items()}
        ys = _round_robin(ypool, rng, half)
        ns = _round_robin(npool, rng, n - half)
        items = [{**as_chain(c), "reaches": True} for c in ys] + [{**as_chain(c), "reaches": False} for c in ns]
        for it in items:
            it["ultimate"] = g.U[it["lei"]]
        res[("reaches", by)] = items

    # --- subtree roots for group_count / whatif
    heads: dict[int, list[str]] = defaultdict(list)
    mids: dict[int, list[str]] = defaultdict(list)
    for p in sorted(g.K):
        if g.ent.get(p, {}).get("regStatus") != "ISSUED":
            continue
        sub = below(g, p)
        if p in sub:
            continue
        sz = len(sub)
        bucket = 0 if sz <= 15 else 1 if sz <= 50 else 2 if sz <= 150 else 3
        if 5 <= sz <= 300 and p not in g.D:
            heads[bucket].append(p)
        if 5 <= sz <= 200 and p in g.D:
            mids[min(bucket, 2)].append(p)

    def root_item(p):
        return {"lei": p, "below": len(below(g, p)), "direct_kids": len(g.K[p]),
                "orphaned": len(g.K[p])}  # one direct parent per entity: every direct kid is orphaned

    for by in ("lei", "name"):
        n = want[("group_count", by)]
        pool = {k: [p for p in v if by == "lei" or usable_name(g, p, counts)] for k, v in heads.items()}
        res[("group_count", by)] = [root_item(p) for p in _round_robin(pool, rng, n)]
        n = want[("whatif", by)]
        hp = {k: [p for p in v if by == "lei" or usable_name(g, p, counts)] for k, v in heads.items()}
        mp = {k: [p for p in v if by == "lei" or usable_name(g, p, counts)] for k, v in mids.items()}
        taken = {x["lei"] for x in res[("group_count", by)]}
        hp = {k: [p for p in v if p not in taken] for k, v in hp.items()}
        items = [root_item(p) for p in _round_robin(mp, rng, (n + 1) // 2)] + \
                [root_item(p) for p in _round_robin(hp, rng, n - (n + 1) // 2)]
        for it in items:
            it["is_head"] = it["lei"] not in g.D
        res[("whatif", by)] = items
    return res


# ------------------------------------------------------------------ rendering

SCHEMAS = {
    "chain_top": '{"top_lei": "<20-character LEI>", "hops": <integer>}',
    "reaches": '{"reaches_ultimate": <true or false>, "top_lei": "<20-character LEI>"}',
    "group_count": '{"count": <integer>}',
    "whatif": '{"below": <integer>, "orphaned": <integer>}',
}


def ref(g: Graph, lei: str, by: str) -> str:
    if by == "lei":
        return f"the legal entity with LEI {lei}"
    e = g.ent[lei]
    return f'the legal entity named "{e["name"].strip()}" (legal address country {e.get("country") or "unknown"})'


def render(g: Graph, typ: str, by: str, lei: str) -> str:
    x = ref(g, lei, by)
    if typ == "chain_top":
        return (f"Start from {x}. Follow its direct-parent links upward: its direct parent, then that parent's "
                "direct parent, and so on, until you reach an entity that has no direct parent. Give the LEI of that "
                "top entity and the number of direct-parent links you followed to get there.")
    if typ == "reaches":
        return (f"Take {x}. It reports an ultimate parent. Follow its direct-parent links upward until you reach "
                "an entity with no direct parent. Does that chain pass through the entity that it reports as its "
                "ultimate parent (answer true if the reported ultimate parent is anywhere on the chain, false if not)? "
                "Also give the LEI of the top entity of the chain.")
    if typ == "group_count":
        return (f"Consider {x} as the head of a group. Count the entities whose direct-parent chain reaches it "
                "(every entity below it, at any depth, not counting the head itself). Count only the "
                "direct-parent relationship, not the reported ultimate-parent field.")
    if typ == "whatif":
        return (f"Suppose {x} is removed from the register (sold or struck off). (1) How many entities sit below "
                "it, meaning their direct-parent chain passes through it? (2) Of those, how many would be left "
                "with no direct parent at all, because it was their only direct parent?")
    raise ValueError(typ)


def answer_for(typ: str, item: dict) -> dict:
    if typ == "chain_top":
        return {"top_lei": item["top"], "hops": item["hops"]}
    if typ == "reaches":
        return {"reaches_ultimate": item["reaches"], "top_lei": item["top"]}
    if typ == "group_count":
        return {"count": item["below"]}
    return {"below": item["below"], "orphaned": item["orphaned"]}


def qid(typ: str, by: str, i: int) -> str:
    return f"{typ}-{by}-{i:02d}"


# ------------------------------------------------------------------ checks against Cypher, reference, live API

def cypher_check(conn, scratch_conn, typ: str, item: dict) -> str | None:
    """Recompute with the shared Cypher files. Returns an error string or None."""
    from parent_check import audit, whatif
    lei = item["lei"]
    if typ in ("chain_top", "reaches"):
        r = audit.rows(conn, "check", lei=lei)[0]
        tops = {t["lei"] for t in r["tops"]}
        if tops != {item["top"]}:
            return f"tops {tops} != {item['top']}"
        if typ == "chain_top" and r["paths"] and len(r["paths"][0]) - 1 != item["hops"]:
            return f"hops {len(r['paths'][0]) - 1} != {item['hops']}"
        if typ == "reaches":
            v = {(x["child"], x["ultimate"]): x["verdict"] for x in audit.rows(conn, "verdicts", live=audit.LIVE, leis=[lei])}
            vv = v.get((lei, item["ultimate"]))
            if (vv in ("OK", "OVERSHOOT")) != item["reaches"]:
                return f"verdict {vv}"
    else:
        g = audit.rows(conn, "group", lei=lei)[0]
        if typ == "group_count" and g["chainCount"] != item["below"]:
            return f"chainCount {g['chainCount']} != {item['below']}"
        d = audit.rows(conn, "descendants", lei=lei)[0]["leis"]
        if len(d) != item["below"]:
            return f"descendants {len(d)} != {item['below']}"
        if typ == "whatif":
            w = whatif.remove_parent_conn(scratch_conn, lei)
            if (w["entities_below"], w["lose_direct_parent"]) != (item["below"], item["orphaned"]):
                return f"whatif {w['entities_below']},{w['lose_direct_parent']}"
    return None


def api_check(typ: str, item: dict) -> str | None:
    """Replay on the live GLEIF API (cached). Returns a drift description or None."""
    import gleif_api_mcp as api
    lei = item["lei"]
    if typ in ("chain_top", "reaches"):
        cur, hops, seen = lei, 0, {lei}
        while True:
            p = api.get_direct_parent(cur).get("direct_parent")
            if not p:
                break
            cur = p["lei"]
            hops += 1
            if cur in seen or hops > 12:
                return "api chain loops"
            seen.add(cur)
        if cur != item["top"] or hops != item["hops"]:
            return f"api chain top {cur} hops {hops} vs {item['top']} hops {item['hops']}"
        if typ == "reaches":
            u = (api.get_ultimate_parent(lei).get("ultimate_parent") or {}).get("lei")
            if u != item["ultimate"]:
                return f"api ultimate {u} vs {item['ultimate']}"
        return None
    seen, q = set(), deque([lei])
    kids_of_root = None
    while q:
        cur = q.popleft()
        page = 1
        while True:
            r = api.get_direct_children(cur, page, 100)
            if "error" in r:
                return f"api error {r['error']}"
            for x in r["records"]:
                if x["lei"] not in seen and x["lei"] != lei:
                    seen.add(x["lei"])
                    q.append(x["lei"])
            if cur == lei:
                kids_of_root = r["total"]
            if page >= (r["last_page"] or 1):
                break
            page += 1
    if len(seen) != item["below"]:
        return f"api below {len(seen)} vs {item['below']}"
    if typ == "whatif" and kids_of_root != item["orphaned"]:
        return f"api direct kids {kids_of_root} vs {item['orphaned']}"
    return None


# ------------------------------------------------------------------ main

def load_graph() -> Graph:
    from parent_check import reference
    csv_dir = sorted((ROOT / "data" / "csv").iterdir())[-1]
    ent, D, U = reference.load(csv_dir)
    return Graph.from_maps(ent, D, U)


def build(seed: int, use_api: bool, out: Path) -> list[dict]:
    from parent_check import audit
    g = load_graph()
    cands = candidates(g, seed)
    conn = audit.connect(ROOT / "store" / "gleif.rl", read_only=True)
    scratch = audit.connect(audit.scratch_copy(ROOT / "store" / "gleif.rl"), read_only=False)
    questions, drift = [], []
    for typ in TYPES:
        for by in ("lei", "name"):
            n = QUOTA[(typ, by)]
            kept: list[dict] = []
            # keep the "reaches" yes/no balance: quota per side
            for it in cands[(typ, by)]:
                if typ == "reaches":
                    side = sum(1 for k in kept if k["reaches"] == it["reaches"])
                    if side >= (n // 2 if it["reaches"] else n - n // 2):
                        continue
                if len(kept) >= n:
                    break
                err = cypher_check(conn, scratch, typ, it)
                if err:
                    drift.append({"type": typ, "by": by, "lei": it["lei"], "where": "cypher", "why": err})
                    continue
                if use_api:
                    err = api_check(typ, it)
                    if err:
                        drift.append({"type": typ, "by": by, "lei": it["lei"], "where": "api", "why": err})
                        continue
                kept.append(it)
                print(f"ok {typ} {by} {it['lei']}", file=sys.stderr, flush=True)
            for i, it in enumerate(kept, 1):
                e = g.ent[it["lei"]]
                questions.append({
                    "id": qid(typ, by, i), "type": typ, "by": by,
                    "question": render(g, typ, by, it["lei"]),
                    "schema": SCHEMAS[typ],
                    "answer": answer_for(typ, it),
                    "meta": {k: v for k, v in it.items() if k not in ("below", "orphaned", "top", "reaches")}
                            | {"name": e["name"], "country": e.get("country"), "api_checked": use_api},
                })
    out.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions))
    (out.parent / "drift.json").write_text(json.dumps(
        {"seed": seed, "api_checked": use_api, "dropped": drift,
         "dropped_by_where": dict(Counter(d["where"] for d in drift))}, indent=1))
    print(f"wrote {len(questions)} questions, dropped {len(drift)} candidates", file=sys.stderr)
    return questions


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--no-api", action="store_true")
    ap.add_argument("--out", type=Path, default=HERE / "questions.jsonl")
    a = ap.parse_args()
    build(a.seed, not a.no_api, a.out)


if __name__ == "__main__":
    main()
