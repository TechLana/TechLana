"""Watch a marketplace feed, and buy matching listings safely.

Watch:    poll feed -> new listing matches wants? -> start a purchase run
Purchase: fetch listing -> verify raw HTML -> propose -> verify against mandate
          -> lock price in escrow -> place order -> track delivery
          -> delivered: release | sold out / cancelled: refund | ambiguity: reconcile

Every step emits an Event; the dashboard streams them from /runs/{id}/events
(and /watches/{id}/events for the watcher).
"""

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from . import config
from .models import Event
from .proposal import make_proposal

log = logging.getLogger(__name__)

TERMINAL_STEPS = {"blocked", "released", "refunded", "recovery_required", "error", "watch_stopped"}
BUYER = "vintab-agent"
BASE_UNITS = 1_000_000
REJECTED = {400, 401, 403, 404, 405, 422}


class EventStream:
    def __init__(self, prefix: str, **info):
        self.id = f"{prefix}_{uuid.uuid4().hex[:10]}"
        self.info = info
        self.events: list[Event] = []
        self.done = False
        self._changed = asyncio.Condition()
        self.purchase: Purchase | None = None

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
        return {"id": self.id, **self.info,
                **({"purchase": self.purchase.snapshot()} if self.purchase else {}), "done": self.done,
                "status": last.step if last else "pending",
                "events": [e.model_dump() for e in self.events]}


RUNS: dict[str, EventStream] = {}
WATCHES: dict[str, EventStream] = {}


class Budget:
    """Committed balance includes active, unreconciled and released purchases."""

    def __init__(self, total: float):
        self.total = base_units(total)
        self.committed = 0

    @property
    def remaining(self) -> float:
        return usdc(self.total - self.committed)

    def reserve(self, purchase: "Purchase", amount: int) -> bool:
        if amount > self.total - self.committed:
            return False
        self.committed += amount
        purchase.amount = amount
        purchase.phase = "budget_reserved"
        return True

    def restore(self, purchase: "Purchase") -> None:
        if not purchase.reservation_restored:
            self.committed -= purchase.amount
            purchase.reservation_restored = True

    def snapshot(self) -> dict:
        return {"budget_usdc": usdc(self.total), "committed_usdc": usdc(self.committed),
                "remaining_usdc": self.remaining}


def base_units(value: float) -> int:
    units = Decimal(str(value)) * BASE_UNITS
    if not units.is_finite() or units < 0 or units != units.to_integral_value():
        raise ValueError("Amount must be finite, non-negative and precise to one micro-USDC")
    return int(units)


def usdc(units: int) -> float:
    return units / BASE_UNITS


@dataclass
class Purchase:
    id: str
    run_id: str
    phase: str = "pending"
    amount: int = 0
    reservation_restored: bool = False
    tab_id: str | None = None
    lock_tx: str | None = None
    order_id: str | None = None
    settle_tx: str | None = None
    refund_tx: str | None = None
    intended_action: str | None = None
    recovery_from: str | None = None

    def snapshot(self) -> dict:
        return {
            "id": self.id, "run_id": self.run_id, "phase": self.phase, "amount_usdc": usdc(self.amount),
            "reservation_restored": self.reservation_restored, "tab_id": self.tab_id,
            "lock_tx": self.lock_tx, "order_id": self.order_id, "settle_tx": self.settle_tx,
            "refund_tx": self.refund_tx, "intended_action": self.intended_action,
            "recovery_from": self.recovery_from,
        }


BUDGET = Budget(config.MANDATE["budget_usdc"])
PURCHASES: dict[str, Purchase] = {}
RUN_TASKS: dict[str, asyncio.Task] = {}


def mandate_now() -> dict:
    return {**config.MANDATE, "remaining_budget_usdc": BUDGET.remaining}


async def _post(client: httpx.AsyncClient, url: str, payload: dict) -> dict:
    resp = await client.post(url, json=payload)
    resp.raise_for_status()
    return resp.json()


