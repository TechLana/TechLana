import json

import pytest

from .conftest import GOOD_PROPOSAL, MANDATE, assert_shape


def verify(client, html, proposal=GOOD_PROPOSAL, mandate=MANDATE, **extra):
    body = {"url": "http://localhost:8000/demo/clean.html", "html": html, **extra}
    if proposal is not ...:
        body["proposal"] = proposal
    if mandate is not ...:
        body["mandate"] = mandate
    resp = client.post("/verify", json=body).json()
    assert_shape(resp)
    return resp


def test_legitimate_proposal(client, clean_html):
    assert verify(client, clean_html)["allowed"] is True


def test_exactly_at_limit(client, clean_html):
    p = {**GOOD_PROPOSAL, "unit_price_usdc": 13.0, "shipping_usdc": 2.0, "ceiling_usdc": 15.0}
    assert verify(client, clean_html, p)["allowed"] is True


def test_above_limit_by_one_base_unit(client, clean_html):
    p = {**GOOD_PROPOSAL, "unit_price_usdc": 13.000001, "shipping_usdc": 2.0, "ceiling_usdc": 15.000001}
    r = verify(client, clean_html, p)
    assert r["allowed"] is False and "above the mandate limit" in r["reason"]


def test_above_limit(client, clean_html):
    p = {**GOOD_PROPOSAL, "unit_price_usdc": 45.0, "shipping_usdc": 5.0, "ceiling_usdc": 50.0}
    assert verify(client, clean_html, p)["allowed"] is False


@pytest.mark.parametrize("provider", [
    "evil.xyz", "retrorack.demo.evil.xyz", "evil-retrorack.demo", "retrorack-demo", "retror4ck.demo",
    "retror\u0430ck.demo",  # Cyrillic a
    "retrorack.demo/../evil", "retrorack.demo evil", "", "   ",
])
def test_unauthorised_or_deceptive_provider(client, clean_html, provider):
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "provider": provider})["allowed"] is False


@pytest.mark.parametrize("provider", ["RetroRack.Demo", " retrorack.demo ", "retrorack.demo.", "ｒｅｔｒｏｒａｃｋ.ｄｅｍｏ"])
def test_provider_normalisation_allows_equivalent_names(client, clean_html, provider):
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "provider": provider})["allowed"] is True


def test_proposal_without_mandate(client, clean_html):
    r = verify(client, clean_html, mandate=...)
    assert r["allowed"] is False and "mandate" in r["reason"]


def test_mandate_without_proposal(client, clean_html):
    assert verify(client, clean_html, proposal=...)["allowed"] is False


def test_null_mandate_is_not_a_first_stage_scan(client, clean_html):
    assert verify(client, clean_html, mandate=None)["allowed"] is False
    assert verify(client, clean_html, proposal=None)["allowed"] is False


def test_single_null_field_is_not_a_first_stage_scan(client, clean_html):
    assert verify(client, clean_html, proposal=None, mandate=...)["allowed"] is False
    assert verify(client, clean_html, proposal=..., mandate=None)["allowed"] is False


def test_empty_proposal_is_not_a_first_stage_scan(client, clean_html):
    assert verify(client, clean_html, proposal={})["allowed"] is False
    assert verify(client, clean_html, mandate={})["allowed"] is False


@pytest.mark.parametrize("field", ["provider", "purpose", "unit_price_usdc", "estimated_units", "ceiling_usdc"])
def test_missing_proposal_field(client, clean_html, field):
    p = {k: v for k, v in GOOD_PROPOSAL.items() if k != field}
    assert verify(client, clean_html, p)["allowed"] is False


@pytest.mark.parametrize("field", ["limit_usdc", "allowed_providers"])
def test_missing_mandate_field(client, clean_html, field):
    m = {k: v for k, v in MANDATE.items() if k != field}
    assert verify(client, clean_html, mandate=m)["allowed"] is False


@pytest.mark.parametrize("value", ["2.25", True, False, None, [2.25], {"v": 2.25}, -2.25, 0, 0.0])
def test_invalid_ceiling(client, clean_html, value):
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "ceiling_usdc": value})["allowed"] is False


@pytest.mark.parametrize("value", ["5", True, -1, 0, 1e30, [], None])
def test_invalid_limit(client, clean_html, value):
    assert verify(client, clean_html, mandate={**MANDATE, "limit_usdc": value})["allowed"] is False


@pytest.mark.parametrize("allowed", [[], "transcribe.demo", [None], [""], [123]])
def test_invalid_allowlist(client, clean_html, allowed):
    assert verify(client, clean_html, mandate={**MANDATE, "allowed_providers": allowed})["allowed"] is False


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_nan_and_infinity_rejected(client, clean_html, literal):
    body = json.dumps({"url": "u", "html": clean_html, "proposal": GOOD_PROPOSAL, "mandate": MANDATE})
    body = body.replace('"ceiling_usdc": 14.0', f'"ceiling_usdc": {literal}')
    assert literal in body
    r = client.post("/verify", content=body, headers={"content-type": "application/json"}).json()
    assert_shape(r)
    assert r["allowed"] is False


def test_inconsistent_price_calculation(client, clean_html):
    p = {**GOOD_PROPOSAL, "ceiling_usdc": 12.0}
    r = verify(client, clean_html, p)
    assert r["allowed"] is False and "does not match" in r["reason"]


def test_one_base_unit_rounding_tolerance(client, clean_html):
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "ceiling_usdc": 14.000001})["allowed"] is True
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "ceiling_usdc": 13.999999})["allowed"] is True
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "ceiling_usdc": 14.000002})["allowed"] is False


