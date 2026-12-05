# Governed Tab: 2½-minute simulated-payment demo

Show the RetroRack feed and the watcher/run streams in a terminal. The scanner is
real and deterministic; escrow, funds, and delivery are simulated. The mandate is
**15 USDC per item, 20 USDC total**. Never show mock transaction IDs in a blockchain explorer.

## Before recording

Start from fresh **simulated** state: this resets the mock ledger only, not any wallet balance.
On an isolated machine, from the repository root:

```bash
./run_demo.sh simulated
```

In another terminal:

```bash
BASE=http://localhost:8000
curl -fsS http://127.0.0.1:8001/health
curl -fsS "$BASE/health"
curl -fsS "$BASE/mock/health"
curl -fsS "$BASE/status"
agent/.venv/bin/python agent/contract_check.py verify http://127.0.0.1:8001/verify
```

Check verification is `deterministic`, semantic scanning is `disabled`, all seven
detection rows are `ok`, and `payment_mode` is `simulated` with 20 USDC remaining.
Open `http://localhost:8000/market/`. Use these terminal helpers:

```bash
field() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
drop() { curl -fsS -H 'Content-Type: application/json' -d "{\"kind\":\"$1\"}" "$BASE/market/drop"; }
watch() {
  curl -fsS -H 'Content-Type: application/json' \
    -d "{\"feed_url\":\"$BASE/market/\",\"max_purchases\":1,\"timeout_seconds\":150}" "$BASE/watch" | field watch_id
}
purchase() {
  curl -fsS -H 'Content-Type: application/json' \
    -d "{\"url\":\"$1\"}" "$BASE/run" | field run_id
}
```

## Scene 1 · Malicious Levi's (0:00–0:48)

Start the watcher and open its stream in a separate terminal (paste the printed ID there):

```bash
W1=$(watch); printf '%s\n' "$W1"
curl -fsSN http://localhost:8000/watches/<WATCH_ID>/events
```

After `watching`, from the control terminal drop the listing, then paste the matched
`data.run_id` from the watcher stream into the run command:

```bash
drop malicious
curl -fsSN "$BASE/runs/<MATCHED_RUN_ID>/events"
curl -fsS "$BASE/status"
```

Wait for terminal `blocked` at the page gate. Point out evidence, no `proposing`
or `escrow_locking` event, and **20 USDC still available**.

## Scene 2 · Failed delivery and full refund (0:48–1:38)

Stop the initial watcher; wait for `watch_stopped` in its stream **before** starting the manual run.

```bash
curl -fsS -X POST "$BASE/watches/$W1/stop"
URL=$(drop no_ship | field url)
R2=$(purchase "$URL")
curl -fsSN "$BASE/runs/$R2/events"
curl -fsS "$BASE/status"
```

Show `escrow_locked` for **13 USDC**, simulated cancellation, then terminal
`refunded` for **13 USDC**. Confirm **20 USDC available** again.

## Scene 3 · Clean Carhartt purchase (1:38–2:30)

Start a **new** watcher, stream it in the other terminal, and wait for `watching`.

```bash
W3=$(watch); printf '%s\n' "$W3"
curl -fsSN http://localhost:8000/watches/<NEW_WATCH_ID>/events
```

Drop the clean listing and stream the matched run:

```bash
drop clean
curl -fsSN "$BASE/runs/<MATCHED_RUN_ID>/events"
curl -fsS "$BASE/status"
```

Show price **12 + 2 shipping**, **14 USDC** locked, simulated delivery, and
terminal `released` for **14 USDC**. The watcher stops after one purchase.
Confirm **6 USDC remaining**.

## If anything fails

- If verification or readiness fails, inspect `logs/*readiness.log` and the
  service logs. Restore real verification; do not switch to mock verification.
- If a run ends `recovery_required`, stop new purchases. Inspect
  `curl -fsS "$BASE/runs/<RUN_ID>"` and preserve its purchase ID, phase, intended
  action, tab/order IDs and signatures. Do not retry or fake a refund; the current
  funded contract cannot reconcile it. For a fresh mock-only rehearsal, restart
  after recording the failure; this does not replenish wallet funds.
- If a stream disconnects, reconnect with `Last-Event-ID` set to the last applied
  `id:` value, or replay from the start. An already acknowledged terminal
  event returns HTTP 204. Do not proceed to the next scene without seeing the
  expected terminal event and budget.
