"""Flat field vs graph walk, across the whole register.

A "flat field" check trusts each company's reported ultimate-parent field. A graph walk
follows DIRECT_PARENT links upward. This script measures where the two disagree.

Two independent routes feed one counting function (`analyze`):
  * Cypher: tables read from the store with the product's own queries (verdicts.cypher via
    audit.verdicts, plus chain pairs and group counts from Cypher). Read-only.
  * Reference: the store is dumped to CSVs and read by reference.py (plain Python, no
    Cypher): verdicts from reference.verdict, chains by BFS.
Every number in results.json is computed both ways and the script stops if they differ.
A third check runs group.cypher (the product's `pc group` query) on the top groups, and the
group counts from one Cypher query over all heads are compared with the tally in Python.

Usage: DO_NOT_TRACK=1 .venv/bin/python eval/flatfield/run.py [--store store/gleif.rl]
Writes eval/flatfield/results.json and eval/flatfield/results.md. About 1 minute.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

os.environ.setdefault("DO_NOT_TRACK", "1")

from parent_check import audit, reference  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

VERDICTS = ["OK", "OVERSHOOT", "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT", "CYCLE"]
SPOTLIGHT = {"IGJSJL3JD5P30I6NJZ34": "Morgan Stanley", "5493003BZYYYCDIO0R13": "SoftBank Group",
             "784F5XWPLTWKTBV3E584": "Goldman Sachs"}
NOT_REACHED = ("BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT", "CYCLE")
FLAGGED = ("BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT")


# --------------------------------------------------------------------------- tables
# A "tables" dict is the only input of analyze():
#   claims  {company: set(ultimate-parent lei)}          the flat field
#   direct  {company: set(direct-parent lei)}            the graph
#   chain   {company: {ancestor: hops}}                  every ancestor, shortest hops (company itself excluded)
#   verdict {(company, ultimate): verdict}               for companies that have a direct parent
#   names   {lei: name}                                  group heads only (for display)

def cypher_tables(conn) -> tuple[dict, dict]:
    """Tables from the store through Cypher. Also returns the per-head counts of one Cypher query."""
    def rows(q, **p):
        return [dict(r) for r in conn.execute(q, p)]

    claims, direct, chain = defaultdict(set), defaultdict(set), defaultdict(dict)
    for r in rows("MATCH (c:Entity)-[:ULTIMATE_PARENT]->(u:Entity) RETURN c.lei AS c, u.lei AS u"):
        claims[r["c"]].add(r["u"])
    for r in rows("MATCH (c:Entity)-[:DIRECT_PARENT]->(p:Entity) RETURN c.lei AS c, p.lei AS p"):
        direct[r["c"]].add(r["p"])
    for r in rows("""MATCH (c:Entity) WHERE EXISTS { (c)-[:DIRECT_PARENT]->() }
                     MATCH p = ANY SHORTEST (c)-[:DIRECT_PARENT]->{1,50}(x:Entity)
                     WHERE x <> c
                     RETURN c.lei AS c, x.lei AS x, length(p) AS hops"""):
        chain[r["c"]][r["x"]] = r["hops"]
    verdict = audit.verdicts(conn)
    # same shape as group.cypher, for every head at once (m <> g: a company is not its own member)
    heads = rows("""MATCH (g:Entity) WHERE EXISTS { (:Entity)-[:ULTIMATE_PARENT]->(g) }
        CALL (g) { OPTIONAL MATCH ANY SHORTEST (m:Entity)-[:DIRECT_PARENT]->{1,50}(g) WHERE m <> g
                   RETURN collect(DISTINCT m.lei) AS byChain }
        CALL (g) { OPTIONAL MATCH (m:Entity)-[:ULTIMATE_PARENT]->(g) RETURN collect(DISTINCT m.lei) AS byField }
        RETURN g.lei AS lei, g.name AS name, size(byChain) AS chain, size(byField) AS field,
               size([x IN byChain WHERE NOT x IN byField]) AS onlyChain,
               size([x IN byField WHERE NOT x IN byChain]) AS onlyField""")
    names = {h["lei"]: h["name"] or "" for h in heads}
    group_counts = {h["lei"]: [h["field"], h["chain"], h["onlyField"], h["onlyChain"]] for h in heads}
    return ({"claims": dict(claims), "direct": dict(direct), "chain": dict(chain),
             "verdict": verdict, "names": names}, group_counts)


def dump_csvs(conn, d: Path) -> Path:
    """Write the store out as the CSVs reference.load reads."""
    def write(name, head, rows):
        with open(d / name, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)

    q = conn.execute
    write("entities.csv", ["lei:ID(Entity)", "regStatus:string", "directException:string"],
          ((r["lei"], r["reg"] or "", r["exc"] or "") for r in q(
              "MATCH (e:Entity) RETURN e.lei AS lei, e.regStatus AS reg, e.directException AS exc")))
    for name, rel in (("direct", "DIRECT_PARENT"), ("ultimate", "ULTIMATE_PARENT"), ("branch", "BRANCH_OF")):
        write(f"{name}.csv", [":START_ID(Entity)", ":END_ID(Entity)"],
              ((r["a"], r["b"]) for r in q(f"MATCH (a:Entity)-[:{rel}]->(b:Entity) RETURN a.lei AS a, b.lei AS b")))
    return d


def reference_tables(csv_dir: Path, names: dict) -> dict:
    """Tables from CSVs with reference.py and plain BFS. No Cypher."""
    ent, D, U = reference.load(csv_dir)
    claims = {c: set(us) for c, us in U.items() if us}
    direct = {c: set(ps) for c, ps in D.items() if ps}
    chain = {}
    for c in direct:
        dist, frontier = {c: 0}, [c]
        while frontier:
            nxt = []
            for x in frontier:
                for p in D.get(x, ()):
                    if p not in dist:
                        dist[p] = dist[x] + 1
                        nxt.append(p)
            frontier = nxt
        del dist[c]
        assert set(dist) == set(reference.chain(c, D)[0]), c  # BFS agrees with reference.chain
        if dist:
            chain[c] = dist  # a company whose only parent is itself has no ancestors
    verdict = {(c, u): reference.verdict(c, u, ent, D, U) for c, us in U.items() if c in D for u in us}
    return {"claims": claims, "direct": direct, "chain": chain, "verdict": verdict, "names": names}


# --------------------------------------------------------------------------- counting

def analyze(t: dict) -> tuple[dict, dict]:
    """All headline numbers from one tables dict. Returns (results, per-head counts)."""
    claims, direct, chain, verdict, names = t["claims"], t["direct"], t["chain"], t["verdict"], t["names"]
    has_direct = {c for c, ps in direct.items() if ps}
    heads = sorted({u for us in claims.values() for u in us})
    head_set = set(heads)

    field = defaultdict(set)           # head -> companies naming it
    for c, us in claims.items():
        for u in us:
            field[u].add(c)
    by_chain = defaultdict(set)        # head -> companies whose chain reaches it
    for c, anc in chain.items():
        for x in anc:
            if x in head_set:
                by_chain[x].add(c)

    depth = defaultdict(int, {c: max(anc.values()) for c, anc in chain.items() if anc})  # hops to the farthest owner (0: only itself)

    def field_only_reason(c, u):
        if c not in has_direct:
            return "UNCHECKED"
        v = verdict.get((c, u))
        return v if v in NOT_REACHED else f"ODD_{v}"

    def chain_only_class(m, u):
        cl = claims.get(m, set())
        if not cl:
            return "NO_CLAIM", None
        rank = {"CLAIMS_LOWER_HEAD": 0, "CLAIMS_HIGHER_HEAD": 1, "CLAIMS_SIDE_HEAD": 2, "NAMES_OTHER_HEAD": 3}
        best, bv = None, None
        for v in sorted(cl):
            if v in chain.get(m, {}):
                if u in chain.get(v, {}):
                    k = "CLAIMS_LOWER_HEAD"      # field stops below the group head: the chain goes on up to it
                elif v in chain.get(u, {}):
                    k = "CLAIMS_HIGHER_HEAD"     # group head is a middle head; the company names the top
                else:
                    k = "CLAIMS_SIDE_HEAD"
            else:
                k = "NAMES_OTHER_HEAD"           # names a head its own chain never reaches
            if best is None or rank[k] < rank[best]:
                best, bv = k, verdict.get((m, v))
        return best, bv

    # ---- Q1 groups
    group_counts, differ, equal_size_diff = {}, 0, 0
    only_unchecked = beyond_unchecked = with_chain_only = with_checked_field_only = with_live = 0
    f_reason, c_class, c_class_off = Counter(), Counter(), Counter()
    f_reason_groups, c_class_groups = defaultdict(set), defaultdict(set)
    only_chain_pairs = []            # (m, u, class)
    detail = {}
    for u in heads:
        F, C = field.get(u, set()), by_chain.get(u, set())
        of, oc = F - C, C - F
        group_counts[u] = [len(F), len(C), len(of), len(oc)]
        rs = Counter(field_only_reason(c, u) for c in of)
        cs = Counter()
        for m in oc:
            k, v = chain_only_class(m, u)
            cs[k] += 1
            only_chain_pairs.append((m, u, k))
            if k == "NAMES_OTHER_HEAD":
                c_class_off[v] += 1
        for k, n in rs.items():
            f_reason[k] += n
            f_reason_groups[k].add(u)
        for k, n in cs.items():
            c_class[k] += n
            c_class_groups[k].add(u)
        detail[u] = (rs, cs)
        if of or oc:
            differ += 1
            if len(F) == len(C):
                equal_size_diff += 1
            if not oc and set(rs) <= {"UNCHECKED"}:
                only_unchecked += 1
            else:
                beyond_unchecked += 1
        if oc:
            with_chain_only += 1
        if any(k != "UNCHECKED" for k in rs):
            with_checked_field_only += 1
        if rs.get("LIVE_CONFLICT"):
            with_live += 1

    spotlight = {}
    for u in sorted(SPOTLIGHT):
        if u in group_counts:
            f, c, of, oc = group_counts[u]
            spotlight[u] = {"name": names.get(u, ""), "field": f, "chain": c, "field_only": of, "chain_only": oc,
                            "field_only_by_reason": {k: v for k, v in sorted(detail[u][0].items())}}
    ranked = sorted(heads, key=lambda u: (-abs(group_counts[u][0] - group_counts[u][1]), u))
    top = []
    for u in ranked[:10]:
        f, c, of, oc = group_counts[u]
        rs, cs = detail[u]
        top.append({"lei": u, "name": names.get(u, ""), "field": f, "chain": c, "field_only": of,
                    "chain_only": oc, "diff": f - c,
                    "unchecked": rs.get("UNCHECKED", 0),
                    "explained": rs.get("BENIGN_GAP", 0) + rs.get("BRANCH_GAP", 0),
                    "stale": rs.get("STALE", 0), "live_conflict": rs.get("LIVE_CONFLICT", 0),
                    "cycle": rs.get("CYCLE", 0)})
    top_unexpl = sorted(heads, key=lambda u: (-detail[u][0].get("LIVE_CONFLICT", 0), u))
    top_live = [{"lei": u, "name": names.get(u, ""), "live_conflict": detail[u][0]["LIVE_CONFLICT"],
                 "field": group_counts[u][0], "chain": group_counts[u][1]}
                for u in top_unexpl[:5] if detail[u][0].get("LIVE_CONFLICT")]
    heads_with_parent = sum(1 for u in heads if u in has_direct)

    # ---- Q2 exposure roll-up
    claim_pairs = [(c, u) for c, us in claims.items() for u in us]
    checked = [p for p in claim_pairs if p[0] in has_direct]
    vc = Counter(verdict[p] for p in checked)
    unchecked_pairs = len(claim_pairs) - len(checked)
    missed_pairs = sum(vc[v] for v in NOT_REACHED)
    missed_companies = len({c for (c, u) in checked if verdict[(c, u)] in NOT_REACHED})
    chain_pairs_total = len(only_chain_pairs)
    chain_companies = len({m for m, _, _ in only_chain_pairs})
    oc_by = defaultdict(lambda: [0, set(), 0, set()])    # class -> pairs, companies, pairs@top, companies@top
    for m, u, k in only_chain_pairs:
        e = oc_by[k]
        e[0] += 1
        e[1].add(m)
        if u not in has_direct:
            e[2] += 1
            e[3].add(m)
    top_missed_companies = len({m for m, u, _ in only_chain_pairs if u not in has_direct})
    top_missed_pairs = sum(1 for _, u, _ in only_chain_pairs if u not in has_direct)

    # ---- Q3 hops
    depth_dist = Counter(depth[c] for c, _ in checked)
    depth_by_verdict = defaultdict(Counter)
    needed_ge = {2: Counter(), 3: Counter()}
    needed_dist = Counter()
    for c, u in checked:
        v = verdict[(c, u)]
        d = depth[c]
        depth_by_verdict[d][v] += 1
        need = chain.get(c, {}).get(u, d)
        needed_dist[need] += 1
        for k in needed_ge:
            if need >= k:
                needed_ge[k][v] += 1

    # ---- Q4
    def parent_agrees(c, u):
        return any(u in claims.get(p, ()) for p in direct.get(c, ()) if p != c)

    flagged_pairs = [p for p in checked if verdict[p] in FLAGGED]
    live_pairs = [p for p in checked if verdict[p] == "LIVE_CONFLICT"]
    agree_all = sum(1 for c, u in flagged_pairs if parent_agrees(c, u))
    agree_live = sum(1 for c, u in live_pairs if parent_agrees(c, u))
    agree_by_v = Counter(verdict[p] for p in flagged_pairs if parent_agrees(*p))
    live_depth = Counter(depth[c] for c, _ in live_pairs)
    flagged_depth = Counter(depth[c] for c, _ in flagged_pairs)
    live_tops = Counter(sum(1 for x in chain.get(c, {}) if x not in has_direct) for c, _ in live_pairs)

    def share(n, d):
        return round(100 * n / d, 1) if d else 0.0

    res = {
        "register": {"heads": len(heads), "claims": len(claim_pairs), "claiming_companies": len(claims),
                     "checked": len(checked), "unchecked": unchecked_pairs,
                     "heads_with_a_direct_parent": heads_with_parent},
        "verdicts": {v: vc.get(v, 0) for v in VERDICTS},
        "q1_groups": {
            "heads": len(heads), "groups_differ": differ, "groups_same": len(heads) - differ,
            "groups_differ_only_by_unchecked": only_unchecked, "groups_differ_beyond_unchecked": beyond_unchecked,
            "groups_with_chain_only_members": with_chain_only,
            "groups_with_checked_field_only_members": with_checked_field_only,
            "groups_with_live_conflict_members": with_live,
            "groups_differ_with_equal_size": equal_size_diff,
            "field_only_members": sum(f_reason.values()),
            "field_only_by_reason": {k: f_reason[k] for k in sorted(f_reason)},
            "field_only_groups_by_reason": {k: len(f_reason_groups[k]) for k in sorted(f_reason)},
            "chain_only_members": sum(c_class.values()),
            "chain_only_by_class": {k: c_class[k] for k in sorted(c_class)},
            "chain_only_groups_by_class": {k: len(c_class_groups[k]) for k in sorted(c_class)},
            "chain_only_names_other_head_by_verdict": {k: c_class_off[k] for k in sorted(c_class_off, key=str)},
            "spotlight": spotlight, "top10_by_abs_difference": top, "top5_by_live_conflicts": top_live,
        },
        "q2_rollup": {
            "field_attributions": len(claim_pairs), "checked": len(checked), "unchecked": unchecked_pairs,
            "attributed_to_group_chain_does_not_reach": missed_pairs,
            "companies_attributed_to_group_chain_does_not_reach": missed_companies,
            "pct_of_checked": share(missed_pairs, len(checked)),
            "by_verdict": {v: vc.get(v, 0) for v in NOT_REACHED},
            "chain_reaches_head_not_named_pairs": chain_pairs_total,
            "chain_reaches_head_not_named_companies": chain_companies,
            "chain_reaches_head_not_named_by_class": {
                k: {"pairs": e[0], "companies": len(e[1]), "pairs_head_is_top": e[2],
                    "companies_head_is_top": len(e[3])} for k, e in sorted(oc_by.items())},
            "chain_reaches_top_head_not_named_pairs": top_missed_pairs,
            "chain_reaches_top_head_not_named_companies": top_missed_companies,
        },
        "q3_hops": {
            "chain_length_distribution": {str(k): depth_dist[k] for k in sorted(depth_dist)},
            "chain_length_by_verdict": {str(d): {v: depth_by_verdict[d].get(v, 0) for v in VERDICTS}
                                        for d in sorted(depth_by_verdict)},
            "hops_needed_distribution": {str(k): needed_dist[k] for k in sorted(needed_dist)},
            "needed_2_or_more": sum(needed_ge[2].values()),
            "needed_3_or_more": sum(needed_ge[3].values()),
            "needed_2_or_more_by_verdict": {v: needed_ge[2].get(v, 0) for v in VERDICTS},
            "needed_3_or_more_by_verdict": {v: needed_ge[3].get(v, 0) for v in VERDICTS},
            "flagged_needing_2_or_more": sum(needed_ge[2][v] for v in FLAGGED),
            "flagged_needing_3_or_more": sum(needed_ge[3][v] for v in FLAGGED),
        },
        "q4_other": {
            "flagged": len(flagged_pairs), "flagged_parent_field_agrees": agree_all,
            "by_verdict_flagged": {v: vc.get(v, 0) for v in FLAGGED},
            "parent_field_agrees_by_verdict": {v: agree_by_v.get(v, 0) for v in FLAGGED},
            "live_conflicts": len(live_pairs), "live_parent_field_agrees": agree_live,
            "live_chain_length_distribution": {str(k): live_depth[k] for k in sorted(live_depth)},
            "live_gap_2_or_more_hops_up": sum(n for k, n in live_depth.items() if k >= 2),
            "live_gap_3_or_more_hops_up": sum(n for k, n in live_depth.items() if k >= 3),
            "live_gap_2_or_more_and_parent_agrees": sum(1 for c, u in live_pairs if depth[c] >= 2 and parent_agrees(c, u)),
            "flagged_chain_length_distribution": {str(k): flagged_depth[k] for k in sorted(flagged_depth)},
            "live_chain_tops_distribution": {str(k): live_tops[k] for k in sorted(live_tops)},
        },
    }
    return res, group_counts


def diff(a, b, path=""):
    """Paths where two nested results differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            out += diff(a.get(k), b.get(k), f"{path}/{k}")
        return out
    return [] if a == b else [f"{path}: {a!r} vs {b!r}"]


