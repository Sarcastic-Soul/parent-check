# Suggested fixes: backtest and today's conflicts

For each LIVE_CONFLICT, `suggest.suggest()` gives a short list of entities the chain top could be linked to, and `suggest.add_link()` shows what would change if one link were added (in a transaction, rolled back). This page says how well the list did against GLEIF's own later data, and what it does for today's 98 conflicts.

Reproduce: `DO_NOT_TRACK=1 .venv/bin/python eval/suggest/backtest.py` (about 3 minutes; writes `backtest.json` with every row).

## What the list is

For a conflict (child C names ultimate parent U, but U is not on C's chain) and a chain top T (the last company on the chain, with no direct parent): U itself, plus every live entity that reports U as its ultimate parent and chains up to U (a real member of U's group). Chain members, T, and anything below T are left out (a link to them would loop). The list is cut at 10 and ordered U first, then fewest hops to U, then name. **That order is a tie-break, not a ranking of likelihood.** We tried ranking by same country and it was no better than chance, so we do not rank.

## Method (backtest)

- Old data: `data/csv/20260909-1600`. Labels: `data/csv/20261208-0000` (89 days later).
- Old LIVE_CONFLICT pairs and chain tops: `reference.py` (plain Python). 111 pairs, 60 distinct chain tops.
- Lists: the real Cypher (`queries/suggest_candidates.cypher`) through `suggest.suggest()`, run on a temporary store built from the old CSVs. The script checks that the Cypher verdicts agree with `reference.py` on all 111 children.
- Label: the top gained a direct parent it did not have in September. Hit: that new parent is in the list (cap 10) built from the September data.
- Unit: one chain top (a top shared by many conflicts counts once). A second view counts the 17 conflict pairs GLEIF fixed (same 17 as `eval/timesplit/results.md`); those pairs share tops, so they are not independent.

## Numbers (old 2026-09-09, labels 2026-12-08)

| Measure | Result | Wilson 95% interval |
|---|---|---|
| Chain tops with a non-empty list | 60 of 60 | |
| Tops that gained a direct parent by December | 8 of 60 (13.3%) | 6.9% to 24.2% |
| ...new parent is in the list (cap 10) | 8 of 8 | 67.6% to 100% |
| ...new parent is U itself ("link straight to U") | 7 of 8 | 52.9% to 97.8% |
| Conflict pairs GLEIF fixed | 17 of 111 | |
| ...new parent of the pair's top is in the list | 17 of 17 | 81.6% to 100% |
| ...new parent is U itself | 16 of 17 | |
| List size (cap 10, union over a top's conflicts) | median 5.5, max 11 | |
| List size without the cap | median 5.5, max 439 | |

The single country-ranking check from the earlier prototype is not repeated here.

## How to read this

- **A different count than the prototype.** An earlier prototype reported 73 tops, 20 with a new parent, 17 hits, 13 "straight to U". Using the same two CSV folders we get 60 tops, 8 with a new parent. We could not reproduce 73/20; we do not know how that prototype counted tops. Only the 17 matches: it equals the number of fixed pairs. Treat the numbers on this page as the ones this code produces.
- **n is small.** 8 tops, or 17 pairs that share those tops. The intervals are wide; "8 of 8" means the true rate is plausibly anywhere from about two thirds to 100%.
- **The hit is close to built in.** A conflict is fixed only if the chain now reaches U. The list holds the entities that say they chain to U, so a fix will usually be in it. A hit shows the list does not miss the real fixes (and the cap of 10 did not cut any of the 8). It does not show the list can pick the right parent among its members. What carries information: the list is short (median 5.5 of about 119,000 checked companies), and the true link was U itself in 7 of 8 tops.
- **Backtest only.** We checked against GLEIF's later data, not against a person confirming ownership. A link that makes the data consistent is not proof that the ownership is real. GLEIF consolidation is accounting-based.
- **Selection.** Only tops that gained a parent can be scored. The other 52 tops may be right, wrong, or just not yet fixed.

## Today's 98 LIVE_CONFLICTs (store 2026-12-08)

For each (top, ultimate) pair the first candidate was linked with `add_link_conn` on a scratch copy and rolled back.

| Measure | Result |
|---|---|
| Conflicts with a non-empty list | 97 of 98 (99.0%; 94.4% to 99.8%) |
| Distinct chain tops | 46 |
| (top, ultimate) pairs | 47 |
| First candidate is U itself | 46 of 47 pairs |
| Conflicts resolved if each top takes the link that fits most of its conflicts | 88 of 98 |
| Conflicts resolved if every pair is linked to its first candidate | 97 (not possible together, see below) |
| New conflicts created by any of these links | 0 |
| Conflicts resolved per top (best link) | median 1; 30 tops resolve 1; best is 16 |

- **The empty list.** The top `98450051A868A1ABD802` (ultimate `213800HGS4BXIH738Q37`) has no candidate: U is not eligible (it is below the top or not live) and nothing else qualifies.
- **One top names two ultimates.** UK VENTIENT FINCO LIMITED (`8945002Q8CO1BE22YD65`) has 25 conflicted entities below it: 16 name Lux Blue HoldCo S.a r.l. (`9845009C87FD8753EC91`) and 9 name IIF Int'l Holding SCSp (`254900TOFYHFKZTPCK07`). Linking it to Lux Blue HoldCo resolves the 16 and leaves the 9 as conflicts; linking to IIF resolves the 9 and leaves the 16. One link fits at most one of them, so at least one of the two claims is wrong or the group has a second missing link. This is why the "best link per top" count is 88, not 97. The lists give a candidate per ultimate; the choice between them is for a person.
- Linking to Lux Blue HoldCo took 0.14 s in the transaction; the edge count was unchanged after the rollback.
