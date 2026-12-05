"""Shared data shapes. These mirror the API contracts in the repo README."""

from typing import Literal

from pydantic import BaseModel, Field


class PaymentProposal(BaseModel):
    """What the agent wants to pay for, extracted from the page."""

    provider: str = Field(description="Service provider domain or name, e.g. transcribe.demo")
    purpose: str = Field(description="One short sentence: what is being bought")
    unit_price_usdc: float = Field(description="Price per unit in USDC")
    estimated_units: float = Field(description="Expected number of units for this job")
    ceiling_usdc: float = Field(description="Maximum to lock in the tab: unit price x estimated units")


class RunRequest(BaseModel):
    url: str


# Step names the dashboard can switch on. Keep in sync with the frontend.
Step = Literal[
    "started",
    "fetching",
    "fetched",
    "verifying",
    "blocked",
    "verified",
    "proposing",
    "proposed",
    "tab_opening",
    "tab_open",
    "metering",
    "settling",
    "settled",
    "error",
]


class Event(BaseModel):
    seq: int
    step: Step
    message: str
    data: dict = {}
    ts: float
