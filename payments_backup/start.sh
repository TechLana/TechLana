#!/usr/bin/env bash
# Backup payments service: custodial USDC escrow on Solana devnet, on $PORT (default 8002).
set -euo pipefail
cd "$(dirname "$0")"
PORT=${PORT:-8002}
command -v spl-token >/dev/null || { echo "payments_backup: spl-token CLI not found (install the Solana CLI)"; exit 1; }
if [ ! -x .venv/bin/uvicorn ]; then
  echo "payments_backup: setting up .venv (first run only)..."
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi
export PORT
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
