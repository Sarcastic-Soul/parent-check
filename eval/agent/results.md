# Agent evaluation: graph tools vs the GLEIF REST API

Same question, same model, same prompt. Only the tools differ. Arm A can call the public GLEIF REST API (one record or one page of children per call). Arm B can call the Parent Check tools over the Relate graph. Both arms run through Claude Code headless (`claude -p`) with every built-in tool switched off, so the agent has nothing else to use.

## Headline

Strict accuracy: every field of the answer must be right. In brackets: correct/total, then the 95% Wilson interval in percent.

| Model | A: GLEIF REST API tools | B: Parent Check graph tools |
|---|---|---|
| haiku | 99% (71/72; 93 to 100) | 100% (72/72; 95 to 100) |
| sonnet | 97% (29/30; 83 to 99) | 100% (30/30; 89 to 100) |

## By question type

| Model | Type | A: GLEIF REST API tools | B: Parent Check graph tools |
|---|---|---|---|
| haiku | chain_top | 94% (17/18; 74 to 99) | 100% (18/18; 82 to 100) |
| haiku | reaches | 100% (22/22; 85 to 100) | 100% (22/22; 85 to 100) |
| haiku | group_count | 100% (16/16; 81 to 100) | 100% (16/16; 81 to 100) |
| haiku | whatif | 100% (16/16; 81 to 100) | 100% (16/16; 81 to 100) |
| sonnet | chain_top | 100% (7/7; 65 to 100) | 100% (7/7; 65 to 100) |
| sonnet | reaches | 100% (11/11; 74 to 100) | 100% (11/11; 74 to 100) |
| sonnet | group_count | 83% (5/6; 44 to 97) | 100% (6/6; 61 to 100) |
| sonnet | whatif | 100% (6/6; 61 to 100) | 100% (6/6; 61 to 100) |

## By how the entity is named in the question

`lei` gives the 20-character code. `name` gives the legal name and country, so the agent must find the right entity first.

| Model | Asked by | A: GLEIF REST API tools | B: Parent Check graph tools |
|---|---|---|---|
| haiku | lei | 100% (44/44; 92 to 100) | 100% (44/44; 92 to 100) |
| haiku | name | 96% (27/28; 82 to 99) | 100% (28/28; 88 to 100) |
| sonnet | lei | 95% (19/20; 76 to 99) | 100% (20/20; 84 to 100) |
| sonnet | name | 100% (10/10; 72 to 100) | 100% (10/10; 72 to 100) |

## Effort per run (medians)

| Model | Arm | Runs | Tool calls | Turns | Wall time (s) | Cost (USD) | Output tokens | Context tokens read |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| haiku | A | 72 | 8 | 8 | 12 | 0.002 | 1202 | 30264 |
| haiku | B | 72 | 2 | 3 | 13 | 0.002 | 1008 | 13706 |
| sonnet | A | 30 | 7 | 8 | 13 | 0.033 | 1068 | 26600 |
| sonnet | B | 30 | 2 | 3 | 14 | 0.021 | 525 | 6594 |

## Effort by question type

Group and what-if questions need the whole set of companies below an entity. The API returns one page of children per call, so the agent walks the tree call by call; the graph answers with one traversal.

| Model | Type | Arm | Tool calls (median / max) | Wall time s (median / max) |
|---|---|---|---:|---:|
| haiku | chain_top | A | 6 / 8 | 10 / 14 |
| haiku | chain_top | B | 3 / 4 | 13 / 16 |
| haiku | reaches | A | 6 / 9 | 8 / 13 |
| haiku | reaches | B | 2 / 3 | 11 / 15 |
| haiku | group_count | A | 30 / 250 | 21 / 312 |
| haiku | group_count | B | 2 / 3 | 12 / 23 |
| haiku | whatif | A | 30 / 179 | 31 / 286 |
| haiku | whatif | B | 3 / 6 | 16 / 29 |
| sonnet | chain_top | A | 5 / 7 | 10 / 14 |
| sonnet | chain_top | B | 1 / 2 | 15 / 18 |
| sonnet | reaches | A | 6 / 9 | 12 / 14 |
| sonnet | reaches | B | 1 / 2 | 15 / 17 |
| sonnet | group_count | A | 46 / 206 | 50 / 148 |
| sonnet | group_count | B | 2 / 3 | 11 / 13 |
| sonnet | whatif | A | 20 / 173 | 27 / 79 |
| sonnet | whatif | B | 2 / 3 | 12 / 15 |