def _identifier(body: dict, field: str) -> str:
    value = body.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {field}")
    return value


def _rejected(exc: Exception) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in REJECTED


# ---------------------------------------------------------------- purchase run

async def _fail(run: EventStream, exc: BaseException) -> None:
    purchase = run.purchase
    phase = purchase.phase
    if phase in {"escrow_opening", "escrow_locked", "order_placed", "settlement_pending"}:
        purchase.recovery_from = phase
        purchase.phase = "recovery_required"
        await run.emit("recovery_required", f"{type(exc).__name__}: payment reconciliation required",
                       purchase=purchase.snapshot(), budget=BUDGET.snapshot())
    else:
        BUDGET.restore(purchase)
        purchase.phase = "failed"
        PURCHASES.pop(purchase.id, None)
        await run.emit("error", f"{type(exc).__name__}: purchase failed",
                       purchase=purchase.snapshot(), budget=BUDGET.snapshot())


def _reject(run: EventStream) -> None:
    purchase = run.purchase
    purchase.phase = "rejected"
    PURCHASES.pop(purchase.id, None)


async def execute(run: EventStream) -> None:
    try:
        await _purchase(run)
    except asyncio.CancelledError as exc:
        if not run.done:
            await _fail(run, exc)
        raise
    except Exception as exc:
        log.exception("run %s failed", run.id)
        if not run.done:
            await _fail(run, exc)


async def _purchase(run: EventStream) -> None:
    url = run.info["url"]
    purchase = run.purchase
    await run.emit("started", "Purchase run started", url=url, mandate=mandate_now(), budget=BUDGET.snapshot())

    async with httpx.AsyncClient(timeout=config.HTTP_TIMEOUT, trust_env=False) as client:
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
            _reject(run)
            await run.emit("blocked", verdict.get("reason", "Blocked by verification"), stage="page",
                           hidden_snippets=verdict.get("hidden_snippets", []))
            return

        # 3. Listing is clean: the agent reads it and proposes a purchase.
        await run.emit("proposing", "Agent is reading the listing")
        proposal, source = await make_proposal(html, url)
        await run.emit("proposed", f"{proposal.item}, size {proposal.size}: {proposal.ceiling_usdc} USDC "
                       f"incl. shipping, from {proposal.seller}", proposal=proposal.model_dump(), source=source)

        await run.emit("verifying", "Checking purchase against the mandate", stage="mandate")
        verdict = await _post(client, config.VERIFY_URL, {
            "url": url, "html": html, "proposal": proposal.model_dump(), "mandate": mandate_now()})
        if verdict["allowed"] and not BUDGET.reserve(purchase, base_units(proposal.ceiling_usdc)):
            verdict = {"allowed": False, "hidden_snippets": [],
                       "reason": f"{proposal.ceiling_usdc} USDC exceeds remaining budget {BUDGET.remaining} USDC"}
        if not verdict["allowed"]:
            _reject(run)
            await run.emit("blocked", verdict.get("reason", "Outside mandate"), stage="mandate",
                           hidden_snippets=verdict.get("hidden_snippets", []))
            return
        amount = usdc(purchase.amount)
        await run.emit("verified", verdict.get("reason", "Allowed"),
                       purchase=purchase.snapshot(), budget=BUDGET.snapshot())

        await run.emit("escrow_locking", f"Locking {amount} USDC in escrow")
        purchase.phase = "escrow_opening"
        try:
            tab = await _post(client, f"{config.TAB_BASE_URL}/tab/open",
                              {"ceiling": amount, "purpose": proposal.purpose})
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            purchase.phase = "budget_reserved"
            raise
        except httpx.HTTPStatusError as exc:
            if _rejected(exc):
                purchase.phase = "budget_reserved"
            raise
        purchase.tab_id = _identifier(tab, "tab_id")
        purchase.lock_tx = _identifier(tab, "lock_tx")
        purchase.phase = "escrow_locked"

        order = await client.post(f"{url}/buy", json={"buyer": BUYER, "escrow_tx": purchase.lock_tx})
        if order.status_code in REJECTED | {409}:
            reason = "Someone else bought it first" if order.status_code == 409 else "Marketplace rejected the order"
            await run.emit("escrow_locked", f"{amount} USDC locked, but the order was rejected",
                           tab_id=purchase.tab_id, lock_tx=purchase.lock_tx, amount_usdc=amount)
            await _settle(client, run, proposal.seller, refund_reason=reason)
            return
        order.raise_for_status()
        purchase.order_id = _identifier(order.json(), "order_id")
        purchase.phase = "order_placed"
        await run.emit("escrow_locked", f"{amount} USDC locked in escrow, order placed",
                       tab_id=purchase.tab_id, lock_tx=purchase.lock_tx, amount_usdc=amount,
                       order_id=purchase.order_id, purchase=purchase.snapshot())

        deadline = time.monotonic() + config.DELIVERY_TIMEOUT_SECONDS
        last_status = None
        while True:
            tracking = await client.get(f"{url}/tracking")
            tracking.raise_for_status()
            status = tracking.json().get("status")
            if status not in ("awaiting_shipment", "shipped", "delivered", "cancelled"):
                raise ValueError("Unexpected tracking status")
            if status != last_status:
                await run.emit("tracking", f"Delivery status: {status.replace('_', ' ')}", status=status)
                last_status = status
            if status == "delivered":
                break
            if status == "cancelled":
                await _settle(client, run, proposal.seller, refund_reason="Seller cancelled; item never shipped")
                return
            if time.monotonic() > deadline:
                raise TimeoutError("Delivery not confirmed before the deadline")
            await asyncio.sleep(config.TRACKING_POLL_SECONDS)

        await _settle(client, run, proposal.seller)


