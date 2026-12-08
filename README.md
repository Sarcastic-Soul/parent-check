# Parent Check

Who really owns this company? Parent Check walks the global LEI ownership register (GLEIF, 185,456 legal entities) as a graph in Relate, checks each company's chain of direct parents against the ultimate parent it reports, and explains every mismatch with the path that proves it.

- **Try it in the browser, no install:** https://sarcastic-soul.github.io/parent-check/ (WebAssembly, nothing leaves your tab)
- **Demo video (2 min):** `<YouTube link>`
- **Committed graph:** [`store/gleif.rl`](store/gleif.rl) (16 MB, single file)

## Use case

Banks, payment firms and their AI agents roll risk up to a company's **ultimate parent**: sanctions screening, credit exposure, KYC. GLEIF publishes two answers for each company: its **direct parent** (one step up) and its **ultimate parent** (the top of the group). Most tools read the ultimate-parent field and stop there.

The two answers should agree: follow direct parents up and you should land on the ultimate parent. Parent Check follows them, and on the 2026-12-08 register:

| Verdict | Count | What it means |
|---|---:|---|
| OK | 115,351 | The direct-parent chain ends at the reported ultimate parent |
| OVERSHOOT | 257 | The chain passes the reported ultimate parent and keeps going up |
| BENIGN_GAP | 2,589 | The chain stops at an owner with no LEI (`NO_LEI`, `NON_PUBLIC`...), which names the same ultimate parent |
| BRANCH_GAP | 16 | The chain stops at an international branch whose head office is (or chains up to) the ultimate parent |
| STALE | 2,051 | The ultimate parent is off the chain and some record on the way has a lapsed or retired LEI |
| **LIVE_CONFLICT** | **98** | Every record is live, the ultimate parent is not on the chain, and nothing in the data explains it |
| CYCLE | 4 | Following direct parents loops back to the same company |

**4,754 of 120,366 companies (3.9%) name an ultimate parent that is not on their own ownership chain.** A naive check flags all of them. Parent Check shows that most are harmless or stale, and leaves **98 live conflicts** for a person to read, each with its evidence path. Example: Glenkerie Wind Farm (GB) chains up through five UK companies to a holding company that reports its own owner as `NON_PUBLIC`, yet Glenkerie names a Luxembourg company as its ultimate parent.

**Do these flags matter?** We ran the same rules on GLEIF's own published register from 89 days earlier. 15% of the live conflicts from then have since been fixed upstream (the missing link was added), against 1.4% of OK records that changed at all: about 9 times the background rate, counting one unit per ultimate parent ([details](eval/timesplit/results.md)). Today's flags are frozen with a SHA-256 ([`frozen-20261208.sha256`](eval/timesplit/frozen-20261208.sha256)) to re-check after the deadline. (They were frozen before the BRANCH_GAP rule was added; 16 of them are now explained by branch links.)

The relationships that matter: `DIRECT_PARENT` chains (up to 9 hops), the `ULTIMATE_PARENT` claim, `BRANCH_OF` links to head offices, and reporting exceptions on the entity where a chain stops.

## How it uses Relate

- **Mode: single file** (`store/gleif.rl`, 16 MB).
- **Why this mode:** the register is a published snapshot, so one file is the unit you version, commit, copy to a laptop and hand to an agent. Judges get the exact graph we measured. Write work (what-if) runs on a throwaway `relate clone` so the committed file stays byte-identical.
- **What the graph models:** `(:Entity {lei, name, country, regStatus, directException, ...})`, `-[:DIRECT_PARENT]->`, `-[:ULTIMATE_PARENT]->`, `-[:BRANCH_OF]->`. 185,456 nodes, 262,134 relationships.

| Relate feature | Where |
|---|---|
| `relate import` (CSV, neo4j-admin headers): whole register in 3 s | [`build.py`](src/parent_check/build.py) |
| Quantified paths `{1,50}` + `ANY SHORTEST` for every chain | [`queries/verdicts.cypher`](src/parent_check/queries/verdicts.cypher), [`check.cypher`](src/parent_check/queries/check.cypher) |
| Fulltext index on legal names | [`queries/search.cypher`](src/parent_check/queries/search.cypher) |
| Transactions: `autocommit=False` ... `rollback()` for "what if this parent goes" | [`whatif.py`](src/parent_check/whatif.py) |
| MCP: agent tools over the same queries, plus `relate serve --mcp` | [`mcp_server.py`](src/parent_check/mcp_server.py) |
| `relate pull` / `relate push`: group from a central Neo4j to a local file and findings back | [`sync.py`](src/parent_check/sync.py), [`neo4j/`](neo4j/README.md) |
| WebAssembly (`@relate/relate-wasm`) running the same `.cypher` files in the browser | [`web/`](web/) |

Every answer, in every surface (CLI, MCP, web page, tests), comes from one of the files in [`src/parent_check/queries/`](src/parent_check/queries/).

## Setup and run

