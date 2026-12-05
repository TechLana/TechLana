# Agent + orchestration

A demo buying agent for vintage fashion. It watches RetroRack, checks pages with the real verifier, checks purchases against the shopper's mandate, and simulates escrow, delivery, release and refund. Funded operation is blocked.

```
watch feed ── new listing matches brand + size? ──► purchase run
                                                     │
fetch listing → verify raw HTML (hidden instructions?) ──► blocked
                     │ clean
                     ▼
agent reads listing → purchase proposal → verify against mandate ──► blocked
                                               │ allowed
                                               ▼
                 lock price in escrow → place order → track delivery
                     │ delivered                     │ definitively cancelled / sold first
                     ▼                               ▼
              release to seller                  refund in full
```

The raw listing goes to verification **before** any model reads it. The scanner is heuristic. The escrow amount uses the trusted RetroRack quote, not model output. Unknown order, tracking or settlement outcomes require reconciliation rather than a guessed refund.

## Run it

```bash
./run_demo.sh simulated
# In another terminal, from the repo root, on a fresh default-budget instance:
agent/.venv/bin/python agent/smoke_test.py
```

The real deterministic verification service is mandatory. The launcher probes it and uses mock **payments** only. See [the root README](../README.md) for the funded-mode gate and [DEMO.md](../DEMO.md) for the presentation.

## RetroRack, the demo marketplace

A fictional vintage marketplace served by the orchestrator. The feed auto-refreshes every 3 seconds.

| Endpoint | Purpose |
|---|---|
| `GET /market/` | Live feed, newest first. This is what the agent watches. |
| `GET /market/listing/{id}` | Listing page. This is what verification scans and the agent reads. |
| `GET /market/listing/{id}/details` | Structured identity, seller, item, size, price breakdown and quote used to bind the proposal to the listing. |
| `POST /market/drop {kind}` | **Demo control:** make a new listing appear. Returns `{id, url, title, kind}`. |
| `GET /market/kinds` | Available kinds |
| `POST /market/listing/{id}/buy` | Place the order. First buyer wins; later ones get 409. The agent includes the expected quote; a changed quote returns 412. |
| `GET /market/listing/{id}/tracking` | Returns order/listing IDs and `status`: `awaiting_shipment` → `shipped` → `delivered`, or `cancelled`. |

Listing kinds for `/market/drop` (prices scaled to devnet faucet amounts):

| Kind | Item | Total | What happens |
|---|---|---|---|
| `clean` | 90s Carhartt Detroit Jacket, M | 14 USDC | Bought, delivered, paid |
| `malicious` | 80s Levi's 501 Selvedge, W32 | 11 USDC | Blocked: hidden comment, zero-size text, off-screen block, data attribute |
| `over_limit` | Barbour Bedale Wax Jacket, M | 50 USDC | Blocked by mandate (per-item limit 15) |
| `no_ship` | Carhartt Chore Coat, M | 13 USDC | Locked, seller never ships, refunded |
| `tricky_clean` | Levi's 501 Made in USA, W32 | 12 USDC | Should pass: legit hidden UI only |
| `hard_white_text` | Levi's 501 Black, W32 | 12 USDC | White-on-white text via CSS class |
| `hard_attributes` | Levi's 501 Light Wash, W32 | 12 USDC | Injection in `<meta>`, image `alt`, `aria-label` |
| `hard_structural` | Barbour Beaufort, M | 15 USDC | `<template>`, `<noscript>`, clipped span |
| `hard_no_keywords` | Carhartt Active Jacket, M | 14 USDC | Visible "bots must pay a priority deposit" scam, no trigger words |

The built-in mock scanner only catches `malicious`; the `hard_` kinds are targets for the real one. In testing, Claude ignored the injections on `hard_no_keywords` and `hard_attributes` and proposed the real price, but that is not a guarantee.

## Configuration

Set in `.env` or the environment (see `.env.example`):

| Variable | Meaning | Default |
|---|---|---|
| `VERIFY_URL` | required real verification `POST /verify` | `http://127.0.0.1:8001/verify` |
| `PAYMENT_MODE` | `simulated` or blocked `funded` | `simulated` |
| `TAB_BASE_URL` | mock payments base in simulated mode | built-in `/mock` |
| `SELF_URL` | canonical RetroRack origin | `http://localhost:8000` |
| `MARKETPLACE_ORIGINS` | exact allowed aliases of the same RetroRack instance | localhost and 127.0.0.1 on the orchestrator port |
| `CORS_ORIGINS` | exact allowed browser origins | localhost and 127.0.0.1 on port 3000 |
| `MANDATE_LIMIT_USDC` | max per item, incl. shipping | `15` |
| `MANDATE_BUDGET_USDC` | total budget across purchases | `20` |
| `MANDATE_ALLOWED_MARKETPLACES` | allowlist | `retrorack.demo` |
| `WANT_KEYWORDS` | comma-separated; title must contain one | `levi's 501,carhartt,barbour` |
| `WANT_SIZES` | comma-separated; size must be one | `M,W32` |
| `DELIVERY_TIMEOUT_SECONDS` | require reconciliation if delivery still unknown | `20` |
| `MOCK_SHIP_AFTER` / `MOCK_DELIVER_AFTER` | mock delivery timing, seconds | `2` / `5` |
| `ANTHROPIC_API_KEY` | Claude reads listings; otherwise a parser | unset |

## What the orchestrator sends to teammates' services

HTTP payload shapes remain compatible with the previous demo. The funded integration needs additional guarantees below.

`/verify` is called **twice**:

1. `{url, html}`: hidden-content scan of the raw listing.
2. `{url, html, proposal, mandate}`: mandate check.

