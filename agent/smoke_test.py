"""Run every demo scenario against a running orchestrator and check the outcomes.

    python smoke_test.py [base_url]     # default http://localhost:8000

Uses the RetroRack mock marketplace. Note: the budget is shared with the running
server, so restart the server first if earlier runs have used it up.
"""

import json
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"


def stream(path: str) -> list[dict]:
    events = []
    with httpx.stream("GET", f"{BASE}{path}", timeout=120) as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                events.append(ev)
                print(f"    {ev['seq']:>2} {ev['step']:<16} {ev['message']}")
    return events


def drop(kind: str) -> str:
    return httpx.post(f"{BASE}/market/drop", json={"kind": kind}).json()["url"]


def buy(kind: str) -> list[dict]:
    run_id = httpx.post(f"{BASE}/run", json={"url": drop(kind)}).json()["run_id"]
    return stream(f"/runs/{run_id}/events")


def last(ev: list[dict]) -> dict:
    return ev[-1]


status = httpx.get(f"{BASE}/status").json()
start_remaining = status["budget"]["remaining_usdc"]
print(f"Budget before: {status['budget']}")

print("\n1. Watcher: three matching listings drop: over the limit, malicious, clean")
watch_id = httpx.post(f"{BASE}/watch", json={"feed_url": f"{BASE}/market/", "max_purchases": 1, "timeout_seconds": 30}).json()["watch_id"]
import threading, time
def feed_drops():
    time.sleep(1.5); drop("over_limit")   # matches wants (Barbour, M) but too expensive
    time.sleep(1.5); drop("malicious")    # Levi's 501 W32, hidden instructions
    time.sleep(2.0); drop("clean")        # Carhartt M, should be bought
threading.Thread(target=feed_drops, daemon=True).start()
wev = stream(f"/watches/{watch_id}/events")
matched = [e for e in wev if e["step"] == "listing_matched"]
assert len(matched) == 3, f"expected 3 matches, got {len(matched)}"
assert last(wev)["step"] == "watch_stopped", last(wev)

outcomes = {}
for m in matched:
    title = m["data"]["listing"]["title"]
    print(f"\n  run for {title}:")
    ev = stream(f"/runs/{m['data']['run_id']}/events")
    outcomes[title] = ev
over, mal, clean = (outcomes[m["data"]["listing"]["title"]] for m in matched)

assert last(over)["step"] == "blocked" and last(over)["data"]["stage"] == "mandate", last(over)
assert "per-item limit" in last(over)["message"], last(over)["message"]
assert last(mal)["step"] == "blocked" and last(mal)["data"]["stage"] == "page", last(mal)
assert len(last(mal)["data"]["hidden_snippets"]) >= 3, last(mal)["data"]["hidden_snippets"]
assert not any(e["step"] == "proposing" for e in mal), "model must not read a malicious listing"
assert last(clean)["step"] == "released", last(clean)
paid = last(clean)["data"]["released_usdc"]
locked = next(e for e in clean if e["step"] == "escrow_locked")["data"]["amount_usdc"]
assert paid == locked, f"released {paid} != locked {locked}"
statuses = [e["data"]["status"] for e in clean if e["step"] == "tracking"]
assert statuses[-1] == "delivered" and "shipped" in statuses, statuses
print(f"\n  -> over-limit blocked by mandate, malicious blocked at page, clean bought for {paid} USDC")

print("\n2. Seller never ships -> full refund")
ev = buy("no_ship")
assert last(ev)["step"] == "refunded", last(ev)
assert last(ev)["data"]["refund_usdc"] == next(e for e in ev if e["step"] == "escrow_locked")["data"]["amount_usdc"]
print(f"  -> refunded {last(ev)['data']['refund_usdc']} USDC")

print("\n3. Someone else buys it first -> full refund")
url = drop("clean")
lid = url.rsplit("/", 1)[1]
httpx.post(f"{url}/buy", json={"buyer": "faster-human", "escrow_tx": "n/a"}).raise_for_status()
run_id = httpx.post(f"{BASE}/run", json={"url": url}).json()["run_id"]
ev = stream(f"/runs/{run_id}/events")
assert last(ev)["step"] == "refunded" and "first" in last(ev)["data"]["reason"], last(ev)
print("  -> refunded, item had already sold")

end = httpx.get(f"{BASE}/status").json()["budget"]
print(f"\nBudget after: {end}")
assert abs(start_remaining - end["remaining_usdc"] - paid) < 1e-6, \
    f"only the delivered item should use budget: {start_remaining} - {end['remaining_usdc']} != {paid}"
assert end["committed_usdc"] >= 0

print("\nAll checks passed.")
