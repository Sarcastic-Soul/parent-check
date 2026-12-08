# Agent instructions: parent-check

Hackathon entry for Relate by Neo4j (deadline 2026-12-12 07:30 IST). Plan: `../notes/build-plan.md`.

- Python 3.13 venv at `.venv` (uv). Run tests: `DO_NOT_TRACK=1 .venv/bin/python -m pytest -q`.
- Set `DO_NOT_TRACK=1` for every `relate` CLI call (Relate telemetry is on by default).
- Every answer the product gives comes from a file in `src/parent_check/queries/*.cypher`. CLI, MCP, web page and tests share those files. Do not inline Cypher elsewhere except trivial counts.
- `reference.py` is the independent oracle. Never import `audit.py` from it.
- Relate Python connections are thread-affine and a `.rl` store allows one opener (even read-only). Keep one connection per process; the MCP server runs all calls on one worker thread.
- Transactions: `conn.autocommit = False` ... `conn.rollback()`. Cypher `BEGIN` is a parse error.
- `data/` is gitignored (raw GLEIF files, ~1 GB). `store/gleif.rl` is committed.
- GLEIF data is CC0. Do not imply GLEIF or Neo4j endorsement.
- Plain English in docs. No AI attribution in commits.
