#!/usr/bin/env bash
# Start the verification service in the foreground on $PORT (default 8001).
set -euo pipefail
cd "$(dirname "$0")"
PORT=${PORT:-8001}
if [ ! -x .venv/bin/uvicorn ]; then
  echo "verification: setting up .venv (first run only)..."
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi
export PORT
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
