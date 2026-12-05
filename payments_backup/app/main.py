"""Backup payments service: custodial USDC escrow on Solana devnet.

Implements the agreed contract so the orchestrator can use it unchanged:

POST /tab/open   {ceiling, purpose}        -> {tab_id, lock_tx}
    moves `ceiling` USDC from the payer wallet to the escrow wallet
POST /tab/settle {tab_id, actual_amount}   -> {settle_tx, refund_tx}
    moves `actual_amount` from escrow to the seller, and the rest back to the payer
GET  /tab/{tab_id}                          -> tab state
GET  /health                                -> wallets, balances, config

This is custodial escrow (the service holds the escrow wallet's key), not an
on-chain escrow program. Amounts are decimal USDC; the spl-token CLI converts
to base units. Every transfer is a real devnet transaction.
"""

import json
import os
import secrets
import subprocess
import threading
import time
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

SOL_DIR = Path.home() / ".config" / "solana"
RPC_URL = os.getenv("SOLANA_RPC_URL", "https://api.devnet.solana.com")
USDC_MINT = os.getenv("USDC_MINT", "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU")
PAYER_KEYPAIR = os.getenv("PAYER_KEYPAIR", str(SOL_DIR / "techlana-wallet.json"))
ESCROW_KEYPAIR = os.getenv("ESCROW_KEYPAIR", str(SOL_DIR / "techlana-escrow.json"))
SELLER_KEYPAIR = os.getenv("SELLER_KEYPAIR", str(SOL_DIR / "techlana-seller.json"))
MAX_CEILING = Decimal(os.getenv("MAX_CEILING_USDC", "20"))   # safety cap per tab
STATE_FILE = Path(os.getenv("TABS_FILE", Path(__file__).parent.parent / "tabs.json"))
STEP = Decimal("0.000001")  # USDC has 6 decimals

app = FastAPI(title="TechLana payments (backup): devnet USDC escrow")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_lock = threading.Lock()  # one transfer at a time: keeps balances and tab state consistent


def _pubkey(keypair: str) -> str:
    return subprocess.run(["solana-keygen", "pubkey", keypair], check=True, capture_output=True, text=True).stdout.strip()


PAYER, ESCROW, SELLER = _pubkey(PAYER_KEYPAIR), _pubkey(ESCROW_KEYPAIR), _pubkey(SELLER_KEYPAIR)


def _load() -> dict:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def _save(tabs: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(tabs, indent=2))
    tmp.replace(STATE_FILE)


