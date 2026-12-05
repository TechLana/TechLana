"""Shared data shapes. These mirror the API contracts in the repo README."""

from typing import Literal

from pydantic import BaseModel, Field


class PaymentProposal(BaseModel):
    """What the agent wants to buy, extracted from the listing page.

    provider / purpose / unit_price_usdc / estimated_units / ceiling_usdc are the
    original contract fields and keep their names so verification and payments
    need no changes. The rest describe the vintage listing.
    """

    provider: str           # marketplace domain, e.g. retrorack.demo
    purpose: str            # one line: what is being bought
    unit_price_usdc: float  # total for the one item (item + shipping); verification requires unit x units = ceiling
    estimated_units: float  # always 1 for a single item
    ceiling_usdc: float     # item + shipping: the amount locked in escrow
    item: str
    brand: str
    size: str
    seller: str
    item_price_usdc: float  # listed price, for display
    shipping_usdc: float


class RunRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048, strict=True)


class WatchRequest(BaseModel):
    feed_url: str = Field(min_length=1, max_length=2048, strict=True)
    max_purchases: int = Field(default=1, ge=1, le=10, strict=True)
    timeout_seconds: float = Field(default=600, gt=0, le=600, allow_inf_nan=False, strict=True)


class VerificationSnippet(BaseModel):
    where: str = Field(strict=True, min_length=1, max_length=200)
    text: str = Field(strict=True, max_length=300)


class VerificationVerdict(BaseModel):
    allowed: bool = Field(strict=True)
    reason: str = Field(strict=True, min_length=1, max_length=4096)
    hidden_snippets: list[VerificationSnippet] = Field(max_length=20)


class ListingDetails(BaseModel):
    listing_id: int = Field(strict=True, gt=0)
    quote: str = Field(strict=True, pattern=r"^[a-f0-9]{64}$")
    item: str = Field(strict=True, min_length=1, max_length=200)
    brand: str = Field(strict=True, min_length=1, max_length=100)
    size: str = Field(strict=True, min_length=1, max_length=32)
    seller: str = Field(strict=True, min_length=1, max_length=100)
    item_price_usdc: float = Field(strict=True, gt=0, allow_inf_nan=False)
    shipping_usdc: float = Field(strict=True, ge=0, allow_inf_nan=False)


# Step names the dashboard can switch on. Keep in sync with the frontend.
Step = Literal[
    # watcher stream
    "watching",
    "listing_seen",
    "listing_matched",
    "watch_stopped",
    # purchase run stream
    "started",
    "fetching",
    "fetched",
    "verifying",
    "blocked",
    "verified",
    "proposing",
    "proposed",
    "escrow_locking",
    "escrow_locked",
    "tracking",
    "releasing",
    "released",
    "refunding",
    "refunded",
    "recovery_required",
    "error",
]


class Event(BaseModel):
    seq: int
    step: Step
    message: str
    data: dict = {}
    ts: float