Total list-price cost reported by Claude Code: haiku arm A: 72 runs, $0.31; haiku arm B: 72 runs, $0.14; sonnet arm A: 30 runs, $2.50; sonnet arm B: 30 runs, $0.68.

## How the failures look

| Model | Arm | Wrong answer | No parsable answer | Hit cost cap or time limit | Tool errors per run (mean) |
|---|---|---:|---:|---:|---:|
| haiku | A | 1 | 0 | 0 | 0.00 |
| haiku | B | 0 | 0 | 0 | 0.03 |
| sonnet | A | 1 | 0 | 0 | 0.00 |
| sonnet | B | 0 | 0 | 0 | 0.00 |

## Examples

Transcripts are summarised (tool calls and the agent's own words). Full transcripts are in `eval/agent/runs/`.

### Arm A, a win: `chain_top-lei-10` (haiku)

Question: Start from the legal entity with LEI 815600C6CAEDE4E49572. Follow its direct-parent links upward: its direct parent, then that parent's direct parent, and so on, until you reach an entity that has no direct parent. Give the LEI of that top entity and the number of direct-parent links you followed to get there.

Expected: `{"top_lei": "5067006E3Q64K70MK708", "hops": 6}`. Agent answered: `{"top_lei": "5067006E3Q64K70MK708", "hops": 6}`. 8 tool calls, 13 s.

```
- call `get_lei_record` {"lei": "815600C6CAEDE4E49572"}
- call `get_direct_parent` {"lei": "815600C6CAEDE4E49572"}
- says: The first hop goes to AVENTRON ITALIA SRL (815600DDE9878AAF7B10). Next I'll check its direct parent.
- call `get_direct_parent` {"lei": "815600DDE9878AAF7B10"}
- call `get_direct_parent` {"lei": "506700TIQ3L1KR6L0120"}
- call `get_direct_parent` {"lei": "5067005GC8V98X3ESW49"}
- call `get_direct_parent` {"lei": "506700G2IZ0U6SMXCB47"}
- call `get_direct_parent` {"lei": "5067007Z8P55CQZ20C27"}
- call `get_direct_parent` {"lei": "5067006E3Q64K70MK708"}
- says: Following direct-parent links from SULMONA ENERGY SRL (815600C6CAEDE4E49572) reaches Primeo Energie Genossenschaft (5067006E3Q64K70MK708), which has no direct parent on record. That is 6 links.

The chain, one link at a time:
1. SULMONA ENERGY SRL (815600C6CAEDE4E49572, IT)
2. AVENTRON ITALIA SRL (815600DDE9878AAF7B10, IT)
3. aventron AG (506700TIQ3L1KR6L0120, CH)
4. aventron Holding AG (5067005GC8V98X3ESW49, CH)
5. Primeo Greenpower AG (506700G2IZ0U6SMXCB47, CH)
6. Primeo Holding AG (5067007Z8P
```

### Arm A, a loss: `chain_top-name-06` (haiku)

Question: Start from the legal entity named "RESPONSABILITY INVESTMENTS AG" (legal address country CH). Follow its direct-parent links upward: its direct parent, then that parent's direct parent, and so on, until you reach an entity that has no direct parent. Give the LEI of that top entity and the number of direct-parent links you followed to get there.

Expected: `{"top_lei": "254900TWUJUQ44TQJY84", "hops": 2}`. Agent answered: `{"top_lei": "254900TWUJUQ44TQJY84", "hops": 3}`. 4 tool calls, 9 s.

```
- call `search_by_name` {"name": "RESPONSABILITY INVESTMENTS AG"}
- call `get_direct_parent` {"lei": "5493009U9WGUNLD67175"}
- call `get_direct_parent` {"lei": "213800TFNC2ZYHSGTN11"}
- call `get_direct_parent` {"lei": "254900TWUJUQ44TQJY84"}
- says: The top entity is **M&G PLC** (LEI 254900TWUJUQ44TQJY84), reached in 3 direct-parent links.

1. RESPONSABILITY INVESTMENTS AG (CH, LEI 5493009U9WGUNLD67175) has direct parent M&G FA LIMITED (GB, LEI 213800TFNC2ZYHSGTN11).
2. M&G FA LIMITED has direct parent M&G PLC (GB, LEI 254900TWUJUQ44TQJY84).
3. M&G PLC has no direct-parent record, so the chain stops there.

The name search returned two entities with similar names. I used the one whose country is CH, as you specified. The other, Global Clima
```

### Arm B, a win: `reaches-name-08` (haiku)

Question: Take the legal entity named "TMG CANADIAN HOLDINGS L.L.C." (legal address country US). It reports an ultimate parent. Follow its direct-parent links upward until you reach an entity with no direct parent. Does that chain pass through the entity that it reports as its ultimate parent (answer true if the reported ultimate parent is anywhere on the chain, false if not)? Also give the LEI of the top entity of the chain.

Expected: `{"reaches_ultimate": false, "top_lei": "549300RJIC678ZPVWG08"}`. Agent answered: `{"reaches_ultimate": false, "top_lei": "549300RJIC678ZPVWG08"}`. 2 tool calls, 12 s.

```
- call `search_entity` {"name": "TMG CANADIAN HOLDINGS L.L.C."}
- call `check_parent` {"lei": "549300UWVKSJYZYDWZ83"}
- says: The chain does not reach the reported ultimate parent.

- **Reported ultimate parent:** MORGAN STANLEY (LEI IGJSJL3JD5P30I6NJZ34)
- **Direct-parent chain upward from TMG CANADIAN HOLDINGS L.L.C. (549300UWVKSJYZYDWZ83):**
  1. TMG CANADIAN HOLDINGS L.L.C. (US)
  2. TRANSMONTAIGNE CANADA HOLDINGS INC. (CA, 549300C8HGVC6HMEVK28)
  3. MORGAN STANLEY CAPITAL GROUP INC. (US, VB7RXNZGO6KVDABYB880)
  4. MORGAN STANLEY DOMESTIC HOLDINGS, LLC (US, 549300RJIC678ZPVWG08). This is the top: it has no direct p
```

## Limits

- The 72 questions were written by us, from our own graph, and the graph tools were built with these kinds of question in mind (a group count, a what-if). A question set written by someone else could favour arm A more. The result says what the graph makes easy, not how agents do on any question about companies.
- Arm A is a fair but plain baseline: seven tools that mirror the public API, one record per call. A cleverer arm A (own caching, own graph built from the bulk files) would be arm B.
- API drift: the store is the 2026-12-08 golden copy and the live API serves the same publish date. We replayed every candidate question against the API and dropped the ones where the two disagreed (0 dropped for API disagreement, 0 for Cypher/Python disagreement). So these results do not measure data drift. They measure effort and accuracy when both sources agree. Details in `drift.json`.
- Small n. Each cell is a handful to a few dozen runs, one attempt each. Intervals are wide; differences under about 20 points inside one question type are not reliable. The model is not deterministic, so a rerun gives slightly different numbers.
- Per-run cost cap and wall-clock limit: a run that hits either is scored wrong. Large groups (hundreds of members) cost arm A many calls, so the cap hits arm A more often. That is part of the real-world cost, but it is a choice we made.
- Strict grading: a count that is off by one is wrong, and so is a right LEI with a wrong hop count.
- Sonnet was run on a 30-question stratified subset only, so its cells are smaller than Haiku's.
- Tools only. Neither arm can browse the web or run code. A real analyst could do more than arm A does here.

# Round 2: large groups

Round 1 groups were small (5 to 300 entities). Round 2 asks about the biggest groups in the store: 154 to 775 entities on the chain. Same prompt, same per-run cost cap, same time limit. Both arms can answer in principle: the live API serves the same data through `direct-children` (for the chain count, one call per parent that has children) and `ultimate-children` (the reported field), with `page[size]` up to 200. A run that hits the cost cap or time limit is reported as "ran out of budget" or "ran out of time", separately from "wrong answer".

Questions:

| Id | Type | Group head | Entities on chain | Name it as ultimate parent | Answer |
|---|---|---|---:|---:|---|
| big_group-lei-01 | big_group | Morgan Stanley | 775 | 1017 | 775 |
| big_group-lei-02 | big_group | HSBC Holdings | 449 | 456 | 449 |
| big_group-name-01 | big_group | Allianz | 405 | 453 | 405 |
| big_group-name-02 | big_group | Siemens | 564 | 575 | 564 |
| big_group-lei-03 | big_group | Aberdeen Group | 367 | 378 | 367 |
| big_group-lei-04 | big_group | AXA | 304 | 319 | 304 |
| big_group_ev-lei-01 | big_group_ev | Citigroup | 704 | 748 | 704 + 3 real members |
| big_group_ev-lei-02 | big_group_ev | BNP Paribas | 519 | 525 | 519 + 3 real members |
| big_group_ev-name-01 | big_group_ev | Lloyds Banking Group | 344 | 347 | 344 + 3 real members |
| big_group_diff-lei-01 | big_group_diff | Morgan Stanley | 775 | 1017 | 244 |
| big_group_diff-lei-02 | big_group_diff | Brookfield | 154 | 433 | 279 |
| big_group_diff-name-01 | big_group_diff | Aegon | 285 | 369 | 87 |
| big_group-lei-05 | big_group | Bank of America | 722 | 760 | 722 |
| big_group-lei-06 | big_group | NatWest Group | 315 | 316 | 315 |
| big_group-name-03 | big_group | UniCredit | 307 | 302 | 307 |
| big_group-lei-07 | big_group | Munich Re | 271 | 263 | 271 |
| big_group-name-04 | big_group | Generali | 264 | 271 | 264 |
| big_group-lei-08 | big_group | Schroders | 262 | 289 | 262 |
| big_group-name-05 | big_group | BPCE | 248 | 275 | 248 |
| big_group-lei-09 | big_group | Credit Agricole | 238 | 250 | 238 |
| big_group-name-06 | big_group | Omnicom | 233 | 236 | 233 |
| big_group-lei-10 | big_group | Standard Chartered | 224 | 226 | 224 |
| big_group-name-07 | big_group | Volkswagen | 192 | 210 | 192 |
| big_group-lei-11 | big_group | Credit Mutuel | 183 | 185 | 183 |
| big_group_ev-lei-03 | big_group_ev | Enel | 179 | 185 | 179 + 3 real members |
| big_group_ev-name-02 | big_group_ev | Vinci | 187 | 222 | 187 + 3 real members |
| big_group_diff-lei-03 | big_group_diff | Bank of America | 722 | 760 | 40 |
| big_group_diff-name-02 | big_group_diff | Allianz | 405 | 453 | 49 |

Types: `big_group` = count on chain; `big_group_diff` = ultimate-parent but not on chain; `big_group_ev` = count plus 3 real examples.

## Round 2 accuracy

| Model | Type | A: GLEIF REST API tools | B: Parent Check graph tools |
|---|---|---|---|
| haiku | all | 75% (21/28; 57 to 87) | 100% (28/28; 88 to 100) |
| haiku | big_group | 83% (15/18; 61 to 94) | 100% (18/18; 82 to 100) |
| haiku | big_group_diff | 20% (1/5; 4 to 62) | 100% (5/5; 57 to 100) |
| haiku | big_group_ev | 100% (5/5; 57 to 100) | 100% (5/5; 57 to 100) |
| sonnet | all | 79% (22/28; 60 to 90) | 100% (28/28; 88 to 100) |
| sonnet | big_group | 89% (16/18; 67 to 97) | 100% (18/18; 82 to 100) |
| sonnet | big_group_diff | 80% (4/5; 38 to 96) | 100% (5/5; 57 to 100) |
| sonnet | big_group_ev | 40% (2/5; 12 to 77) | 100% (5/5; 57 to 100) |

## Round 2 outcomes

| Model | Arm | Correct | Wrong answer | Ran out of budget | Ran out of time | No answer |
|---|---|---:|---:|---:|---:|---:|
| haiku | A | 21 | 6 | 1 | 0 | 0 |
| haiku | B | 28 | 0 | 0 | 0 | 0 |
| sonnet | A | 22 | 6 | 0 | 0 | 0 |
| sonnet | B | 28 | 0 | 0 | 0 | 0 |

## Round 2 effort

Medians over the runs. Cost is the list price reported by Claude Code (a run that hit the cap shows about the cap).

| Model | Arm | Runs | Tool calls (median / max) | Wall time s (median / max) | Cost USD (median / total) |
|---|---|---:|---:|---:|---:|
| haiku | A | 28 | 276 / 777 | 274 / 859 | 0.096 / 5.01 |
| haiku | B | 28 | 3 / 6 | 16 / 57 | 0.002 / 0.08 |
| sonnet | A | 28 | 150 / 293 | 161 / 363 | 0.561 / 18.39 |
| sonnet | B | 28 | 3 / 4 | 14 / 22 | 0.024 / 0.76 |

Wall time leaves out haiku A `big_group_diff-lei-03` (5916 s), sonnet A `big_group_diff-lei-03` (5498 s): longer than the 900 s time limit, so the computer was paused during the run (the agent itself made 87 to 318 calls). Their tool calls and cost are counted.

## Round 2 in short

- Arm A: 77% (43/56; 64 to 86) correct over both models; median 219 tool calls and $0.415 per run; 1 ran out of budget, 0 ran out of time, 12 wrong answers (median miss 3.1% of the true count).
- Arm B: 100% (56/56; 94 to 100) correct over both models; median 3 tool calls and $0.018 per run; 0 ran out of budget, 0 ran out of time, 0 wrong answers.

Notes for round 2:

- Arm A tool change: `get_direct_children` and `get_ultimate_children` now allow `page_size` up to 200, the live API maximum (round 1 capped it at 100). Round 1 runs used the old cap. Arm B is unchanged.
- The chain count has no shortcut in the API: the agent must call `direct-children` on every parent that has children, so a group of 300 to 800 entities takes 200 to 800 calls. The reported-ultimate count alone would be one call (`ultimate-children` returns a total), so it is not asked here. `big_group_diff` needs both lists.
- Heads were picked by rule (no parent of their own, status ISSUED, 150 to 1,500 on the chain, unique name for name questions), then replayed on the live API. Goldman Sachs and Deutsche Bank were dropped because the live API already lists one extra entity under each that the 2026-12-08 store does not have (`drift_big.json`); two other heads replaced them. SoftBank (53 on chain) is below the size range. Morgan Stanley and Bank of America and Allianz appear twice, once as a count and once as a difference.
- API answers are cached on disk (`eval/agent/cache`), so wall time leaves out most live network wait. Tool calls and cost do not depend on that.
- Every run uses the same limits as round 1: Haiku $0.60 per run, Sonnet $1.50 per run, 900 s. Both arms, both models.

## Round 2 per question

Each cell: outcome, tool calls, seconds. `ok` = correct; `wrong` = wrong answer; `budget` = ran out of budget; `time` = ran out of time; `none` = no answer.

| Question | Head | Expected | haiku A | haiku B | sonnet A | sonnet B |
|---|---|---|---|---|---|---|
| big_group-lei-01 | Morgan Stanley | 775 | budget (777 calls, 557s) | ok (2 calls, 19s) | wrong (277 calls, 324s, said 945) | ok (3 calls, 16s) |
| big_group-lei-02 | HSBC Holdings | 449 | ok (471 calls, 512s) | ok (2 calls, 19s) | ok (226 calls, 233s) | ok (3 calls, 22s) |
| big_group-name-01 | Allianz | 405 | wrong (456 calls, 576s, said 404) | ok (4 calls, 22s) | ok (223 calls, 266s) | ok (4 calls, 17s) |
| big_group-name-02 | Siemens | 564 | wrong (13 calls, 43s, said 552) | ok (3 calls, 30s) | ok (71 calls, 124s) | ok (3 calls, 14s) |
| big_group-lei-03 | Aberdeen Group | 367 | ok (370 calls, 198s) | ok (2 calls, 26s) | ok (118 calls, 168s) | ok (3 calls, 13s) |
| big_group-lei-04 | AXA | 304 | ok (328 calls, 384s) | ok (2 calls, 25s) | ok (184 calls, 254s) | ok (3 calls, 12s) |
| big_group_ev-lei-01 | Citigroup | 704 | ok (718 calls, 455s) | ok (3 calls, 16s) | wrong (258 calls, 363s, said 696) | ok (3 calls, 14s) |
| big_group_ev-lei-02 | BNP Paribas | 519 | ok (527 calls, 431s) | ok (3 calls, 16s) | wrong (159 calls, 257s, said 518) | ok (2 calls, 14s) |
| big_group_ev-name-01 | Lloyds Banking Group | 344 | ok (349 calls, 200s) | ok (4 calls, 17s) | ok (67 calls, 88s) | ok (3 calls, 14s) |
| big_group_diff-lei-01 | Morgan Stanley | 244 | wrong (13 calls, 38s, said 0) | ok (5 calls, 27s) | wrong (293 calls, 260s, said 228) | ok (3 calls, 19s) |
| big_group_diff-lei-02 | Brookfield | 279 | ok (369 calls, 855s) | ok (5 calls, 57s) | ok (167 calls, 186s) | ok (3 calls, 18s) |
| big_group_diff-name-01 | Aegon | 87 | wrong (215 calls, 521s, said 83) | ok (5 calls, 21s) | ok (96 calls, 130s) | ok (3 calls, 16s) |
| big_group-lei-05 | Bank of America | 722 | ok (734 calls, 859s) | ok (2 calls, 14s) | wrong (113 calls, 161s, said 720) | ok (2 calls, 14s) |
| big_group-lei-06 | NatWest Group | 315 | ok (316 calls, 274s) | ok (2 calls, 15s) | ok (143 calls, 122s) | ok (3 calls, 15s) |
| big_group-name-03 | UniCredit | 307 | ok (314 calls, 431s) | ok (3 calls, 15s) | ok (77 calls, 73s) | ok (4 calls, 16s) |
| big_group-lei-07 | Munich Re | 271 | ok (273 calls, 302s) | ok (2 calls, 13s) | ok (122 calls, 111s) | ok (3 calls, 15s) |
| big_group-name-04 | Generali | 264 | ok (280 calls, 407s) | ok (3 calls, 15s) | ok (158 calls, 224s) | ok (3 calls, 14s) |
| big_group-lei-08 | Schroders | 262 | ok (267 calls, 128s) | ok (2 calls, 13s) | ok (133 calls, 142s) | ok (3 calls, 13s) |
| big_group-name-05 | BPCE | 248 | ok (253 calls, 117s) | ok (3 calls, 15s) | ok (240 calls, 148s) | ok (3 calls, 15s) |
| big_group-lei-09 | Credit Agricole | 238 | ok (239 calls, 136s) | ok (2 calls, 13s) | ok (212 calls, 245s) | ok (2 calls, 14s) |
| big_group-name-06 | Omnicom | 233 | ok (236 calls, 150s) | ok (3 calls, 16s) | ok (27 calls, 50s) | ok (3 calls, 16s) |
| big_group-lei-10 | Standard Chartered | 224 | ok (226 calls, 150s) | ok (2 calls, 12s) | ok (134 calls, 142s) | ok (2 calls, 14s) |
| big_group-name-07 | Volkswagen | 192 | ok (197 calls, 92s) | ok (3 calls, 15s) | ok (175 calls, 206s) | ok (3 calls, 13s) |
| big_group-lei-11 | Credit Mutuel | 183 | ok (184 calls, 93s) | ok (2 calls, 13s) | ok (82 calls, 111s) | ok (2 calls, 12s) |
| big_group_ev-lei-03 | Enel | 179 | ok (182 calls, 85s) | ok (2 calls, 13s) | ok (183 calls, 92s) | ok (3 calls, 14s) |
| big_group_ev-name-02 | Vinci | 187 | ok (203 calls, 141s) | ok (3 calls, 14s) | wrong (278 calls, 270s, said 188) | ok (3 calls, 13s) |
| big_group_diff-lei-03 | Bank of America | 40 | wrong (318 calls, 5916s, said 37) | ok (6 calls, 24s) | ok (87 calls, 5498s) | ok (3 calls, 19s) |
| big_group_diff-name-02 | Allianz | 49 | wrong (254 calls, 310s, said 47) | ok (3 calls, 19s) | ok (134 calls, 111s) | ok (3 calls, 13s) |

Evidence check (`big_group_ev`): the count must be right and the 3 example LEIs must all be real members of the group.

| Model | Arm | Count right | 3 real examples | Both |
|---|---|---:|---:|---:|
| haiku | A | 5/5 | 5/5 | 5/5 |
| haiku | B | 5/5 | 5/5 | 5/5 |
| sonnet | A | 2/5 | 5/5 | 2/5 |
| sonnet | B | 5/5 | 5/5 | 5/5 |

