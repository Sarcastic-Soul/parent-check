# Time split: does GLEIF fix what Parent Check flags?

Short answer: rarely, and slowly. After 89 days, 15% of LIVE_CONFLICT pairs were fixed, 0.5% of STALE and 1.0% of BENIGN_GAP. The OK control barely moves, so the flags do get attention, but most of them stay.

## Method

- Three GLEIF golden copy publishes: 2026-09-09 16:00 (89 days before today), 2026-11-08 16:00 (29 days before), and today 2026-12-08 00:00. For each date we took the last publish of that day. Dates are exact, not rounded to 90 and 30.
- Same rules at every date (`reference.py`). Level 1 registration status is taken from the publish of that date, so STALE is judged on what was true then.
- Unit: a pair (child, reported ultimate parent). Every pair is classified at the old date, then looked up today.
- Outcomes today: **fixed** (pair is now OK or OVERSHOOT), **reparented** (child now reports other ultimate parents), **dropped** (child no longer reports both parents, usually because its record left the active data), **broke** (was OK/OVERSHOOT, now flagged), **same**.
- Control: pairs that were OK at the old date. They show how much the data changes anyway.
- Statistics: change rate with a Wilson 95% interval, and a two-proportion z-test against the control. Because pairs that share an ultimate parent change together, we also repeat the test with one unit per ultimate parent, which is the safer number.

## 89 days (2026-09-09 to 2026-12-08)

| Verdict then | Pairs | Fixed | Reparented | Dropped | Broke | Same | Any change (95% CI) |
|---|---:|---:|---:|---:|---:|---:|---|
| LIVE_CONFLICT | 111 | 17 | 7 | 4 | 0 | 83 | 25.2% (18.1 to 34.0) |
| STALE | 2,104 | 11 | 43 | 32 | 0 | 2,018 | 4.1% (3.3 to 5.0) |
| BENIGN_GAP | 2,562 | 26 | 8 | 62 | 0 | 2,466 | 3.8% (3.1 to 4.6) |
| OVERSHOOT | 270 | 0 | 26 | 6 | 0 | 238 | 11.9% (8.5 to 16.3) |
| CYCLE | 5 | 0 | 0 | 2 | 0 | 3 | too few to compare |
| OK (control) | 114,151 | 0 | 203 | 1,309 | 71 | 112,568 | 1.4% (1.3 to 1.5) |

## 29 days (2026-11-08 to 2026-12-08)

| Verdict then | Pairs | Fixed | Reparented | Dropped | Broke | Same | Any change (95% CI) |
|---|---:|---:|---:|---:|---:|---:|---|
| LIVE_CONFLICT | 104 | 7 | 0 | 1 | 0 | 96 | 7.7% (4.0 to 14.5) |
| STALE | 2,055 | 5 | 4 | 13 | 0 | 2,033 | 1.1% (0.7 to 1.6) |
| BENIGN_GAP | 2,600 | 17 | 6 | 33 | 0 | 2,544 | 2.2% (1.7 to 2.8) |
| OVERSHOOT | 252 | 0 | 6 | 1 | 0 | 245 | 2.8% (1.4 to 5.6) |
| CYCLE | 4 | 0 | 0 | 1 | 0 | 3 | too few to compare |
| OK (control) | 115,015 | 0 | 62 | 447 | 39 | 114,467 | 0.5% (0.4 to 0.5) |

## Against the control

Change rate of each flagged class minus the control rate, with the rate ratio, one unit per ultimate parent (the cautious test):

| Window | Class | Difference | Ratio (95% CI) | p |
|---|---|---|---|---|
| 89 days | LIVE_CONFLICT | +22.6 pts | 9.2 (5.9 to 14.3) | <0.0001 |
| 89 days | STALE | +1.1 pts | 1.4 (1.0 to 1.9) | 0.03 |
| 89 days | BENIGN_GAP | +4.8 pts | 2.7 (2.1 to 3.6) | <0.0001 |
| 29 days | LIVE_CONFLICT | +3.0 pts | 3.9 (1.0 to 15.2) | 0.04 |
| 29 days | STALE | +0.8 pts | 1.7 (1.1 to 2.7) | 0.02 |
| 29 days | BENIGN_GAP | +2.2 pts | 3.2 (2.1 to 4.8) | <0.0001 |

The per-pair test gives bigger ratios (for example 18x for LIVE_CONFLICT at 89 days) but treats pairs as independent, which they are not. Full output, including the per-pair test and the verdict each pair has today, is in `20260909-1600_vs_20261208-0000.json` and `20261108-1600_vs_20261208-0000.json`.

## What it means

- GLEIF fixes few of these. After about three months, 83 of 111 LIVE_CONFLICT pairs, 2,018 of 2,104 STALE pairs and 2,466 of 2,562 BENIGN_GAP pairs are unchanged.
- LIVE_CONFLICT is fixed fastest: 15% fixed in 89 days, 6.7% in 29 days. The control changes 1.4% and 0.5% in the same windows. These are real fixes: we opened the cases, and in every one of the 17 the direct parent had gained its own direct parent, so the chain now reaches the reported ultimate parent. Example: the Greek solar and wind companies under `213800UBOO1UXZFFL982` now chain up to `213800T9Y5XCOVRZ4Y57`.
- STALE barely moves (0.5% fixed). Fixing it needs someone to renew a lapsed LEI. When a STALE pair does change, it is mostly because the child now reports a different ultimate parent (43 of 86).
- BENIGN_GAP is fixed at about 1% in 89 days. These stay flagged by a naive check but are expected to stay, since the owner has no LEI.
- The control is not still. About 1.4% of OK pairs change in 89 days, mostly because the child's record left the active data. 71 OK pairs became flagged ("broke"). New problems appear (71) in the same range as old ones are fixed (54 across the three flagged classes), so the flag list does not shrink by itself.

## Limits

- Few events. The 29-day LIVE_CONFLICT result is 7 fixed pairs from one ultimate parent. The 89-day result is 17 pairs from 8 ultimate parents. Treat the percentages as rough.
- Pairs are not independent, so per-pair p-values are too small. Use the per-ultimate rows.
- "Any change" mixes good outcomes (fixed) with neutral ones (a child leaving the data, reparenting). We do not know if a reparented pair is now right. The "excl. dropped" figures in the JSON leave out the children that left.
- Only two old dates and one end date. We did not model time trends or GLEIF's own convergence rule.
- STALE depends on Level 1 status at each date, so a STALE pair can leave STALE because a LEI was renewed, not because a link changed.
- Today's publish is the only end point. The frozen flags (`frozen-20261208.csv`, 110 LIVE_CONFLICT and 2,055 STALE, sha256 in `frozen-20261208.sha256`) can be checked against any later publish with `recheck.py`, which gives a forward test where nothing was tuned after seeing the answer. These flags were frozen under the first rule set, before the BRANCH_GAP rule existed. Under the current rules 16 of the frozen items are explained by GLEIF branch links (12 LIVE_CONFLICT and 4 STALE) and would no longer be flagged. The recheck uses the frozen file as is; the rule change was not tuned on any later data.
- Verdicts come from the pure-Python oracle (`reference.py`), not the Cypher audit.

## Reproduce

```
python -m parent_check.fetch --date 2026-09-09
python -m parent_check.build --raw data/raw/20260909-1600 --csv-only
python eval/timesplit/run.py --old data/csv/20260909-1600 --new data/csv/20261208-0000 --examples 5
python eval/timesplit/recheck.py --new data/csv/<newer_stamp> --old data/csv/20261208-0000
```