# --------------------------------------------------------------------------- report

def n(x):
    return f"{x:,}"


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "0%"


def write_md(r: dict, extra: dict, path: Path) -> None:
    q1, q2, q3, q4, reg = r["q1_groups"], r["q2_rollup"], r["q3_hops"], r["q4_other"], r["register"]
    fr, cc = q1["field_only_by_reason"], q1["chain_only_by_class"]
    unchecked = fr.get("UNCHECKED", 0)
    explained = fr.get("BENIGN_GAP", 0) + fr.get("BRANCH_GAP", 0)
    L = []
    a = L.append
    a("# Flat field vs graph walk\n")
    a(f"Register: GLEIF {extra['publish']}. Every number below is computed two ways (Cypher on the store, "
      "and plain Python from a dump of the store through `reference.py`) and the script stops if they differ. "
      "Regenerate with `DO_NOT_TRACK=1 .venv/bin/python eval/flatfield/run.py`.\n")
    a("**Flat field** = trust each company's reported ultimate parent. **Graph walk** = follow direct parents "
      "upward until the chain ends. A company is in a group *by field* if it names the head as its ultimate "
      "parent, and *by chain* if its direct-parent chain reaches the head.\n")
    a("## Headlines\n")
    a(f"- Of {n(q1['heads'])} group heads, **{n(q1['groups_differ'])}** ({pct(q1['groups_differ'], q1['heads'])}) "
      f"have a different member list by field than by chain. {n(q1['groups_differ_beyond_unchecked'])} of them "
      f"differ for a reason other than \"the company reports no direct parent, so its chain cannot be checked\".")
    a(f"- {n(q1['field_only_members'])} company-to-group links exist only in the field: {n(unchecked)} cannot be "
      f"checked (no direct parent), {n(explained)} are explained by the data, {n(fr.get('STALE', 0))} involve a "
      f"lapsed record, {n(fr.get('CYCLE', 0))} in a loop and **{n(fr.get('LIVE_CONFLICT', 0))} are unexplained**. "
      f"{n(q1['chain_only_members'])} links exist only on the chain.")
    a(f"- A bank rolling up by the field would put **{n(q2['attributed_to_group_chain_does_not_reach'])} of "
      f"{n(q2['checked'])} checkable companies ({q2['pct_of_checked']}%)** in a group their chain does not reach, "
      f"and would miss {n(q2['chain_reaches_head_not_named_companies'])} companies whose chain does reach a group "
      "head they do not name.")
    a(f"- A lookup of the direct parent alone cannot settle {n(q3['needed_2_or_more'])} checkable companies "
      f"({pct(q3['needed_2_or_more'], reg['checked'])}); {n(q3['needed_3_or_more'])} need three or more hops. "
      f"Most flagged companies are one hop from the break: only {n(q3['flagged_needing_2_or_more'])} of the "
      f"{n(q4['flagged'])} flagged and {n(q4['live_gap_2_or_more_hops_up'])} of the {n(q4['live_conflicts'])} "
      "unexplained conflicts need two or more.")
    pa = q4["parent_field_agrees_by_verdict"]
    nb = q4["flagged"] - q4["by_verdict_flagged"]["BENIGN_GAP"]
    nb_agree = q4["flagged_parent_field_agrees"] - pa["BENIGN_GAP"]
    a(f"- A cheaper shortcut, \"does my direct parent name the same ultimate parent?\", passes {n(nb_agree)} of "
      f"the {n(nb)} flagged companies that are not `BENIGN_GAP` ({pct(nb_agree, nb)}), including {n(pa['STALE'])} "
      f"`STALE` and {n(pa['LIVE_CONFLICT'])} of the {n(q4['live_conflicts'])} unexplained conflicts. Only the walk shows the head is not on the chain.\n")

    a("## 1. Group membership: field vs chain\n")
    a("| | Groups |\n|---|---:|")
    a(f"| Group heads (someone's reported ultimate parent) | {n(q1['heads'])} |")
    a(f"| Same members by field and by chain | {n(q1['groups_same'])} |")
    a(f"| Different | {n(q1['groups_differ'])} |")
    a(f"| ...only because some members have no direct parent | {n(q1['groups_differ_only_by_unchecked'])} |")
    a(f"| ...for another reason (chain-only members, or field-only members that can be checked) | {n(q1['groups_differ_beyond_unchecked'])} |")
    a(f"| Groups with at least one chain-only member | {n(q1['groups_with_chain_only_members'])} |")
    a(f"| Groups with at least one unexplained conflict member | {n(q1['groups_with_live_conflict_members'])} |")
    a(f"| Different member list but same size | {n(q1['groups_differ_with_equal_size'])} |\n")
    a("**In the field group but not reachable by chain** (company, group head) links:\n")
    a("| Reason | Links | Groups |\n|---|---:|---:|")
    labels = [("UNCHECKED", "No direct parent reported (cannot be checked)"),
              ("BENIGN_GAP", "Chain stops at an owner with no ID, which names the same head (`BENIGN_GAP`)"),
              ("BRANCH_GAP", "Chain stops at a foreign branch whose head office reaches the head (`BRANCH_GAP`)"),
              ("STALE", "A record on the way is lapsed or retired (`STALE`)"),
              ("CYCLE", "Ownership loop (`CYCLE`)"),
              ("LIVE_CONFLICT", "**Unexplained conflict (`LIVE_CONFLICT`)**")]
    for k, lab in labels:
        if k in fr:
            a(f"| {lab} | {n(fr[k])} | {n(q1['field_only_groups_by_reason'][k])} |")
    a(f"| **Total** | **{n(q1['field_only_members'])}** | |\n")
    a("**On the chain but not in the field group:**\n")
    a("| Reason | Links | Groups |\n|---|---:|---:|")
    clabels = [("NO_CLAIM", "Company reports no ultimate parent at all"),
               ("CLAIMS_LOWER_HEAD", "Names a head lower on its own chain; the chain goes on up to this one (`OVERSHOOT`)"),
               ("CLAIMS_HIGHER_HEAD", "Names a head above this one, which is a middle head (normal nesting)"),
               ("CLAIMS_SIDE_HEAD", "Names another head on its chain, on a side branch"),
               ("NAMES_OTHER_HEAD", "Names a head its chain never reaches")]
    for k, lab in clabels:
        if k in cc:
            a(f"| {lab} | {n(cc[k])} | {n(q1['chain_only_groups_by_class'][k])} |")
    a(f"| **Total** | **{n(q1['chain_only_members'])}** | |\n")
    a("Verdicts of the \"names a head its chain never reaches\" links: "
      + ", ".join(f"{k} {n(v)}" for k, v in q1["chain_only_names_other_head_by_verdict"].items()) + ".\n")
    sp = q1["spotlight"]
    if sp:
        a("Named examples: " + "; ".join(f"{g['name']} {n(g['field'])} by field, {n(g['chain'])} by chain"
                                         for g in sp.values()) + ".\n")
    a("**Top 10 groups by size gap** (field count minus chain count). `Field-only` columns split the field-only "
      "members by reason: no direct parent / explained / lapsed / loop / unexplained.\n")
    a("| Group | By field | By chain | Gap | No direct parent | Explained | Lapsed | Loop | Unexplained | Chain-only |\n"
      "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for g in q1["top10_by_abs_difference"]:
        a(f"| {g['name']} | {n(g['field'])} | {n(g['chain'])} | {g['diff']:+,} | {n(g['unchecked'])} | "
          f"{n(g['explained'])} | {n(g['stale'])} | {n(g['cycle'])} | {n(g['live_conflict'])} | {n(g['chain_only'])} |")
    a("")
    if q1["top5_by_live_conflicts"]:
        a("Groups with the most unexplained members: " + "; ".join(
            f"{g['name']} {g['live_conflict']} (field {n(g['field'])}, chain {n(g['chain'])})"
            for g in q1["top5_by_live_conflicts"]) + ".\n")
    a(f"{n(q1['groups_differ_beyond_unchecked'])} groups differ beyond the unchecked members; "
      f"{n(reg['heads_with_a_direct_parent'])} heads are themselves owned by someone (their field group is a "
      "middle of a bigger chain).\n")

    a("## 2. Exposure roll-up\n")
    a(f"{n(reg['claims'])} companies report an ultimate parent; {n(q2['checked'])} also report a direct parent "
      f"(checkable) and {n(q2['unchecked'])} do not.\n")
    a("**Attributed by the field to a group the chain does not reach:**\n")
    a("| Verdict | Companies |\n|---|---:|")
    for v in NOT_REACHED:
        a(f"| `{v}` | {n(q2['by_verdict'][v])} |")
    a(f"| **Total** | **{n(q2['attributed_to_group_chain_does_not_reach'])}** ({q2['pct_of_checked']}% of checkable) |\n")
    a("`BENIGN_GAP` and `BRANCH_GAP` are probably right: the data explains the break. `STALE` is a record to refresh. "
      "Only `LIVE_CONFLICT` has no explanation. The point is that the field alone cannot tell these apart.\n")
    a("**Chain reaches a group head the company does not name** (the roll-up would miss them):\n")
    a("| Class | Links | Companies | Links to a head that is itself a top | Companies |\n|---|---:|---:|---:|---:|")
    for k, lab in clabels:
        e = q2["chain_reaches_head_not_named_by_class"].get(k)
        if e:
            a(f"| {lab} | {n(e['pairs'])} | {n(e['companies'])} | {n(e['pairs_head_is_top'])} | {n(e['companies_head_is_top'])} |")
    a(f"| **Total** | **{n(q2['chain_reaches_head_not_named_pairs'])}** | **{n(q2['chain_reaches_head_not_named_companies'])}** | "
      f"**{n(q2['chain_reaches_top_head_not_named_pairs'])}** | **{n(q2['chain_reaches_top_head_not_named_companies'])}** |\n")
    a("A company can appear in several rows (one per group head it reaches), so companies are counted once in the total only.\n")

    a("## 3. Hops\n")
    a("Chain length = hops from the company to its farthest owner (shortest path). Hops needed to decide a verdict = "
      "hops to the reported ultimate parent if the chain reaches it, else the full chain length (the whole chain has to be "
      "walked to show the parent is not on it). A one-hop lookup of the direct parent answers only the ones that need 1.\n")
    a("Chain length 0 is a company whose only direct parent is itself (2 companies, loops).\n")
    a("| Chain length | Companies | Share | `OK` | `OVERSHOOT` | Flagged | Loop |\n|---:|---:|---:|---:|---:|---:|---:|")
    for k, cnt in q3["chain_length_distribution"].items():
        bv = q3["chain_length_by_verdict"][k]
        fl = sum(bv[v] for v in FLAGGED)
        a(f"| {k} | {n(cnt)} | {pct(cnt, reg['checked'])} | {n(bv['OK'])} | {n(bv['OVERSHOOT'])} | {n(fl)} | {n(bv['CYCLE'])} |")
    a("")
    a("| Hops needed to decide | Companies |\n|---:|---:|")
    for k, cnt in q3["hops_needed_distribution"].items():
        a(f"| {k} | {n(cnt)} |")
    a("")
    a("| Verdict | Needs 2 or more hops | Needs 3 or more hops |\n|---|---:|---:|")
    for v in VERDICTS:
        a(f"| `{v}` | {n(q3['needed_2_or_more_by_verdict'][v])} | {n(q3['needed_3_or_more_by_verdict'][v])} |")
    a(f"| **Total** | **{n(q3['needed_2_or_more'])}** | **{n(q3['needed_3_or_more'])}** |\n")

    a("## 4. Other\n")
    a(f"- **Parent agrees, chain does not.** For {n(q4['flagged_parent_field_agrees'])} of {n(q4['flagged'])} flagged "
      f"companies ({pct(q4['flagged_parent_field_agrees'], q4['flagged'])}) a direct parent names the same ultimate parent as "
      "the company, so a \"does my parent say the same?\" check clears them. By verdict: "
      + ", ".join(f"`{v}` {n(c)} of {n(q4['by_verdict_flagged'][v])}" for v, c in q4["parent_field_agrees_by_verdict"].items())
      + ". Most `BENIGN_GAP` cases pass by construction (the chain top names the head); the useful part is the "
      "others: only walking the whole chain shows the head is not on it.")
    ld = q4["live_chain_length_distribution"]
    a(f"- **Where the gap sits.** Chain length of the {n(q4['live_conflicts'])} unexplained conflicts: "
      + ", ".join(f"{k} hop{'s' if k != '1' else ''}: {n(v)}" for k, v in ld.items())
      + f". The chain stops 2 or more hops above the company for {n(q4['live_gap_2_or_more_hops_up'])} "
      f"({pct(q4['live_gap_2_or_more_hops_up'], q4['live_conflicts'])}) and 3 or more for "
      f"{n(q4['live_gap_3_or_more_hops_up'])} ({pct(q4['live_gap_3_or_more_hops_up'], q4['live_conflicts'])}); "
      f"for {n(q4['live_gap_2_or_more_and_parent_agrees'])} of those {n(q4['live_gap_2_or_more_hops_up'])} the direct parent "
      "names the same ultimate parent as the company, so the break is invisible one hop up.")
    a(f"- Heads that are themselves owned: {n(reg['heads_with_a_direct_parent'])} of {n(reg['heads'])}. "
      f"For the {n(r['verdicts']['OVERSHOOT'])} `OVERSHOOT` companies the field stops at one of these.\n")

    a("## Method and cross-checks\n")
    a("- Store opened read-only. Cypher side: `audit.verdicts` (`verdicts.cypher`), chain pairs "
      "(`ANY SHORTEST ... {1,50}` with hop count), the two relationship lists, and one query that computes "
      "field and chain counts for every head at once.")
    a("- Reference side: the store is dumped to CSV, read with `reference.load`, verdicts from `reference.verdict`, "
      "chains by BFS (each BFS member set is asserted equal to `reference.chain`).")
    a(f"- Both sides' tables go through the same counting function, and all {n(extra['numbers_compared'])} numbers in "
      f"`results.json` are equal ({n(extra['verdicts_compared'])} verdicts, {n(extra['chain_pairs'])} chain pairs compared).")
    a(f"- The per-head counts from the single Cypher query (all {n(q1['heads'])} heads) equal the Python tally "
      f"for every head. `group.cypher` (what `pc group` runs) on the top 10 groups gives the same field and chain counts: "
      f"{extra['group_cypher_check']}.")
    a("- Group tests: `tests/test_flatfield.py` (fixture graph with known answers, and the real store against `results.json`).\n")
    a("## Limits\n")
    a("- \"Chain\" is the GLEIF accounting-consolidation direct-parent chain loaded in the store (ACTIVE links only; "
      "fund relationships left out). It is not legal or beneficial ownership.")
    a(f"- {n(q2['unchecked'])} companies report an ultimate parent and no direct parent. The walk cannot say anything "
      "about them, so the field-only counts for \"no direct parent\" are a floor on the field's problems, not a measure of them.")
    a("- A company is never counted as a member of its own group by chain. Two companies name themselves as ultimate "
      "parent and have a direct parent; they get the verdict the audit gives them.")
    a("- Hops count shortest paths. A company with several parents has several paths; the chain length is the "
      "farthest owner's shortest distance.")
    a("- \"Parent agrees\" tests whether any direct parent names the same ultimate parent; it is one simple "
      "alternative to a full walk, not the only possible shortcut.")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def flat(d, p=""):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(flat(v, f"{p}/{k}"))
    elif isinstance(d, list):
        for i, v in enumerate(d):
            out.update(flat(v, f"{p}/{i}"))
    else:
        out[p] = d
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(ROOT / "store" / "gleif.rl"))
    ap.add_argument("--out", default=str(HERE))
    args = ap.parse_args()
    out = Path(args.out)
    t0 = time.time()
    conn = audit.connect(args.store)
    try:
        print("cypher tables ...", flush=True)
        tc, cypher_group_counts = cypher_tables(conn)
        print(f"  {time.time() - t0:.0f} s; dumping store and running reference ...", flush=True)
        with tempfile.TemporaryDirectory() as td:
            tr = reference_tables(dump_csvs(conn, Path(td)), tc["names"])
        print(f"  {time.time() - t0:.0f} s; analysing ...", flush=True)
        rc, gc_py = analyze(tc)
        rr, gc_ref = analyze(tr)
        bad = diff(rc, rr)
        if bad:
            sys.exit("Cypher and reference results differ:\n" + "\n".join(bad[:20]))
        bad_t = {k: sum(1 for x in tc[k] if tc[k][x] != tr[k].get(x)) for k in ("claims", "direct", "chain", "verdict")}
        if any(bad_t.values()) or any(len(tc[k]) != len(tr[k]) for k in bad_t):
            sys.exit(f"input tables differ: {bad_t}")
        if cypher_group_counts != gc_py or gc_py != gc_ref:
            sys.exit("per-head group counts differ between Cypher query and Python tally")
        # group.cypher, the query behind `pc group`, on the top 10 groups
        gdiff = []
        for g in rc["q1_groups"]["top10_by_abs_difference"]:
            row = next(iter(conn.execute(open(ROOT / "src/parent_check/queries/group.cypher").read(), {"lei": g["lei"]})))
            if (row["fieldCount"], row["chainCount"], len(row["onlyField"]), len(row["onlyChain"])) != (
                    g["field"], g["chain"], g["field_only"], g["chain_only"]):
                gdiff.append(g["name"])
        if gdiff:
            sys.exit(f"group.cypher disagrees on: {gdiff}")
        info = json.loads((Path(args.store).with_suffix(".json")).read_text())
        res = dict(rc)
        res["source"] = {"publish_date": info["source"]["publish_date"][:10], "store": "store/gleif.rl"}
        nums = len(flat(rc))
        extra = {"publish": res["source"]["publish_date"], "numbers_compared": nums,
                 "verdicts_compared": len(tc["verdict"]), "chain_pairs": sum(len(v) for v in tc["chain"].values()),
                 "group_cypher_check": "10 of 10 match"}
        out.mkdir(parents=True, exist_ok=True)
        (out / "results.json").write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        write_md(rc, extra, out / "results.md")
        print(f"done in {time.time() - t0:.0f} s; {nums} numbers equal on both routes")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
