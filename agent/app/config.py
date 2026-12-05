"""Runtime configuration, read from environment variables.

If VERIFY_URL / TAB_BASE_URL are unset, the orchestrator talks to the mock
endpoints this app serves itself under /mock, so it works before teammates'
services exist. Switching to the real services is just setting the env vars.
"""

import os

PORT = int(os.getenv("PORT", "8000"))
SELF_URL = os.getenv("SELF_URL", f"http://localhost:{PORT}")

VERIFY_URL = os.getenv("VERIFY_URL", f"{SELF_URL}/mock/verify")
TAB_BASE_URL = os.getenv("TAB_BASE_URL", f"{SELF_URL}/mock").rstrip("/")

MANDATE = {
    "limit_usdc": float(os.getenv("MANDATE_LIMIT_USDC", "5.0")),
    "allowed_providers": [
        p.strip()
        for p in os.getenv("MANDATE_ALLOWED_PROVIDERS", "transcribe.demo").split(",")
        if p.strip()
    ],
}

# Simulated metering: how many usage ticks to emit between tab open and settle.
METER_TICKS = int(os.getenv("METER_TICKS", "5"))
METER_TICK_SECONDS = float(os.getenv("METER_TICK_SECONDS", "0.8"))

HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "30"))
