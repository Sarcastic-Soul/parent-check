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
