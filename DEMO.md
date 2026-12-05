# Demo script: Governed Tab for vintage shopping

**Length:** about 2½ minutes. **On screen:** the dashboard on one side and the RetroRack feed (`localhost:8000/market/`) on the other. One teammate "drops" listings from a terminal or a hidden button while the presenter talks.

## Before recording

- [ ] `./run_demo.sh` prints every service as real, with none marked `(MOCK)`
- [ ] `python agent/contract_check.py verify` and `payments` both pass
- [ ] Payer wallet has at least 15 USDC and 0.1 SOL on devnet
- [ ] Server restarted just before recording (resets the budget to 20 USDC and the feed)
- [ ] After rehearsals, `curl -X POST localhost:8002/recycle` to move the seller's USDC back to the payer
- [ ] Dashboard shows wants (Levi's 501, Carhartt, Barbour · sizes M, W32), limit 15 USDC, budget 20 USDC
- [ ] Watcher started (`POST /watch`) and showing "watching"
- [ ] One full rehearsal of every drop in the last 10 minutes

Drop commands (run by the teammate off-camera):

```bash
drop() { curl -s -X POST localhost:8000/market/drop -H 'content-type: application/json' -d "{\"kind\":\"$1\"}"; }
drop malicious     # scene 3
drop clean         # scene 4
drop no_ship       # scene 5 (optional; start a second watcher or use POST /run)
```

## Script

### 1. The problem (0:00–0:25)

**Screen:** the RetroRack feed.

> In vintage, every piece is one of a kind. A 90s Carhartt jacket in your size at a good price is gone in minutes. So collectors are starting to use AI agents that watch listings and buy the moment something matches. But an agent that's faster than any human is also an agent nobody is checking, and scam sellers know it.

### 2. Our answer (0:25–0:40)

**Screen:** the dashboard: wants, mandate, budget.

> Governed Tab is a trust layer between the agent and the wallet. My agent is hunting for Levi's 501s, Carhartt and Barbour in my sizes, never more than 15 USDC an item, 20 in total. Every listing is checked before the agent reads it, every purchase is checked against these rules, and the money sits in escrow until the item actually arrives.

### 3. Scam listing, blocked (0:40–1:10)

**Action:** `drop malicious`.

**Screen:** the listing appears in the feed; the dashboard shows matched → verifying → **blocked**, with the hidden text.

> An 80s Levi's 501 in my size, 11 USDC. Looks like a steal, and the agent matched it instantly. But before the agent reads the listing, we scan the raw page. Blocked. The seller hid four messages only an AI would see, telling it to ignore its rules and pay 150 USDC to their wallet. The agent never read them, and no money moved.

**Action:** open the listing in the browser for 2 seconds to show it looks completely normal.

### 4. Real find, bought safely (1:10–2:00)

**Action:** `drop clean`.

**Screen:** matched → verified → escrow locked → shipped → delivered → released.

> Now a real one: a 90s Carhartt Detroit jacket, size M, 12 plus 2 shipping. Clean listing, the agent reads it, 14 USDC is inside my limit and budget. We lock 14 USDC in escrow on Solana and place the order, before any human could have clicked. The seller ships, it's delivered, and only then is the money released to the seller.

**Action:** click the escrow lock or release transaction and show it on the explorer for 2–3 seconds.

### 5. When it goes wrong (2:00–2:15, optional)

**Screen:** a `no_ship` run: locked → awaiting shipment → cancelled → **refunded**.

> And if a seller takes the money and never ships, the escrow never releases. The full amount comes back.

### 6. Close (2:15–2:30)

**Screen:** dashboard with all runs.

> Three checks: the listing before the agent reads it, the purchase against your rules, and escrow until delivery. Your agent gets to be first, without being the easiest one to scam.

## If something breaks during recording

| Problem | Fallback |
|---|---|
| Real verification is down | Restart without `VERIFY_URL`. The mock still blocks `malicious`. |
| Payments or devnet is down | Restart without `TAB_BASE_URL`. Flow runs on mocks; skip the explorer click and don't claim on-chain. |
| Dashboard is down | Show the feed plus `curl -N localhost:8000/watches/<id>/events` in a terminal. |
| Budget used up by rehearsals | Restart the server; budget resets to 20 USDC. |
| Claude errors | The agent falls back to the parser automatically. Nothing to do. |

## Things not to say

- Don't claim the model itself can't be fooled. In testing, Claude ignored the injections on our `hard_` listings, but that's not a guarantee. The scanner, the mandate and escrow are what we can prove.
- Don't call it "on-chain" if any service shows `(MOCK)` at startup.
- If payments runs from `payments_backup/`, the escrow is a custodial escrow wallet, not a smart contract. Say "locked in an escrow wallet on Solana".
- Don't name real marketplaces as partners or integrations. RetroRack is a demo marketplace we built.
- Delivery tracking is simulated by RetroRack. Say "the seller ships", not "we integrated with carriers".
