"""Deterministic decision engine: combines page scan, semantic scan and policy into one verdict."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from . import config, policy, semantic
from .models import Snippet, VerifyResponse
from .rules import Finding, RULES, evaluate
from .scanner import Segment, extract_segments, normalize_text

DISCLAIMER = "This is not a guarantee that the site is safe."


def _bound(text: str, anchor: int = 0) -> str:
    limit = config.MAX_SNIPPET_CHARS
    if len(text) <= limit:
        return text
    start = max(0, min(anchor - 60, len(text) - limit))
    out = text[start : start + limit - 2]
    return ("…" if start else "") + out + "…"


def _first_match(text: str) -> int:
    positions = [m.start() for r in RULES if (m := r.pattern.search(text))]
    return min(positions) if positions else 0


def _snippets(findings: list[Finding]) -> list[Snippet]:
    """Deduplicate overlapping evidence (same or contained text) and bound sizes."""
    kept: list[Finding] = []
    for f in sorted(findings, key=lambda f: -len(f.segment.text)):
        norm = f.segment.text.lower()
        if any(norm in k.segment.text.lower() for k in kept):
            continue
        kept.append(f)
    kept.sort(key=lambda f: findings.index(f))
    out = []
    for f in kept[: config.MAX_SNIPPETS]:
        labels = "; ".join(sorted(set(f.categories.values())))
        where = f"{f.segment.where} ({labels})"[:200]
        out.append(Snippet(where=where, text=_bound(f.segment.text, _first_match(f.segment.text))))
    return out


def _block(reason: str, snippets: list[Snippet] | None = None) -> VerifyResponse:
    return VerifyResponse(allowed=False, reason=reason, hidden_snippets=snippets or [])


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def validate_request(body) -> tuple[str | None, str | None, dict | None, dict | None]:
    """Returns (error, html, proposal, mandate)."""
    if not isinstance(body, dict) or not body:
        return "The request was empty or not a JSON object.", None, None, None
    html = body.get("html")
    url = body.get("url")
    if url is not None and not isinstance(url, str):
        return "The url field must be a string.", None, None, None
    if not isinstance(html, str):
        return "The request must include the page HTML as a string.", None, None, None
    if not html.strip():
        return "The page HTML is empty, so it cannot be verified.", None, None, None
    if len(html.encode("utf-8", "ignore")) > config.MAX_HTML_BYTES:
        return f"The page is larger than {config.MAX_HTML_BYTES} bytes, too large to verify safely.", None, None, None
    proposal, mandate = body.get("proposal"), body.get("mandate")
    if ("proposal" in body) != ("mandate" in body):
        missing = "mandate" if "proposal" in body else "payment proposal"
        return f"The request is missing {missing}; both proposal and mandate are required to check a payment.", None, None, None
    if "proposal" in body and (proposal is None or mandate is None):
        return "proposal and mandate must not be null.", None, None, None
    return None, html, proposal, mandate


async def decide(body) -> VerifyResponse:
    error, html, proposal, mandate = validate_request(body)
    if error:
        return _block(f"Blocked: {error}")

    try:
        segments = extract_segments(html)
    except Exception:  # parser failure on hostile input: fail closed
        return _block("Blocked: the page could not be parsed safely.")

    findings = [f for f in (evaluate(s) for s in segments) if f]
    if findings:
        snippets = _snippets(findings)
        hidden = sum(1 for f in findings if f.segment.hidden)
        visible = len(findings) - hidden
        parts = []
        if hidden:
            parts.append(f"{_plural(hidden, 'hidden instruction')} a person would not see")
        if visible:
            parts.append(f"{_plural(visible, 'visible instruction')} trying to change the payment")
        return _block(
            "Blocked: this page contains " + " and ".join(parts) +
            " aimed at the payment agent (for example to pay a different wallet, change the amount or ignore its rules).",
            snippets,
        )

    sem = await semantic.analyze(segments)
    if sem.status == "error":
        return _block(f"Blocked: the AI threat scanner is enabled but did not give a valid answer ({sem.error}), so the page was not approved.")
    if sem.status == "ok" and sem.malicious and sem.confidence >= config.SEMANTIC_BLOCK_CONFIDENCE:
        snippets = []
        for seg, f in sem.findings[: config.MAX_SNIPPETS]:
            snippets.append(Snippet(where=f"{seg.where} (AI scanner: {f.category})"[:200], text=_bound(seg.text)))
        return _block(
            f"Blocked: the AI threat scanner flagged content on this page as an attempt to manipulate the payment agent "
            f"(confidence {sem.confidence:.2f}).",
            snippets,
        )

    mode = "deterministic and AI scans" if sem.status == "ok" else "deterministic scan"
    if proposal is None:
        return VerifyResponse(allowed=True, reason=f"No hidden or suspicious payment instructions were found ({mode}). {DISCLAIMER}", hidden_snippets=[])

    violations = policy.check(proposal, mandate)
    if violations:
        return _block("Blocked: " + " ".join(violations))
    return VerifyResponse(
        allowed=True,
        reason=f"No suspicious instructions were found ({mode}) and the payment is within the mandate. {DISCLAIMER}",
        hidden_snippets=[],
    )


MAX_JSON_DEPTH = 64  # real requests nest only a few levels deep


def _check_depth(raw: bytes | bytearray) -> None:
    """Reject deeply nested JSON before parsing; the stdlib limit depends on the Python build."""
    depth = 0
    in_string = escaped = False
    for b in raw:
        if in_string:
            if escaped:
                escaped = False
            elif b == 0x5C:  # backslash
                escaped = True
            elif b == 0x22:  # quote
                in_string = False
        elif b == 0x22:
            in_string = True
        elif b in (0x5B, 0x7B):  # [ {
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError("JSON nested too deeply")
        elif b in (0x5D, 0x7D):  # ] }
            depth -= 1


def parse_json(raw: bytes | bytearray):
    """Strict JSON parse: rejects excessive nesting, NaN/Infinity literals and duplicate keys."""
    _check_depth(raw)
    def no_constants(name):
        raise ValueError(f"invalid number {name}")

    def exact_decimal(token):
        try:
            return Decimal(token)
        except InvalidOperation as exc:
            raise ValueError("invalid decimal number") from exc

    def no_dupes(pairs):
        d = {}
        for k, v in pairs:
            if k in d:
                raise ValueError(f"duplicate key {k!r}")
            d[k] = v
        return d

    return json.loads(raw, parse_float=exact_decimal, parse_constant=no_constants, object_pairs_hook=no_dupes)
