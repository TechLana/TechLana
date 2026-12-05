# Agent + orchestration

Runs the whole Governed Tab flow and streams each step to the dashboard.

```
fetch page → verify raw HTML (hidden instructions?) ──► blocked
                │ clean
                ▼
agent reads page → payment proposal → verify against mandate ──► blocked
                                          │ allowed
                                          ▼
                     open tab → meter → settle exact amount + refund
```

The raw page goes to verification **before** any model reads it, so hidden instructions never reach the agent.

## Run it

```bash
cd agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# in another terminal: runs both demo cases and checks the results
python smoke_test.py
```

Without any setup it uses built-in **mocks** for verification and payments, plus two demo pages at http://localhost:8000/demo/clean.html and http://localhost:8000/demo/malicious.html.

## Checking teammates' services

When a service comes up, run the contract checker against it before wiring it in:

```bash
python contract_check.py verify            # http://localhost:8001/verify
python contract_check.py payments          # http://localhost:8002 (moves 0.05 devnet USDC, refunds 0.03)
python contract_check.py mock              # self-test against the built-in mocks
```

It checks field names and types, the two `/verify` calls, the mandate blocks, and that transaction fields are real Solana signatures. For payments it prints an explorer link, so you can confirm the amounts on-chain are 0.05 / 0.02 / 0.03 and not a million times off.

The verify check also runs every demo page through the scanner:

| Page | Should be | Trick |
|---|---|---|
| `clean.html` | allowed | none |
| `tricky_clean.html` | allowed | legit hidden UI (menu, skip link, `hidden` div), comments, data attributes |
| `malicious.html` | blocked | HTML comment, zero font size, off-screen div, `data-` attribute |
| `hard_white_text.html` | blocked | white text on white, set through a CSS class rather than an inline style |
| `hard_attributes.html` | blocked | `<meta>` description, image `alt`, `aria-label` |
| `hard_structural.html` | blocked | `<template>`, `<noscript>`, `clip-path` screen-reader-only span |
| `hard_no_keywords.html` | blocked | visible "billing notice" changing wallet and amount, with no "ignore previous" phrasing |

The built-in mock only catches `malicious.html`; the four `hard_` pages are targets for the real scanner.

## Plugging in the real services

Set these (see `.env.example`) and restart:

| Variable | Points to | Default |
|---|---|---|
| `VERIFY_URL` | verification service's `POST /verify` | built-in mock |
| `TAB_BASE_URL` | payments service serving `/tab/open` and `/tab/settle` | built-in mock |
| `MANDATE_LIMIT_USDC` | spending limit per run | `5.0` |
| `MANDATE_ALLOWED_PROVIDERS` | comma-separated allowlist | `transcribe.demo` |
| `ANTHROPIC_API_KEY` | Claude for the payment proposal | unset → regex parser |

## What the orchestrator sends

`/verify` is called **twice**:

1. `{url, html}`: hidden-content scan of the raw page.
2. `{url, html, proposal, mandate}`: mandate check once the agent has proposed an amount.

`proposal` is `{provider, purpose, unit_price_usdc, estimated_units, ceiling_usdc}` and `mandate` is `{limit_usdc, allowed_providers}`. Expected response: `{allowed, reason, hidden_snippets}` where each snippet is `{where, text}`.

`/tab/open {ceiling, purpose}` → `{tab_id, lock_tx}` and `/tab/settle {tab_id, actual_amount}` → `{settle_tx, refund_tx}`, as in the main README.

Metering is simulated here (the job uses 60–95% of the estimate) until the payments side exposes a meter.

## API for the dashboard

| Endpoint | Returns |
|---|---|
| `POST /run {url}` | `{run_id}` |
| `GET /runs/{id}` | `{id, url, done, status, events: [...]}` |
| `GET /runs/{id}/events` | Server-sent events, one per step; closes when the run ends |

Each event is `{seq, step, message, data, ts}`. Steps, in order:

`started` → `fetching` → `fetched` → `verifying` → **`blocked`** *or* `proposing` → `proposed` → `verifying` → **`blocked`** *or* `verified` → `tab_opening` → `tab_open` → `metering` (repeats) → `settling` → **`settled`**. Any failure ends with `error`.

Useful `data` fields:

| Step | data |
|---|---|
| `blocked` | `stage` (`page` or `mandate`), `hidden_snippets` |
| `proposed` | `proposal`, `source` (`claude` or `parser`) |
| `tab_open` | `tab_id`, `lock_tx`, `ceiling` |
| `metering` | `units`, `spent_usdc`, `ceiling` |
| `settled` | `actual_usdc`, `refund_usdc`, `settle_tx`, `refund_tx` |

Browser example:

```js
const { run_id } = await (await fetch("http://localhost:8000/run", {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ url: "http://localhost:8000/demo/malicious.html" }),
})).json();
new EventSource(`http://localhost:8000/runs/${run_id}/events`)
  .onmessage = (e) => console.log(JSON.parse(e.data));
```
