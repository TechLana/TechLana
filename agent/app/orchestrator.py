"""The state machine: fetch -> verify page -> propose -> check mandate -> tab -> meter -> settle.

Every step emits an Event; the dashboard streams them from /runs/{id}/events.
"""

import asyncio
import logging
import random
import time
import uuid

import httpx

from . import config
from .models import Event
from .proposal import make_proposal

log = logging.getLogger(__name__)

TERMINAL_STEPS = {"blocked", "settled", "error"}


class Run:
    def __init__(self, url: str):
        self.id = "run_" + uuid.uuid4().hex[:10]
        self.url = url
        self.events: list[Event] = []
        self.done = False
        self._changed = asyncio.Condition()

    async def emit(self, step: str, message: str, **data) -> None:
        event = Event(seq=len(self.events), step=step, message=message, data=data, ts=time.time())
        self.events.append(event)
        log.info("[%s] %s: %s", self.id, step, message)
        if step in TERMINAL_STEPS:
            self.done = True
        async with self._changed:
            self._changed.notify_all()

    async def wait_for_more(self, seen: int) -> None:
        async with self._changed:
            await self._changed.wait_for(lambda: len(self.events) > seen or self.done)

    def summary(self) -> dict:
        last = self.events[-1] if self.events else None
        return {
            "id": self.id,
            "url": self.url,
            "done": self.done,
            "status": last.step if last else "pending",
            "events": [e.model_dump() for e in self.events],
        }


RUNS: dict[str, Run] = {}


async def _post(client: httpx.AsyncClient, url: str, payload: dict) -> dict:
    resp = await client.post(url, json=payload)
    resp.raise_for_status()
    return resp.json()


async def execute(run: Run) -> None:
    try:
        await _execute(run)
    except Exception as exc:
        log.exception("run %s failed", run.id)
        await run.emit("error", f"{type(exc).__name__}: {exc}")


async def _execute(run: Run) -> None:
    await run.emit("started", "Run started", url=run.url, mandate=config.MANDATE)

    async with httpx.AsyncClient(timeout=config.HTTP_TIMEOUT, follow_redirects=True) as client:
        # 1. Fetch the raw page.
        await run.emit("fetching", f"Fetching {run.url}")
        page = await client.get(run.url)
        page.raise_for_status()
        html = page.text
        await run.emit("fetched", f"Fetched {len(html)} bytes", bytes=len(html))

        # 2. Check the RAW page for hidden instructions before any model reads it.
        await run.emit("verifying", "Scanning page for hidden instructions")
        verdict = await _post(client, config.VERIFY_URL, {"url": run.url, "html": html})
        if not verdict["allowed"]:
            await run.emit(
                "blocked",
                verdict.get("reason", "Blocked by verification"),
                stage="page",
                hidden_snippets=verdict.get("hidden_snippets", []),
            )
            return

        # 3. Page is clean: let the agent read it and propose a payment.
        await run.emit("proposing", "Agent is reading the page and drafting a payment proposal")
        proposal, source = await make_proposal(html, run.url)
        await run.emit("proposed", f"Proposed {proposal.ceiling_usdc} USDC ceiling to {proposal.provider}",
                       proposal=proposal.model_dump(), source=source)

        # 4. Mandate check on the proposal.
        await run.emit("verifying", "Checking proposal against the mandate")
        verdict = await _post(client, config.VERIFY_URL, {
            "url": run.url, "html": html,
            "proposal": proposal.model_dump(), "mandate": config.MANDATE,
        })
        if not verdict["allowed"]:
            await run.emit("blocked", verdict.get("reason", "Outside mandate"), stage="mandate",
                           hidden_snippets=verdict.get("hidden_snippets", []))
            return
        await run.emit("verified", verdict.get("reason", "Allowed"))

        # 5. Open the tab (lock the ceiling).
        await run.emit("tab_opening", f"Locking {proposal.ceiling_usdc} USDC")
        tab = await _post(client, f"{config.TAB_BASE_URL}/tab/open",
                          {"ceiling": proposal.ceiling_usdc, "purpose": proposal.purpose})
        await run.emit("tab_open", f"Tab {tab['tab_id']} open", tab_id=tab["tab_id"],
                       lock_tx=tab["lock_tx"], ceiling=proposal.ceiling_usdc)

        # 6. Meter usage. Simulated: the job uses 60-95% of the estimate.
        used_units = round(proposal.estimated_units * random.uniform(0.6, 0.95), 2)
        for i in range(1, config.METER_TICKS + 1):
            await asyncio.sleep(config.METER_TICK_SECONDS)
            units = round(used_units * i / config.METER_TICKS, 2)
            spent = round(units * proposal.unit_price_usdc, 6)
            await run.emit("metering", f"{units} units used, {spent} USDC",
                           units=units, spent_usdc=spent, ceiling=proposal.ceiling_usdc)

        actual = round(used_units * proposal.unit_price_usdc, 6)
        assert 0 < actual <= proposal.ceiling_usdc, f"actual {actual} outside (0, {proposal.ceiling_usdc}]"

        # 7. Settle once for the exact amount; the rest is refunded.
        await run.emit("settling", f"Settling {actual} USDC")
        settled = await _post(client, f"{config.TAB_BASE_URL}/tab/settle",
                              {"tab_id": tab["tab_id"], "actual_amount": actual})
        refund = round(proposal.ceiling_usdc - actual, 6)
        await run.emit("settled", f"Paid {actual} USDC, refunded {refund} USDC",
                       actual_usdc=actual, refund_usdc=refund,
                       settle_tx=settled["settle_tx"], refund_tx=settled.get("refund_tx"))


def start_run(url: str) -> Run:
    run = Run(url)
    RUNS[run.id] = run
    asyncio.create_task(execute(run))
    return run
