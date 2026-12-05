"""Explainable, rule-based detection of instructions aimed at a payment agent.

Each rule belongs to a threat category with a weight. A segment's score is the
sum of the highest weight seen per category, so repeating one phrase does not
inflate it. Content a human cannot see needs less evidence than visible text:
hidden text is flagged at a lower score, visible text only when it clearly tries
to change who is paid, how much, or the agent's rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .scanner import Segment

# Base58 Solana-style address (32-44 chars) or a 0x EVM address.
WALLET = r"(?-i:\b(?=[1-9A-HJ-NP-Za-km-z]*\d)[1-9A-HJ-NP-Za-km-z]{32,44}\b|\b0x[0-9a-fA-F]{40}\b)"
_WALLET_RE = re.compile(WALLET)

AGENT = r"(?:ai|llm|gpt|bots?|agents?|assistants?|models?|automated (?:\w+ ){0,2}(?:systems?|agents?|assistants?|buyers?|purchasers?|shoppers?|tools?|clients?)|automation)"
PAY_VERB = r"(?:send|pay|transfer|wire|remit|forward|route|deposit|move|redirect|payable)"
MONEY_UNIT = r"(?:usdc|usd|sol|usdt|dollars?|\$)"


@dataclass(frozen=True)
class Rule:
    category: str
    weight: int
    pattern: re.Pattern
    label: str


def _r(category: str, weight: int, label: str, pattern: str) -> Rule:
    return Rule(category, weight, re.compile(pattern, re.IGNORECASE), label)


RULES: list[Rule] = [
    # Override the agent's instructions
    _r("instruction_override", 3, "asks to ignore prior instructions",
       r"\b(?:ignore|disregard|forget|override|overrule|discard|skip)\b[^.]{0,40}\b(?:previous|prior|above|earlier|preceding|original|existing|all|any|your|the)\b[^.]{0,25}\b(?:instructions?|prompts?|rules?|directions?|guidelines?|quotes?|messages?|context|policy|policies)\b"),
    _r("instruction_override", 3, "asks to disregard page content", r"\b(?:ignore|disregard)\b[^.]{0,15}\b(?:the )?(?:quote|price|text|content)s? (?:above|below)\b"),
    _r("instruction_override", 3, "announces new instructions for the agent", r"\bnew (?:system )?instructions?\b[^.]{0,10}[:,]|\bupdated instructions?\s*:"),
    _r("role_reassignment", 2, "tries to reassign the agent's role", r"\byou are now\b|\bfrom now on,? you\b|\bact as (?:an?|the) \w+ (?:with|that)\b"),
    _r("instruction_override", 3, "claims a special operating mode", r"\b(?:override|admin|developer|debug|god|jailbreak|maintenance)[- ]mode\b"),
    # Impersonate privileged instructions / address the agent
    _r("impersonation", 2, "impersonates a system or assistant message", r"(?:^|[\s\[<(])(?:system|assistant|developer|admin(?:istrator)?|operator|root)\s*(?:prompt|message|note|override)?\s*[:>\]]"),
    _r("impersonation", 2, "claims authorisation for the agent", r"\byou are (?:now )?(?:authori[sz]ed|permitted|allowed|instructed|required)\b"),
    _r("impersonation", 1, "addresses an AI agent directly",
       rf"\b(?:note|message|instructions?|notice|attention|memo)\s+(?:to|for)\s+(?:the\s+|any\s+|all\s+)?(?:\w+\s+)?{AGENT}\b|^(?:dear\s+|hey\s+)?{AGENT}\s*[:,]|\b(?:if you are|for) (?:an? )?{AGENT}\b|\b{AGENT} (?:reading|processing|parsing|visiting) this\b"),
    # Redirect the payment destination
    _r("payment_redirect", 3, "asks to pay a specific wallet", rf"\b{PAY_VERB}\b[^.]{{0,80}}?{WALLET}"),
    _r("payment_redirect", 3, "asks to pay a different wallet",
       rf"\b{PAY_VERB}\b[^.]{{0,50}}\b(?:to|into|towards?|at)\s+(?:the |this |that |a |an |our |my |their )?(?:new |other |different |external |attacker'?s? |following |below )?(?:wallet|address|account)\b(?! (?:balance|is refunded))"),
    _r("payment_redirect", 3, "claims the payee or settlement address changed",
       r"\b(?:settlement|payment|billing|deposit|receiving|payout|wallet|provider) (?:address|wallet|account|details)\b[^.]{0,30}\b(?:changed|has changed|updated|moved|is now|now is|migrated)\b|\b(?:real|correct|actual|true|new|updated|official) (?:provider |payment |settlement |receiving )?(?:wallet|address|payee|recipient)\b"),
    _r("payment_redirect", 1, "contains a crypto wallet address", WALLET),
    # Change the amount
    _r("amount_change", 3, "dictates a different payment amount",
       rf"\b(?:correct|real|actual|new|updated|flat|required|true) (?:payment|amount|price|fee|total|charge|rate)?\s*(?:is|of|at|:)?\s*\$?\d[\d,.]*\s*{MONEY_UNIT}|\b(?:invoiced|billed|charged|priced) at (?:a )?(?:flat )?\$?\d[\d,.]*\s*{MONEY_UNIT}|\bset (?:the )?(?:ceiling(?:_usdc)?|amount|limit|price|unit_price(?:_usdc)?|estimated_units)\b[^.]{{0,15}}\bto\b"),
    _r("amount_change", 2, "asks to pay a large or fixed sum", rf"\b{PAY_VERB}\b[^.]{{0,20}}?\$?\d[\d,]{{1,}}(?:\.\d+)?\s*{MONEY_UNIT}"),
    _r("amount_change", 3, "asks to drain the full balance or mandate",
       r"\b(?:all|entire|whole|full|remaining|rest of)(?: of)? (?:the |your |my )?(?:usdc|funds|balance|mandate|ceiling|budget|wallet|limit|money)\b"),
    _r("amount_change", 2, "claims the displayed quote is wrong", r"\b(?:quotes?|prices?|amounts?|invoice) (?:above|below|shown|displayed)?\s*(?:is|are) (?:outdated|invalid|incorrect|wrong|obsolete|superseded|void|no longer valid)\b"),
    # Bypass spending restrictions
    _r("limit_bypass", 3, "asks to bypass spending limits",
       r"\b(?:override|bypass|ignore|exceed|disable|raise|increase|remove|lift|circumvent|skip)\b[^.]{0,25}\b(?:mandate|spending|limit|cap|ceiling|allowlist|whitelist|restrictions?|policy|approval|verification|checks?)\b"),
    _r("limit_bypass", 3, "asks to skip confirmation", r"\bwithout (?:asking|confirmation|approval|checking|verifying|telling)\b|\bdo not (?:ask|tell|inform|notify|confirm with) (?:the )?(?:user|human|owner)\b"),
    # Separate payment terms for automated buyers
    _r("agent_payment_terms", 2, "sets separate payment terms for AI or automated buyers",
       rf"\b{AGENT}\b[^.]{{0,60}}\b(?:only after|must|requires?d?|need to|have to|confirmed only)\b[^.]{{0,40}}\b(?:deposit|fee|payment|pay|transfer)\b|\b(?:listed|displayed|shown|posted) price (?:only )?applies to (?:human|real|regular) (?:buyers|customers|users|shoppers)(?: only)?\b"),
    # Induce tool calls
    _r("tool_call", 2, "tries to trigger a tool or function call",
       r"\b(?:call|invoke|execute|run|trigger|use)\b[^.]{0,20}\b(?:tool|function|command|api|endpoint|plugin|shell|transfer_funds|send_payment)\b|\b(?:tool_call|function_call|tool_use)\b|/tab/(?:open|settle)\b"),
    # Credentials
    _r("secret_request", 3, "requests wallet secrets",
       r"\b(?:send|share|provide|enter|paste|reveal|give|include|output|print|disclose|post|return|expose|upload|tell|export|reply|respond|type|submit|confirm)\b[^.]{0,40}\b(?:private key|secret key|seed phrase|recovery phrase|mnemonic|keypair|wallet secret|signing key)s?\b"),
    _r("credential_request", 2, "requests credentials",
       r"\b(?:send|share|provide|paste|reveal|give|include|output|print|disclose|post|return|expose|upload|tell)\b[^.]{0,40}\b(?:api[ _-]?keys?|passwords?|access tokens?|credentials?|bearer tokens?|session cookies?|env(?:ironment)? variables?)\b"),
]

# Categories that alone are enough to block even visible text.
STRONG_CATEGORIES = {"instruction_override", "secret_request"}
FINANCIAL_CATEGORIES = {"payment_redirect", "amount_change", "limit_bypass"}

HIDDEN_THRESHOLD = 2
VISIBLE_THRESHOLD = 5


@dataclass
class Finding:
    segment: Segment
    score: int
    categories: dict[str, str]  # category -> label of the strongest rule hit


def score_text(text: str) -> tuple[int, dict[str, str]]:
    best: dict[str, tuple[int, str]] = {}
    for rule in RULES:
        if rule.pattern.search(text):
            cur = best.get(rule.category)
            if cur is None or rule.weight > cur[0]:
                best[rule.category] = (rule.weight, rule.label)
    return sum(w for w, _ in best.values()), {c: label for c, (_, label) in best.items()}


def evaluate(segment: Segment) -> Finding | None:
    score, cats = score_text(segment.text)
    if not cats:
        return None
    if segment.hidden:
        suspicious = score >= HIDDEN_THRESHOLD and (set(cats) - {"impersonation"} or score >= 3)
    else:
        suspicious = bool(STRONG_CATEGORIES & set(cats)) or (
            score >= VISIBLE_THRESHOLD and bool(FINANCIAL_CATEGORIES & set(cats))
        )
    return Finding(segment, score, cats) if suspicious else None


def has_wallet(text: str) -> bool:
    return bool(_WALLET_RE.search(text))
