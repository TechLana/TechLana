"""Watch a marketplace feed, and buy matching listings safely.

Watch:    poll feed -> new listing matches wants? -> start a purchase run
Purchase: fetch listing -> verify raw HTML -> propose -> verify against mandate
          -> lock price in escrow -> place order -> track delivery
          -> delivered: release to seller | sold out / cancelled / timeout: refund

Every step emits an Event; the dashboard streams them from /runs/{id}/events
(and /watches/{id}/events for the watcher).
"""

import asyncio
import logging
import re
import time
import uuid
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from . import config
from .models import Event
from .proposal import make_proposal

log = logging.getLogger(__name__)

TERMINAL_STEPS = {"blocked", "released", "refunded", "error", "watch_stopped"}
BUYER = "governed-tab-agent"


class EventStream:
    def __init__(self, prefix: str, **info):
        self.id = f"{prefix}_{uuid.uuid4().hex[:10]}"
        self.info = info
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

    def has(self, step: str) -> bool:
        return any(e.step == step for e in self.events)

    def summary(self) -> dict:
        last = self.events[-1] if self.events else None
        return {"id": self.id, **self.info, "done": self.done,
                "status": last.step if last else "pending",
                "events": [e.model_dump() for e in self.events]}


RUNS: dict[str, EventStream] = {}
WATCHES: dict[str, EventStream] = {}


class Budget:
    """Total spend across purchases. Money is 'committed' from escrow lock until refund."""

    def __init__(self, total: float):
        self.total = total
        self.committed = 0.0
        self.lock = asyncio.Lock()

    @property
    def remaining(self) -> float:
        return round(self.total - self.committed, 6)

    def snapshot(self) -> dict:
        return {"budget_usdc": self.total, "committed_usdc": round(self.committed, 6),
                "remaining_usdc": self.remaining}


BUDGET = Budget(config.MANDATE["budget_usdc"])


def mandate_now() -> dict:
    return {**config.MANDATE, "remaining_budget_usdc": BUDGET.remaining}


async def _post(client: httpx.AsyncClient, url: str, payload: dict) -> dict:
    resp = await client.post(url, json=payload)
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------- purchase run

async def execute(run: EventStream) -> None:
    try:
        await _purchase(run)
    except Exception as exc:
        log.exception("run %s failed", run.id)
        await run.emit("error", f"{type(exc).__name__}: {exc}")


