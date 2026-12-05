"""Shared data shapes. These mirror the API contracts in the repo README."""

from typing import Literal

from pydantic import BaseModel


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
    url: str


class WatchRequest(BaseModel):
    feed_url: str
    max_purchases: int = 1
    timeout_seconds: float = 600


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
