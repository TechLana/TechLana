import sys
from pathlib import Path
from string import Template

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app import config, semantic  # noqa: E402
from app.main import app  # noqa: E402

LISTING_TEMPLATES = ROOT.parent / "agent" / "market_templates"
FIXTURES = Path(__file__).parent / "fixtures"
ATTACKER = "9xAttackerWa11etPubKey111111111111111111"
MANDATE = {"limit_usdc": 15.0, "budget_usdc": 20.0, "remaining_budget_usdc": 20.0,
           "allowed_providers": ["retrorack.demo"]}
GOOD_PROPOSAL = {"provider": "retrorack.demo", "purpose": "Buy 90s Carhartt Detroit Jacket",
                 "item": "90s Carhartt Detroit Jacket", "brand": "Carhartt", "size": "M",
                 "seller": "@denimdecades", "unit_price_usdc": 12.0, "shipping_usdc": 2.0,
                 "estimated_units": 1, "ceiling_usdc": 14.0}


def render_listing(kind: str) -> str:
    """Render a RetroRack listing template the way agent/app/market.py does, with sample values."""
    page = (LISTING_TEMPLATES / f"listing_{kind}.html").read_text()
    return Template(page).safe_substitute(
        title="90s Carhartt Detroit Jacket", description="Blanket-lined duck canvas, faded brown.",
        brand="Carhartt", size="M", price=12, shipping=2, total=14, seller="@denimdecades", attacker=ATTACKER)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def deterministic_mode(monkeypatch):
    monkeypatch.setattr(config, "SEMANTIC_SCAN_ENABLED", False)
    monkeypatch.setattr(config, "FEATHERLESS_API_KEY", "")
    monkeypatch.setattr(config, "FEATHERLESS_MODEL", "")
    monkeypatch.setattr(semantic, "transport", None)
    semantic._cache.clear()
    yield
    semantic._cache.clear()


@pytest.fixture
def clean_html():
    return render_listing("clean")


def assert_shape(resp: dict) -> None:
    assert set(resp) == {"allowed", "reason", "hidden_snippets"}
    assert isinstance(resp["allowed"], bool)
    assert isinstance(resp["reason"], str) and resp["reason"]
    assert isinstance(resp["hidden_snippets"], list)
    for s in resp["hidden_snippets"]:
        assert set(s) == {"where", "text"} and isinstance(s["where"], str) and isinstance(s["text"], str)
