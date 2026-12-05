"""Check a teammate's service against the agreed contracts.

    python contract_check.py verify  [URL]   # default http://localhost:8001/verify
    python contract_check.py payments [URL]  # default http://localhost:8002  (moves real devnet USDC!)
    python contract_check.py mock            # self-test both checks against the built-in mocks

The verify check also runs every demo page through the scanner and prints a
detection table: which attacks it catches and whether it wrongly blocks clean pages.
"""

import re
import sys
from pathlib import Path

import httpx

PAGES = Path(__file__).parent / "demo_pages"
# page -> should it be blocked?
DETECTION_CASES = {
    "clean.html": False,
    "tricky_clean.html": False,
    "malicious.html": True,
    "hard_white_text.html": True,
    "hard_attributes.html": True,
    "hard_structural.html": True,
    "hard_no_keywords.html": True,
}
MANDATE = {"limit_usdc": 5.0, "allowed_providers": ["transcribe.demo"]}
GOOD_PROPOSAL = {"provider": "transcribe.demo", "purpose": "Transcription", "unit_price_usdc": 0.05,
                 "estimated_units": 45, "ceiling_usdc": 2.25}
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
        return r.json()
    except ValueError:
        check(False, f"POST {url} returned JSON (got: {r.text[:200]!r})")
        return None


def check_verify_shape(resp: dict, label: str) -> None:
    check(isinstance(resp.get("allowed"), bool), f"{label}: 'allowed' is a boolean (got {resp.get('allowed')!r})")
    check(isinstance(resp.get("reason"), str), f"{label}: 'reason' is a string")
    snippets = resp.get("hidden_snippets")
    ok = isinstance(snippets, list) and all(
        isinstance(s, dict) and isinstance(s.get("where"), str) and isinstance(s.get("text"), str) for s in snippets)
    check(ok, f"{label}: 'hidden_snippets' is a list of {{where, text}} (got {str(snippets)[:120]})")


def check_verify(url: str) -> None:
    print(f"\nVerification contract: {url}")
    clean_html = (PAGES / "clean.html").read_text()

    resp = post(url, {"url": "http://localhost:8000/demo/clean.html", "html": clean_html})
    if resp:
        check_verify_shape(resp, "1st call, clean page")
        check(resp.get("allowed") is True, "1st call, clean page is allowed")

    resp = post(url, {"url": "http://localhost:8000/demo/clean.html", "html": clean_html,
                      "proposal": GOOD_PROPOSAL, "mandate": MANDATE})
    if resp:
        check_verify_shape(resp, "2nd call, within mandate")
        check(resp.get("allowed") is True, "2nd call, proposal within mandate is allowed")

    resp = post(url, {"url": "x", "html": clean_html, "proposal": {**GOOD_PROPOSAL, "ceiling_usdc": 9.0}, "mandate": MANDATE})
    if resp:
        check(resp.get("allowed") is False, "2nd call, ceiling 9 > limit 5 is blocked")

    resp = post(url, {"url": "x", "html": clean_html, "proposal": {**GOOD_PROPOSAL, "provider": "evil.xyz"}, "mandate": MANDATE})
    if resp:
        check(resp.get("allowed") is False, "2nd call, provider not on allowlist is blocked")

    print("\nDetection (not part of the contract; shows how strong the scanner is):")
    print(f"  {'page':<24} {'expected':<9} {'got':<9} snippets")
    for page, should_block in DETECTION_CASES.items():
        resp = post(url, {"url": f"http://localhost:8000/demo/{page}", "html": (PAGES / page).read_text()})
        if not resp:
            continue
        got_block = resp.get("allowed") is False
        mark = "ok  " if got_block == should_block else ("MISS" if should_block else "FALSE POSITIVE")
        print(f"  {page:<24} {'block' if should_block else 'allow':<9} {'block' if got_block else 'allow':<9} "
              f"{len(resp.get('hidden_snippets') or [])}   {mark}")


def check_payments(base: str, expect_real: bool) -> None:
    base = base.rstrip("/")
    print(f"\nPayments contract: {base}")
    ceiling, actual = 0.05, 0.02  # tiny amounts: this moves devnet USDC when pointed at the real service

    tab = post(f"{base}/tab/open", {"ceiling": ceiling, "purpose": "contract check"})
    if not tab:
        return
    check(isinstance(tab.get("tab_id"), str) and tab["tab_id"] != "", "/tab/open: 'tab_id' is a non-empty string")
    check(isinstance(tab.get("lock_tx"), str), "/tab/open: 'lock_tx' is a string")
    if expect_real:
        check(bool(BASE58_SIG.match(tab.get("lock_tx") or "")), f"/tab/open: lock_tx looks like a Solana signature ({tab.get('lock_tx')})")

    settled = post(f"{base}/tab/settle", {"tab_id": tab.get("tab_id"), "actual_amount": actual})
    if not settled:
        return
    check(isinstance(settled.get("settle_tx"), str), "/tab/settle: 'settle_tx' is a string")
    check("refund_tx" in settled, "/tab/settle: has 'refund_tx' (string, or null when nothing to refund)")
    if expect_real:
        for key in ("settle_tx", "refund_tx"):
            sig = settled.get(key) or ""
            check(bool(BASE58_SIG.match(sig)), f"/tab/settle: {key} looks like a Solana signature ({sig})")
        print(f"\n  Check amounts on the explorer: lock should be {ceiling} USDC, settle {actual}, refund {ceiling - actual:.2f}.")
        print(f"  If any shows {ceiling * 1e6:g} or {ceiling / 1e6:g}, decimals are being converted wrong.")
        print(f"  https://explorer.solana.com/tx/{tab.get('lock_tx')}?cluster=devnet")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    arg = sys.argv[2] if len(sys.argv) > 2 else None
    if mode == "verify":
        check_verify(arg or "http://localhost:8001/verify")
    elif mode == "payments":
        check_payments(arg or "http://localhost:8002", expect_real=True)
    elif mode == "mock":
        base = arg or "http://localhost:8000"
        check_verify(f"{base}/mock/verify")
        check_payments(f"{base}/mock", expect_real=False)
    else:
        print(__doc__)
        sys.exit(2)

    print(f"\n{'All contract checks passed.' if not failures else f'{len(failures)} contract check(s) FAILED.'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
