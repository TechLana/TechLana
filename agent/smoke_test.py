"""Run the corrected demo and related regressions against a fresh simulated stack."""

import json
import sys

import httpx

TERMINAL = {"blocked", "released", "refunded", "recovery_required", "error", "watch_stopped"}


def run_smoke(base: str):
    with httpx.Client(base_url=base, timeout=35, trust_env=False) as client:
        def get(path):
            return client.get(path).raise_for_status().json()

        def post(path, **body):
            return client.post(path, json=body).raise_for_status().json()

        def stream(path, until=None, headers=None):
            events = []
            ids = []
            with client.stream("GET", f"{path}/events", headers=headers) as response:
                assert response.raise_for_status().headers["content-type"].startswith("text/event-stream")
                for line in response.iter_lines():
                    if line.startswith("id: "):
                        ids.append(line[4:])
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        events.append(event)
                        print(f"    {event['seq']:>2} {event['step']:<16} {event['message']}")
                        if event["step"] == until:
                            break
            assert ids == [f"{path.rsplit('/', 1)[-1]}:{e['seq']}" for e in events], ids
            if until is None:
                assert events[-1]["step"] in TERMINAL, events
                assert get(path)["done"] and get(path)["events"][-len(events):] == events
            else:
                assert events[-1]["step"] == until, events
            return events, ids

        def budget(committed, remaining):
            state = get("/status")["budget"]
            print(f"Budget: {state}")
            assert state == {"budget_usdc": 20, "committed_usdc": committed, "remaining_usdc": remaining}, state

        def drop(kind):
            return post("/market/drop", kind=kind)["url"]

        def buy(url):
            return f"/runs/{post('/run', url=url)['run_id']}"

        def watch():
            watch_id = post("/watch", feed_url=get("/status")["feed_url"], max_purchases=1, timeout_seconds=30)["watch_id"]
            path = f"/watches/{watch_id}"
            stream(path, until="watching")
            return path

        def watch_run(path, kind):
            drop(kind)
            matched, _ = stream(path, until="listing_matched")
            return f"/runs/{matched[-1]['data']['run_id']}"

        assert get("/health")["payment_mode"] == "simulated", "Smoke never runs with real payments"
        budget(0, 20)

        print("\nPreflight: over-limit and sold-first")
        events, _ = stream(buy(drop("over_limit")))
        assert events[-1]["step"] == "blocked" and "limit" in events[-1]["message"].lower()
        assert not any(e["step"] == "escrow_locking" for e in events)
        sold = drop("clean")
        post(f"{sold}/buy", buyer="faster-human", escrow_tx="n/a")
        events, _ = stream(buy(sold))
        assert events[-1]["step"] == "refunded" and "first" in events[-1]["data"]["reason"]
        assert events[-1]["data"]["refund_usdc"] == 14
        budget(0, 20)

        print("\nScene 1: malicious watch run blocked before proposal/payment")
        initial_watch = watch()
        run = watch_run(initial_watch, "malicious")
        events, _ = stream(run)
        assert events[-1]["step"] == "blocked" and events[-1]["data"]["stage"] == "page"
        assert len(events[-1]["data"]["hidden_snippets"]) >= 3
        assert not any(e["step"] in {"proposing", "escrow_locking"} for e in events)
        budget(0, 20)
        assert post(f"{initial_watch}/stop")["ok"]
        assert stream(initial_watch)[0][-1]["step"] == "watch_stopped"

        print("\nScene 2: manual failed-delivery refund")
        events, _ = stream(buy(drop("no_ship")))
        assert events[-1]["step"] == "refunded" and events[-1]["data"]["refund_usdc"] == 13
        assert next(e for e in events if e["step"] == "escrow_locked")["data"]["amount_usdc"] == 13
        budget(0, 20)

        print("\nScene 3: new watcher, successful delivery and release")
        fresh_watch = watch()
        clean_run = watch_run(fresh_watch, "clean")
        events, ids = stream(clean_run)
        assert events[-1]["step"] == "released" and events[-1]["data"]["released_usdc"] == 14
        proposal = next(e for e in events if e["step"] == "proposed")["data"]["proposal"]
        assert (proposal["item_price_usdc"], proposal["shipping_usdc"], proposal["ceiling_usdc"]) == (12, 2, 14)
        assert next(e for e in events if e["step"] == "escrow_locked")["data"]["amount_usdc"] == 14
        statuses = [e["data"]["status"] for e in events if e["step"] == "tracking"]
        assert statuses[-1] == "delivered" and "shipped" in statuses, statuses
        assert stream(fresh_watch)[0][-1]["step"] == "watch_stopped"
        budget(14, 6)

        print("\nSSE replay/terminal reconnect and remaining budget")
        assert stream(clean_run, headers={"Last-Event-ID": ids[0]})[0] == events[1:]
        assert client.get(f"{clean_run}/events", headers={"Last-Event-ID": ids[-1]}).status_code == 204
        events, _ = stream(buy(drop("clean")))
        assert events[-1]["step"] == "blocked" and "remaining budget" in events[-1]["message"]
        assert not any(e["step"] == "escrow_locking" for e in events)
        budget(14, 6)
    print("\nAll smoke checks passed (default 20 USDC; simulated payments).")


if __name__ == "__main__":
    run_smoke(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000")
