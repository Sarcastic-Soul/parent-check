# Parent Check

Who really owns this company? Parent Check loads the global company-ownership register (GLEIF, 185,456 companies) into Relate, walks each company's chain of owners, and shows where that chain disagrees with the top owner the company reports, with the path as proof.

[![tests](https://github.com/Sarcastic-Soul/parent-check/actions/workflows/test.yml/badge.svg)](https://github.com/Sarcastic-Soul/parent-check/actions/workflows/test.yml)

- **Try it in your browser, no install:** https://sarcastic-soul.github.io/parent-check/ (WebAssembly; nothing leaves your tab)
- **Demo video (2 min):** https://youtu.be/zqF0HDO_0rw
- **The graph itself:** [`store/gleif.rl`](store/gleif.rl), one 16 MB file, committed

## Use case

Banks, payment firms and their AI agents add up risk by a company's **ultimate parent**, the company at the top of its group: for sanctions screening, credit limits and know-your-customer checks. The register run by GLEIF gives two answers for every company: its **direct parent** (the owner one step up) and its **ultimate parent**. Most tools read the ultimate-parent field and trust it.

The two answers should agree: follow direct parents up and you should reach the ultimate parent. Parent Check follows them for every company. On the 2026-12-08 register:

| Verdict | Count | What it means |
|---|---:|---|
| Chain matches (`OK`) | 115,351 | The chain of direct parents ends at the reported ultimate parent |
| Chain goes past it (`OVERSHOOT`) | 257 | The chain reaches the reported ultimate parent and keeps going up |
| Explained: owner has no ID (`BENIGN_GAP`) | 2,589 | The chain stops at a company whose owner has no LEI or is not made public, and that company names the same ultimate parent |
| Explained: foreign branch (`BRANCH_GAP`) | 16 | The chain stops at an international branch whose head office leads to the ultimate parent |
| Out-of-date record (`STALE`) | 2,051 | Some record on the way has a lapsed or retired LEI |
| **Unexplained conflict (`LIVE_CONFLICT`)** | **98** | Every record is current, the ultimate parent is not on the chain, and nothing in the data explains it |
| Ownership loop (`CYCLE`) | 4 | Following direct parents comes back to the same company |

A check that reads the field alone cannot see any of this; one that only compares the two fields flags 4,754 companies. Parent Check explains 4,656 of them and leaves **98 for a person**, each with its path.

**Why walk the graph at all?** Grouping companies by the ultimate-parent field gives a different member list than walking the chain for 6,396 of the register's 39,287 groups (16%): Morgan Stanley has 1,017 members by the field and 775 by chain, SoftBank Group 98 and 53. A bank adding up exposure by the field would put 4,758 companies in a group their chain does not reach, and miss 2,136 whose chain reaches a group they do not name. 26,298 checkable companies need two or more hops to settle, and 7,100 need three or more; the longest chain is 9 ([details, every number computed two ways](eval/flatfield/results.md)).

**Are the 98 real?** We checked 40 of them, sampled across groups, against public sources (UK Companies House, company annual reports). For **26 of 40 (65%, 95% interval 50 to 78%) the sources show a real owner that GLEIF's chain is missing**. 1 claim was out of date, 3 were legitimate structures, and 10 we could not settle ([method, sources per row](eval/adjudication/results.md)). Some examples:

- National Bank of Greece's 2025 annual report shows NBG Cyprus at 100% and Stopanska Banka at 94.64%. GLEIF removed both parent links between the November and December publishes, so 5 companies below them now point at a top owner their chain no longer reaches.
- Companies House lists SoftBank Group Corp as the 75%+ owner of SoftBank Group Capital, where GLEIF's chain stops with "owner not made public".
- 25 of the 98 chains stop at UK VENTIENT FINCO LIMITED: 16 UK wind farms that name Lux Blue HoldCo as their ultimate parent and 9 Spanish wind companies that name IIF Int'l Holding, so two missing links explain a quarter of the list.

**Does GLEIF fix them?** On GLEIF's own register from 89 days earlier, 25% of the unexplained conflicts had changed by today (15% fixed outright), against 1.4% of matching records. Counting one unit per group, that is 9.2 times the background rate (95% interval 5.9 to 14.3; [details](eval/timesplit/results.md)). The flags as first computed (110 unexplained conflicts and 2,055 out-of-date records, before the foreign-branch rule explained 12 of the 110) are frozen with a SHA-256 ([`frozen-20261208.csv`](eval/timesplit/frozen-20261208.csv), [`.sha256`](eval/timesplit/frozen-20261208.sha256)) to re-check against a later publish.

**Can it suggest the fix?** For each conflict, `pc suggest` lists the links that would close the gap: the reported ultimate parent itself, then members of its group. `pc whatif --add-link` tests one in a transaction. Back-tested on the September register, all 17 conflicts GLEIF later fixed were fixed with a link on our shortlist (16 of them straight to the ultimate parent). On today's 98, one suggested link per chain top would resolve 88 with no new conflicts; the 10 left are 9 companies under UK VENTIENT FINCO that name a second ultimate parent, and 1 with no candidate ([details](eval/suggest/results.md)). A hit is close to built in, since any fix must reach the reported parent; the value is the short list and the tested effect, not a prediction. The full list, grouped by chain top, with suggested links and source evidence: [`reports/live-conflicts-20261208.md`](reports/live-conflicts-20261208.md) (CSV alongside).

The relationships that matter: `DIRECT_PARENT` chains (up to 9 hops deep in this data), the `ULTIMATE_PARENT` claim, `BRANCH_OF` links to head offices, and the reporting exception on the company where a chain stops.

## How it uses Relate

- **Mode: single file.** `store/gleif.rl` (16 MB) holds today's register; `store/history.rl` (17 MB) holds three publishes (2026-09-09, 2026-11-08, 2026-12-08) in one graph.
- **Why this mode:** the register is a published snapshot, so one file is the unit you version, commit, copy to a laptop and hand to an agent. Judges run on the exact graph we measured. Anything that writes (what-if) works on a throwaway `relate clone`, so the committed file stays byte-identical.
- **What the graph models:** `(:Entity {lei, name, country, regStatus, directException, ...})` with `-[:DIRECT_PARENT]->`, `-[:ULTIMATE_PARENT]->` and `-[:BRANCH_OF]->`. 185,456 nodes, 262,134 relationships.

| Relate feature | What it does here | Where |
|---|---|---|
| `relate import` (neo4j-admin CSV headers) | Whole register into a `.rl` in about 3 s | [`build.py`](src/parent_check/build.py) |
| Quantified paths `{1,50}` with `ANY SHORTEST` | Every chain walk, every verdict | [`verdicts.cypher`](src/parent_check/queries/verdicts.cypher), [`check.cypher`](src/parent_check/queries/check.cypher) |
| Path filters on relationship properties | Walk the chain as of a past publish: `(()-[r:DIRECT_PARENT WHERE $s IN r.snaps]->()){1,50}` | [`history_verdicts.cypher`](src/parent_check/queries/history_verdicts.cypher), [`history.py`](src/parent_check/history.py) |
| Fulltext index (accent folding) with fuzzy retry | "osterreich siemens" finds "Siemens Aktiengesellschaft Österreich"; typos still match | [`search.cypher`](src/parent_check/queries/search.cypher), [`build.py`](src/parent_check/build.py) |
| Unique constraint on `lei` | Rejects duplicate companies | [`build.py`](src/parent_check/build.py) |
| Transactions (`autocommit=False` ... `rollback()`) | "What if this owner is removed / this link is added?" re-runs the verdicts, then rolls back | [`whatif.py`](src/parent_check/whatif.py), [`suggest.py`](src/parent_check/suggest.py) |
| Read-only connections and `statement_timeout` | Agents can run their own Cypher; the engine refuses writes and stops runaway queries at 2 s | [`mcp_server.py`](src/parent_check/mcp_server.py) |
| `relate pull` / `relate push` (Query API) | Pull one group from a central Neo4j into a local file, check it offline, push findings back. Run against real Neo4j 2026.10.2 | [`sync.py`](src/parent_check/sync.py), [`docs/neo4j-run.md`](docs/neo4j-run.md) |
| `@relate/relate-wasm` | The same `.cypher` files in the browser on a 12k-company slice, including suggested-fix tests and a history view | [`web/`](web/) |
| MCP | Agent tools over the same queries | [`mcp_server.py`](src/parent_check/mcp_server.py) |

Every answer in every surface (CLI, MCP, web page, tests) comes from a file in [`src/parent_check/queries/`](src/parent_check/queries/).

## Setup and run

Prerequisites: Linux or macOS, [uv](https://docs.astral.sh/uv/) (it fetches Python 3.13 if you do not have it; 3.11+ works), and the Relate CLI (1.6.0 or 1.5.0; the store and Python package `relate-db` 1.6.0 work with both):

```bash
curl -sSfL https://relatedb.ai/install.sh | bash      # Relate CLI (or: brew install relatedb/tap/relate)
export DO_NOT_TRACK=1                                 # turn off Relate's usage metrics
git clone https://github.com/Sarcastic-Soul/parent-check && cd parent-check
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e '.[dev]'
```

First results, on the committed store (no download, no API key):

```bash
.venv/bin/pc check "Glenkerie Wind Farm"          # one company: chain, reported top owner, verdict, reason
.venv/bin/pc audit                                # verdict counts for the whole register (~15 s)
.venv/bin/pc group "Tata Sons"                    # group members by chain vs by the ultimate-parent field
.venv/bin/pc whatif 213800OGSE3XN3HYLZ95          # remove an owner in a transaction, compare verdicts, roll back
.venv/bin/pc suggest 21380018R31CY58TNW27         # likely missing links for a conflict, each tested in a transaction
.venv/bin/pc history diff "Australia and New Zealand Banking Group" --from 2026-09-09
                                                  # what changed in a group between two publishes
.venv/bin/pc connect 549300ZHPISVPN0QZ116 549300VE1VLZB8T28366   # how two companies are linked
.venv/bin/pc report                               # export the 98 unexplained conflicts to reports/ (md + csv, ~40 s)
.venv/bin/python -m pytest -q                     # 200+ tests (~4 min), incl. Cypher vs an independent Python audit on all 120,366
```

Agent tools (MCP over stdio), for Claude Code or any MCP client. The `relate` CLI must be on the server's `PATH` (it is used for `relate clone`):

```json
{"mcpServers": {"parent-check": {"command": "/abs/path/parent-check/.venv/bin/python",
  "args": ["-m", "parent_check.mcp_server", "--store", "/abs/path/parent-check/store/gleif.rl"]}}}
```

Tools: `search_entity`, `check_parent`, `group_members`, `connect_entities`, `what_if_remove`, `suggest_fix`, `what_if_add_link`, `entity_history`, `group_diff`, `audit_summary`, `run_cypher` (read-only, 2 s limit). `check_parent` and `group_members` take an LEI or a company name. Most calls return in well under a second; `audit_summary`, `what_if_*` and `suggest_fix` take 10 to 15 s, and the first history call about 30 s while it makes its private copy of the history store, so give the client a timeout of 60 s or more.

<details>
<summary>Central registry (Neo4j), browser page, rebuild from fresh GLEIF data</summary>

**Central registry.** Pull one group from a central Neo4j into a local file, check it offline, push findings back as `:Finding` nodes. Commands, timings and a real run against Neo4j 2026.10.2 in Docker are in [`neo4j/README.md`](neo4j/README.md) and [`docs/neo4j-run.md`](docs/neo4j-run.md). `neo4j/serve-standin.sh` runs the same flow on `relate serve --http`, with no Docker.

**Browser page locally:** `cd web && python3 -m http.server 8080`, then open http://localhost:8080.

**Rebuild from fresh GLEIF data** (about 7 minutes, ~1 GB download, CC0):

```bash
.venv/bin/python -m parent_check.fetch          # latest golden copy into data/raw/
.venv/bin/python -m parent_check.build --force  # CSVs + relate import -> store/gleif.rl
.venv/bin/pc history build --force              # history store from every data/csv/<publish> folder
```

</details>

## Where the data lives

- **Persistent store:** [`store/gleif.rl`](store/gleif.rl), with source URLs and counts in [`store/gleif.json`](store/gleif.json).
- **History store:** [`store/history.rl`](store/history.rl) (three publishes), counts in [`store/history.json`](store/history.json).
- Browser slice: [`web/data/`](web/data/) (12k companies: every flagged one with its chains, the groups they name, and a few large groups; `history.json` for the ANZ history view).
- Evaluations: [`eval/`](eval/). Raw GLEIF files are not committed (`data/` is rebuilt by `fetch`).

## For judges

| Criterion | Where to look |
|---|---|
| Relate and connected context | The feature table above; `pc check`, `pc history diff`, the [web page](https://sarcastic-soul.github.io/parent-check/) |
| Functionality | `pc` commands above; 200+ tests, run on every push ([CI](.github/workflows/test.yml)), including every README command; [real Neo4j run](docs/neo4j-run.md) |
| Usefulness | [40 conflicts checked against public sources](eval/adjudication/results.md); [time split](eval/timesplit/results.md); [agent test](eval/agent/results.md) |
| Docs and reproducibility | Setup above runs on the committed store; every number in this README has a script in `eval/` |
| Creativity | A self-consistency audit of a global register, with time travel and suggested fixes, all in one file |

## How we know it is right

- **Two independent implementations agree.** [`reference.py`](src/parent_check/reference.py) applies the same rules in plain Python. A test (offline, from the committed store) checks that Cypher and Python give the same verdict for all 120,366 companies. This proves the Cypher does what the rules say; the source check above tests whether the rules find real problems.
- **Browser = native.** The WebAssembly page gives the same verdicts as native Relate on all 7,784 checked companies in its slice, and the suggested-fix numbers match native ([`tests/web_parity.mjs`](tests/web_parity.mjs)).
- **Past = past.** The history store's verdicts at each of the three dates match the Python audit run on that date's files, pair for pair.
- **Pulled group = full register.** Verdicts on a group pulled through `relate pull` from real Neo4j equal the full store's for Ventient, Tata Sons, Goldman Sachs and Morgan Stanley.
- **Agents.** Same questions, model and prompt; only the tools differ: the public GLEIF REST API, or Parent Check's tools over Relate. On group and what-if questions the API agent needs a median of 20 to 46 tool calls (up to 250 calls or 5 minutes); with the graph it needs 2 to 3. Accuracy was close (Haiku 99% vs 100%, Sonnet 97% vs 100%), because a patient agent can walk the API one company at a time. On the 28 largest groups (154 to 775 companies on the chain) that patience runs out: with the API, Haiku got 75% and Sonnet 79% right at a median of 276 and 150 calls; with the graph, both got 28 of 28 in a median of 3 calls, about 10 times faster. 316 runs in total ([`eval/agent/results.md`](eval/agent/results.md)).

## Honest limits

- GLEIF consolidation is accounting-based, not legal or beneficial ownership. Parent Check finds where GLEIF's records disagree with each other; it says nothing beyond them.
- A verdict is a rule, not proof of error. "Unexplained conflict" means the data cannot explain the gap. The source check above was done by an AI agent reading public pages; 17 of the 26 missing links rest on a primary source, the rest on secondary ones.
- Only `ACTIVE` accounting-consolidation relationships are loaded; fund relationships are left out. 13,709 companies report an ultimate parent but no direct parent, so they cannot be checked.
- Branch links exist only in the newest publish, so `BRANCH_GAP` can only be judged as of 2026-12-08. The frozen list was made before that rule existed; 16 of its items are now explained by branch links.
- Relate quirk we hit: a pattern predicate (`EXISTS {}`) inside a list comprehension built a 256 MB value on this graph. [`verdicts.cypher`](src/parent_check/queries/verdicts.cypher) computes chain facts in a `CALL` subquery instead.

## Tools and AI use

- **Relate** 1.6.0 (CLI and Python `relate-db`; also tested with the 1.5.0 CLI, which built the store), `@relate/relate-wasm`, Python 3.13, `mcp` 2.x, pytest, Node for the WebAssembly parity test, Neo4j 2026.10 community in Docker for the registry run.
- **Data:** GLEIF Golden Copy Level 1, Level 2 relationship and reporting-exception files, CC0. Not endorsed by GLEIF or Neo4j.
- **AI:** built with Claude Code (Anthropic Claude models), which wrote most of the code under my direction, ran the data checks, the source check and drafted docs. The agent test uses Claude models through Claude Code in headless mode; Parent Check itself needs no API key.
- **Reused code:** none. Started 2026-12-08.

## License

MIT. GLEIF data CC0.
