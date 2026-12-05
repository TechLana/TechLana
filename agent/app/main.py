"""HTTP surface for the dashboard.

POST /run                 {url}  -> {run_id}
GET  /runs/{id}                  -> run summary with all events so far
GET  /runs/{id}/events           -> server-sent events, one per step, closes when the run ends
GET  /demo/clean.html, /demo/malicious.html   sample pages
/mock/...                        stand-ins for verification and payments
"""

import json
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, mocks
from .models import RunRequest
from .orchestrator import RUNS, start_run

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Governed Tab orchestrator")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(mocks.router)
app.mount("/demo", StaticFiles(directory=Path(__file__).parent.parent / "demo_pages"), name="demo")


@app.get("/health")
def health():
    return {"ok": True, "verify_url": config.VERIFY_URL, "tab_base_url": config.TAB_BASE_URL,
            "mandate": config.MANDATE}


@app.post("/run")
async def run(req: RunRequest):
    r = start_run(req.url)
    return {"run_id": r.id}


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    if run_id not in RUNS:
        raise HTTPException(404, "unknown run")
    return RUNS[run_id].summary()


@app.get("/runs/{run_id}/events")
async def stream_events(run_id: str):
    if run_id not in RUNS:
        raise HTTPException(404, "unknown run")
    r = RUNS[run_id]

    async def gen():
        sent = 0
        while True:
            while sent < len(r.events):
                yield f"data: {json.dumps(r.events[sent].model_dump())}\n\n"
                sent += 1
            if r.done:
                return
            await r.wait_for_more(sent)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})
