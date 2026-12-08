#!/usr/bin/env bash
# Stand-in for the central registry: serves a COPY of store/gleif.rl over the
# Neo4j HTTP Query API v2 with `relate serve --http`. No Docker, no account.
# Never serves store/gleif.rl itself (a served store is locked by the server).
#
#   neo4j/serve-standin.sh            # foreground; Ctrl-C stops it; prints "ready" when the port is open
#   neo4j/serve-standin.sh --bg       # background; returns once the port is open (pid in data/registry.pid)
#   neo4j/serve-standin.sh --wait     # only wait until the port is open (for scripts, terminal 2)
#   neo4j/serve-standin.sh --stop     # stop the background server
#   PORT=17474 USER_PW=demo:demopw neo4j/serve-standin.sh
#
# The server needs about 10 s (more on the first run: the store copy is made first)
# before the port opens; use --wait or --bg so the next command does not hit "Connection refused".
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

wait_for_port() {   # up to ${WAIT_SECONDS:-120} s
  local i
  for ((i = 0; i < ${WAIT_SECONDS:-120} * 5; i++)); do
    if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then return 0; fi
    sleep 0.2
  done
  echo "registry stand-in did not open port $PORT in ${WAIT_SECONDS:-120} s" >&2
  return 1
}
PIDFILE="$(dirname "$COPY")/registry.pid"
case "${1:-}" in
  --wait) wait_for_port && echo "registry stand-in ready on port $PORT" >&2; exit $? ;;
  --stop) [[ -f "$PIDFILE" ]] && kill "$(cat "$PIDFILE")" && rm -f "$PIDFILE" && echo stopped >&2; exit 0 ;;
esac

command -v relate >/dev/null || { echo "relate CLI not found (https://relatedb.ai/docs/get-started/install/)" >&2; exit 1; }
if [[ ! -e "$COPY" ]]; then
  mkdir -p "$(dirname "$COPY")"
  relate clone "$ROOT/store/gleif.rl" "$COPY" >/dev/null
  # what a real registry has: one Entity per LEI, one Finding per id
  relate -d "$COPY" "CREATE CONSTRAINT entity_lei IF NOT EXISTS FOR (e:Entity) REQUIRE e.lei IS UNIQUE" >/dev/null
  relate -d "$COPY" "CREATE CONSTRAINT finding_id IF NOT EXISTS FOR (f:Finding) REQUIRE f.id IS UNIQUE" >/dev/null
fi
echo "registry stand-in: http://127.0.0.1:$PORT  (user ${USER_PW%%:*})  store copy: $COPY" >&2
if [[ "${1:-}" == "--bg" ]]; then
  relate serve -d "$COPY" --http "$PORT" --auth "$USER_PW" >"$(dirname "$COPY")/registry.log" 2>&1 &
  echo $! > "$PIDFILE"
  wait_for_port || { kill "$(cat "$PIDFILE")" 2>/dev/null; rm -f "$PIDFILE"; exit 1; }
  echo "registry stand-in ready on port $PORT (pid $(cat "$PIDFILE"); stop: neo4j/serve-standin.sh --stop)" >&2
  exit 0
fi
( wait_for_port && echo "registry stand-in ready on port $PORT" >&2 ) &
exec relate serve -d "$COPY" --http "$PORT" --auth "$USER_PW"
