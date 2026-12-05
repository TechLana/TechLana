#!/usr/bin/env bash
# Start the verification service in the foreground on $PORT (default 8001).
set -euo pipefail
cd "$(dirname "$0")"
PORT_OVERRIDE=${PORT-}
SEMANTIC_OVERRIDE=${SEMANTIC_SCAN_ENABLED-}
if [ ! -x .venv/bin/uvicorn ]; then
  echo "verification: setting up .venv (first run only)..."
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi
export PORT=${PORT_OVERRIDE:-${PORT:-8001}}
if [ -n "$SEMANTIC_OVERRIDE" ]; then
  export SEMANTIC_SCAN_ENABLED="$SEMANTIC_OVERRIDE"
fi
exec .venv/bin/uvicorn app.main:app --host "${VERIFY_HOST:-127.0.0.1}" --port "$PORT"
