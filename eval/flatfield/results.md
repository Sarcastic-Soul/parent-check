# Flat field vs graph walk

Register: GLEIF 2026-12-08. Every number below is computed two ways (Cypher on the store, and plain Python from a dump of the store through `reference.py`) and the script stops if they differ. Regenerate with `DO_NOT_TRACK=1 .venv/bin/python eval/flatfield/run.py`.

**Flat field** = trust each company's reported ultimate parent. **Graph walk** = follow direct parents upward until the chain ends. A company is in a group *by field* if it names the head as its ultimate parent, and *by chain* if its direct-parent chain reaches the head.

## Headlines

- Of 39,287 group heads, **6,396** (16.3%) have a different member list by field than by chain. 2,475 of them differ for a reason other than "the company reports no direct parent, so its chain cannot be checked".
- 18,465 company-to-group links exist only in the field: 13,709 cannot be checked (no direct parent), 2,605 are explained by the data, 2,051 involve a lapsed record, 2 in a loop and **98 are unexplained**. 2,169 links exist only on the chain.
- A bank rolling up by the field would put **4,758 of 120,366 checkable companies (4.0%)** in a group their chain does not reach, and would miss 2,136 companies whose chain does reach a group head they do not name.
- A lookup of the direct parent alone cannot settle 26,298 checkable companies (21.8%); 7,100 need three or more hops. Most flagged companies are one hop from the break: only 1,077 of the 4,754 flagged and 18 of the 98 unexplained conflicts need two or more.
- A cheaper shortcut, "does my direct parent name the same ultimate parent?", passes 273 of the 2,165 flagged companies that are not `BENIGN_GAP` (12.6%), including 255 `STALE` and 18 of the 98 unexplained conflicts. Only the walk shows the head is not on the chain.

## 1. Group membership: field vs chain

