"""The configured origins are aliases for the same RetroRack instance."""

import re
from urllib.parse import urlsplit

from . import config

PROVIDER = "retrorack.demo"
LISTING_PATH = re.compile(r"/market/listing/([1-9][0-9]{0,11})")


def _split(url: str):
    if not url or len(url) > 2048 or any(c.isspace() or ord(c) < 32 for c in url) or "\\" in url:
        raise ValueError("Invalid marketplace URL")
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
            parsed.username is not None or parsed.password is not None or
            "?" in url or "#" in url or "%" in parsed.netloc):
        raise ValueError("Invalid marketplace origin")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    if not port:
        raise ValueError("Invalid marketplace port")
    return parsed, (parsed.scheme, parsed.hostname, port)


def origin(url: str) -> tuple:
    parsed, key = _split(url)
    if parsed.path not in {"", "/"}:
        raise ValueError("Marketplace configuration must contain origins only")
    return key


def url_for(url: str, *, feed: bool = False) -> str:
    parsed, key = _split(url)
    if key not in {origin(item) for item in [config.SELF_URL, *config.MARKETPLACE_ORIGINS]}:
        raise ValueError("Marketplace origin is not configured")
    if feed:
        if parsed.path not in {"/market", "/market/"}:
            raise ValueError("Unsupported marketplace feed path")
        path = "/market/"
    else:
        if not LISTING_PATH.fullmatch(parsed.path):
            raise ValueError("Unsupported marketplace listing path")
        path = parsed.path
    return f"{config.SELF_URL.rstrip('/')}{path}"


def listing_id(url: str) -> int:
    return int(LISTING_PATH.fullmatch(urlsplit(url).path).group(1))
