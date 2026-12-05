#!/usr/bin/env bash
# Serve the static VinTab dashboard on $PORT (default 3000). It talks to the orchestrator
# at http://localhost:8000 unless told otherwise (see config.js).
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m http.server "${PORT:-3000}" --bind 127.0.0.1
