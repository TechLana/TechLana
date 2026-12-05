import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app import config, main, orchestrator as orch, proposal
from app.models import PaymentProposal

BASE = "http://localhost:8000"
LISTING = f"{BASE}/market/listing/1"
PROPOSAL = PaymentProposal(
    provider="retrorack.demo", purpose="Buy Jacket", unit_price_usdc=14, estimated_units=1,
    ceiling_usdc=14, item="Jacket", brand="Carhartt", size="M", seller="@shop",
    item_price_usdc=12, shipping_usdc=2,
)
ALLOW = {"allowed": True, "reason": "Allowed", "hidden_snippets": []}
QUOTE = "a" * 64
PAGE = """<h1>Jacket</h1><main>Marketplace: retrorack.demo Brand: Carhartt Size: M
Price: 12 USDC Shipping: 2 USDC Seller: @shop Payment: Escrow</main>"""


class PurchaseTests(unittest.IsolatedAsyncioTestCase):
    def apply(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    async def asyncSetUp(self):
        self.calls = []
        self.open_outcome = self.order_outcome = self.tracking_outcome = self.settle_outcome = None
        self.page_outcome = self.verify_outcome = self.mandate_outcome = None
        self.tracking_started = asyncio.Event()
        self.unblock_tracking = asyncio.Event()
        self.unblock_tracking.set()
        self.watch_started = asyncio.Event()
        self.listings_ready = False
        self.propose = AsyncMock(return_value=(PROPOSAL, "parser"))
        self.client_cls = client = httpx.AsyncClient
        transport = httpx.MockTransport(self.dispatch)
        self.apply(patch.object(orch.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=transport, **kw)))
        self.apply(patch.object(orch, "make_proposal", self.propose))
        self.apply(patch.object(orch, "BUDGET", orch.Budget(20)))
        for name in ("RUNS", "WATCHES", "PURCHASES", "RUN_TASKS", "WATCH_TASKS"):
            self.apply(patch.object(orch, name, {}))
        for name in ("RUNS", "WATCHES", "BUDGET"):
            self.apply(patch.object(main, name, getattr(orch, name)))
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
            return self.reply(self.mandate_outcome if "proposal" in payload else self.verify_outcome, ALLOW)
        if path == "/mock/tab/open":
            return self.reply(self.open_outcome, {"tab_id": "tab-1", "lock_tx": "mock-lock"})
        if path.endswith("/buy"):
            lid = int(path.split("/")[-2])
            self.assertEqual(payload["quote"], QUOTE)
            return self.reply(self.order_outcome, {"order_id": f"order_{lid}", "seller": "@shop",
                                                   "listing_id": lid, "quote": QUOTE})
        if path.endswith("/tracking"):
            self.tracking_started.set()
            await self.unblock_tracking.wait()
            lid = int(path.split("/")[-2])
            if isinstance(self.tracking_outcome, dict):
                return httpx.Response(200, json={"listing_id": lid, "order_id": f"order_{lid}", **self.tracking_outcome})
            return self.reply(self.tracking_outcome, {"status": "delivered", "listing_id": lid, "order_id": f"order_{lid}"})
        if path == "/mock/tab/settle":
            refund_tx = "mock-refund" if payload["actual_amount"] == 0 else None
            return self.reply(self.settle_outcome, {"settle_tx": "mock-settle", "refund_tx": refund_tx})
        if path == "/market/":
            self.watch_started.set()
            html = "".join(f'<article class="listing" data-id="{i}"><a href="listing/{i}">Carhartt</a>'
                           f'<span class="size">M</span><span class="price">12 USDC</span></article>'
                           for i in (1, 2)) if self.listings_ready else ""
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        if path.endswith("/details"):
            return httpx.Response(200, json={"listing_id": int(path.split("/")[-2]), "quote": QUOTE,
                                            **PROPOSAL.model_dump(include={"item", "brand", "size", "seller",
                                                                           "item_price_usdc", "shipping_usdc"})})
        if self.page_outcome is not None:
            return self.page_outcome
        return httpx.Response(200, text=PAGE, headers={"content-type": "text/html"})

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

    async def test_unconfirmed_settlement_responses_do_not_claim_success(self):
        for status, response in (("delivered", {"settle_tx": "partial", "refund_tx": "mock-refund"}),
                                 ("cancelled", {"settle_tx": "mock-settle", "refund_tx": None})):
            with self.subTest(status=status):
                orch.PURCHASES.clear()
                orch.BUDGET = orch.Budget(20)
                self.tracking_outcome = {"status": status}
                self.settle_outcome = response
                run = orch.start_run(LISTING)
                self.assertEqual(await self.finished(run), "recovery_required")
                self.assertEqual(orch.BUDGET.remaining, 6)
        self.assertEqual(self.count("/mock/tab/settle"), 2)

    async def test_cancelling_locked_purchase_requires_reconciliation(self):
        self.unblock_tracking.clear()
        run = orch.start_run(LISTING)
        await asyncio.wait_for(self.tracking_started.wait(), 1)
        task = orch.RUN_TASKS[run.id]
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(run.events[-1].step, "recovery_required")
        self.assertEqual(orch.BUDGET.remaining, 6)
        self.assertEqual(self.count("/mock/tab/settle"), 0)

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

    async def test_verification_outage_fails_before_proposal(self):
        self.verify_outcome = httpx.ConnectError("refused")
        self.assertEqual(await self.finished(orch.start_run(LISTING)), "error")
        self.propose.assert_not_awaited()
        self.assertEqual(self.count("/mock/tab/open"), 0)
        self.assertEqual(orch.BUDGET.remaining, 20)

    async def test_malformed_verdict_fails_closed_at_both_gates(self):
        for verdict in ({"allowed": "true", "reason": "x", "hidden_snippets": []}, {"allowed": True},
                        {"allowed": True, "reason": "x", "hidden_snippets": [1]}, 500):
            with self.subTest(verdict=verdict):
                self.verify_outcome = verdict
                self.assertEqual(await self.finished(orch.start_run(LISTING)), "error")
                self.propose.assert_not_awaited()
        self.verify_outcome = None
        self.mandate_outcome = {"allowed": 1, "reason": "x", "hidden_snippets": []}
        self.assertEqual(await self.finished(orch.start_run(LISTING)), "error")
        self.propose.assert_awaited_once()
        self.assertEqual(self.count("/mock/tab/open"), 0)
        self.assertEqual(orch.BUDGET.remaining, 20)

    async def test_untrusted_origin_paths_and_feed_links_are_rejected(self):
        transport = httpx.ASGITransport(app=main.app)
        async with self.client_cls(transport=transport, base_url=BASE) as client:
            for url in ("http://not-allowed.example/market/listing/1", "file:///market/listing/1",
                        "http://localhost:8001/market/listing/1", "http://someone@localhost:8000/market/listing/1",
                        f"{LISTING}/tracking", f"{LISTING}?query=1"):
                with self.subTest(url=url):
                    self.assertEqual((await client.post("/run", json={"url": url})).status_code, 422)
            self.assertEqual((await client.post("/watch", json={"feed_url": "http://not-allowed.example/market/"})).status_code, 422)
            for limits in ({"max_purchases": 0}, {"max_purchases": 11}, {"max_purchases": True}, {"timeout_seconds": 601}):
                self.assertEqual((await client.post("/watch", json={"feed_url": f"{BASE}/market/", **limits})).status_code, 422)
        self.assertEqual(self.calls, [])
        self.assertEqual(orch.parse_feed('<article class="listing"><a href="https://not-allowed.example/market/listing/1">A</a>'
                                         '<span class="size">M</span><span class="price">1</span></article>', f"{BASE}/market/"), [])

    async def test_redirect_not_followed_and_configured_aliases_deduplicate(self):
        self.page_outcome = httpx.Response(302, headers={"location": "http://not-allowed.example/market/listing/2"})
        self.assertEqual(await self.finished(orch.start_run(LISTING)), "error")
        self.assertEqual(self.calls, [("/market/listing/1", None)])
        self.page_outcome = None
        run = orch.start_run(LISTING)
        self.assertIs(orch.start_run("http://127.0.0.1:8000/market/listing/1"), run)
        self.assertEqual(await self.finished(run), "released")

    async def test_extracted_listing_mismatch_never_opens_escrow(self):
        for change in ({"seller": "@elsewhere"}, {"item": "Different item"}, {"size": "S"},
                       {"item_price_usdc": 11}, {"provider": "other.example"}):
            with self.subTest(change=change):
                self.propose.return_value = (PROPOSAL.model_copy(update=change), "claude")
                self.assertEqual(await self.finished(orch.start_run(LISTING)), "blocked")
        self.assertEqual(self.count("/mock/tab/open"), 0)

    async def test_ai_provider_failure_falls_back_to_real_parser(self):
        vendor = AsyncMock(side_effect=httpx.ConnectError("provider unavailable"))
        with patch.object(orch, "make_proposal", proposal.make_proposal), \
                patch.object(proposal, "_has_anthropic_credentials", return_value=True), \
                patch.object(proposal, "propose_with_claude", vendor):
            run = orch.start_run(LISTING)
            self.assertEqual(await self.finished(run), "released")
        vendor.assert_awaited_once()
        self.assertEqual(next(e for e in run.events if e.step == "proposed").data["source"], "parser")