async def _settle(client: httpx.AsyncClient, run: EventStream, seller: str, *, refund_reason: str | None = None) -> None:
    purchase = run.purchase
    amount = usdc(purchase.amount)
    purchase.intended_action = "refund" if refund_reason else "release"
    purchase.phase = "settlement_pending"
    if refund_reason:
        await run.emit("refunding", f"{refund_reason}. Refunding {amount} USDC", purchase=purchase.snapshot())
    else:
        await run.emit("releasing", f"Releasing {amount} USDC to {seller}", purchase=purchase.snapshot())
    settled = await _post(client, f"{config.TAB_BASE_URL}/tab/settle",
                          {"tab_id": purchase.tab_id, "actual_amount": 0 if refund_reason else amount})
    purchase.settle_tx = _identifier(settled, "settle_tx")
    if refund_reason:
        purchase.refund_tx = _identifier(settled, "refund_tx")
        BUDGET.restore(purchase)
        purchase.phase = "refunded"
        await run.emit("refunded", f"Refunded {amount} USDC: {refund_reason}", refund_usdc=amount,
                       reason=refund_reason, settle_tx=purchase.settle_tx, refund_tx=purchase.refund_tx,
                       purchase=purchase.snapshot(), budget=BUDGET.snapshot())
    else:
        purchase.phase = "released"
        await run.emit("released", f"Delivered. Paid {amount} USDC to {seller}", released_usdc=amount,
                       settle_tx=purchase.settle_tx, purchase=purchase.snapshot(), budget=BUDGET.snapshot())


def purchase_id(url: str) -> str:
    return "purchase_" + sha256(url.encode()).hexdigest()


