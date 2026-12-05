import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app import config, orchestrator as orch
from app.models import PaymentProposal

BASE = "http://localhost:8000"
LISTING = f"{BASE}/market/listing/1"
PROPOSAL = PaymentProposal(
    provider="retrorack.demo", purpose="Buy Jacket", unit_price_usdc=14, estimated_units=1,
    ceiling_usdc=14, item="Jacket", brand="Carhartt", size="M", seller="@shop",
    item_price_usdc=12, shipping_usdc=2,
)
ALLOW = {"allowed": True, "reason": "Allowed", "hidden_snippets": []}


class PurchaseTests(unittest.IsolatedAsyncioTestCase):
    def apply(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    async def asyncSetUp(self):
        self.calls = []
        self.open_outcome = self.order_outcome = self.tracking_outcome = self.settle_outcome = None
        self.tracking_started = asyncio.Event()
        self.unblock_tracking = asyncio.Event()
        self.unblock_tracking.set()
        self.watch_started = asyncio.Event()
        self.listings_ready = False
        self.propose = AsyncMock(return_value=(PROPOSAL, "parser"))
        client = httpx.AsyncClient
        transport = httpx.MockTransport(self.dispatch)
        self.apply(patch.object(orch.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=transport, **kw)))
        self.apply(patch.object(orch, "make_proposal", self.propose))
        self.apply(patch.object(orch, "BUDGET", orch.Budget(20)))
        for name in ("RUNS", "WATCHES", "PURCHASES", "RUN_TASKS", "WATCH_TASKS"):
            self.apply(patch.object(orch, name, {}))
        for name, value in (("VERIFY_URL", f"{BASE}/verify"), ("TAB_BASE_URL", f"{BASE}/mock"),
                            ("WATCH_POLL_SECONDS", 0.001)):
            self.apply(patch.object(config, name, value))

    async def asyncTearDown(self):
        tasks = [*orch.RUN_TASKS.values(), *orch.WATCH_TASKS.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def dispatch(self, request):
        path = request.url.path
        payload = json.loads(request.content) if request.content else None
        self.calls.append((path, payload))
        if path == "/verify":
            return httpx.Response(200, json=ALLOW)
        if path == "/mock/tab/open":
            return self.reply(self.open_outcome, {"tab_id": "tab-1", "lock_tx": "mock-lock"})
        if path.endswith("/buy"):
            return self.reply(self.order_outcome, {"order_id": "order_1", "seller": "@shop"})
        if path.endswith("/tracking"):
            self.tracking_started.set()
            await self.unblock_tracking.wait()
            return self.reply(self.tracking_outcome, {"status": "delivered"})
        if path == "/mock/tab/settle":
            return self.reply(self.settle_outcome, {"settle_tx": "mock-settle", "refund_tx": "mock-refund"})
        if path == "/market/":
            self.watch_started.set()
            html = "".join(f'<article class="listing" data-id="{i}"><a href="listing/{i}">Carhartt</a>'
                           f'<span class="size">M</span><span class="price">12 USDC</span></article>'
                           for i in (1, 2)) if self.listings_ready else ""
            return httpx.Response(200, text=html)
        return httpx.Response(200, text="<h1>Jacket</h1>")

    @staticmethod
    def reply(outcome, default):
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, int):
            return httpx.Response(outcome)
        return httpx.Response(200, json=outcome if outcome is not None else default)

    def count(self, path):
        return sum(p == path for p, _ in self.calls)

    async def finished(self, run):
        if task := orch.RUN_TASKS.get(run.id):
            await asyncio.wait_for(asyncio.shield(task), 1)
        self.assertTrue(run.done)
        return run.events[-1].step

    async def test_confirmed_open_failure_restores_budget_and_allows_retry(self):
        self.open_outcome = httpx.ConnectError("refused")
        first = orch.start_run(LISTING)
        self.assertEqual(await self.finished(first), "error")
        self.assertEqual(orch.BUDGET.remaining, 20)
        self.open_outcome = None
        second = orch.start_run(LISTING)
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(first.purchase.id, second.purchase.id)
        self.assertEqual(await self.finished(second), "released")
        self.assertEqual(orch.BUDGET.remaining, 6)

    async def test_ambiguous_open_preserves_budget_and_blocks_retry(self):
        for outcome in (httpx.ReadTimeout("lost response"), 503, {"tab_id": "tab-1"}):
            with self.subTest(outcome=outcome):
                orch.PURCHASES.clear()
                orch.BUDGET = orch.Budget(20)
                self.open_outcome = outcome
                run = orch.start_run(LISTING)
                self.assertEqual(await self.finished(run), "recovery_required")
                self.assertEqual(run.purchase.recovery_from, "escrow_opening")
                self.assertEqual(orch.BUDGET.remaining, 6)
                self.assertIs(orch.start_run(LISTING), run)
        self.assertEqual(self.count("/mock/tab/open"), 3)
        self.assertEqual(self.count("/mock/tab/settle"), 0)

    async def test_tracking_failure_retains_locked_identifiers(self):
        self.tracking_outcome = 503
        run = orch.start_run(LISTING)
        self.assertEqual(await self.finished(run), "recovery_required")
        txn = run.purchase
        self.assertEqual((txn.recovery_from, txn.tab_id, txn.lock_tx, txn.order_id),
                         ("order_placed", "tab-1", "mock-lock", "order_1"))
        self.assertEqual(orch.BUDGET.remaining, 6)
        self.assertEqual(self.count("/mock/tab/settle"), 0)

    async def test_settlement_timeout_does_not_retry_or_restore_reservation(self):
        for status, amount in (("delivered", 14), ("cancelled", 0)):
            with self.subTest(status=status):
                orch.PURCHASES.clear()
                orch.BUDGET = orch.Budget(20)
                self.tracking_outcome = {"status": status}
                self.settle_outcome = httpx.ReadTimeout("lost response")
                run = orch.start_run(LISTING)
                self.assertEqual(await self.finished(run), "recovery_required")
                self.assertEqual(run.purchase.recovery_from, "settlement_pending")
                self.assertIs(orch.start_run(LISTING), run)
                self.assertEqual(orch.BUDGET.remaining, 6)
                self.assertEqual(self.calls[-1], ("/mock/tab/settle", {"tab_id": "tab-1", "actual_amount": amount}))
        self.assertEqual(self.count("/mock/tab/settle"), 2)

    async def test_definitive_order_rejection_refunds_once(self):
        self.order_outcome = 409
        run = orch.start_run(LISTING)
        self.assertEqual(await self.finished(run), "refunded")
        self.assertEqual(orch.BUDGET.remaining, 20)
        self.assertIs(orch.start_run(LISTING), run)
        self.assertEqual(self.count("/mock/tab/settle"), 1)

    async def test_ambiguous_order_does_not_issue_refund(self):
        self.order_outcome = httpx.ReadTimeout("lost response")
        run = orch.start_run(LISTING)
        self.assertEqual(await self.finished(run), "recovery_required")
        self.assertEqual(run.purchase.recovery_from, "escrow_locked")
        self.assertEqual(orch.BUDGET.remaining, 6)
        self.assertEqual(self.count("/mock/tab/settle"), 0)

    async def test_duplicate_attempt_and_budget_reservation_are_atomic(self):
        self.unblock_tracking.clear()
        run = orch.start_run(LISTING)
        self.assertIs(orch.start_run(LISTING), run)
        other = orch.start_run(f"{BASE}/market/listing/2")
        await asyncio.wait_for(self.tracking_started.wait(), 1)
        self.assertEqual(await self.finished(other), "blocked")
        self.unblock_tracking.set()
        self.assertEqual(await self.finished(run), "released")
        self.assertIs(orch.start_run(LISTING), run)
        self.assertEqual(self.count("/mock/tab/open"), 1)
        self.assertEqual(orch.BUDGET.remaining, 6)

    async def test_watchers_reserve_slots_and_stopping_leaves_locked_run_alive(self):
        orch.BUDGET = orch.Budget(30)
        self.unblock_tracking.clear()
        first = orch.start_watch(f"{BASE}/market/", 1, 10)
        second = orch.start_watch(f"{BASE}/market/", 1, 10)
        while not all(w.events for w in (first, second)):
            await asyncio.sleep(0)
        self.listings_ready = True
        async def wait_for_runs():
            while not first.run_ids or not second.run_ids:
                await asyncio.sleep(0)
        await asyncio.wait_for(wait_for_runs(), 1)
        self.assertEqual([len(w.run_ids) for w in (first, second)], [1, 1])
        runs = [orch.RUNS[w.run_ids[0]] for w in (first, second)]
        self.assertNotEqual(runs[0].purchase.id, runs[1].purchase.id)
        self.assertIs(orch.start_run(runs[0].info["url"]), runs[0])
        await asyncio.wait_for(self.tracking_started.wait(), 1)
        await orch.stop_watch(first.id)
        await orch.stop_watch(second.id)
        self.unblock_tracking.set()
        for run in runs:
            self.assertEqual(await self.finished(run), "released")
        self.assertEqual(self.count("/mock/tab/open"), 2)
