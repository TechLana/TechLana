"""Runtime configuration, read from environment variables.

If VERIFY_URL / TAB_BASE_URL are unset, the orchestrator talks to the mock
endpoints this app serves itself under /mock, so it works before teammates'
services exist. Switching to the real services is just setting the env vars.
"""

import os


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


PORT = int(os.getenv("PORT", "8000"))
SELF_URL = os.getenv("SELF_URL", f"http://localhost:{PORT}")

VERIFY_URL = os.getenv("VERIFY_URL", f"{SELF_URL}/mock/verify")
TAB_BASE_URL = os.getenv("TAB_BASE_URL", f"{SELF_URL}/mock").rstrip("/")

# /run and /watch only accept URLs under these prefixes, so a public tunnel can't
# make this machine fetch arbitrary addresses. Comma-separated; "*" allows anything.
ALLOWED_URL_PREFIXES = _list("ALLOWED_URL_PREFIXES", f"{SELF_URL}/market/")

# The shopper's mandate. Prices are scaled to devnet faucet amounts (20 USDC per request).
MANDATE = {
    "limit_usdc": float(os.getenv("MANDATE_LIMIT_USDC", "15")),        # max per item, incl. shipping
    "budget_usdc": float(os.getenv("MANDATE_BUDGET_USDC", "20")),      # total across all purchases
    "allowed_providers": _list("MANDATE_ALLOWED_MARKETPLACES", "retrorack.demo"),
}

# What the shopper is hunting for. A feed listing must match a keyword AND a size.
WANTED = {
    "keywords": [k.lower() for k in _list("WANT_KEYWORDS", "levi's 501,carhartt,barbour")],
    "sizes": [s.upper() for s in _list("WANT_SIZES", "M,W32")],
}

WATCH_POLL_SECONDS = float(os.getenv("WATCH_POLL_SECONDS", "1"))

# Escrow: how often to poll the listing's tracking, and how long before giving up and refunding.
TRACKING_POLL_SECONDS = float(os.getenv("TRACKING_POLL_SECONDS", "1"))
DELIVERY_TIMEOUT_SECONDS = float(os.getenv("DELIVERY_TIMEOUT_SECONDS", "20"))

# Mock marketplace: seconds from purchase until shipped / delivered.
MOCK_SHIP_AFTER = float(os.getenv("MOCK_SHIP_AFTER", "2"))
MOCK_DELIVER_AFTER = float(os.getenv("MOCK_DELIVER_AFTER", "5"))

HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "30"))