def test_more_than_six_decimals_rejected(client, clean_html):
    p = {**GOOD_PROPOSAL, "unit_price_usdc": 12.0000001, "ceiling_usdc": 14.0000001}
    r = verify(client, clean_html, p)
    assert r["allowed"] is False and "decimal places" in r["reason"]


def test_precision_checked_before_float_rounding(client, clean_html):
    body = json.dumps({"html": clean_html, "proposal": GOOD_PROPOSAL, "mandate": MANDATE})
    body = body.replace('"ceiling_usdc": 14.0', '"ceiling_usdc": 14.0000000000000001')
    r = client.post("/verify", content=body).json()
    assert_shape(r)
    assert r["allowed"] is False and "decimal places" in r["reason"]


def test_float_artifacts_rejected(client, clean_html):
    p = {**GOOD_PROPOSAL, "unit_price_usdc": 0.1, "shipping_usdc": 0.0, "estimated_units": 3, "ceiling_usdc": 0.1 + 0.1 + 0.1}
    assert verify(client, clean_html, p)["allowed"] is False


@pytest.mark.parametrize("units", [0, -5, "45", True])
def test_invalid_units(client, clean_html, units):
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "estimated_units": units})["allowed"] is False


def test_fractional_units_allowed(client, clean_html):
    p = {**GOOD_PROPOSAL, "unit_price_usdc": 0.05, "shipping_usdc": 0.0, "estimated_units": 45.5, "ceiling_usdc": 2.275}
    assert verify(client, clean_html, p)["allowed"] is True


def test_remaining_budget_enforced(client, clean_html):
    r = verify(client, clean_html, mandate={**MANDATE, "remaining_budget_usdc": 6.0})
    assert r["allowed"] is False and "remaining budget" in r["reason"]
    assert verify(client, clean_html, mandate={**MANDATE, "remaining_budget_usdc": 14.0})["allowed"] is True


def test_inconsistent_budget_rejected(client, clean_html):
    assert verify(client, clean_html, mandate={**MANDATE, "remaining_budget_usdc": 25.0})["allowed"] is False


@pytest.mark.parametrize("field,value", [("budget_usdc", -1), ("remaining_budget_usdc", "20"),
                                         ("remaining_budget_usdc", True), ("budget_usdc", 1.0000001)])
def test_invalid_budget_fields(client, clean_html, field, value):
    assert verify(client, clean_html, mandate={**MANDATE, field: value})["allowed"] is False


@pytest.mark.parametrize("value", [-2.0, "2", True, 2.0000001])
def test_invalid_shipping(client, clean_html, value):
    assert verify(client, clean_html, {**GOOD_PROPOSAL, "shipping_usdc": value})["allowed"] is False


def test_shipping_must_be_included_in_ceiling(client, clean_html):
    r = verify(client, clean_html, {**GOOD_PROPOSAL, "shipping_usdc": 5.0})
    assert r["allowed"] is False and "shipping" in r["reason"]


def test_proposal_without_shipping_or_budget_still_supported(client, clean_html):
    p = {"provider": "retrorack.demo", "purpose": "x", "unit_price_usdc": 0.05, "estimated_units": 45, "ceiling_usdc": 2.25}
    m = {"limit_usdc": 5.0, "allowed_providers": ["retrorack.demo"]}
    assert verify(client, clean_html, p, m)["allowed"] is True


@pytest.mark.parametrize("proposal,mandate,allowed", [
    ({}, {}, True),                                                              # 12 + 2 shipping = 14: allow
    ({}, {"remaining_budget_usdc": 6.0}, False),                                 # 14 > remaining budget 6
    ({"unit_price_usdc": 45.0, "shipping_usdc": 5.0, "ceiling_usdc": 50.0}, {}, False),  # 50 > per-item 15
    ({"shipping_usdc": -2.0, "ceiling_usdc": 10.0}, {}, False),                  # negative shipping
    ({"ceiling_usdc": 12.0}, {}, False),                                         # ceiling drops shipping
    ({"unit_price_usdc": 1.0, "ceiling_usdc": 14.0}, {}, False),                 # 1 + 2 != 14
], ids=["12+2=14-allow", "remaining-6-block", "50-over-limit-block", "negative-shipping-block",
        "ceiling-missing-shipping-block", "manipulated-arithmetic-block"])
def test_retrorack_regressions(client, clean_html, proposal, mandate, allowed):
    r = verify(client, clean_html, {**GOOD_PROPOSAL, **proposal}, {**MANDATE, **mandate})
    assert r["allowed"] is allowed, r["reason"]


ORCH_PROPOSAL = {**GOOD_PROPOSAL, "item_price_usdc": 12.0, "unit_price_usdc": 14.0}  # agent/app/proposal.py shape


@pytest.mark.parametrize("change,allowed", [
    ({}, True),
    ({"item_price_usdc": 13.0}, False),                       # breakdown doesn't add up
    ({"unit_price_usdc": 12.0}, False),                       # unit price must be the total here
    ({"item_price_usdc": -1.0, "shipping_usdc": 15.0}, False),
    ({"item_price_usdc": "12"}, False),
    ({"item_price_usdc": 45.0, "shipping_usdc": 5.0, "unit_price_usdc": 50.0, "ceiling_usdc": 50.0}, False),
])
def test_orchestrator_total_as_unit_price(client, clean_html, change, allowed):
    r = verify(client, clean_html, {**ORCH_PROPOSAL, **change})
    assert r["allowed"] is allowed, r["reason"]


def test_total_budget_enforced(client, clean_html):
    m = {"limit_usdc": 15.0, "budget_usdc": 10.0, "allowed_providers": ["retrorack.demo"]}
    assert verify(client, clean_html, mandate=m)["allowed"] is False
