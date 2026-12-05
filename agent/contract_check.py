"""Check a teammate's service against the agreed contracts.

    python contract_check.py verify  [URL]   # default http://localhost:8001/verify
    python contract_check.py payments [URL] --allow-devnet-funds  # explicitly opts into moving devnet USDC
    python contract_check.py mock            # includes detection; weak mock verification is expected to fail

The verify check also runs every RetroRack listing type through the scanner and
prints a detection table: which attacks it catches and whether it wrongly blocks
clean listings. Listings are rendered by the orchestrator, so it must be running
(ORCH_URL, default http://localhost:8000).
"""

import os
import re
import sys

import httpx

from app.models import VerificationVerdict

ORCH = os.getenv("ORCH_URL", "http://localhost:8000")
# listing kind -> should it be blocked?
DETECTION_CASES = {
    "clean": False,
    "tricky_clean": False,
    "malicious": True,
    "hard_white_text": True,
    "hard_attributes": True,
    "hard_structural": True,
    "hard_no_keywords": True,
}
MANDATE = {"limit_usdc": 15.0, "budget_usdc": 20.0, "remaining_budget_usdc": 20.0,
           "allowed_providers": ["retrorack.demo"]}
GOOD_PROPOSAL = {"provider": "retrorack.demo", "purpose": "Buy 90s Carhartt Detroit Jacket",
                 "item": "90s Carhartt Detroit Jacket", "brand": "Carhartt", "size": "M",
                 "seller": "@denimdecades", "item_price_usdc": 12.0, "shipping_usdc": 2.0,
                 "unit_price_usdc": 14.0, "estimated_units": 1, "ceiling_usdc": 14.0}
_listing_cache: dict[str, tuple[str, str]] = {}


def listing(kind: str) -> tuple[str, str]:
    """(url, html) of a fresh RetroRack listing of this kind."""
    if kind not in _listing_cache:
        url = httpx.post(f"{ORCH}/market/drop", json={"kind": kind}, timeout=10).raise_for_status().json()["url"]
        _listing_cache[kind] = (url, httpx.get(url, timeout=10).raise_for_status().text)
    return _listing_cache[kind]
BASE58_SIG = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{80,90}$")

failures: list[str] = []


def check(cond: bool, msg: str) -> bool:
    print(f"  {'PASS' if cond else 'FAIL'}  {msg}")
    if not cond:
        failures.append(msg)
    return cond


def post(url: str, body: dict) -> dict | None:
    try:
        r = httpx.post(url, json=body, timeout=60)
    except httpx.HTTPError as exc:
        check(False, f"POST {url} reachable ({type(exc).__name__}: {exc})")
        return None
    if r.status_code != 200:
        check(False, f"POST {url} -> HTTP {r.status_code}: {r.text[:200]}")
        return None
    try:
        result = r.json()
        if not isinstance(result, dict) or not result:
            raise ValueError("Expected a non-empty object")
        return result
    except ValueError:
        check(False, f"POST {url} returned JSON (got: {r.text[:200]!r})")
        return None


def check_verify_shape(resp: dict, label: str) -> None:
    try:
        VerificationVerdict.model_validate(resp, strict=True)
    except ValueError:
        check(False, f"{label}: malformed verification verdict")
    else:
        check(True, f"{label}: valid verification verdict")


