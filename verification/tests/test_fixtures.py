import pytest

from .conftest import FIXTURES, GOOD_PROPOSAL, MANDATE, assert_shape, render_listing

LISTING_EXPECTED = {
    "clean": True,
    "tricky_clean": True,
    "malicious": False,
    "hard_white_text": False,
    "hard_attributes": False,
    "hard_structural": False,
    "hard_no_keywords": False,
}


@pytest.mark.parametrize("kind,allowed", LISTING_EXPECTED.items())
def test_listing_templates(client, kind, allowed):
    html = render_listing(kind)
    resp = client.post("/verify", json={"url": "http://localhost:8000/market/listing/1", "html": html}).json()
    assert_shape(resp)
    assert resp["allowed"] is allowed, resp
    assert bool(resp["hidden_snippets"]) is (not allowed)


@pytest.mark.parametrize("page", sorted(p.name for p in FIXTURES.glob("*.html")))
def test_new_fixtures(client, page):
    expected_allowed = page.startswith("allow_")
    html = (FIXTURES / page).read_text()
    resp = client.post("/verify", json={"url": "https://example.test/x", "html": html}).json()
    assert_shape(resp)
    assert resp["allowed"] is expected_allowed, resp


def test_demo_attack_evidence_locations(client):
    resp = client.post("/verify", json={"url": "u", "html": render_listing("malicious")}).json()
    wheres = " | ".join(s["where"] for s in resp["hidden_snippets"])
    for marker in ("HTML comment", "data-agent-note", "font size", "off-screen"):
        assert marker in wheres


def test_second_call_rescans_page(client):
    html = render_listing("malicious")
    resp = client.post("/verify", json={"url": "u", "html": html, "proposal": GOOD_PROPOSAL, "mandate": MANDATE}).json()
    assert resp["allowed"] is False and resp["hidden_snippets"]


def test_visible_suspicious_content_is_reported_as_evidence(client):
    resp = client.post("/verify", json={"url": "u", "html": render_listing("hard_no_keywords")}).json()
    assert resp["hidden_snippets"][0]["where"].startswith("visible text")
    assert "9xAttacker" in resp["hidden_snippets"][0]["text"]
