"""Runtime configuration, read from environment variables.

Verification is required. Simulated payment mode uses the built-in escrow mock.
"""

import os


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


PORT = int(os.getenv("PORT", "8000"))
SELF_URL = os.getenv("SELF_URL", f"http://localhost:{PORT}")
MARKETPLACE_ORIGINS = _list("MARKETPLACE_ORIGINS", f"http://localhost:{PORT},http://127.0.0.1:{PORT}")
CORS_ORIGINS = _list("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")

VERIFY_URL = os.getenv("VERIFY_URL", "http://127.0.0.1:8001/verify")
PAYMENT_MODE = os.getenv("PAYMENT_MODE", "simulated")
TAB_BASE_URL = os.getenv("TAB_BASE_URL", f"http://127.0.0.1:{PORT}/mock" if PAYMENT_MODE == "simulated" else "").rstrip("/")
MAX_ACTIVE_RUNS = 16
MAX_ACTIVE_WATCHES = 8
MAX_RUN_HISTORY = 1000
MAX_WATCH_HISTORY = 128
MAX_MARKETPLACE_BYTES = 2_000_000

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
