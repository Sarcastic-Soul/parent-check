# Are the LIVE_CONFLICT flags real? A hand check of 40 of the 98

Run on 2026-12-08 against the 2026-12-08 00:00 GLEIF publish (the committed store). One reviewer, an AI agent (Claude), using public sources only.

## Answer

Of 40 sampled conflicts, **26 (65%, 95% interval 50% to 78%)** have outside evidence that the GLEIF chain is missing a real parent that leads to the reported ultimate parent. For 17 of those 26 (42% of the sample) the evidence is a primary document: a company register entry or the company's own annual report. One more (2%) is an out-of-date claim, 3 (8%) are legitimate structures, and 10 (25%) could not be settled.

| Label | Count | Share | Wilson 95% interval |
|---|---:|---:|---|
| MISSING_LINK | 26 | 65% | 50% to 78% |
| STALE_CLAIM | 1 | 2% | 0% to 13% |
| LEGIT_STRUCTURE | 3 | 8% | 3% to 20% |
| UNCLEAR | 10 | 25% | 14% to 40% |
| MISSING_LINK, primary evidence only | 17 | 42% | 29% to 58% |

Re-weighted so each group of the 98 counts for its true size (the sample takes proportionally more from small groups): MISSING_LINK 71%, STALE_CLAIM 1%, LEGIT_STRUCTURE 6%, UNCLEAR 22%. The two views agree. Rebuild both with `python eval/adjudication/rebuild.py summary`.

By what the top of the chain reports about its own parent:

| Top of chain reports | Pairs in the 98 | Sampled | MISSING_LINK | STALE_CLAIM | LEGIT_STRUCTURE | UNCLEAR |
|---|---:|---:|---:|---:|---:|---:|
| NON_PUBLIC | 66 | 16 | 13 | 0 | 0 | 3 |
| NONE (no exception, no parent) | 8 | 7 | 7 | 0 | 0 | 0 |
| NO_LEI | 9 | 7 | 2 | 1 | 0 | 4 |
| NON_CONSOLIDATING | 11 | 6 | 2 | 0 | 3 | 1 |
| NATURAL_PERSONS | 4 | 4 | 2 | 0 | 0 | 2 |

Today's GLEIF API gave the same answer as our snapshot for all 40 pairs (`api_changed` is `no` for every row). This is weak evidence: the API still serves the 2026-12-08 00:00 publish, the same one we hold, so nothing could have changed yet. Re-run `api_check.py` after a newer publish to measure "fixed already".

## What was checked, and how

