#!/usr/bin/env bash
# OPTIONAL real Neo4j registry: bulk-import data/csv/<stamp> and start Neo4j.
#   neo4j/load.sh                     # newest data/csv/<stamp>
#   CSV_DIR=data/csv/20261208-0000 NEO4J_PASSWORD=secret neo4j/load.sh
# Then:  export NEO4J_URI=http://127.0.0.1:7474 NEO4J_USERNAME=neo4j \
#               NEO4J_PASSWORD=${NEO4J_PASSWORD:-parent-check-demo} NEO4J_DATABASE=neo4j
# Stop:  docker compose -f neo4j/docker-compose.yml down   (add -v to delete the data volume)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CSV_DIR="${CSV_DIR:-$(ls -d "$ROOT"/data/csv/*/ | sort | tail -1)}"
export CSV_DIR="$(cd "$CSV_DIR" && pwd)"
export NEO4J_PASSWORD="${NEO4J_PASSWORD:-parent-check-demo}"
C=(docker compose -f "$ROOT/neo4j/docker-compose.yml")
echo "importing $CSV_DIR" >&2
"${C[@]}" --profile load run --rm loader      # --overwrite-destination: safe to re-run
"${C[@]}" up -d neo4j
until [[ "$("${C[@]}" ps --format '{{.Health}}' neo4j)" == "healthy" ]]; do sleep 3; done
"${C[@]}" exec -T neo4j cypher-shell -u neo4j -p "$NEO4J_PASSWORD" -f /schema.cypher
"${C[@]}" exec -T neo4j cypher-shell -u neo4j -p "$NEO4J_PASSWORD" \
  "MATCH (e:Entity) RETURN count(e) AS entities"
