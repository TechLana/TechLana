#!/usr/bin/env bash
# ./run_demo.sh [simulated|funded]
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$(pwd)
LOGS="$ROOT/logs"
MODE=${1:-${PAYMENT_MODE:-simulated}}
ORCH_PORT=${ORCH_PORT:-8000}
ORCH_HOST=${ORCH_HOST:-127.0.0.1}
VERIFY_PORT=${VERIFY_PORT:-8001}
ORCH_PROBE="http://127.0.0.1:$ORCH_PORT"
export VERIFY_URL="http://127.0.0.1:$VERIFY_PORT/verify"
export SEMANTIC_SCAN_ENABLED=false
export PAYMENT_MODE="$MODE"
export SELF_URL=${SELF_URL:-http://localhost:$ORCH_PORT}
PIDS=()

case "$MODE" in
  simulated) export TAB_BASE_URL="$ORCH_PROBE/mock";;
  funded) export TAB_BASE_URL=${TAB_BASE_URL:-http://127.0.0.1:8002};;
  *) echo "Usage: ./run_demo.sh [simulated|funded]" >&2; exit 2;;
esac

mkdir -p "$LOGS"
cleanup() {
  if (( ${#PIDS[@]} )); then
    kill "${PIDS[@]}" 2>/dev/null || true
    wait 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ ! -x agent/.venv/bin/uvicorn ]]; then
  python3 -m venv agent/.venv
  agent/.venv/bin/pip install -q -r agent/requirements.txt
fi

ready() {
  local pid=$1
  shift
  for _ in $(seq 1 60); do
    if agent/.venv/bin/python agent/readiness.py "$@" >"$LOGS/$1-readiness.log" 2>&1; then
      return 0
    fi
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done
  cat "$LOGS/$1-readiness.log" >&2
  return 1
}

if ! agent/.venv/bin/python agent/readiness.py verification "$VERIFY_URL" >"$LOGS/verification-readiness.log" 2>&1; then
  if [[ ! -x verification/start.sh ]]; then
    echo "Real verification is mandatory; verification/start.sh is missing." >&2
    exit 1
  fi
  (cd verification && PORT=$VERIFY_PORT exec ./start.sh) >"$LOGS/verification.log" 2>&1 &
  PIDS+=("$!")
  ready "$!" verification "$VERIFY_URL" || { echo "Real verification did not become ready." >&2; exit 1; }
fi
echo "Real deterministic verification ready: $VERIFY_URL"

if [[ "$MODE" == funded ]]; then
  if ! agent/.venv/bin/python agent/readiness.py funded "$TAB_BASE_URL"; then
    echo "Funded mode stopped: real payment service unavailable or unhealthy; no mock fallback." >&2
  else
    echo "Funded mode stopped: payment reconciliation and settlement guarantees are not implemented." >&2
  fi
  exit 1
fi

ENV_ARGS=()
[[ ! -f agent/.env ]] || ENV_ARGS=(--env-file .env)
(cd agent && PORT=$ORCH_PORT exec .venv/bin/uvicorn app.main:app --host "$ORCH_HOST" --port "$ORCH_PORT" "${ENV_ARGS[@]}") \
  >"$LOGS/orchestrator.log" 2>&1 &
ORCH_PID=$!
PIDS+=("$ORCH_PID")
ready "$ORCH_PID" orchestrator "$ORCH_PROBE" "$VERIFY_URL" "$TAB_BASE_URL" "$MODE" ||
  { echo "Orchestrator did not become ready; see logs/orchestrator.log." >&2; exit 1; }
echo "Orchestrator: $SELF_URL (payment mode: simulated; $TAB_BASE_URL)"

if [[ -x dashboard/start.sh ]]; then
  (cd dashboard && PORT=3000 exec ./start.sh) >"$LOGS/dashboard.log" 2>&1 &
  PIDS+=("$!")
  echo "Optional dashboard launch requested on port 3000 (not a readiness guarantee)."
fi
echo "Marketplace: $SELF_URL/market/"
wait "$ORCH_PID"
