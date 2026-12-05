"""Runtime configuration, read from environment variables at import time."""

import os


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


PORT = _int("PORT", 8001)

# Input bounds
MAX_HTML_BYTES = _int("MAX_HTML_BYTES", 2_000_000)
MAX_SNIPPETS = _int("MAX_SNIPPETS", 20)
MAX_SNIPPET_CHARS = _int("MAX_SNIPPET_CHARS", 300)

# Featherless semantic scanner (optional)
SEMANTIC_SCAN_ENABLED = _bool("SEMANTIC_SCAN_ENABLED", False)
FEATHERLESS_API_KEY = os.getenv("FEATHERLESS_API_KEY", "").strip()
FEATHERLESS_BASE_URL = os.getenv("FEATHERLESS_BASE_URL", "https://api.featherless.ai/v1").strip().rstrip("/")
FEATHERLESS_MODEL = os.getenv("FEATHERLESS_MODEL", "").strip()
SEMANTIC_TIMEOUT_SECONDS = _float("SEMANTIC_TIMEOUT_SECONDS", 8.0)
SEMANTIC_MAX_RETRIES = _int("SEMANTIC_MAX_RETRIES", 1)
SEMANTIC_MAX_INPUT_CHARS = _int("SEMANTIC_MAX_INPUT_CHARS", 6000)
SEMANTIC_BLOCK_CONFIDENCE = _float("SEMANTIC_BLOCK_CONFIDENCE", 0.5)