Prerequisites: Linux or macOS, Python 3.11+, [uv](https://docs.astral.sh/uv/), and the Relate CLI 1.5.0:

```bash
curl -sSfL https://relatedb.ai/install.sh | bash      # Relate CLI (or: brew install relatedb/tap/relate)
export DO_NOT_TRACK=1                                 # turn off Relate's usage metrics
git clone https://github.com/Sarcastic-Soul/parent-check && cd parent-check
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e '.[dev]'
```

First result (uses the committed store, no download, no API key):

```bash
.venv/bin/pc audit                                # verdict counts for the whole register (~10 s)
.venv/bin/pc check "Glenkerie Wind Farm"          # one company: chain, ultimate parent, verdict, reason
.venv/bin/pc group "Tata Sons"                    # group members by chain vs by the ultimate-parent field
.venv/bin/pc whatif 213800OGSE3XN3HYLZ95          # remove a parent in a transaction, diff verdicts, roll back
.venv/bin/python -m pytest -q                     # tests, incl. Cypher vs an independent Python audit
```

Agent tools (MCP, stdio), for Claude Code or any MCP client:

```json
{"mcpServers": {"parent-check": {"command": "/abs/path/parent-check/.venv/bin/python",
  "args": ["-m", "parent_check.mcp_server", "--store", "/abs/path/parent-check/store/gleif.rl"]}}}
```

Tools: `search_entity`, `check_parent`, `group_members`, `what_if_remove`, `audit_summary`, `run_cypher` (read-only).

Central registry flow (pull one group, check offline, push findings back): see [`neo4j/README.md`](neo4j/README.md). Works with `relate serve --http` as a stand-in, no Docker; optionally a real Neo4j.

Browser page locally: `cd web && python3 -m http.server 8080`, open http://localhost:8080.

Rebuild from fresh GLEIF data (about 7 minutes, ~1 GB download, CC0):

```bash
.venv/bin/python -m parent_check.fetch          # latest golden copy into data/raw/
.venv/bin/python -m parent_check.build --force  # CSVs + relate import -> store/gleif.rl
```

## Where the data lives

- **Persistent store:** [`store/gleif.rl`](store/gleif.rl), with its source URLs and counts in [`store/gleif.json`](store/gleif.json).
- Browser slice: [`web/data/`](web/data/) (11k entities: every flagged company with its chains, plus a few large groups).
- Evaluation outputs: [`eval/`](eval/).
- Raw GLEIF files are not committed (`data/` is rebuilt by `fetch`).

## How we know it is right

- **Two independent implementations agree.** [`reference.py`](src/parent_check/reference.py) applies the same rules with plain Python dicts. The test suite checks that Cypher and Python give the same verdict for all 120,366 companies.
- **Browser = native.** The WebAssembly page gives the same verdicts as native Relate on all slice companies ([`tests/web_parity.mjs`](tests/web_parity.mjs)).
- **Pulled group = full register.** Verdicts on a group pulled through `relate pull` equal the same group's verdicts in the full store (7 real groups tested).
- **Time split against GLEIF's own later data**: see above and [`eval/timesplit/results.md`](eval/timesplit/results.md).
- **Agents:** Same questions, same model, same prompt; only the tools differ. Arm A gets the public GLEIF REST API, arm B gets the Parent Check MCP tools over the Relate graph, both through Claude Code headless with every built-in tool off. Accuracy is close: Haiku 99% (71/72) with the API vs 100% (72/72) with the graph; Sonnet 97% (29/30) vs 100% (30/30). Effort is not: on group and what-if questions the API arm needs a median of 20 to 46 tool calls and up to 250 calls or 5 minutes, the graph arm 2 to 3 calls and at most 29 s. 204 runs, $3.62 list price in total ([`eval/agent/results.md`](eval/agent/results.md)).

## Honest limits

- GLEIF consolidation is accounting-based, not legal or beneficial ownership. Parent Check finds where GLEIF's own records disagree; it says nothing about who controls a company beyond them.
- GLEIF already runs a rule that direct and ultimate parents converge. What remains is what gets past it, often because a link is missing above a company.
- Verdicts are rules, not proof of error. A LIVE_CONFLICT means "the data cannot explain this", not "this record is wrong".
- Only `ACTIVE` accounting-consolidation relationships are loaded; fund relationships are left out.
- Relate quirk we hit: a pattern predicate (`EXISTS {}`) inside a list comprehension built a 256 MB value on this graph. [`verdicts.cypher`](src/parent_check/queries/verdicts.cypher) computes chain facts inside a `CALL` subquery instead.

## Tools and AI use

- **Relate** 1.5.0 (CLI, Python `relate-db`, `@relate/relate-wasm`), Python 3.13, `mcp` 2.x, pytest, Node for the WebAssembly parity test. Optional: Neo4j 2026.10 in Docker.
- **Data:** GLEIF Golden Copy Level 1, Level 2 relationship and reporting-exception files, CC0. Not endorsed by GLEIF or Neo4j.
- **AI:** built with Claude Code (Anthropic Claude models), which wrote most of the code under my direction, ran the data checks and drafted docs. The agent evaluation uses Claude models through Claude Code in headless mode; no API key is needed to use Parent Check itself.
- **Reused code:** none. Started 2026-12-08.

## License

MIT. GLEIF data CC0.