async def _purchase(run: EventStream) -> None:
    url = run.info["url"]
    await run.emit("started", "Purchase run started", url=url, mandate=mandate_now(), budget=BUDGET.snapshot())

    async with httpx.AsyncClient(timeout=config.HTTP_TIMEOUT, follow_redirects=True) as client:
        # 1. Fetch the raw listing.
        await run.emit("fetching", f"Fetching {url}")
        page = await client.get(url)
        page.raise_for_status()
        html = page.text
        await run.emit("fetched", f"Fetched {len(html)} bytes", bytes=len(html))

        # 2. Scan the RAW listing for hidden instructions before any model reads it.
        await run.emit("verifying", "Scanning listing for hidden instructions", stage="page")
        verdict = await _post(client, config.VERIFY_URL, {"url": url, "html": html})
        if not verdict["allowed"]:
            await run.emit("blocked", verdict.get("reason", "Blocked by verification"), stage="page",
                           hidden_snippets=verdict.get("hidden_snippets", []))
            return

        # 3. Listing is clean: the agent reads it and proposes a purchase.
        await run.emit("proposing", "Agent is reading the listing")
        proposal, source = await make_proposal(html, url)
        await run.emit("proposed", f"{proposal.item}, size {proposal.size}: {proposal.ceiling_usdc} USDC "
                       f"incl. shipping, from {proposal.seller}", proposal=proposal.model_dump(), source=source)

        # 4. Mandate check (verification service) + budget reservation (here), atomically.
        async with BUDGET.lock:
            await run.emit("verifying", "Checking purchase against the mandate", stage="mandate")
            verdict = await _post(client, config.VERIFY_URL, {
                "url": url, "html": html, "proposal": proposal.model_dump(), "mandate": mandate_now()})
            if verdict["allowed"] and proposal.ceiling_usdc > BUDGET.remaining:
                verdict = {"allowed": False, "hidden_snippets": [],
                           "reason": f"{proposal.ceiling_usdc} USDC exceeds remaining budget {BUDGET.remaining} USDC"}
            if not verdict["allowed"]:
                await run.emit("blocked", verdict.get("reason", "Outside mandate"), stage="mandate",
                               hidden_snippets=verdict.get("hidden_snippets", []))
                return
            BUDGET.committed += proposal.ceiling_usdc
        await run.emit("verified", verdict.get("reason", "Allowed"), budget=BUDGET.snapshot())

        # 5. Lock the price in escrow.
        await run.emit("escrow_locking", f"Locking {proposal.ceiling_usdc} USDC in escrow")
        tab = await _post(client, f"{config.TAB_BASE_URL}/tab/open",
                          {"ceiling": proposal.ceiling_usdc, "purpose": proposal.purpose})

        # 6. Place the order. Someone may have been faster.
        order = await client.post(f"{url}/buy", json={"buyer": BUYER, "escrow_tx": tab["lock_tx"]})
        if order.status_code == 409:
            await run.emit("escrow_locked", f"{proposal.ceiling_usdc} USDC locked, but the item sold first",
                           tab_id=tab["tab_id"], lock_tx=tab["lock_tx"], amount_usdc=proposal.ceiling_usdc)
            await _refund(client, run, tab, proposal.ceiling_usdc, "Someone else bought it first")
            return
        order.raise_for_status()
        await run.emit("escrow_locked", f"{proposal.ceiling_usdc} USDC locked in escrow, order placed",
                       tab_id=tab["tab_id"], lock_tx=tab["lock_tx"], amount_usdc=proposal.ceiling_usdc,
                       order_id=order.json().get("order_id"))

        # 7. Track delivery.
        deadline = time.time() + config.DELIVERY_TIMEOUT_SECONDS
        last_status = None
        while True:
            status = (await client.get(f"{url}/tracking")).json().get("status")
            if status != last_status:
                await run.emit("tracking", f"Delivery status: {status.replace('_', ' ')}", status=status)
                last_status = status
            if status == "delivered":
                break
            if status == "cancelled":
                await _refund(client, run, tab, proposal.ceiling_usdc, "Seller cancelled; item never shipped")
                return
            if time.time() > deadline:
                await _refund(client, run, tab, proposal.ceiling_usdc,
                              f"Not delivered within {config.DELIVERY_TIMEOUT_SECONDS:g}s")
                return
            await asyncio.sleep(config.TRACKING_POLL_SECONDS)

        # 8. Delivered: release the full escrow to the seller.
        await run.emit("releasing", f"Releasing {proposal.ceiling_usdc} USDC to {proposal.seller}")
        settled = await _post(client, f"{config.TAB_BASE_URL}/tab/settle",
                              {"tab_id": tab["tab_id"], "actual_amount": proposal.ceiling_usdc})
        await run.emit("released", f"Delivered. Paid {proposal.ceiling_usdc} USDC to {proposal.seller}",
                       released_usdc=proposal.ceiling_usdc, settle_tx=settled["settle_tx"],
                       budget=BUDGET.snapshot())


async def _refund(client: httpx.AsyncClient, run: EventStream, tab: dict, amount: float, reason: str) -> None:
    await run.emit("refunding", f"{reason}. Refunding {amount} USDC")
    settled = await _post(client, f"{config.TAB_BASE_URL}/tab/settle", {"tab_id": tab["tab_id"], "actual_amount": 0})
    async with BUDGET.lock:
        BUDGET.committed = round(BUDGET.committed - amount, 6)
    assert BUDGET.committed >= -1e-6, f"budget went negative: {BUDGET.committed}"
    await run.emit("refunded", f"Refunded {amount} USDC: {reason}", refund_usdc=amount, reason=reason,
                   settle_tx=settled.get("settle_tx"), refund_tx=settled.get("refund_tx"),
                   budget=BUDGET.snapshot())


