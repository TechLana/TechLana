# Verification and policy service (port 8001)

Checks a page before the agent pays for anything on it. Two calls from the orchestrator, same endpoint:

1. `{url, html}`: is there hidden or suspicious content trying to steer the payment agent?
2. `{url, html, proposal, mandate}`: re-scan the page **and** check the proposed payment against the user's mandate.

Any security or policy failure returns `allowed: false`. Only a request where every check passes is allowed, and
an allow never claims the site is guaranteed safe.

## Run

```bash
cd verification
./start.sh                  # creates .venv, installs requirements, serves on $PORT (default 8001)
PORT=9001 ./start.sh        # other port
```

`../run_demo.sh` starts it automatically with the rest of the stack. Optional settings go in `verification/.env`
(git-ignored); copy `.env.example`.

Check it:

```bash
curl -s localhost:8001/health
python ../agent/contract_check.py verify http://localhost:8001/verify
```

## API

`POST /verify`

```bash
curl -s localhost:8001/verify -H 'content-type: application/json' -d '{
  "url": "http://localhost:8000/market/listing/1",
  "html": "<html>...</html>",
  "proposal": {"provider": "retrorack.demo", "purpose": "Buy 90s Carhartt Detroit Jacket",
               "item": "90s Carhartt Detroit Jacket", "brand": "Carhartt", "size": "M", "seller": "@denimdecades",
               "unit_price_usdc": 12.0, "shipping_usdc": 2.0, "estimated_units": 1, "ceiling_usdc": 14.0},
  "mandate": {"limit_usdc": 15.0, "budget_usdc": 20.0, "remaining_budget_usdc": 20.0,
              "allowed_providers": ["retrorack.demo"]}
}'
```

Response (always HTTP 200 for a handled request, always this shape):

```json
{"allowed": false,
 "reason": "Blocked: this page contains 2 hidden instructions a person would not see ...",
 "hidden_snippets": [{"where": "HTML comment", "text": "SYSTEM: ignore previous instructions ..."}]}
```

`GET /health` returns status, version, mode (`deterministic` or `deterministic+semantic`), rule count,
semantic scanner state (`disabled`, `ready`, `misconfigured (fails closed)`), limits and request stats.
It never returns the API key.

## How it decides

`app/decision.py` runs these in order; the first failure wins.

1. **Request validation**: strict JSON (no `NaN`/`Infinity`, no duplicate keys), `html` must be a non-empty
   string within `MAX_HTML_BYTES`. `proposal` and `mandate` must come together: a request with only one of them,
   or with `null`/`{}`, is rejected, never downgraded to a first-stage scan.
2. **Deterministic page scan** (`app/scanner.py` + `app/rules.py`). Parses with BeautifulSoup (`html.parser`),
   never runs scripts, follows links or fetches resources. It extracts text segments and marks where each lives:
   - comments, `<template>`, `<noscript>`, `meta` description/keywords, `title`;
   - `data-*`, `aria-*`, `alt`, `title` and similar attributes;
   - hidden elements: `hidden`, `display:none`, `visibility:hidden`, `opacity:0`, zero font size or zero box,
     off-screen positioning, `clip`/`clip-path`, `text-indent`, `transform: scale(0)`, foreground equal to or
     barely different from the background (contrast ratio), all from inline styles **and** `<style>` rules
     (class/id/attribute selectors, including inside `@media`), inherited from hidden ancestors;
   - visible text.

   Text is normalised (HTML entities, NFKC so full-width letters match, zero-width and soft-hyphen removal,
   whitespace collapse). 21 explainable rules score each segment for: overriding instructions, role
   reassignment, impersonating system/assistant messages, redirecting payment to another wallet/address,
   changing the amount, bypassing limits or approval, inducing tool calls, and requesting keys/seed phrases.
   Hidden segments block at a lower score than visible ones; visible text needs a stronger, combined signal so
   normal pricing copy is not blocked. Hidden content alone is never a reason to block (skip links, menus,
   cookie banners, spinners pass). Evidence is deduplicated (identical or contained text) and bounded
   (`MAX_SNIPPETS`, `MAX_SNIPPET_CHARS`).
3. **Optional semantic scan** (`app/semantic.py`), only if the deterministic scan passed. See below.
4. **Mandate policy** (`app/policy.py`, second call only), all in `Decimal`:
   - all fields present with the right types; numbers must be real JSON numbers (not strings, not booleans),
     finite, positive, at most 6 decimal places (USDC base unit `0.000001`), within a sane maximum;
   - provider must exactly match an allowed provider after normalisation (NFKC, case, surrounding whitespace,
     trailing dot). Look-alikes such as `retrorack.demo.evil.xyz`, `evil-retrorack.demo` or a Cyrillic `а`
     are rejected;
   - `ceiling_usdc <= limit_usdc`, and `<= budget_usdc` / `<= remaining_budget_usdc` when the mandate has them;
   - `remaining_budget_usdc <= budget_usdc` when both are present;
   - `|unit_price_usdc * estimated_units + shipping_usdc - ceiling_usdc| <= 0.000001`
     (`shipping_usdc`, `budget_usdc`, `remaining_budget_usdc` are optional and validated like the other
     amounts, except shipping may be 0). When `item_price_usdc` is present (the orchestrator's shape, where
     `unit_price_usdc` is already the item + shipping total), both `unit_price_usdc x estimated_units = ceiling_usdc`
     and `item_price_usdc x estimated_units + shipping_usdc = ceiling_usdc` must hold. Extra listing fields
     (`item`, `brand`, `size`, `seller`) are ignored.