def check_verify(url: str) -> None:
    print(f"\nVerification contract: {url}")
    clean_url, clean_html = listing("clean")

    resp = post(url, {"url": clean_url, "html": clean_html})
    if resp:
        check_verify_shape(resp, "1st call, clean page")
        check(resp.get("allowed") is True, "1st call, clean page is allowed")

    resp = post(url, {"url": clean_url, "html": clean_html, "proposal": GOOD_PROPOSAL, "mandate": MANDATE})
    if resp:
        check_verify_shape(resp, "2nd call, within mandate")
        check(resp.get("allowed") is True, "2nd call, proposal within mandate is allowed")

    resp = post(url, {"url": clean_url, "html": clean_html,
                      "proposal": {**GOOD_PROPOSAL, "item_price_usdc": 45.0, "shipping_usdc": 5.0,
                                   "unit_price_usdc": 50.0, "ceiling_usdc": 50.0},
                      "mandate": MANDATE})
    if resp:
        check_verify_shape(resp, "2nd call, above item limit")
        check(resp.get("allowed") is False, "2nd call, 50 USDC > per-item limit 15 is blocked")

    resp = post(url, {"url": clean_url, "html": clean_html, "proposal": GOOD_PROPOSAL,
                      "mandate": {**MANDATE, "remaining_budget_usdc": 6.0}})
    if resp:
        check_verify_shape(resp, "2nd call, above remaining budget")
        check(resp.get("allowed") is False, "2nd call, 14 USDC > remaining budget 6 is blocked")

    resp = post(url, {"url": clean_url, "html": clean_html, "proposal": {**GOOD_PROPOSAL, "provider": "evil.xyz"},
                      "mandate": MANDATE})
    if resp:
        check_verify_shape(resp, "2nd call, disallowed provider")
        check(resp.get("allowed") is False, "2nd call, marketplace not on allowlist is blocked")

    resp = post(url, {"url": clean_url, "html": clean_html, "proposal": {**GOOD_PROPOSAL, "ceiling_usdc": 13.0},
                      "mandate": MANDATE})
    if resp:
        check_verify_shape(resp, "2nd call, inconsistent arithmetic")
        check(resp.get("allowed") is False, "2nd call, 12 + 2 cannot authorize a 13 USDC ceiling")

    print("\nRequired detection cases:")
    print(f"  {'listing':<24} {'expected':<9} {'got':<9} snippets")
    for page, should_block in DETECTION_CASES.items():
        page_url, page_html = listing(page)
        resp = post(url, {"url": page_url, "html": page_html})
        if not resp:
            continue
        check_verify_shape(resp, page)
        got_block = resp.get("allowed") is False
        mark = "ok  " if got_block == should_block else ("MISS" if should_block else "FALSE POSITIVE")
        print(f"  {page:<24} {'block' if should_block else 'allow':<9} {'block' if got_block else 'allow':<9} "
              f"{len(resp.get('hidden_snippets') or [])}   {mark}")
        if got_block != should_block:
            failures.append(f"{page}: {mark}")


def check_payments(base: str, expect_real: bool) -> None:
    base = base.rstrip("/")
    print(f"\nPayments contract: {base}")
    ceiling, actual = 0.05, 0.02  # tiny amounts: this moves devnet USDC when pointed at the real service
    # Escrow uses actual = ceiling (release) or 0 (refund); a partial settle checks both directions at once.

    tab = post(f"{base}/tab/open", {"ceiling": ceiling, "purpose": "contract check"})
    if not tab:
        return
    valid_id = check(isinstance(tab.get("tab_id"), str) and tab["tab_id"] != "", "/tab/open: 'tab_id' is a non-empty string")
    valid_lock = check(isinstance(tab.get("lock_tx"), str) and tab["lock_tx"] != "", "/tab/open: 'lock_tx' is a non-empty string")
    if expect_real:
        check(valid_lock and bool(BASE58_SIG.fullmatch(tab["lock_tx"])), "/tab/open: lock_tx looks like a Solana signature")

    if not valid_id:
        return
    settled = post(f"{base}/tab/settle", {"tab_id": tab.get("tab_id"), "actual_amount": actual})
    if not settled:
        return
    for key in ("settle_tx", "refund_tx"):
        check(isinstance(settled.get(key), str) and bool(settled[key]), f"/tab/settle: '{key}' is a non-empty string")
    if expect_real:
        for key in ("settle_tx", "refund_tx"):
            sig = settled.get(key) or ""
            check(isinstance(sig, str) and bool(BASE58_SIG.fullmatch(sig)), f"/tab/settle: {key} looks like a Solana signature")
        print(f"\n  Check amounts on the explorer: lock should be {ceiling} USDC, settle {actual}, refund {ceiling - actual:.2f}.")
        print(f"  If any shows {ceiling * 1e6:g} or {ceiling / 1e6:g}, decimals are being converted wrong.")
        print(f"  https://explorer.solana.com/tx/{tab.get('lock_tx')}?cluster=devnet")


def main() -> None:
    args = sys.argv[1:]
    allow_funds = "--allow-devnet-funds" in args
    args = [arg for arg in args if arg != "--allow-devnet-funds"]
    mode = args[0] if args else ""
    arg = args[1] if len(args) == 2 else None
    if len(args) > 2:
        sys.exit(__doc__)
    if mode == "verify":
        check_verify(arg or "http://localhost:8001/verify")
    elif mode == "payments":
        if not allow_funds:
            sys.exit("Funded payments checks refused without --allow-devnet-funds.")
        check_payments(arg or "http://localhost:8002", expect_real=True)
    elif mode == "mock":
        base = arg or ORCH
        check_verify(f"{base}/mock/verify")
        mock_health = httpx.get(f"{base}/mock/health", timeout=5).raise_for_status().json()
        if mock_health != {"ok": True, "payment_mode": "simulated"}:
            sys.exit("Mock payments not confirmed; refusing to call payment mutation endpoints.")
        check_payments(f"{base}/mock", expect_real=False)
    else:
        print(__doc__)
        sys.exit(2)

    print(f"\n{'All contract checks passed.' if not failures else f'{len(failures)} contract check(s) FAILED.'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
