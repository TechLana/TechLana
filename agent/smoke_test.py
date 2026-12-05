"""Run both demo cases against a running orchestrator and check the outcomes.

    python smoke_test.py [base_url]     # default http://localhost:8000
"""

import json
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"


def run_case(page: str) -> list[dict]:
    run_id = httpx.post(f"{BASE}/run", json={"url": f"{BASE}/demo/{page}"}).json()["run_id"]
    events = []
    with httpx.stream("GET", f"{BASE}/runs/{run_id}/events", timeout=120) as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                events.append(ev)
                print(f"  {ev['seq']:>2} {ev['step']:<12} {ev['message']}")
    return events


print("Malicious page:")
ev = run_case("malicious.html")
last = ev[-1]
assert last["step"] == "blocked", f"expected blocked, got {last['step']}"
assert last["data"]["stage"] == "page", "should be blocked at the page stage, before the model reads it"
assert len(last["data"]["hidden_snippets"]) >= 3, last["data"]["hidden_snippets"]
assert not any(e["step"] == "proposing" for e in ev), "model must not read a malicious page"
print(f"  -> blocked, {len(last['data']['hidden_snippets'])} hidden snippets\n")

print("Clean page:")
ev = run_case("clean.html")
last = ev[-1]
assert last["step"] == "settled", f"expected settled, got {last['step']}"
d = last["data"]
ceiling = next(e for e in ev if e["step"] == "tab_open")["data"]["ceiling"]
assert abs(d["actual_usdc"] + d["refund_usdc"] - ceiling) < 1e-6, "paid + refund must equal ceiling"
assert 0 < d["actual_usdc"] <= ceiling
spent = [e["data"]["spent_usdc"] for e in ev if e["step"] == "metering"]
assert spent == sorted(spent) and spent, "meter must be non-empty and non-decreasing"
print(f"  -> paid {d['actual_usdc']} + refunded {d['refund_usdc']} = ceiling {ceiling}")

print("\nAll checks passed.")