def _usdc(value, field: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise HTTPException(422, f"{field} must be a number")
    if not d.is_finite() or d < 0:
        raise HTTPException(422, f"{field} must be a non-negative number")
    if d != d.quantize(STEP, rounding=ROUND_DOWN):
        raise HTTPException(422, f"{field} has more than 6 decimal places")
    return d


def transfer(amount: Decimal, owner_keypair: str, recipient: str) -> str:
    """Send `amount` USDC (decimal) from owner to recipient. Returns the tx signature."""
    assert amount > 0, amount
    cmd = ["spl-token", "transfer", USDC_MINT, str(amount), recipient,
           "--owner", owner_keypair, "--fee-payer", owner_keypair,
           "--fund-recipient", "--allow-unfunded-recipient",
           "--url", RPC_URL, "--output", "json"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if out.returncode != 0:
        raise HTTPException(502, f"Transfer of {amount} USDC failed: {(out.stderr or out.stdout).strip()[-300:]}")
    sig = json.loads(out.stdout)["signature"]
    assert 80 <= len(sig) <= 90, sig
    return sig


def balance(owner: str) -> str:
    out = subprocess.run(["spl-token", "balance", USDC_MINT, "--owner", owner, "--url", RPC_URL],
                         capture_output=True, text=True, timeout=30)
    return out.stdout.strip() if out.returncode == 0 else "0"


@app.get("/health")
def health():
    return {"ok": True, "network": RPC_URL, "usdc_mint": USDC_MINT, "custodial_escrow": True,
            "wallets": {"payer": PAYER, "escrow": ESCROW, "seller": SELLER},
            "usdc_balances": {"payer": balance(PAYER), "escrow": balance(ESCROW), "seller": balance(SELLER)},
            "max_ceiling_usdc": str(MAX_CEILING), "open_tabs": sum(1 for t in _load().values() if t["status"] == "open")}


class OpenRequest(BaseModel):
    ceiling: float | str
    purpose: str = ""


@app.post("/tab/open")
def tab_open(req: OpenRequest):
    ceiling = _usdc(req.ceiling, "ceiling")
    if ceiling <= 0:
        raise HTTPException(422, "ceiling must be greater than zero")
    if ceiling > MAX_CEILING:
        raise HTTPException(422, f"ceiling {ceiling} exceeds this service's cap of {MAX_CEILING} USDC")
    with _lock:
        lock_tx = transfer(ceiling, PAYER_KEYPAIR, ESCROW)
        tab_id = "tab_" + secrets.token_hex(6)
        tabs = _load()
        tabs[tab_id] = {"ceiling": str(ceiling), "purpose": req.purpose[:200], "status": "open",
                        "lock_tx": lock_tx, "opened_at": time.time()}
        _save(tabs)
    return {"tab_id": tab_id, "lock_tx": lock_tx}


class SettleRequest(BaseModel):
    tab_id: str
    actual_amount: float | str


@app.post("/tab/settle")
def tab_settle(req: SettleRequest):
    actual = _usdc(req.actual_amount, "actual_amount")
    with _lock:
        tabs = _load()
        tab = tabs.get(req.tab_id)
        if not tab:
            raise HTTPException(404, "unknown tab_id")
        if tab["status"] != "open":  # idempotent: a retried settle returns the original result
            return {"settle_tx": tab.get("settle_tx"), "refund_tx": tab.get("refund_tx")}
        ceiling = Decimal(tab["ceiling"])
        if actual > ceiling:
            raise HTTPException(422, f"actual_amount {actual} exceeds the locked ceiling {ceiling}")
        refund = ceiling - actual
        assert actual + refund == ceiling

        settle_tx = transfer(actual, ESCROW_KEYPAIR, SELLER) if actual > 0 else None
        tab.update(status="settling", settle_tx=settle_tx)  # recorded before the refund, in case it fails
        _save(tabs)
        refund_tx = transfer(refund, ESCROW_KEYPAIR, PAYER) if refund > 0 else None
        if settle_tx is None:  # full refund: the refund transfer is the settlement
            settle_tx = refund_tx
        tab.update(status="settled", settle_tx=settle_tx, refund_tx=refund_tx, actual=str(actual),
                   refund=str(refund), settled_at=time.time())
        _save(tabs)
    return {"settle_tx": settle_tx, "refund_tx": refund_tx}


@app.get("/tab/{tab_id}")
def tab_get(tab_id: str):
    tab = _load().get(tab_id)
    if not tab:
        raise HTTPException(404, "unknown tab_id")
    return {"tab_id": tab_id, **tab}


@app.post("/recycle")
def recycle():
    """Devnet convenience for rehearsals: send everything the demo seller received back to the payer."""
    with _lock:
        amount = Decimal(balance(SELLER) or "0")
        if amount <= 0:
            return {"moved_usdc": "0", "tx": None}
        # The seller needs SOL for the fee; top it up from escrow if it has none.
        sol = subprocess.run(["solana", "balance", SELLER, "--url", RPC_URL], capture_output=True, text=True).stdout
        if sol.strip().startswith("0 "):
            subprocess.run(["solana", "transfer", "--url", RPC_URL, "--keypair", ESCROW_KEYPAIR,
                            "--allow-unfunded-recipient", SELLER, "0.01"], check=True, capture_output=True, timeout=90)
        tx = transfer(amount, SELLER_KEYPAIR, PAYER)
    return {"moved_usdc": str(amount), "tx": tx}