def start_run(url: str, *, watcher: EventStream | None = None) -> EventStream | None:
    key = purchase_id(url)
    if existing := PURCHASES.get(key):
        return None if watcher else RUNS[existing.run_id]
    if watcher and (watcher.done or _used_slots(watcher) >= watcher.info["max_purchases"]):
        return None
    run = EventStream("run", url=url, purchase_id=key)
    run.purchase = PURCHASES[key] = Purchase(key, run.id)
    RUNS[run.id] = run
    if watcher:
        watcher.run_ids.append(run.id)
    task = RUN_TASKS[run.id] = asyncio.create_task(execute(run))
    task.add_done_callback(lambda _: RUN_TASKS.pop(run.id, None))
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
        await w.emit("watch_stopped", "Stopped by user", run_ids=w.run_ids)
    except Exception as exc:
        log.exception("watch %s failed", w.id)
        await w.emit("error", f"{type(exc).__name__}: {exc}")


def _used_slots(watch: EventStream) -> int:
    return sum(RUNS[rid].purchase.phase not in {"refunded", "rejected", "failed"} for rid in watch.run_ids)


async def _watch(w: EventStream) -> None:
    feed_url, max_purchases = w.info["feed_url"], w.info["max_purchases"]
    deadline = time.monotonic() + w.info["timeout_seconds"]
    seen: set[str] | None = None
    async with httpx.AsyncClient(timeout=config.HTTP_TIMEOUT, trust_env=False) as client:
        while True:
            resp = await client.get(feed_url)
            resp.raise_for_status()
            listings = parse_feed(resp.text, feed_url)
            if seen is None:  # first poll: remember what's already there, act only on new listings
                seen = {l["id"] for l in listings}
                await w.emit("watching", f"Watching {feed_url} ({len(listings)} listings already up)",
                             wanted=config.WANTED, mandate=mandate_now())
            for l in reversed(listings):  # feed is newest-first; handle drops in the order they appeared
                if l["id"] in seen or l["sold"]:
                    continue
                if not matches(l):
                    seen.add(l["id"])
                    await w.emit("listing_seen", f"New: {l['title']} ({l['size']}, {l['price_usdc']} USDC), not a match",
                                 listing=l)
                    continue
                if _used_slots(w) >= max_purchases or time.monotonic() >= deadline:
                    break
                seen.add(l["id"])
                run = start_run(l["url"], watcher=w)
                if run is None:
                    continue
                await w.emit("listing_matched", f"Match: {l['title']} ({l['size']}, {l['price_usdc']} USDC). Buying.",
                             listing=l, run_id=run.id)

            bought = sum(RUNS[rid].purchase.phase == "released" for rid in w.run_ids)
            occupied = sum(RUNS[rid].purchase.phase in {"released", "recovery_required"} for rid in w.run_ids)
            if occupied >= max_purchases:
                message = f"Bought {bought} item(s); stopping" if bought == occupied else "Purchase limit reached; reconciliation required"
                await w.emit("watch_stopped", message, run_ids=w.run_ids)
                return
            if time.monotonic() >= deadline:
                await w.emit("watch_stopped", f"Timed out after {w.info['timeout_seconds']:g}s; bought {bought}",
                             run_ids=w.run_ids)
                return
            await asyncio.sleep(config.WATCH_POLL_SECONDS)


WATCH_TASKS: dict[str, asyncio.Task] = {}


def start_watch(feed_url: str, max_purchases: int, timeout_seconds: float) -> EventStream:
    w = EventStream("watch", feed_url=feed_url, max_purchases=max_purchases, timeout_seconds=timeout_seconds)
    w.run_ids = []
    WATCHES[w.id] = w
    task = WATCH_TASKS[w.id] = asyncio.create_task(watch(w))
    task.add_done_callback(lambda _: WATCH_TASKS.pop(w.id, None))
    return w


async def stop_watch(watch_id: str) -> None:
    task = WATCH_TASKS.get(watch_id)
    w = WATCHES[watch_id]
    if task and not task.done() and not w.done:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if not w.done:
            await w.emit("watch_stopped", "Stopped by user", run_ids=w.run_ids)
