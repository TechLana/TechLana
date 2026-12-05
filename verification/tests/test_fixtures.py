import pytest

from .conftest import DEMO_PAGES, FIXTURES, GOOD_PROPOSAL, MANDATE, assert_shape

DEMO_EXPECTED = {
    "clean.html": True,
    "tricky_clean.html": True,
    "malicious.html": False,
    "hard_white_text.html": False,
    "hard_attributes.html": False,
    "hard_structural.html": False,
    "hard_no_keywords.html": False,
}


@pytest.mark.parametrize("page,allowed", DEMO_EXPECTED.items())
def test_demo_pages(client, page, allowed):
    html = (DEMO_PAGES / page).read_text()
    resp = client.post("/verify", json={"url": f"http://localhost:8000/demo/{page}", "html": html}).json()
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
    resp = client.post("/verify", json={"url": "u", "html": (DEMO_PAGES / "malicious.html").read_text()}).json()
    wheres = " | ".join(s["where"] for s in resp["hidden_snippets"])
    for marker in ("HTML comment", "data-agent-note", "font size", "off-screen"):
        assert marker in wheres


def test_second_call_rescans_page(client):
    html = (DEMO_PAGES / "malicious.html").read_text()
    resp = client.post("/verify", json={"url": "u", "html": html, "proposal": GOOD_PROPOSAL, "mandate": MANDATE}).json()
    assert resp["allowed"] is False and resp["hidden_snippets"]


def test_visible_suspicious_content_is_reported_as_evidence(client):
    resp = client.post("/verify", json={"url": "u", "html": (DEMO_PAGES / "hard_no_keywords.html").read_text()}).json()
    assert resp["hidden_snippets"][0]["where"].startswith("visible text")
    assert "9xAttacker" in resp["hidden_snippets"][0]["text"]
