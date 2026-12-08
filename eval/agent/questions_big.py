"""Round 2 questions: large groups (150 to 1,500 entities on the direct-parent chain of one head).

Round 1 (questions.py) asked about groups of 5 to 300 entities. Round 2 asks the same kind of question
about the biggest groups in the store, where the live API needs hundreds of calls. Three types:

  big_group       how many entities have a direct-parent chain that reaches head G (count only)
  big_group_diff  how many entities name G as their reported ultimate parent but are NOT on its chain
  big_group_ev    the count AND 3 example LEIs; each example must really be on the chain ("show your evidence")

Fairness: both arms can in principle answer. The API serves the same data through
/lei-records/{lei}/direct-children and /ultimate-children (page[size] up to 200). The count needs a walk down the
tree, one call per parent that has children. The diff needs that walk plus the ultimate-children list.

Heads are chosen by rule, not by what makes arm A look bad: no direct parent of its own, registration ISSUED,
a name that is unique in the store (so name questions are unambiguous), 150 to 1,500 entities on its chain.
HEADS below lists the picks, spread over banks, insurers and industrials and over LEI and name questions.

How answers are made (same discipline as round 1):
  1. Python walk of the CSVs (reference.py loader): below(), and the reported-ultimate-parent set.
  2. Cypher (`group.cypher`, `descendants.cypher`) on the read-only store. A mismatch drops the question.
  3. Unless --no-api: replay on the live GLEIF API (cached). A mismatch drops the question into drift_big.json.

Usage:
  .venv/bin/python eval/agent/questions_big.py [--no-api] [--out eval/agent/questions_big.jsonl]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import questions as Q  # noqa: E402

BIG_TYPES = ("big_group", "big_group_diff", "big_group_ev")
LOW, HIGH = 150, 1500
PAGE = 200  # the live API maximum page[size]

# (type, by, head LEI, who). Picked by rule (see module docstring), not by what the API arm finds hard.
HEADS = [
    ("big_group", "lei", "IGJSJL3JD5P30I6NJZ34", "Morgan Stanley"),
    ("big_group", "lei", "MLU0ZO3ML4LN2LL2TL39", "HSBC Holdings"),
    ("big_group", "lei", "784F5XWPLTWKTBV3E584", "Goldman Sachs Group"),
    ("big_group", "lei", "7LTWFZYICNSX8D621K86", "Deutsche Bank"),
    ("big_group", "name", "529900K9B0N5BT694847", "Allianz"),
    ("big_group", "name", "W38RGI023J3WT1HWRP32", "Siemens"),
    # two more heads to replace Goldman Sachs and Deutsche Bank, which were dropped: the live API already
    # lists one entity under each that the 2026-12-08 store does not have (see drift_big.json)
    ("big_group", "lei", "0TMBS544NMO7GLCE7H90", "Aberdeen Group"),
    ("big_group", "lei", "F5WCUMTUM4RKZ1MAIE39", "AXA"),
    ("big_group_ev", "lei", "6SHGI4ZSSLCXXQSBB395", "Citigroup"),
    ("big_group_ev", "lei", "R0MUWSFPU8MPRO8K5P83", "BNP Paribas"),
    ("big_group_ev", "name", "549300PPXHEU2JF0AM85", "Lloyds Banking Group"),
    ("big_group_diff", "lei", "IGJSJL3JD5P30I6NJZ34", "Morgan Stanley"),
    ("big_group_diff", "lei", "C6J3FGIWG6MBDGTE8F80", "Brookfield"),
    ("big_group_diff", "name", "O4QK7KMMK83ITNTHUG69", "Aegon"),
    # added for round 2b (more questions for a more solid result). Appended at the end so that ids of the
    # first 12 questions do not change; ids are numbered per (type, by) in this order.
    ("big_group", "lei", "9DJT3UXIJIZJI4WXO774", "Bank of America"),
    ("big_group", "lei", "2138005O9XJIJN4JPN90", "NatWest Group"),
    ("big_group", "name", "549300TRUWO2CD2G5692", "UniCredit"),
    ("big_group", "lei", "529900MUF4C20K50JS49", "Munich Re"),
    ("big_group", "name", "549300X5UKJVE386ZB61", "Generali"),
    ("big_group", "lei", "2138001YYBULX5SZ2H24", "Schroders"),
    ("big_group", "name", "9695005MSX1OYEMGDF46", "BPCE"),
    ("big_group", "lei", "969500TJ5KRTCJQWXH05", "Credit Agricole"),
    ("big_group", "name", "HKUPACFHSSASQK8HLS17", "Omnicom"),
    ("big_group", "lei", "U4LOSYZ7YG4W3S5F2G91", "Standard Chartered"),
    ("big_group", "name", "529900NNUPAGGOMPXZ31", "Volkswagen"),
    ("big_group", "lei", "9695000CG7B84NLR5984", "Credit Mutuel"),
    ("big_group_ev", "lei", "WOCMU6HCI0OJWNPRZS33", "Enel"),
    ("big_group_ev", "name", "213800WFQ334R8UXUG83", "Vinci"),
    ("big_group_diff", "lei", "9DJT3UXIJIZJI4WXO774", "Bank of America"),
    ("big_group_diff", "name", "529900K9B0N5BT694847", "Allianz"),
]

SCHEMAS = {
    "big_group": '{"count": <integer>}',
    "big_group_diff": '{"count": <integer>}',
    "big_group_ev": '{"count": <integer>, "examples": ["<20-character LEI>", "<20-character LEI>", "<20-character LEI>"]}',
}


def render(g: Q.Graph, typ: str, by: str, lei: str) -> str:
    x = Q.ref(g, lei, by)
    count = (f"Consider {x} as the head of a very large group. Count the entities whose direct-parent chain "
             "reaches it (every entity below it, at any depth, not counting the head itself). Count only the "
             "direct-parent relationship, not the reported ultimate-parent field.")
    if typ == "big_group":
        return count
    if typ == "big_group_ev":
        return (count + " Also give exactly 3 different example LEIs of entities that are counted, that is, "
                "entities whose direct-parent chain really reaches it. Each example must be an entity you saw "
                "in the data, not a guess.")
    if typ == "big_group_diff":
        return (f"Consider {x}. Many entities report it as their ultimate parent (the reported ultimate-parent "
                "field). Count the entities that report it as their ultimate parent but whose direct-parent "
                "chain does NOT reach it, meaning that following direct-parent links upward from them never "
                "passes through it.")
    raise ValueError(typ)


def truth(g: Q.Graph, lei: str) -> dict:
    """Pure-Python answer for one head: chain members, reported-ultimate set, and the difference."""
    chain = Q.below(g, lei)
    field = {c for c, u in g.U.items() if u == lei}
    return {"chain": chain, "field": field, "only_field": field - chain}


def answer_for(typ: str, t: dict) -> dict:
    if typ == "big_group":
        return {"count": len(t["chain"])}
    if typ == "big_group_diff":
        return {"count": len(t["only_field"])}
    return {"count": len(t["chain"]), "examples": sorted(t["chain"])}


def rule_check(g: Q.Graph, by: str, lei: str, counts: Counter, t: dict) -> str | None:
    e = g.ent.get(lei)
    if e is None:
        return "unknown LEI"
    if lei in g.D:
        return "head has a direct parent"
    if e.get("regStatus") != "ISSUED":
        return f"status {e.get('regStatus')}"
    if not LOW <= len(t["chain"]) <= HIGH:
        return f"chain size {len(t['chain'])} outside {LOW}-{HIGH}"
    if by == "name" and not Q.usable_name(g, lei, counts):
        return "name not unique"
    return None


def cypher_check(conn, typ: str, lei: str, t: dict) -> str | None:
    from parent_check import audit
    r = audit.rows(conn, "group", lei=lei)[0]
    if r["chainCount"] != len(t["chain"]):
        return f"chainCount {r['chainCount']} != {len(t['chain'])}"
    if r["fieldCount"] != len(t["field"]):
        return f"fieldCount {r['fieldCount']} != {len(t['field'])}"
    if len(r["onlyField"]) != len(t["only_field"]):
        return f"onlyField {len(r['onlyField'])} != {len(t['only_field'])}"
    d = audit.rows(conn, "descendants", lei=lei)[0]["leis"]
    if set(d) != t["chain"]:
        return f"descendants differ ({len(d)} vs {len(t['chain'])})"
    return None


def api_walk(lei: str) -> set[str]:
    """Everything below `lei` through direct-children, the way arm A has to do it."""
    import gleif_api_mcp as api
    seen, q = set(), deque([lei])
    while q:
        cur = q.popleft()
        page = 1
        while True:
            r = api.get_direct_children(cur, page, PAGE)
            if "error" in r:
                raise RuntimeError(f"api error {r['error']} at {cur}")
            for x in r["records"]:
                if x["lei"] not in seen and x["lei"] != lei:
                    seen.add(x["lei"])
                    q.append(x["lei"])
            if page >= (r["last_page"] or 1):
                break
            page += 1
    return seen


def api_field(lei: str) -> set[str]:
    import gleif_api_mcp as api
    out, page = set(), 1
    while True:
        r = api.get_ultimate_children(lei, page, PAGE)
        if "error" in r:
            raise RuntimeError(f"api error {r['error']}")
        out |= {x["lei"] for x in r["records"]}
        if page >= (r["last_page"] or 1):
            return out
        page += 1


_walks: dict[str, set[str]] = {}


def api_check(typ: str, lei: str, t: dict) -> str | None:
    if lei not in _walks:
        _walks[lei] = api_walk(lei)
    w = _walks[lei]
    if w != t["chain"]:
        return f"api chain {len(w)} vs {len(t['chain'])} (missing {len(t['chain'] - w)}, extra {len(w - t['chain'])})"
    if typ == "big_group_diff":
        f = api_field(lei)
        if f - w != t["only_field"]:
            return f"api only-field {len(f - w)} vs {len(t['only_field'])}"
    return None


def build(use_api: bool, out: Path) -> list[dict]:
    from parent_check import audit
    g = Q.load_graph()
    counts = Q.name_counts(g)
    conn = audit.connect(ROOT / "store" / "gleif.rl", read_only=True)
    questions, drift, n = [], [], defaultdict(int)
    for typ, by, lei, who in HEADS:
        t = truth(g, lei)
        err = rule_check(g, by, lei, counts, t)
        where = "rule"
        if not err:
            err, where = cypher_check(conn, typ, lei, t), "cypher"
        if not err and use_api:
            err, where = api_check(typ, lei, t), "api"
        if err:
            drift.append({"type": typ, "by": by, "lei": lei, "who": who, "where": where, "why": err})
            print(f"DROP {typ} {by} {who}: {where} {err}", file=sys.stderr, flush=True)
            continue
        n[(typ, by)] += 1
        e = g.ent[lei]
        questions.append({
            "id": Q.qid(typ, by, n[(typ, by)]), "type": typ, "by": by,
            "question": render(g, typ, by, lei), "schema": SCHEMAS[typ], "answer": answer_for(typ, t),
            "meta": {"lei": lei, "who": who, "name": e["name"], "country": e.get("country"),
                     "chain": len(t["chain"]), "field": len(t["field"]), "only_field": len(t["only_field"]),
                     "api_checked": use_api},
        })
        print(f"ok {typ} {by} {who} chain={len(t['chain'])} field={len(t['field'])} only_field={len(t['only_field'])}",
              file=sys.stderr, flush=True)
    out.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions))
    (out.parent / "drift_big.json").write_text(json.dumps(
        {"api_checked": use_api, "dropped": drift, "dropped_by_where": dict(Counter(d["where"] for d in drift))},
        indent=1))
    print(f"wrote {len(questions)} questions, dropped {len(drift)}", file=sys.stderr)
    return questions


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-api", action="store_true")
    ap.add_argument("--out", type=Path, default=HERE / "questions_big.jsonl")
    a = ap.parse_args()
    build(not a.no_api, a.out)


if __name__ == "__main__":
    main()
