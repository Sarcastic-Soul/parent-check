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

Terminal 2:

```bash
export DO_NOT_TRACK=1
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

Not needed. Needs Docker, about 0.5 GB of image and 0.5 GB of data, and about
2 minutes the first time (tested with `neo4j:2026`, version 2026.10.2).

```bash
neo4j/load.sh                    # neo4j-admin import of data/csv/<newest>, starts Neo4j, adds constraints
export NEO4J_URI=http://127.0.0.1:7474 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=parent-check-demo NEO4J_DATABASE=neo4j
.venv/bin/python -m parent_check.sync run 335800YLT7FVL71YN622 --dest data/tata.rl --real
docker compose -f neo4j/docker-compose.yml stop     # stop (data kept); add `down -v` to delete the volume
```

Use `NEO4J_PASSWORD=... neo4j/load.sh` to pick another password. Browser at
http://127.0.0.1:7474.

Neo4j 5.26 (`NEO4J_IMAGE=neo4j:5.26`): `pull` works, `push` fails with
`HTTP 415 Unsupported Media Type`, because `relate push` 1.5.0 sends the
versioned content type `application/vnd.neo4j.query.v1.2`. Use 2026.x.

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
their direct-parent ancestors, and the `DIRECT_PARENT` / `ULTIMATE_PARENT`
edges that start at those. That is enough to give each member the same
verdict it has in the full register (tested). The query is `sync.pull_query()`:
plain variable-length paths, so it runs on Neo4j 5 and later.

Measured (this laptop, stand-in registry, 185,456 entities):

| Group | Entities pulled | Edges | `pull_group` | File |
|---|---|---|---|---|
| Tata Sons | 72 | 136 | 0.9 s | 160 KB |
| Goldman Sachs | 558 | 1,026 | 1.3 s | 1.2 MB |
| Morgan Stanley | 1,024 | 2,011 | 1.8 s | 2.5 MB |

On Neo4j 2026.10 in Docker: Tata Sons 3.1 s (first query), Morgan Stanley 0.8 s;
push of 1 finding 2.7 s.

## Notes

- `relate pull` skips fulltext indexes and (on some sources) uniqueness
  constraints. `pull_group` recreates `entity_name`, `entity_lei`, `finding_id`.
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