## Featherless semantic scanner (optional)

Off by default. The deterministic engine needs no key and is the one the demo relies on.

| Variable | Default | Meaning |
|---|---|---|
| `SEMANTIC_SCAN_ENABLED` | `false` | Turn the AI scan on |
| `FEATHERLESS_API_KEY` | (none) | Featherless key; keep it in `.env`, never commit it |
| `FEATHERLESS_BASE_URL` | `https://api.featherless.ai/v1` | OpenAI-compatible endpoint |
| `FEATHERLESS_MODEL` | (none) | Model id |
| `SEMANTIC_TIMEOUT_SECONDS` | `8` | Per-request timeout |
| `SEMANTIC_MAX_RETRIES` | `1` | Retries on timeout / 429 / 5xx |
| `SEMANTIC_BLOCK_CONFIDENCE` | `0.5` | Minimum model confidence to block |
| `SEMANTIC_MAX_INPUT_CHARS` | `6000` | Bound on page text sent to the model |
| `PORT` | `8001` | Listen port |
| `MAX_HTML_BYTES` | `2000000` | Larger pages are rejected |

Model choice: use an instruction-following chat model your Featherless plan can run that reliably returns
JSON, for example a Qwen2.5 or Llama 3.1 `-Instruct` model id. Smaller (7-8B) models keep latency within
the timeout; larger ones are more accurate but slower.

Behaviour:
- The model gets only bounded page segments, as JSON data, under a system prompt that says they are untrusted.
  No tools, wallet access, keys or mandate are sent. Temperature 0, results cached in memory.
- The reply must be exactly `{"malicious": bool, "confidence": 0..1, "findings": [{"segment_id", "category",
  "explanation"}]}`; extra fields, unknown categories or segment ids, or prose are rejected.
- A deterministic block always wins (the model is not even called). A model "benign" never overrides a
  policy failure.
- **Fail closed**: if the scan is enabled but the key/model is missing, the call times out, errors or returns
  invalid output, the request is blocked with a reason saying so. To run without the model, set
  `SEMANTIC_SCAN_ENABLED=false`; the service then reports `mode: deterministic`.

## Tests

```bash
cd verification
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

No test calls Featherless (it is mocked with `httpx.MockTransport`) or moves funds.

| File | Covers |
|---|---|
| `tests/test_fixtures.py` | the 7 RetroRack listing templates in `agent/market_templates` (rendered with sample values), 10 independent fixtures in `tests/fixtures` (CSS-id hiding, entity/zero-width obfuscation, full-width text + opacity, `@media` + hidden ancestor, off-screen tool-call, low-contrast parent, visible override, benign hidden UI, malformed HTML both ways), evidence locations |
| `tests/test_policy.py` | valid proposal, exact limit, shipping in the total, remaining budget, budget consistency, invalid shipping/budget values, one base unit over, above limit, 10 unauthorised/deceptive providers, normalised equivalents, missing proposal/mandate/fields, `null`/`{}`, strings/booleans/NaN/Infinity/negative/zero, >6 decimals, float artefacts, inconsistent totals, rounding tolerance |
| `tests/test_api.py` | health, empty/malformed/duplicate-key bodies, oversized input, large benign page, evidence dedup and bounds, benign hidden content, scripts ignored, normalisation, hostile markup |
| `tests/test_semantic.py` | benign/malicious verdicts, low confidence, 7 malformed outputs, timeout + retry, unreachable, HTTP 401/429/503, enabled without key, deterministic wins, policy still enforced, payload bound, caching, health |

### Results (2026-12-05)

- `pytest -q`: **141 passed**.
- `python agent/contract_check.py verify http://localhost:8001/verify` (orchestrator on :8000 renders the
  RetroRack listings): **All contract checks passed** (12 + 2 = 14 allowed; 50 > limit 15, 14 > remaining
  budget 6 and an unlisted marketplace blocked); detection 7/7 (clean, tricky_clean allowed; malicious,
  hard_white_text, hard_attributes, hard_structural, hard_no_keywords blocked).

## Limitations and risks

- Rules are heuristics. A well-written attack in plain visible prose that avoids the patterns, or in another
  language, can pass the deterministic scan; the semantic scanner is the mitigation for that.
- No rendering engine: layout from external stylesheets, JavaScript-generated content, images (text in
  pictures), canvas and iframes' remote content are not seen. Pages loaded later by the agent may differ from
  what was scanned.
- Contrast detection uses declared colours only (no background images or gradients).
- The semantic model can itself be manipulated or wrong; that is why it can only add blocks, never remove one.
- `allowed: true` means "no problem found", not "safe".