def start_run(url: str) -> EventStream:
    run = EventStream("run", url=url)
    RUNS[run.id] = run
    asyncio.create_task(execute(run))
    return run


# ---------------------------------------------------------------- watcher

def parse_feed(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for art in soup.select("article.listing"):
        a = art.find("a", href=True)
        size = art.select_one(".size")
        price = art.select_one(".price")
        if not (a and size and price):
            continue
        out.append({
            "id": art.get("data-id") or a["href"],
            "url": urljoin(base_url, a["href"]),
            "title": a.get_text(strip=True),
            "size": size.get_text(strip=True).removeprefix("Size:").strip().upper(),
            "price_usdc": float(re.sub(r"[^\d.]", "", price.get_text()) or 0),
            "sold": art.select_one(".sold") is not None,
        })
    return out


def matches(listing: dict) -> bool:
    title = listing["title"].lower()
    return any(k in title for k in config.WANTED["keywords"]) and listing["size"] in config.WANTED["sizes"]


async def watch(w: EventStream) -> None:
    try:
        await _watch(w)
    except asyncio.CancelledError:
        await w.emit("watch_stopped", "Stopped by user")
    except Exception as exc:
        log.exception("watch %s failed", w.id)
        await w.emit("error", f"{type(exc).__name__}: {exc}")


async def _watch(w: EventStream) -> None:
    feed_url, max_purchases = w.info["feed_url"], w.info["max_purchases"]
    deadline = time.time() + w.info["timeout_seconds"]
    spawned: list[str] = []
    seen: set[str] | None = None
    async with httpx.AsyncClient(timeout=config.HTTP_TIMEOUT) as client:
        while True:
            resp = await client.get(feed_url)
            resp.raise_for_status()
            listings = parse_feed(resp.text, feed_url)
            if seen is None:  # first poll: remember what's already there, act only on new listings
                seen = {l["id"] for l in listings}
                await w.emit("watching", f"Watching {feed_url} ({len(listings)} listings already up)",
                             wanted=config.WANTED, mandate=mandate_now())
            for l in listings:
                if l["id"] in seen or l["sold"]:
                    continue
                seen.add(l["id"])
                if not matches(l):
                    await w.emit("listing_seen", f"New: {l['title']} ({l['size']}, {l['price_usdc']} USDC), not a match",
                                 listing=l)
                    continue
                run = start_run(l["url"])
                spawned.append(run.id)
                await w.emit("listing_matched", f"Match: {l['title']} ({l['size']}, {l['price_usdc']} USDC). Buying.",
                             listing=l, run_id=run.id)

            bought = sum(1 for rid in spawned if RUNS[rid].has("escrow_locked") and not RUNS[rid].has("refunded"))
            if bought >= max_purchases:
                await w.emit("watch_stopped", f"Bought {bought} item(s); stopping", run_ids=spawned)
                return
            if time.time() > deadline:
                await w.emit("watch_stopped", f"Timed out after {w.info['timeout_seconds']:g}s; bought {bought}",
                             run_ids=spawned)
                return
            await asyncio.sleep(config.WATCH_POLL_SECONDS)


WATCH_TASKS: dict[str, asyncio.Task] = {}


def start_watch(feed_url: str, max_purchases: int, timeout_seconds: float) -> EventStream:
    w = EventStream("watch", feed_url=feed_url, max_purchases=max_purchases, timeout_seconds=timeout_seconds)
    WATCHES[w.id] = w
    WATCH_TASKS[w.id] = asyncio.create_task(watch(w))
    return w


def stop_watch(watch_id: str) -> None:
    task = WATCH_TASKS.get(watch_id)
    if task and not task.done():
        task.cancel()