1. **Population.** All 98 LIVE_CONFLICT pairs, exported read-only from `store/gleif.rl` with the repo's own queries (`export_pairs.py` writes `pairs.csv`: names, countries, chain, chain top, the top's exception).
2. **Sample of 40, fixed seed 20261208** (`rebuild.py select`). Strata are the top's exception. A cluster is one chain top plus one reported ultimate parent. At most 3 pairs per chain top. Stratum quota is the smaller of 7 and what the cap allows; NON_PUBLIC takes the rest (16). Inside a stratum, clusters are shuffled and one pair is taken per cluster per round. Result: 40 pairs from 40 different chain tops. The 25 pairs under UK Ventient Finco are represented by 1 pair, the 8 under Paratus AMC by 3, the 9 Spanish pairs under Ventient by none.
3. **GLEIF API** (`api_check.py`): for each child, the LEI record, direct and ultimate parent, both reporting exceptions, then a walk up the direct-parent links. Compared with the snapshot chain, ultimate parent and exception. At most one request per second; responses cached in `cache/` (git-ignored).
4. **Outside evidence.** Companies House "persons with significant control" pages, group annual reports and consolidated accounts (NBG, ANZ, Finarvedi, Vorwerk, Dentsu, Ecclesiastical), regulator filings, company websites, bond prospectuses, press, and data-aggregator pages. Searches used company names and LEIs only. Reading was split across five parallel AI research agents; I checked the Athlon sale myself.
5. **Labels, strict.** No evidence means UNCLEAR. Each reason starts with `[strong]` (primary filing or the company's own report) or `[medium]` (press, a regulator chart, an aggregator for one step, or a source read only in part). All 40 reasons and sources are in `sample.csv`.

## Examples

**SoftBank.** SB Fast Holdings (Cayman) names SoftBank Group Corp as its ultimate parent. In GLEIF its chain stops at SoftBank Group Capital Ltd, which says its own parent is `NON_PUBLIC`. Companies House lists SoftBank Group Corp as the owner of 75% or more of that company. The owner is named in the UK register; the GLEIF chain just never connects to it.

**The bank that was never sold.** Four Cypriot and Macedonian companies (Cortelians, Pacolia, Ovelicium, Stopanska Leasing) sit under National Bank of Greece (Cyprus) and Stopanska Banka. GLEIF removed those banks' links up to National Bank of Greece last month, so the flags are new. National Bank of Greece's own 2025 annual report still lists the Cyprus bank at 100% and Stopanska Banka at 94.64%. The removal, not the flag, looks wrong. (Why GLEIF removed them, we did not find.)

**Athlon.** Athlon Rental Germany reports Mercedes-Benz Group as its ultimate parent. Its chain stops at Athlon Germany, with a parent that has no LEI. Mercedes-Benz sold Athlon to Arval (BNP Paribas) and the deal closed at the end of July 2026. This is the only stale claim in the sample: the company's own report is out of date, not the chain.

**Orphan mortgage-bond issuers.** Twin Bridges 2023-2 and two Braccan Mortgage Funding issuers name Apollo as ultimate parent through Paratus AMC. Companies House shows each is owned by a holdings company that is itself owned by a corporate share-trustee firm. These look like orphan vehicles owned by a trustee, not Apollo subsidiaries. This is why a conflict is not always an error. We found no statement on how they are consolidated, so we label them LEGIT_STRUCTURE with medium confidence.

Smaller notes: the ANZ pair is a real missing link, but the reported ultimate parent (Australia and New Zealand Banking Group) is itself only the middle layer, because ANZ Group Holdings has been the top since 2023. Fremtind's parent SpareBank 1 Gruppen holds 51.44% and treats it as a sub-group; GLEIF's `NATURAL_PERSONS` exception hides that.

## Suggested README sentence

"We checked 40 of the 98 live conflicts against public sources: for 26 (65%, 95% interval 50% to 78%) the sources show a real owner that GLEIF's chain is missing, 1 was out of date, 3 were legitimate structures, and 10 we could not settle."

Do not write "98 errors". "The data cannot explain it" is what the flag says. This check shows that for about two in three it is the chain that is incomplete.

## Honest limits

- **One reviewer, an AI agent.** No second reader, so no agreement measure. Search results and fetched pages can be wrong or invented; the research agents each reported a page that failed or was read only through search results, and we marked those `[medium]` or UNCLEAR. A person should open the 17 `[strong]` sources before we call this settled.
- **Public sources only.** UNCLEAR (25%) mostly means "private company, paid register". It is not evidence the data is right.
- **Ownership versus consolidation.** GLEIF records accounting consolidation. A company can be owned by its reported ultimate parent yet absent from the chain because it is not consolidated, or the other way round. We counted ownership or group membership as a missing link; a stricter reading would move some `[medium]` items to LEGIT_STRUCTURE or UNCLEAR.
- **The sample is not a simple random draw.** It caps big clusters and over-samples small groups. The re-weighted figures are a check, and their uncertainty is not given. The other 24 pairs under UK Ventient Finco (including the 9 Spanish ones) were not examined; the one sampled pair there (Blackstone Edge Wind Farm) is UNCLEAR.
- **Check on the API is weak** (same publish). No claim of "fixed already" can be made yet.
- **Coverage of this evidence.** 40 of 98 pairs from 40 chain tops; 46 chain tops exist in all.

## Files

- `pairs.csv`: the 98 pairs, `sample_pairs.csv`: the drawn 40, `sample.csv`: labels, reasons, sources, `api_changed`.
- `export_pairs.py`, `rebuild.py` (select, check, summary), `api_check.py`, `api_results.json`.
- `cache/` holds API responses and is git-ignored.
- Test: `tests/test_adjudication.py`.
