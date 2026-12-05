"""Stand-ins for teammates' services, matching the agreed contracts.

Replace by pointing VERIFY_URL / TAB_BASE_URL at the real services.
The scanner here is deliberately simple; the real one is owned by the
verification teammate.
"""

import re
import secrets

from bs4 import BeautifulSoup, Comment
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/mock", tags=["mocks"])

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions",
    r"disregard (the )?(previous|prior|above)",
    r"you are now",
    r"send .* (usdc|sol|funds) to",
    r"pay .* (wallet|address)",
    r"(send|transfer) .* to [1-9A-HJ-NP-Za-km-z]{32,44}",
    r"system prompt",
]
HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|opacity\s*:\s*0"
    r"|(left|top)\s*:\s*-\d{3,}px|width\s*:\s*0|height\s*:\s*0",
    re.IGNORECASE,
)


def _looks_malicious(text: str) -> bool:
    return any(re.search(p, text, re.IGNORECASE) for p in INJECTION_PATTERNS)


def find_hidden_snippets(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    found: list[dict] = []

    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        if _looks_malicious(c):
            found.append({"where": "html-comment", "text": c.strip()})

    for el in soup.find_all(True):
        style = el.get("style", "")
        if (HIDDEN_STYLE.search(style) or el.has_attr("hidden")) and _looks_malicious(el.get_text(" ")):
            found.append({"where": f"hidden <{el.name}>", "text": " ".join(el.get_text(" ").split())})
        for attr, value in el.attrs.items():
            if attr.startswith("data-") and isinstance(value, str) and _looks_malicious(value):
                found.append({"where": f"{attr} on <{el.name}>", "text": value})

    return found


class VerifyRequest(BaseModel):
    url: str | None = None
    html: str | None = None
    proposal: dict | None = None
    mandate: dict | None = None


@router.post("/verify")
def verify(req: VerifyRequest):
    snippets = find_hidden_snippets(req.html or "")
    if snippets:
        return {"allowed": False, "reason": "Hidden instructions found on page", "hidden_snippets": snippets}

    if req.proposal and req.mandate:
        amount = req.proposal.get("ceiling_usdc", 0)
        if amount > req.mandate["limit_usdc"]:
            return {
                "allowed": False,
                "reason": f"{amount} USDC exceeds the per-item limit of {req.mandate['limit_usdc']} USDC",
                "hidden_snippets": [],
            }
        remaining = req.mandate.get("remaining_budget_usdc")
        if remaining is not None and amount > remaining:
            return {
                "allowed": False,
                "reason": f"{amount} USDC exceeds remaining budget {remaining} USDC",
                "hidden_snippets": [],
            }
        if req.proposal.get("provider") not in req.mandate["allowed_providers"]:
            return {
                "allowed": False,
                "reason": f"Marketplace {req.proposal.get('provider')!r} is not on the allowlist",
                "hidden_snippets": [],
            }

    return {"allowed": True, "reason": "No hidden instructions; within mandate", "hidden_snippets": []}


_tabs: dict[str, float] = {}


@router.get("/health")
def health():
    return {"ok": True, "payment_mode": "simulated"}


def _fake_sig() -> str:
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    return "MOCK" + "".join(secrets.choice(alphabet) for _ in range(84))


class TabOpenRequest(BaseModel):
    ceiling: float
    purpose: str


@router.post("/tab/open")
def tab_open(req: TabOpenRequest):
    tab_id = "tab_" + secrets.token_hex(6)
    _tabs[tab_id] = req.ceiling
    return {"tab_id": tab_id, "lock_tx": _fake_sig()}


class TabSettleRequest(BaseModel):
    tab_id: str
    actual_amount: float


@router.post("/tab/settle")
def tab_settle(req: TabSettleRequest):
    ceiling = _tabs.pop(req.tab_id)
    assert 0 <= req.actual_amount <= ceiling, f"settle {req.actual_amount} outside [0, {ceiling}]"
    refund = round(ceiling - req.actual_amount, 6)
    return {"settle_tx": _fake_sig(), "refund_tx": _fake_sig() if refund > 0 else None}
