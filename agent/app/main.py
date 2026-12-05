"""HTTP surface for the dashboard.

POST /watch {feed_url, max_purchases}  -> {watch_id}   watch a marketplace feed and buy matches
GET  /watches/{id}/events                              SSE: watching, listing_seen, listing_matched (with run_id), watch_stopped
POST /watches/{id}/stop
POST /run {url}                        -> {run_id}     buy one listing directly
GET  /runs/{id}, /runs/{id}/events                     purchase run summary / SSE
GET  /status                                           mandate, wants and budget
/market/...                                            RetroRack demo marketplace
/mock/...                                              stand-ins for verification and payments
"""

import json
import logging
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from . import config, market, marketplace, mocks
from .models import RunRequest, WatchRequest
from .orchestrator import BUDGET, RUNS, WATCHES, CapacityError, EventStream, mandate_now, start_run, start_watch, stop_watch

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Governed Tab orchestrator")
for allowed_origin in config.CORS_ORIGINS:
    marketplace.origin(allowed_origin)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS,
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type", "Last-Event-ID"])
app.include_router(mocks.router)
app.include_router(market.router)


def _configuration_error() -> str | None:
    if config.PAYMENT_MODE != "simulated":
        return "Funded mode is blocked until the payment reconciliation and settlement contract is available"
    try:
        verify = urlsplit(config.VERIFY_URL)
        if verify.path != "/verify" or "?" in config.VERIFY_URL or "#" in config.VERIFY_URL:
            return "VERIFY_URL must point to the real verification service's /verify endpoint"
        marketplace.origin(f"{verify.scheme}://{verify.netloc}")
        marketplace.url_for(f"{config.SELF_URL.rstrip('/')}/market/", feed=True)
        mock = urlsplit(config.TAB_BASE_URL)
        if mock.path != "/mock" or "?" in config.TAB_BASE_URL or "#" in config.TAB_BASE_URL:
            raise ValueError
        scheme, host, port = marketplace.origin(f"{mock.scheme}://{mock.netloc}")
        if scheme != "http" or host not in {"127.0.0.1", "localhost", "::1"} or port != config.PORT:
            raise ValueError
    except ValueError:
        return "Invalid demo service URL configuration"
    return None


def _require_ready() -> None:
    if error := _configuration_error():
        raise HTTPException(503, error)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, exc):
    detail = [{key: item[key] for key in ("loc", "msg", "type")} for item in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.get("/health")
def health():
    _require_ready()
    return {"ok": True, "verify_url": config.VERIFY_URL, "tab_base_url": config.TAB_BASE_URL,
            "mandate": config.MANDATE, "payment_mode": config.PAYMENT_MODE}


@app.get("/status")
def status():
    return {"mandate": mandate_now(), "wanted": config.WANTED, "budget": BUDGET.snapshot(),
            "feed_url": f"{config.SELF_URL.rstrip('/')}/market/", "payment_mode": config.PAYMENT_MODE}


@app.post("/run")
async def run(req: RunRequest):
    _require_ready()
    try:
        return {"run_id": start_run(req.url).id}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except CapacityError as exc:
        raise HTTPException(429, str(exc)) from exc


@app.post("/watch")
async def watch(req: WatchRequest):
    _require_ready()
    try:
        return {"watch_id": start_watch(req.feed_url, req.max_purchases, req.timeout_seconds).id}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except CapacityError as exc:
        raise HTTPException(429, str(exc)) from exc


@app.post("/watches/{watch_id}/stop")
async def watch_stop(watch_id: str):
    _get(WATCHES, watch_id)
    await stop_watch(watch_id)
    return {"ok": True}


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    return _get(RUNS, run_id).summary()


@app.get("/watches/{watch_id}")
def get_watch(watch_id: str):
    return _get(WATCHES, watch_id).summary()


@app.get("/runs/{run_id}/events")
async def run_events(run_id: str, last_event_id: str | None = Header(default=None)):
    return _sse(_get(RUNS, run_id), last_event_id)


@app.get("/watches/{watch_id}/events")
async def watch_events(watch_id: str, last_event_id: str | None = Header(default=None)):
    return _sse(_get(WATCHES, watch_id), last_event_id)


def _get(store: dict, key: str) -> EventStream:
    if key not in store:
        raise HTTPException(404, "unknown id")
    return store[key]


def _sse(stream: EventStream, last_event_id: str | None) -> Response:
    start = 0
    if last_event_id:
        prefix, _, offset = last_event_id.partition(":")
        if prefix != stream.id or not offset.isascii() or not offset.isdigit() or len(offset) > 10:
            raise HTTPException(400, "Invalid Last-Event-ID")
        start = int(offset) + 1
        if start > len(stream.events):
            raise HTTPException(400, "Unknown Last-Event-ID")
    if stream.done and start == len(stream.events):
        return Response(status_code=204)

    async def gen():
        sent = start
        while True:
            while sent < len(stream.events):
                yield f"id: {stream.id}:{sent}\ndata: {json.dumps(stream.events[sent].model_dump())}\n\n"
                sent += 1
            if stream.done:
                return
            await stream.wait_for_more(sent)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
