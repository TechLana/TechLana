"""Non-financial startup probes. Never calls a payment mutation endpoint."""

import sys

import httpx


def _routes(client, url, *paths):
    declared = client.get(f"{url}/openapi.json").raise_for_status().json()["paths"]
    if not all("post" in declared.get(path, {}) for path in paths):
        raise ValueError("payment service is missing required payment routes")


def probe(mode, url, *args):
    with httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client:
        if mode == "verification":
            health = client.get(f"{url.removesuffix('/verify')}/health").raise_for_status().json()
            if (health.get("service") != "verification" or health.get("status") != "ok" or
                    health.get("mode") != "deterministic" or health.get("scanner", {}).get("semantic", {}).get("state") != "disabled"):
                raise ValueError("real deterministic verification is not ready")
            verdict = client.post(url, json={"html": "<p>Readiness check.</p>"}).raise_for_status().json()
            if verdict.get("allowed") is not True or not isinstance(verdict.get("reason"), str) or verdict.get("hidden_snippets") != []:
                raise ValueError("verification endpoint failed its readiness check")
        elif mode == "orchestrator":
            verify_url, tab_base_url, payment_mode = args
            health = client.get(f"{url}/health").raise_for_status().json()
            if (health.get("ok") is not True or health.get("verify_url") != verify_url or
                    health.get("tab_base_url") != tab_base_url or health.get("payment_mode") != payment_mode):
                raise ValueError("orchestrator service wiring does not match launcher")
            mock = client.get(f"{tab_base_url}/health").raise_for_status().json()
            if mock != {"ok": True, "payment_mode": "simulated"}:
                raise ValueError("mock payments are not ready")
            _routes(client, url, "/mock/tab/open", "/mock/tab/settle")
            client.get(f"{url}/market/").raise_for_status()
        elif mode == "funded":
            health = client.get(f"{url}/health").raise_for_status().json()
            if health.get("ok") is not True and health.get("status") not in ("ok", "healthy"):
                raise ValueError("payment service is not healthy")
            _routes(client, url, "/tab/open", "/tab/settle")
        else:
            raise ValueError("unknown readiness probe")


if __name__ == "__main__":
    try:
        probe(*sys.argv[1:])
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError) as exc:
        sys.exit(f"{sys.argv[1]} not ready: {type(exc).__name__}: {exc}")
