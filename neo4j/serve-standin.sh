#!/usr/bin/env bash
# Stand-in for the central registry: serves a COPY of store/gleif.rl over the
# Neo4j HTTP Query API v2 with `relate serve --http`. No Docker, no account.
# Never serves store/gleif.rl itself (a served store is locked by the server).
#
#   neo4j/serve-standin.sh            # foreground; Ctrl-C stops it
#   PORT=17474 USER_PW=demo:demopw neo4j/serve-standin.sh
#
# In another terminal, set the registry credentials:
#   eval "$(neo4j/serve-standin.sh --env)"
set -euo pipefail
export DO_NOT_TRACK=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-17474}"
USER_PW="${USER_PW:-demo:demopw}"
COPY="${REGISTRY_COPY:-$ROOT/data/registry.rl}"

if [[ "${1:-}" == "--env" ]]; then
  echo "export NEO4J_URI=http://127.0.0.1:$PORT NEO4J_USERNAME=${USER_PW%%:*} NEO4J_PASSWORD=${USER_PW#*:} NEO4J_DATABASE=neo4j"
  exit 0
fi

command -v relate >/dev/null || { echo "relate CLI not found (https://relatedb.ai/docs/get-started/install/)" >&2; exit 1; }
if [[ ! -e "$COPY" ]]; then
  mkdir -p "$(dirname "$COPY")"
  relate clone "$ROOT/store/gleif.rl" "$COPY" >/dev/null
  # what a real registry has: one Entity per LEI, one Finding per id
  relate -d "$COPY" "CREATE CONSTRAINT entity_lei IF NOT EXISTS FOR (e:Entity) REQUIRE e.lei IS UNIQUE" >/dev/null
  relate -d "$COPY" "CREATE CONSTRAINT finding_id IF NOT EXISTS FOR (f:Finding) REQUIRE f.id IS UNIQUE" >/dev/null
fi
echo "registry stand-in: http://127.0.0.1:$PORT  (user ${USER_PW%%:*})  store copy: $COPY" >&2
exec relate serve -d "$COPY" --http "$PORT" --auth "$USER_PW"
