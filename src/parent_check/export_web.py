"""Export a small slice of the store for the in-browser demo (web/).

  python -m parent_check.export_web [--store store/gleif.rl] [--out web]

Writes:
  web/data/slice.json   nodes + edges for the page (loaded into Relate WASM, in memory)
  web/data/parity.json  native verdicts for every child in the slice (checked by tests/web_parity.mjs)
  web/queries/*.cypher  copies of src/parent_check/queries/*.cypher (the page runs these, not a fork)

The slice holds:
  * every child with a non-OK verdict, its whole direct-parent chain, its ultimate parent
  * the ultimate edges of every entity in the slice (BENIGN_GAP needs the tops' ultimate edges)
  * the BRANCH_OF edges of every entity in the slice, plus the head offices and their chains (BRANCH_GAP)
  * a few well-known groups (Tata, Reliance, HSBC, Siemens, Toyota) and their members
  * a few hundred random OK entities
  * the owners named in WHATIF (the page's what-if example)
The slice is closed upward: every entity in it has all of its direct parents in it, so
verdicts computed on the slice equal the verdicts computed on the full store.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from collections import Counter, defaultdict, deque
from pathlib import Path

from . import audit

GROUP_SEARCHES = ["Tata", "Reliance", "HSBC", "Siemens", "Toyota"]
GROUP_MEMBER_CAP = 1500
OK_SAMPLE = 300
SEED = 12
FORD = "549300RL1RRI2KDVNN22"  # branch case: SOCIETE GENERALE (GB branch) -> head office in FR
VERDICTS = ["OK", "OVERSHOOT", "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT", "CYCLE"]
# What-if demo: HSBC PROPERTY (UK) LIMITED, with HSBC INVESTMENT COMPANY LIMITED removed from its chain.
# Cutting that one owner changes the verdict of 81 companies below it (found by scanning the slice).
WHATIF = {"lei": "213800ERO439T4OK4R61", "removed": "213800T2FNIBQHLJ2U02"}
NODE_FIELDS = ["lei", "name", "country", "regStatus", "directException", "ultimateException", "category"]


def load_graph(conn):
    nodes = {}
    for r in conn.execute("MATCH (e:Entity) RETURN e.lei AS lei, e.name AS name, e.country AS country, "
                          "e.regStatus AS regStatus, e.directException AS de, e.ultimateException AS ue, "
                          "e.category AS category"):
        nodes[r["lei"]] = [r["lei"], r["name"] or "", r["country"] or "", r["regStatus"] or "",
                           r["de"] or "", r["ue"] or "", r["category"] or ""]
    up = defaultdict(list)    # child -> direct parents
    down = defaultdict(list)  # parent -> direct children
    for r in conn.execute("MATCH (a:Entity)-[:DIRECT_PARENT]->(b:Entity) RETURN a.lei AS a, b.lei AS b"):
        up[r["a"]].append(r["b"])
        down[r["b"]].append(r["a"])
    ult = defaultdict(list)
    for r in conn.execute("MATCH (a:Entity)-[:ULTIMATE_PARENT]->(b:Entity) RETURN a.lei AS a, b.lei AS b"):
        ult[r["a"]].append(r["b"])
    branch = defaultdict(list)  # branch -> head offices
    for r in conn.execute("MATCH (a:Entity)-[:BRANCH_OF]->(b:Entity) RETURN a.lei AS a, b.lei AS b"):
        branch[r["a"]].append(r["b"])
    return nodes, up, down, ult, branch


def descendants(lei, down, cap=None):
    seen, order, q = {lei}, [], deque([lei])
    while q:
        x = q.popleft()
        for c in down.get(x, ()):
            if c not in seen:
                seen.add(c)
                order.append(c)
                q.append(c)
                if cap and len(order) >= cap:
                    return order
    return order


def ancestors(lei, up):
    seen, q = {lei}, deque([lei])
    while q:
        x = q.popleft()
        for p in up.get(x, ()):
            if p not in seen:
                seen.add(p)
                q.append(p)
    return seen - {lei}


def close(seed, up, ult, branch):
    """Add all ancestors; add ultimate targets and head offices of every member; repeat until stable."""
    keep = set(seed)
    todo = list(keep)
    while todo:
        x = todo.pop()
        for y in [*up.get(x, ()), *ult.get(x, ()), *branch.get(x, ())]:
            if y not in keep:
                keep.add(y)
                todo.append(y)
    return keep


def pick_chips(verdicts, nodes, up, down, ult, prefer=None):
    """One real, readable example per non-OK verdict, preferring large well-named groups."""
    by_v = defaultdict(list)
    for (c, u), v in verdicts.items():
        by_v[v].append((c, u))

    def named(x):
        n = nodes[x][1]
        return bool(n) and n.isascii()

    notes = {
        "LIVE_CONFLICT": "All records are live, but the reported ultimate parent is not on the chain.",
        "BENIGN_GAP": "Chain stops at an owner with no LEI; both sides name the same ultimate parent.",
        "BRANCH_GAP": "Chain stops at a branch; its head office is, or chains up to, the reported ultimate parent.",
        "STALE": "A record on the path has a lapsed or retired registration.",
        "OVERSHOOT": "The chain keeps going above the reported ultimate parent.",
        "CYCLE": "The chain loops back to the entity itself.",
    }
    chips = []
    sizes = {}
    for v in ("LIVE_CONFLICT", "BENIGN_GAP", "BRANCH_GAP", "STALE", "OVERSHOOT", "CYCLE"):
        cands = []
        for c, u in by_v[v]:
            if not (named(c) and named(u)):
                continue
            chain = ancestors(c, up)
            if len(chain) > 6 or any(not named(x) for x in chain):
                continue
            if v not in ("STALE", "CYCLE") and any(nodes[x][3] not in audit.LIVE for x in (c, u, *chain)):
                continue  # keep the example clean: only STALE (and the rare CYCLE) should involve a lapsed record
            if u not in sizes:
                sizes[u] = len(descendants(u, down, cap=2000))
            cands.append((sizes[u], len(chain), c, u))
        cands.sort(key=lambda t: (t[2] not in (prefer or ()), -t[0], t[1], t[2]))
        if cands:
            _, _, c, u = cands[0]
            chips.append({"verdict": v, "lei": c, "label": nodes[c][1], "note": notes[v],
                          "country": nodes[c][2], "ultimate": nodes[u][1]})
    return chips


def export(store: Path, out: Path) -> dict:
    conn = audit.connect(store)
    info = json.loads(store.with_suffix(".json").read_text()) if store.with_suffix(".json").exists() else {}
    nodes, up, down, ult, branch = load_graph(conn)
    verdicts = audit.verdicts(conn)
    cnt = Counter(verdicts.values())
    rng = random.Random(SEED)

    seed = set()
    for (c, u), v in verdicts.items():
        if v != "OK":
            seed.update((c, u))

    groups = []
    for term in GROUP_SEARCHES:
        hits = audit.rows(conn, "search", q=term, limit=60)
        best = None
        for h in hits:
            n = len(descendants(h["lei"], down))
            if best is None or n > best[0]:
                best = (n, h)
        if best and best[0] > 0:
            n, h = best
            members = descendants(h["lei"], down, cap=GROUP_MEMBER_CAP)
            seed.add(h["lei"])
            seed.update(members)
            groups.append({"search": term, "lei": h["lei"], "name": h["name"], "country": h["country"],
                           "members": n, "inSlice": len(members)})

    ok_pool = sorted(k for k, v in verdicts.items() if v == "OK")
    for c, u in rng.sample(ok_pool, OK_SAMPLE):
        seed.update((c, u))

    seed.update(WHATIF.values())
    keep = close(seed, up, ult, branch)
    chips = pick_chips(verdicts, nodes, up, down, ult, prefer={FORD})
    keep.update(c["lei"] for c in chips)
    keep = close(keep, up, ult, branch)

    order = sorted(keep)
    slice_nodes = [nodes[x] for x in order]
    direct = [[c, p] for c in order for p in sorted(up.get(c, ())) if p in keep]
    ultimate = [[c, u] for c in order for u in sorted(ult.get(c, ())) if u in keep]
    branch_edges = [[c, h] for c in order for h in sorted(branch.get(c, ())) if h in keep]
    assert all(p in keep for c in order for p in up.get(c, ())), "slice not closed upward"

    codes = {v: i for i, v in enumerate(VERDICTS)}
    parity = [[c, u, codes[v]] for (c, u), v in sorted(verdicts.items()) if c in keep]
    slice_cnt = Counter(VERDICTS[p[2]] for p in parity)

    publish = (info.get("source", {}).get("publish_date") or "")[:10]
    data = {
        "publishDate": publish,
        "source": "GLEIF Golden Copy, relationship records (CC0)",
        "live": audit.LIVE,
        "fields": NODE_FIELDS,
        "nodes": slice_nodes,
        "direct": direct,
        "ultimate": ultimate,
        "branch": branch_edges,
        "register": {
            "entities": info.get("stats", {}).get("entities", len(nodes)),
            "directEdges": info.get("stats", {}).get("direct"),
            "ultimateEdges": info.get("stats", {}).get("ultimate"),
            "checked": len(verdicts),
            "verdicts": {v: cnt.get(v, 0) for v in VERDICTS},
        },
        "sliceNative": {v: slice_cnt.get(v, 0) for v in VERDICTS},
        "chips": chips,
        "groups": groups,
        "whatIf": WHATIF,
    }
    out_data = out / "data"
    out_data.mkdir(parents=True, exist_ok=True)
    (out_data / "slice.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    (out_data / "parity.json").write_text(json.dumps({"verdicts": VERDICTS, "rows": parity},
                                                     separators=(",", ":")))
    qdir = out / "queries"
    qdir.mkdir(parents=True, exist_ok=True)
    for f in audit.QUERIES.glob("*.cypher"):
        shutil.copyfile(f, qdir / f.name)
    conn.close()
    return {"nodes": len(slice_nodes), "direct": len(direct), "ultimate": len(ultimate), "branch": len(branch_edges),
            "children": len(parity), "slice_verdicts": dict(slice_cnt), "groups": groups, "chips": chips}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=Path, default=audit.DEFAULT_STORE)
    ap.add_argument("--out", type=Path, default=Path("web"))
    a = ap.parse_args()
    print(json.dumps(export(a.store, a.out), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
