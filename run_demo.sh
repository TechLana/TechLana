#!/usr/bin/env bash
# Start the whole Governed Tab stack on this machine.
#
#   ./run_demo.sh
#
# Each teammate's folder needs an executable start.sh that launches their
# service on the port in $PORT (see README "Running the demo"). Folders that
# aren't there yet are skipped, and the orchestrator uses its built-in mocks
# in their place. Ctrl-C stops everything.

set -u
cd "$(dirname "$0")"
ROOT=$(pwd)
LOGS="$ROOT/logs"
mkdir -p "$LOGS"

ORCH_PORT=${ORCH_PORT:-8000}
PIDS=()

cleanup() {
  echo
  echo "Stopping..."
  for pid in "${PIDS[@]:-}"; do
    [ -n "$pid" ] && kill "$pid" 2>/dev/null
  done
  wait 2>/dev/null
}
trap cleanup EXIT INT TERM

port_busy() { lsof -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

wait_for_port() {  # name port seconds
  for _ in $(seq "$3"); do
    port_busy "$2" && return 0
    sleep 1
  done
  return 1
}

# start_service <folder> <port>  -> sets STARTED=1 if it came up
start_service() {
  local dir=$1 port=$2
  STARTED=0
  if [ ! -x "$ROOT/$dir/start.sh" ]; then
    echo "  $dir: no $dir/start.sh yet, skipping"
    return
  fi
  if port_busy "$port"; then
    echo "  $dir: port $port already in use, assuming it's running"
    STARTED=1
    return
  fi
  (cd "$ROOT/$dir" && PORT=$port exec ./start.sh) >"$LOGS/$dir.log" 2>&1 &
  PIDS+=($!)
  if wait_for_port "$dir" "$port" 60; then
    echo "  $dir: up on http://localhost:$port  (log: logs/$dir.log)"
    STARTED=1
  else
    echo "  $dir: did NOT come up on port $port within 60s, see logs/$dir.log"
  fi
}

echo "Starting services:"

start_service verification 8001
[ "$STARTED" = 1 ] && export VERIFY_URL=http://localhost:8001/verify

if [ -x "$ROOT/payments/start.sh" ]; then
  start_service payments 8002
else
  echo "  payments: no payments/start.sh, using payments_backup/ (custodial devnet escrow)"
  start_service payments_backup 8002
fi
[ "$STARTED" = 1 ] && export TAB_BASE_URL=http://localhost:8002

start_service dashboard 3000

# Orchestrator
if port_busy "$ORCH_PORT"; then
  echo "  orchestrator: port $ORCH_PORT is already in use. Stop the other server or set ORCH_PORT."
  exit 1
fi
if [ ! -x "$ROOT/agent/.venv/bin/uvicorn" ]; then
  echo "  orchestrator: setting up agent/.venv (first run only)..."
  python3 -m venv "$ROOT/agent/.venv" && "$ROOT/agent/.venv/bin/pip" install -q -r "$ROOT/agent/requirements.txt" || exit 1
fi
ENV_ARGS=()
[ -f "$ROOT/agent/.env" ] && ENV_ARGS=(--env-file .env)   # e.g. ANTHROPIC_API_KEY
(cd "$ROOT/agent" && PORT=$ORCH_PORT exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "$ORCH_PORT" ${ENV_ARGS[@]+"${ENV_ARGS[@]}"}) \
  >"$LOGS/orchestrator.log" 2>&1 &
PIDS+=($!)
if ! wait_for_port orchestrator "$ORCH_PORT" 30; then
  echo "  orchestrator: did NOT come up, see logs/orchestrator.log"
  exit 1
fi
echo "  orchestrator: up on http://localhost:$ORCH_PORT  (log: logs/orchestrator.log)"

echo
echo "Wiring:"
curl -s "http://localhost:$ORCH_PORT/health" | python3 -c '
import json, sys
h = json.load(sys.stdin)
for name, key in (("verification", "verify_url"), ("payments", "tab_base_url")):
    url = h[key]
    print(f"  {name:<13} -> {url}" + ("   (MOCK)" if "/mock" in url else ""))
'
echo
echo "Marketplace: http://localhost:$ORCH_PORT/market/   (drop a listing: curl -X POST localhost:$ORCH_PORT/market/drop -H 'content-type: application/json' -d '{\"kind\":\"clean\"}')"
echo "Running. Ctrl-C to stop everything."
wait
