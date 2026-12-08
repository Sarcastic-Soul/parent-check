# Central registry: pull a group, check offline, push findings back

Story: a bank keeps the full GLEIF ownership register in Neo4j or Aura (the
registry). A KYC analyst pulls ONE corporate group into a local Relate file,
runs Parent Check offline (verdicts, what-if), then pushes the verdicts back as
`(:Finding {verdict, reason, checkedAt, tool})-[:ABOUT]->(:Entity)`.

```
registry (Neo4j / Aura / stand-in)  --relate pull-->  group.rl  --Parent Check-->  Findings  --relate push-->  registry
```

All commands run from the `parent-check` folder. Relate usage metrics are off
with `DO_NOT_TRACK=1` (the Python code sets it too).

## A. Stand-in registry, no Docker (use this for the demo)

`relate serve --http` speaks the same Query API v2 as Neo4j, on a copy of the
committed store. The copy matters: a served store is locked, so the committed
`store/gleif.rl` is never served.

Terminal 1:

```bash
export DO_NOT_TRACK=1
neo4j/serve-standin.sh          # copies store/gleif.rl to data/registry.rl, serves http://127.0.0.1:17474
```

The port opens about 10 s after the start (about 20 s the first time, while the copy
is made). The script prints `registry stand-in ready on port 17474` when it is open.
Terminal 2 can run `neo4j/serve-standin.sh --wait` first (waits up to 120 s), or use
one terminal: `neo4j/serve-standin.sh --bg` (returns when the port is open),
`neo4j/serve-standin.sh --stop` at the end.

Terminal 2:

```bash
export DO_NOT_TRACK=1
neo4j/serve-standin.sh --wait                # no "Connection refused" in the next command
eval "$(neo4j/serve-standin.sh --env)"       # sets NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD (demo / demopw)

# the whole flow in one go: pull Tata Sons, check, push dry run, push for real
.venv/bin/python -m parent_check.sync run 335800YLT7FVL71YN622 --dest data/tata.rl --real

# or step by step
.venv/bin/python -m parent_check.sync pull  335800YLT7FVL71YN622 --dest data/tata.rl   # relate pull, ~1 s
.venv/bin/python -m parent_check.sync check data/tata.rl                                # writes Finding nodes
.venv/bin/python -m parent_check.sync push  data/tata.rl                                # dry run (default)
.venv/bin/python -m parent_check.sync push  data/tata.rl --real                         # sends

# the analyst now works offline on data/tata.rl
PARENT_CHECK_STORE=data/tata.rl .venv/bin/python -m parent_check.cli audit
```

Look at the findings in the registry:

```bash
curl -s -u demo:demopw -H 'Content-Type: application/json' \
  -d '{"statement":"MATCH (f:Finding)-[:ABOUT]->(e:Entity) RETURN e.lei, e.name, f.verdict, f.reason"}' \
  http://127.0.0.1:17474/db/neo4j/query/v2
```

Stop the server with Ctrl-C in terminal 1. Delete `data/registry.rl` to reset it.

## B. OPTIONAL: a real Neo4j in Docker

Not needed for the demo, but it is tested: the same pull, check, push flow ran
against a real Neo4j `2026.10.2` (community, `neo4j:2026`). A transcript is in
[`docs/neo4j-run.md`](../docs/neo4j-run.md). Needs Docker, about 650 MB of image,
700 MB of data volume and 40 MB of CSV.

```bash
export DO_NOT_TRACK=1
NEO4J_PASSWORD=choose-one neo4j/load.sh     # about 3 min the first time (table below)
export NEO4J_URI=http://127.0.0.1:7474 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=choose-one NEO4J_DATABASE=neo4j
.venv/bin/python -m parent_check.sync run 335800YLT7FVL71YN622 --dest data/tata.rl --real
docker compose -f neo4j/docker-compose.yml down -v    # delete container and data volume
docker image rm neo4j:2026                             # give the 650 MB back
```

Without `NEO4J_PASSWORD` the throwaway default `parent-check-demo` is used (local
only; port 7474 is bound on all interfaces by Docker, so set your own on a shared
network). Browser at http://127.0.0.1:7474.

`neo4j/load.sh` works on a fresh clone that has only `store/gleif.rl`:

1. Exports four CSVs (neo4j-admin headers) from the store to `data/csv/store-export/`
   with `relate --load store/gleif.rl` (read into memory; the store is never opened
   for writing). Skipped when the export is newer than the store. To use ready-made
   CSVs instead (`python -m parent_check.build` writes them): `CSV_DIR=data/csv/<stamp>`.
2. `neo4j-admin database import full` (the `loader` service, compose profile `load`).
3. Starts Neo4j and waits for the healthcheck.
4. Creates the schema (`neo4j/schema.cypher`) and prints the version and counts.

Timings on this laptop (185,456 entities, 262,134 relationships):

| Step | Time |
|---|---|
| CSV export from `store/gleif.rl` | about 13 s |
| `neo4j-admin import` | 76 s (import itself 62 s) |
| Neo4j start until healthy | 47 s |
| `schema.cypher` (2 constraints, fulltext and range index) | 57 s |
| Whole `load.sh` | 3 min 13 s |