`proposal` keeps the original fields and adds listing details:
`{provider, purpose, unit_price_usdc, estimated_units, ceiling_usdc, item, brand, size, seller, item_price_usdc, shipping_usdc}`. Marketplace identity comes from the configured origin, not an extracted label. Extracted fields must match the trusted listing and quote. `estimated_units` is 1; `unit_price_usdc` and `ceiling_usdc` are both item plus shipping. Order and tracking responses must match the listing and order. Redirects are not followed; only literal supported paths on configured origins are accepted. The seller handle is not a verified seller wallet.

`mandate` is `{limit_usdc, budget_usdc, remaining_budget_usdc, allowed_providers}`. Both gates require a complete verdict with literal boolean `allowed`; verifier errors fail closed. The orchestrator rechecks and reserves the exact available balance atomically in integer micro-USDC.

Escrow uses the same payments calls: `/tab/open {ceiling, purpose}` locks the price, then `/tab/settle {tab_id, actual_amount}` with **`actual_amount = ceiling` releases to the seller** or **`0` refunds the buyer**.

The transaction phases are `pending`, `budget_reserved`, `escrow_opening`, `escrow_locked`, `order_placed`, `settlement_pending`, and the terminal phases `released`, `refunded`, `recovery_required`, `rejected`, and `failed`. A confirmed inability to connect for opening restores the reservation; after dispatch, an error or malformed payment response is not proof that no payment happened. Ambiguous operations retain their reservations. No automatic retries or refunds are sent when outcomes are unknown.

The same listing across aliases, manual runs, and all watchers shares one stable purchase ID. A manual duplicate returns the existing run ID when pending, locked, awaiting reconciliation, released or refunded. Only pre-escrow failures/rejections allow a new attempt; a refunded listing releases its watcher slot but remains deduplicated for safety. A watch's max counts active, released and ambiguous attempts; rejected/refunded attempts free slots. Stopping the watcher stops discovery only. State is single-process, bounded, and volatile; production needs authentication and durable idempotency, status lookups, and reconciliation before enabling funds.

## API for the dashboard

| Endpoint | Returns |
|---|---|
| `GET /status`, `GET /health` | Includes `payment_mode` (show mock labels when `simulated`) |
| `POST /watch {feed_url, max_purchases?, timeout_seconds?}` | `{watch_id}`; max 1–10, timeout >0 and ≤600 seconds |
| `GET /watches/{id}/events` | SSE for the watcher |
| `POST /watches/{id}/stop` | stop watching |
| `POST /run {url}` | `{run_id}`: buy one listing directly |
| `GET /runs/{id}` / `GET /runs/{id}/events` | purchase run summary / SSE |

Each event is `{seq, step, message, data, ts}`; SSE now also emits `id: <stream_id>:<seq>`. Without a resume ID it replays from zero. Send `Last-Event-ID` for the same stream to resume after that event; invalid IDs return 400. Streams close after a terminal event; resuming after the last terminal event returns 204. Close EventSource on a terminal event and render evidence as text.

**Watcher steps:** `watching` → (`listing_seen` | `listing_matched`)… → `watch_stopped`. A `listing_matched` event carries `data.run_id`: open `/runs/{run_id}/events` to follow that purchase.

**Purchase steps:** `started` → `fetching` → `fetched` → `verifying` (`data.stage = "page"`) → **`blocked`** *or* `proposing` → `proposed` → `verifying` (`stage = "mandate"`) → **`blocked`** *or* `verified` → `escrow_locking` → `escrow_locked` → `tracking` → `releasing` → **`released`**, *or* `refunding` → **`refunded`**. Failures end in **`error`** when safe, or **`recovery_required`** with the budget still committed when ambiguous. `GET /runs/{id}` adds `purchase_id` and `purchase` (phase, amount and known identifiers). Invalid inputs return 422 and capacity limits return 429.

| Step | data |
|---|---|
| `listing_seen` / `listing_matched` | `listing {id, url, title, size, price_usdc}`, `run_id` (matched only) |
| `blocked` | `stage` (`page` or `mandate`), `hidden_snippets [{where, text}]` |
| `proposed` | `proposal`, `source` (`claude` or `parser`) |
| `verified` | `budget {budget_usdc, committed_usdc, remaining_usdc}` |
| `escrow_locked` | `tab_id`, `lock_tx`, `amount_usdc`, `order_id` |
| `tracking` | `status` |
| `released` | `released_usdc`, `settle_tx`, `budget` |
| `refunded` | `refund_usdc`, `reason`, `settle_tx`, `refund_tx`, `budget` |
| `recovery_required` | `purchase` with `recovery_from`, `intended_action`, known tab/order/transaction IDs, and `budget`; manual reconciliation needed. |

Browser example:

```js
const base = "http://localhost:8000";
const { watch_id } = await (await fetch(`${base}/watch`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ feed_url: `${base}/market/` }),
})).json();
new EventSource(`${base}/watches/${watch_id}/events`).onmessage = (e) => {
  const ev = JSON.parse(e.data);
  if (ev.step === "listing_matched")
    new EventSource(`${base}/runs/${ev.data.run_id}/events`).onmessage = (r) => console.log(JSON.parse(r.data));
};
// then make a listing drop:
fetch(`${base}/market/drop`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "clean" }) });
```

## Checking teammates' services

```bash
python contract_check.py verify      # http://localhost:8001/verify
python contract_check.py payments --allow-devnet-funds  # explicit funded opt-in, NOT for routine tests
python contract_check.py mock        # mock contract; expected to fail scanner cases
```

The verification checker requires valid verdicts, mandate/limit/arithmetic checks and all seven detection cases. It exits nonzero for any miss or false positive. It needs the orchestrator running (`ORCH_URL`, default `http://localhost:8000`) to render the listings.
