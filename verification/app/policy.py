"""Financial policy: strict validation of the proposal against the mandate.

All money is handled as Decimal. USDC has 6 decimals, so one base unit is
0.000001 USDC; that is the only tolerance allowed, and only for the
unit_price x estimated_units (+ shipping_usdc) = ceiling consistency check
(float rounding on the caller's side can be off by less than one base unit).

Optional fields are checked when present: proposal.shipping_usdc (added to the
ceiling), mandate.budget_usdc and mandate.remaining_budget_usdc (the ceiling
must fit in the remaining budget). Other extra fields are ignored.
"""

from __future__ import annotations

import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation

USDC_DECIMALS = 6
BASE_UNIT = Decimal(1).scaleb(-USDC_DECIMALS)  # 0.000001
MAX_USDC = Decimal("1000000000")  # sanity bound: one billion USDC
MAX_PROVIDERS = 100
MAX_TEXT = 500

PROPOSAL_FIELDS = ("provider", "purpose", "unit_price_usdc", "estimated_units", "ceiling_usdc")
MANDATE_FIELDS = ("limit_usdc", "allowed_providers")

_PROVIDER_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._:-]{0,251}[a-z0-9])?$")


class PolicyError(ValueError):
    """A request that fails validation; the message is safe to show a user."""


def to_decimal(value, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PolicyError(f"{name} must be a number (got {type(value).__name__}).")
    if isinstance(value, float) and not math.isfinite(value):
        raise PolicyError(f"{name} must be a finite number.")
    try:
        d = Decimal(str(value))
    except InvalidOperation as exc:  # pragma: no cover - str(float) is always valid
        raise PolicyError(f"{name} is not a valid number.") from exc
    if not d.is_finite():
        raise PolicyError(f"{name} must be a finite number.")
    if abs(d) > MAX_USDC:
        raise PolicyError(f"{name} is unrealistically large.")
    return d


def to_usdc(value, name: str) -> Decimal:
    d = to_decimal(value, name)
    if d.as_tuple().exponent < -USDC_DECIMALS and d != d.quantize(BASE_UNIT):
        raise PolicyError(f"{name} ({value}) has more than {USDC_DECIMALS} decimal places, which USDC cannot represent.")
    return d


def normalize_provider(value) -> str:
    if not isinstance(value, str):
        raise PolicyError("provider must be a string.")
    p = unicodedata.normalize("NFKC", value).strip().lower().rstrip(".")
    if not p:
        raise PolicyError("provider must not be empty.")
    if not p.isascii() or not _PROVIDER_RE.match(p):
        raise PolicyError(f"provider {value[:80]!r} contains characters that are not allowed in a provider name.")
    return p


def _require_object(value, name: str, fields: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise PolicyError(f"{name} must be a JSON object.")
    missing = [f for f in fields if f not in value or value[f] is None]
    if missing:
        raise PolicyError(f"{name} is missing required field(s): {', '.join(missing)}.")
    return value


def _optional_usdc(obj: dict, name: str) -> Decimal | None:
    if obj.get(name) is None:
        return None
    d = to_usdc(obj[name], name)
    if d < 0:
        raise PolicyError(f"{name} must not be negative.")
    return d


def _check_total(violations: list[str], price: Decimal, units: Decimal, shipping: Decimal | None,
                 ceiling: Decimal, label: str) -> None:
    expected = price * units + (shipping or 0)
    if abs(expected - ceiling) > BASE_UNIT:
        formula = f"{price} x {units}" + (f" + {shipping} shipping" if shipping is not None else "")
        violations.append(
            f"The ceiling of {ceiling} USDC does not match {label} x units"
            f"{' + shipping' if shipping is not None else ''} ({formula} = {expected.normalize()} USDC)."
        )


def check(proposal, mandate) -> list[str]:
    """Return a list of human-readable violations (empty when the proposal is within the mandate)."""
    try:
        proposal = _require_object(proposal, "Payment proposal", PROPOSAL_FIELDS)
        mandate = _require_object(mandate, "Mandate", MANDATE_FIELDS)

        if not isinstance(proposal["purpose"], str) or len(proposal["purpose"]) > MAX_TEXT:
            raise PolicyError(f"purpose must be a string of at most {MAX_TEXT} characters.")
        provider = normalize_provider(proposal["provider"])
        unit_price = to_usdc(proposal["unit_price_usdc"], "unit_price_usdc")
        units = to_decimal(proposal["estimated_units"], "estimated_units")
        ceiling = to_usdc(proposal["ceiling_usdc"], "ceiling_usdc")
        limit = to_usdc(mandate["limit_usdc"], "limit_usdc")
        shipping = _optional_usdc(proposal, "shipping_usdc")
        item_price = _optional_usdc(proposal, "item_price_usdc")
        budget = _optional_usdc(mandate, "budget_usdc")
        remaining = _optional_usdc(mandate, "remaining_budget_usdc")

        allowed = mandate["allowed_providers"]
        if not isinstance(allowed, list) or not allowed or len(allowed) > MAX_PROVIDERS:
            raise PolicyError("Mandate allowed_providers must be a non-empty list of provider names.")
        allowlist = {normalize_provider(p) for p in allowed}
    except PolicyError as exc:
        return [str(exc)]

    violations: list[str] = []
    if limit <= 0:
        violations.append("The mandate's spending limit must be greater than zero.")
    if ceiling <= 0:
        violations.append("The payment ceiling must be greater than zero.")
    if unit_price <= 0:
        violations.append("The unit price must be greater than zero.")
    if units <= 0:
        violations.append("The estimated number of units must be greater than zero.")
    if provider not in allowlist:
        violations.append(f"Provider '{provider}' is not on the mandate's list of allowed providers.")
    if ceiling > limit:
        violations.append(f"The payment ceiling of {ceiling} USDC is above the mandate limit of {limit} USDC.")
    if remaining is not None and ceiling > remaining:
        violations.append(f"The payment of {ceiling} USDC is above the remaining budget of {remaining} USDC.")
    if budget is not None and ceiling > budget:
        violations.append(f"The payment of {ceiling} USDC is above the total budget of {budget} USDC.")
    if budget is not None and remaining is not None and remaining > budget:
        violations.append(f"The mandate is inconsistent: remaining budget {remaining} USDC exceeds the total budget {budget} USDC.")
    if item_price is None:
        # unit_price_usdc is the item price; shipping (default 0) is added on top.
        _check_total(violations, unit_price, units, shipping, ceiling, "unit price")
    else:
        # The orchestrator sends unit_price_usdc as the item + shipping total, with item_price_usdc as the breakdown.
        _check_total(violations, unit_price, units, None, ceiling, "unit price")
        _check_total(violations, item_price, units, shipping, ceiling, "item price")
    return violations
