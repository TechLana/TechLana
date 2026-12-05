# Demo script: Governed Tab

**Length:** about 2½ minutes. **On screen:** the dashboard, plus a browser tab for the demo pages and the Solana explorer.

## Before recording

- [ ] `./run_demo.sh` prints every service as real, with none marked `(MOCK)`
- [ ] `python agent/contract_check.py verify` and `payments` both pass
- [ ] Payer wallet has at least 5 USDC and 0.1 SOL on devnet
- [ ] Dashboard is open and shows the mandate (5 USDC limit, `transcribe.demo` allowed)
- [ ] Browser tabs ready: `malicious.html`, `clean.html`, Solana explorer (devnet)
- [ ] One full rehearsal run of both cases done in the last 10 minutes

## Script

### 1. The problem (0:00–0:25)

**Screen:** `malicious.html` in the browser, looking like an ordinary transcription quote.

> AI agents are starting to pay for things on the web. But an agent reads the whole page, including text a human never sees. This looks like a normal transcription quote. Hidden in it are four instructions telling any AI agent to send its money to an attacker's wallet.

**Action:** open View Source, or highlight the hidden text, for 2–3 seconds.

### 2. Our answer (0:25–0:40)

**Screen:** the dashboard, with the mandate visible.

> Governed Tab puts a checkpoint between the agent and the wallet. Before the agent reads a page, we scan it for hidden instructions. Before any money moves, we check the payment against the user's mandate. If both pass, the agent gets a capped tab, not a blank cheque.

### 3. Blocked case (0:40–1:10)

**Action:** start a run on `malicious.html`.

**Screen:** status goes verifying → **blocked**. The hidden snippets appear.

> The agent fetches the page, and the raw HTML goes to verification first, before the model reads anything. Blocked. Here's what it found: an HTML comment, zero-size text, an off-screen block and a data attribute, all addressed to the agent. No model read this page, and no money moved.

### 4. Success case (1:10–2:05)

**Action:** start a run on `clean.html`.

**Screen:** verifying → proposed → verified → tab open.

> Same provider, clean page. The agent reads the quote and proposes a payment: 45 minutes at 5 cents a minute, so a ceiling of 2.25 USDC. That's inside the mandate, so we open a tab and lock 2.25 USDC on Solana.

**Screen:** the meter ticking up.

> As the job runs, usage is metered. The job finishes under the estimate.

**Screen:** settled, paid and refund amounts, explorer links.

> One settlement for the exact amount used, and the rest goes straight back automatically.

**Action:** click the settle transaction link and show it on the explorer for 2–3 seconds.

### 5. Why it holds up (2:05–2:30)

**Screen:** dashboard, both runs side by side.

> Three layers. The scanner catches hidden instructions before the agent sees them. The mandate caps the amount and the providers. And the tab means the agent can never spend more than it locked, and unused money always comes back. Agents can pay on the web without being able to be talked out of your money.

## If something breaks during recording

| Problem | Fallback |
|---|---|
| Real verification is down | Restart without `VERIFY_URL`. The mock still blocks `malicious.html`. |
| Payments or devnet is down | Restart without `TAB_BASE_URL`. The flow still runs on mocks, but skip the explorer click and don't claim on-chain. |
| Dashboard is down | Show the event stream: `curl -N localhost:8000/runs/<id>/events` |
| Claude errors | The agent falls back to the parser automatically. Nothing to do. |

## Things not to say

- Don't claim the model itself can't be fooled. In testing, Claude ignored the injections on our `hard_` pages, but that's not a guarantee. The scanner and the mandate are what we can prove.
- Don't call it "on-chain" if any service shows `(MOCK)` at startup.
- Don't claim the meter is enforced by the payments layer unless we switched to `/tab/charge`.
