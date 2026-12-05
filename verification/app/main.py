"""Verification + policy service (port 8001)."""

import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from . import config, semantic
from .decision import decide, parse_json
from .models import VerifyResponse
from .rules import RULES

app = FastAPI(title="TechLana verification + policy", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])

_started = time.time()
_stats = {"requests": 0, "blocked": 0, "allowed": 0, "last_latency_ms": None}


@app.get("/health")
def health():
    sem = semantic.status()
    return {
        "status": "ok",
        "service": "verification",
        "version": app.version,
        "port": config.PORT,
        "uptime_seconds": round(time.time() - _started, 1),
        "mode": "deterministic+semantic" if sem["enabled"] else "deterministic",
        "scanner": {"deterministic": {"state": "ready", "rules": len(RULES)}, "semantic": sem},
        "limits": {
            "max_html_bytes": config.MAX_HTML_BYTES,
            "max_snippets": config.MAX_SNIPPETS,
            "max_snippet_chars": config.MAX_SNIPPET_CHARS,
        },
        "stats": _stats,
    }


@app.post("/verify", response_model=VerifyResponse)
async def verify(request: Request) -> VerifyResponse:
    t0 = time.perf_counter()
    raw = bytearray()
    limit = config.MAX_HTML_BYTES + 100_000
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            result = VerifyResponse(allowed=False, reason="Blocked: the request is too large to verify safely.", hidden_snippets=[])
            break
        raw.extend(chunk)
    else:
        try:
            body = parse_json(raw)
        except (ValueError, RecursionError):
            result = VerifyResponse(allowed=False, reason="Blocked: the request is not valid JSON.", hidden_snippets=[])
        else:
            result = await decide(body)
    _stats["requests"] += 1
    _stats["allowed" if result.allowed else "blocked"] += 1
    _stats["last_latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return result