Expected end of the output:

```
name, version, edition
"Neo4j Kernel", "2026.10.2", "community"
entities
185456
rel, n
"BRANCH_OF", 163
"DIRECT_PARENT", 127896
"ULTIMATE_PARENT", 134075
```

Same counts as `store/gleif.rl`.

Flow timings against it (warm; the very first query after the import took 44 s
because the store files were cold):

| Step | Time |
|---|---|
| `sync pull` Tata Sons (72 entities, 137 rels) | 0.2 s (Ventient Energy 0.4 s) |
| `sync pull` Goldman Sachs / Morgan Stanley | 0.7 to 1.1 s (once 17 s, right after a write) |
| `sync check` (offline) | 0.2 s |
| `sync push --real` (1 finding) | 3 to 4 s; 15 findings 7 to 10 s (once 73 s) |

A single Cypher statement on the server takes 0.1 to 0.3 s, so the push time is
mostly `relate push`, not Neo4j.

Verdicts of a pulled group equal the full register's verdicts (4 groups checked:
Ventient Energy, Tata Sons, Goldman Sachs, Morgan Stanley; the unit tests
check 10 fixture groups). To run the optional test against your server (it writes
`:Finding` nodes into it):

```bash
PARENT_CHECK_NEO4J_URL=http://127.0.0.1:7474 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=... \
  .venv/bin/python -m pytest -q tests/test_sync.py -k real_neo4j
```

Neo4j 5.26 (`NEO4J_IMAGE=neo4j:5.26`): `pull` works, `push` fails with
`HTTP 415 Unsupported Media Type`, because `relate push` 1.5.0 sends the
versioned content type `application/vnd.neo4j.query.v1.2`. Use 2026.x.
(`neo4j:2026` is the rolling tag for 2026.x; at the time of the test it was 2026.10.2.)

## C. Your own Neo4j or Aura

Load the register once (Aura: Data Importer or `relate push` of the whole store;
the CSVs in `data/csv/<stamp>` use neo4j-admin headers; both untested here). Then
create the schema (`neo4j/schema.cypher`: unique `Entity.lei` and `Finding.id`),
and set the credentials. Never write them to a file in the repo.

```bash
export NEO4J_URI=neo4j+s://<id>.databases.neo4j.io      # https://<host>:<port> or http://127.0.0.1:7474 also work
export NEO4J_USERNAME=neo4j NEO4J_PASSWORD='...' NEO4J_DATABASE=neo4j
.venv/bin/python -m parent_check.sync run <LEI> --dest data/group.rl          # dry-run push only
.venv/bin/python -m parent_check.sync push data/group.rl --real               # when the plan looks right
```

`http://` to a host that is not this machine needs `--allow-plaintext`
(credentials travel in the clear). The registry URL is the Query API (HTTP,
port 7474 or Aura's https), not Bolt.

## What the pull copies

For a group head H: H, every entity whose direct-parent chain reaches H (up to
`--hops`, default 50), every entity that reports H as its ultimate parent, all
their direct-parent ancestors, the head offices of any international branch
(`BRANCH_OF`) in those chains with their own ancestors, and the `DIRECT_PARENT` /
`ULTIMATE_PARENT` / `BRANCH_OF` edges that start at those. That is enough to give each member the same
verdict it has in the full register (tested). The query is `sync.pull_query()`:
plain variable-length paths, so it runs on Neo4j 5 and later.

Measured (this laptop, stand-in registry, 185,456 entities):

| Group | Entities pulled | Edges | `pull_group` | File |
|---|---|---|---|---|
| Tata Sons | 72 | 137 | 0.9 s | 160 KB |
| Goldman Sachs | 558 | 1,026 | 1.3 s | 1.2 MB |
| Morgan Stanley | 1,024 | 2,011 | 1.8 s | 2.5 MB |

Real Neo4j 2026.10 in Docker: see section B.

## Notes

- `relate pull` skips fulltext indexes and (on some sources) uniqueness
  constraints. `pull_group` recreates `entity_name`, `entity_lei`, `finding_id`.
- `sync check` and `sync push` need an existing `.rl`: a typo is an error (exit 1),
  not an empty new store. `push` also refuses a file that was never checked
  (`run sync check first`); a checked group with no findings pushes nothing and warns.
- Pull destination must not exist. A pull that returns nothing (wrong LEI) is
  not an error for Relate; `pull_group` raises `empty pull` and removes the file.
- Findings use `--merge-key Finding:id --merge-key Entity:lei`. Entities already
  in the registry are not touched (`Entity=skip`); findings are replaced, so
  pushing twice does not duplicate. `relate push` never deletes: a finding that
  no longer applies stays in the registry until someone removes it.
- Finding ids are `parent-check:<child LEI>:<reported ultimate LEI>`. Extra
  properties: `group` (head LEI), `ultimate`.
- `relate push --dry-run` shows `SET n = row.props` for the skipped Entity
  statement; nothing is sent for Entity (checked: a local edit to an Entity name
  did not reach the registry).
