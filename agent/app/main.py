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

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from . import config, market, mocks
from .models import RunRequest, WatchRequest
from .orchestrator import BUDGET, RUNS, WATCHES, EventStream, mandate_now, start_run, start_watch, stop_watch

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="VinTab orchestrator")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(mocks.router)
app.include_router(market.router)


@app.get("/health")
def health():
    return {"ok": True, "verify_url": config.VERIFY_URL, "tab_base_url": config.TAB_BASE_URL,
            "mandate": config.MANDATE}


@app.get("/status")
def status():
    return {"mandate": mandate_now(), "wanted": config.WANTED, "budget": BUDGET.snapshot(),
            "feed_url": f"{config.SELF_URL}/market/"}


def _check_url(url: str) -> None:
    allowed = config.ALLOWED_URL_PREFIXES
    if "*" not in allowed and not any(url.startswith(p) for p in allowed):
        raise HTTPException(400, f"URL not allowed; must start with one of {allowed}")


@app.post("/run")
async def run(req: RunRequest):
    _check_url(req.url)
    return {"run_id": start_run(req.url).id}


@app.post("/watch")
async def watch(req: WatchRequest):
    _check_url(req.feed_url)
    return {"watch_id": start_watch(req.feed_url, req.max_purchases, req.timeout_seconds).id}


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
async def run_events(run_id: str):
    return _sse(_get(RUNS, run_id))


@app.get("/watches/{watch_id}/events")
async def watch_events(watch_id: str):
    return _sse(_get(WATCHES, watch_id))


def _get(store: dict, key: str) -> EventStream:
    if key not in store:
        raise HTTPException(404, "unknown id")
    return store[key]


def _sse(stream: EventStream) -> StreamingResponse:
    async def gen():
        sent = 0
        while True:
            while sent < len(stream.events):
                yield f"data: {json.dumps(stream.events[sent].model_dump())}\n\n"
                sent += 1
            if stream.done:
                return
            await stream.wait_for_more(sent)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
