#!/usr/bin/env bash
# OPTIONAL real Neo4j registry: bulk-import the register and start Neo4j (community image).
#   neo4j/load.sh                     # CSVs exported from store/gleif.rl (works on a fresh clone)
#   CSV_DIR=data/csv/20261208-0000 NEO4J_PASSWORD=secret neo4j/load.sh   # use ready-made CSVs
# Without store/gleif.rl the newest data/csv/<stamp> is used.
# Then:  export NEO4J_URI=http://127.0.0.1:7474 NEO4J_USERNAME=neo4j \
#               NEO4J_PASSWORD=${NEO4J_PASSWORD:-parent-check-demo} NEO4J_DATABASE=neo4j
# Stop:  docker compose -f neo4j/docker-compose.yml down   (add -v to delete the data volume)
# Never opens store/gleif.rl for writing: `relate --load` reads it into memory.
set -euo pipefail
export DO_NOT_TRACK=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STORE="$ROOT/store/gleif.rl"
export NEO4J_PASSWORD="${NEO4J_PASSWORD:-parent-check-demo}"
C=(docker compose -f "$ROOT/neo4j/docker-compose.yml")
step() { STEP_T0=$SECONDS; echo ">> $*" >&2; }
done_() { echo "   ($((SECONDS - STEP_T0)) s)" >&2; }

# 1. CSVs in neo4j-admin import format (same layout as `python -m parent_check.build` writes)
if [[ -n "${CSV_DIR:-}" ]]; then
  :
elif [[ -f "$STORE" ]]; then
  CSV_DIR="$ROOT/data/csv/store-export"
  if [[ ! -f "$CSV_DIR/.done" || "$STORE" -nt "$CSV_DIR/.done" ]]; then
    command -v relate >/dev/null || { echo "relate CLI not found (https://relatedb.ai/docs/get-started/install/)" >&2; exit 1; }
    step "export CSVs from $STORE"
    mkdir -p "$CSV_DIR"; rm -f "$CSV_DIR/.done"
    q() { relate --load "$STORE" --max-rows 0 --csv "$1" > "$2"; }   # --max-rows 0: no 100-row cap under an agent harness
    q 'MATCH (e:Entity) RETURN e.lei AS `lei:ID(Entity)`, e.name AS `name:string`, e.country AS `country:string`,
         e.city AS `city:string`, e.jurisdiction AS `jurisdiction:string`, e.category AS `category:string`,
         e.entityStatus AS `entityStatus:string`, e.regStatus AS `regStatus:string`,
         e.directException AS `directException:string`, e.ultimateException AS `ultimateException:string`' "$CSV_DIR/entities.csv" &
    for t in direct:DIRECT_PARENT ultimate:ULTIMATE_PARENT branch:BRANCH_OF; do
      q "MATCH (a:Entity)-[r:${t#*:}]->(b:Entity) RETURN a.lei AS \`:START_ID(Entity)\`, b.lei AS \`:END_ID(Entity)\`,
           r.regStatus AS \`regStatus:string\`, r.start AS \`start:string\`, r.validatedBy AS \`validatedBy:string\`,
           r.lastUpdate AS \`lastUpdate:string\`" "$CSV_DIR/${t%%:*}.csv" &
    done
    wait
    touch "$CSV_DIR/.done"; done_
  fi
else
  CSV_DIR="$(ls -d "$ROOT"/data/csv/*/ | sort | tail -1)"
fi
export CSV_DIR="$(cd "$CSV_DIR" && pwd)"
echo "importing $CSV_DIR" >&2

# 2. bulk import into the empty database, then start the server
step "neo4j-admin import"
"${C[@]}" --profile load run --rm loader      # --overwrite-destination: safe to re-run
done_
step "start neo4j, wait until healthy"
"${C[@]}" up -d neo4j
until [[ "$("${C[@]}" ps --format '{{.Health}}' neo4j)" == "healthy" ]]; do sleep 3; done
done_

# 3. schema (unique Entity.lei / Finding.id, fulltext name index) and a count
step "schema"
"${C[@]}" exec -T neo4j cypher-shell -u neo4j -p "$NEO4J_PASSWORD" -f /schema.cypher
done_
for q in "CALL dbms.components() YIELD name, versions RETURN name, versions[0] AS version" \
         "MATCH (e:Entity) RETURN count(e) AS entities" \
         "MATCH ()-[r]->() RETURN type(r) AS rel, count(*) AS n ORDER BY rel"; do
  "${C[@]}" exec -T neo4j cypher-shell -u neo4j -p "$NEO4J_PASSWORD" "$q"
done
