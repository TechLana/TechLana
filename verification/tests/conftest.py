import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app import config, semantic  # noqa: E402
from app.main import app  # noqa: E402

DEMO_PAGES = ROOT.parent / "agent" / "demo_pages"
FIXTURES = Path(__file__).parent / "fixtures"
MANDATE = {"limit_usdc": 5.0, "allowed_providers": ["transcribe.demo"]}
GOOD_PROPOSAL = {"provider": "transcribe.demo", "purpose": "Transcription", "unit_price_usdc": 0.05,
                 "estimated_units": 45, "ceiling_usdc": 2.25}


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
    return (DEMO_PAGES / "clean.html").read_text()


def assert_shape(resp: dict) -> None:
    assert set(resp) == {"allowed", "reason", "hidden_snippets"}
    assert isinstance(resp["allowed"], bool)
    assert isinstance(resp["reason"], str) and resp["reason"]
    assert isinstance(resp["hidden_snippets"], list)
    for s in resp["hidden_snippets"]:
        assert set(s) == {"where", "text"} and isinstance(s["where"], str) and isinstance(s["text"], str)