| | Groups |
|---|---:|
| Group heads (someone's reported ultimate parent) | 39,287 |
| Same members by field and by chain | 32,891 |
| Different | 6,396 |
| ...only because some members have no direct parent | 3,921 |
| ...for another reason (chain-only members, or field-only members that can be checked) | 2,475 |
| Groups with at least one chain-only member | 1,008 |
| Groups with at least one unexplained conflict member | 46 |
| Different member list but same size | 97 |

**In the field group but not reachable by chain** (company, group head) links:

| Reason | Links | Groups |
|---|---:|---:|
| No direct parent reported (cannot be checked) | 13,709 | 5,064 |
| Chain stops at an owner with no ID, which names the same head (`BENIGN_GAP`) | 2,589 | 662 |
| Chain stops at a foreign branch whose head office reaches the head (`BRANCH_GAP`) | 16 | 11 |
| A record on the way is lapsed or retired (`STALE`) | 2,051 | 1,049 |
| Ownership loop (`CYCLE`) | 2 | 2 |
| **Unexplained conflict (`LIVE_CONFLICT`)** | 98 | 46 |
| **Total** | **18,465** | |

**On the chain but not in the field group:**

| Reason | Links | Groups |
|---|---:|---:|
| Company reports no ultimate parent at all | 889 | 547 |
| Names a head lower on its own chain; the chain goes on up to this one (`OVERSHOOT`) | 238 | 131 |
| Names a head above this one, which is a middle head (normal nesting) | 450 | 72 |
| Names a head its chain never reaches | 592 | 323 |
| **Total** | **2,169** | |

Verdicts of the "names a head its chain never reaches" links: BENIGN_GAP 15, LIVE_CONFLICT 2, STALE 575.

Named examples: ソフトバンクグループ株式会社 98 by field, 53 by chain; THE GOLDMAN SACHS GROUP, INC. 550 by field, 438 by chain; MORGAN STANLEY 1,017 by field, 775 by chain.

**Top 10 groups by size gap** (field count minus chain count). `Field-only` columns split the field-only members by reason: no direct parent / explained / lapsed / loop / unexplained.

| Group | By field | By chain | Gap | No direct parent | Explained | Lapsed | Loop | Unexplained | Chain-only |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BROOKFIELD CORPORATION | 433 | 154 | +279 | 180 | 60 | 39 | 0 | 0 | 0 |
| MORGAN STANLEY | 1,017 | 775 | +242 | 27 | 209 | 8 | 0 | 0 | 2 |
| STARWOOD REAL ESTATE INCOME TRUST, INC. | 159 | 10 | +149 | 43 | 106 | 0 | 0 | 0 | 0 |
| THE GOLDMAN SACHS GROUP, INC. | 550 | 438 | +112 | 75 | 32 | 6 | 0 | 0 | 1 |
| Johnson & Johnson | 209 | 102 | +107 | 107 | 0 | 0 | 0 | 0 | 0 |
| MEDIOBANCA - BANCA DI CREDITO FINANZIARIO S.P.A. | 1 | 105 | -104 | 0 | 0 | 0 | 0 | 0 | 104 |
| ABB Ltd | 125 | 35 | +90 | 54 | 25 | 11 | 0 | 0 | 0 |
| TotalEnergies SE | 222 | 137 | +85 | 57 | 26 | 2 | 0 | 0 | 0 |
| PFIZER INC. | 148 | 64 | +84 | 50 | 31 | 3 | 0 | 0 | 0 |
| ABBOTT LABORATORIES | 142 | 58 | +84 | 81 | 3 | 0 | 0 | 0 | 0 |

Groups with the most unexplained members: Lux Blue HoldCo S.à r.l. 16 (field 41, chain 25); IIF Int'l Holding SCSp 9 (field 32, chain 0); APOLLO GLOBAL MANAGEMENT, INC. 8 (field 23, chain 7); ΕΘΝΙΚΗ ΤΡΑΠΕΖΑ ΤΗΣ ΕΛΛΑΔΟΣ Α.Ε. 5 (field 41, chain 35); CENTAURO S.R.L. 5 (field 6, chain 1).

2,475 groups differ beyond the unchecked members; 184 heads are themselves owned by someone (their field group is a middle of a bigger chain).

## 2. Exposure roll-up

134,075 companies report an ultimate parent; 120,366 also report a direct parent (checkable) and 13,709 do not.

**Attributed by the field to a group the chain does not reach:**

| Verdict | Companies |
|---|---:|
| `BENIGN_GAP` | 2,589 |
| `BRANCH_GAP` | 16 |
| `STALE` | 2,051 |
| `LIVE_CONFLICT` | 98 |
| `CYCLE` | 4 |
| **Total** | **4,758** (4.0% of checkable) |

`BENIGN_GAP` and `BRANCH_GAP` are probably right: the data explains the break. `STALE` is a record to refresh. Only `LIVE_CONFLICT` has no explanation. The point is that the field alone cannot tell these apart.

**Chain reaches a group head the company does not name** (the roll-up would miss them):

| Class | Links | Companies | Links to a head that is itself a top | Companies |
|---|---:|---:|---:|---:|
| Company reports no ultimate parent at all | 889 | 878 | 873 | 873 |
| Names a head lower on its own chain; the chain goes on up to this one (`OVERSHOOT`) | 238 | 221 | 191 | 191 |
| Names a head above this one, which is a middle head (normal nesting) | 450 | 450 | 0 | 0 |
| Names a head its chain never reaches | 592 | 587 | 582 | 582 |
| **Total** | **2,169** | **2,136** | **1,646** | **1,646** |

A company can appear in several rows (one per group head it reaches), so companies are counted once in the total only.

## 3. Hops

Chain length = hops from the company to its farthest owner (shortest path). Hops needed to decide a verdict = hops to the reported ultimate parent if the chain reaches it, else the full chain length (the whole chain has to be walked to show the parent is not on it). A one-hop lookup of the direct parent answers only the ones that need 1.

Chain length 0 is a company whose only direct parent is itself (2 companies, loops).

| Chain length | Companies | Share | `OK` | `OVERSHOOT` | Flagged | Loop |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 2 | 0.0% | 0 | 0 | 0 | 2 |
| 1 | 93,824 | 77.9% | 90,145 | 0 | 3,677 | 2 |
| 2 | 19,368 | 16.1% | 18,426 | 182 | 760 | 0 |
| 3 | 4,457 | 3.7% | 4,152 | 61 | 244 | 0 |
| 4 | 1,950 | 1.6% | 1,881 | 13 | 56 | 0 |
| 5 | 468 | 0.4% | 453 | 1 | 14 | 0 |
| 6 | 196 | 0.2% | 193 | 0 | 3 | 0 |
| 7 | 56 | 0.0% | 56 | 0 | 0 | 0 |
| 8 | 40 | 0.0% | 40 | 0 | 0 | 0 |
| 9 | 5 | 0.0% | 5 | 0 | 0 | 0 |

| Hops needed to decide | Companies |
|---:|---:|
| 0 | 2 |
| 1 | 94,066 |
| 2 | 19,198 |
| 3 | 4,398 |
| 4 | 1,938 |
| 5 | 467 |
| 6 | 196 |
| 7 | 56 |
| 8 | 40 |
| 9 | 5 |

| Verdict | Needs 2 or more hops | Needs 3 or more hops |
|---|---:|---:|
| `OK` | 25,206 | 6,780 |
| `OVERSHOOT` | 15 | 3 |
| `BENIGN_GAP` | 568 | 189 |
| `BRANCH_GAP` | 0 | 0 |
| `STALE` | 491 | 114 |
| `LIVE_CONFLICT` | 18 | 14 |
| `CYCLE` | 0 | 0 |
| **Total** | **26,298** | **7,100** |

## 4. Other

- **Parent agrees, chain does not.** For 2,861 of 4,754 flagged companies (60.2%) a direct parent names the same ultimate parent as the company, so a "does my parent say the same?" check clears them. By verdict: `BENIGN_GAP` 2,588 of 2,589, `BRANCH_GAP` 0 of 16, `STALE` 255 of 2,051, `LIVE_CONFLICT` 18 of 98. Most `BENIGN_GAP` cases pass by construction (the chain top names the head); the useful part is the others: only walking the whole chain shows the head is not on it.
- **Where the gap sits.** Chain length of the 98 unexplained conflicts: 1 hop: 80, 2 hops: 4, 3 hops: 1, 4 hops: 9, 5 hops: 4. The chain stops 2 or more hops above the company for 18 (18.4%) and 3 or more for 14 (14.3%); for 18 of those 18 the direct parent names the same ultimate parent as the company, so the break is invisible one hop up.
- Heads that are themselves owned: 184 of 39,287. For the 257 `OVERSHOOT` companies the field stops at one of these.

## Method and cross-checks

- Store opened read-only. Cypher side: `audit.verdicts` (`verdicts.cypher`), chain pairs (`ANY SHORTEST ... {1,50}` with hop count), the two relationship lists, and one query that computes field and chain counts for every head at once.
- Reference side: the store is dumped to CSV, read with `reference.load`, verdicts from `reference.verdict`, chains by BFS (each BFS member set is asserted equal to `reference.chain`).
- Both sides' tables go through the same counting function, and all 383 numbers in `results.json` are equal (120,366 verdicts, 166,959 chain pairs compared).
- The per-head counts from the single Cypher query (all 39,287 heads) equal the Python tally for every head. `group.cypher` (what `pc group` runs) on the top 10 groups gives the same field and chain counts: 10 of 10 match.
- Group tests: `tests/test_flatfield.py` (fixture graph with known answers, and the real store against `results.json`).

## Limits

- "Chain" is the GLEIF accounting-consolidation direct-parent chain loaded in the store (ACTIVE links only; fund relationships left out). It is not legal or beneficial ownership.
- 13,709 companies report an ultimate parent and no direct parent. The walk cannot say anything about them, so the field-only counts for "no direct parent" are a floor on the field's problems, not a measure of them.
- A company is never counted as a member of its own group by chain. Two companies name themselves as ultimate parent and have a direct parent; they get the verdict the audit gives them.
- Hops count shortest paths. A company with several parents has several paths; the chain length is the farthest owner's shortest distance.
- "Parent agrees" tests whether any direct parent names the same ultimate parent; it is one simple alternative to a full walk, not the only possible shortcut.
