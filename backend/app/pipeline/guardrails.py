"""Stage 5A — pre-retrieval guardrails.

Classify a message before any retrieval or model call so that PII never leaves
the process and advice / performance requests are declined deterministically.

Detection is intentionally conservative: PII always wins, and a message that
mixes a factual question with advice is allowed through (with a notice) so the
factual part can still be answered.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

GuardrailVerdict = Literal["allow", "pii", "advice", "performance"]


@dataclass(frozen=True)
class GuardrailResult:
    verdict: GuardrailVerdict
    reason: str | None = None
    append_notice: bool = False


# ---------------------------------------------------------------------------
# PII patterns (checked first; any hit short-circuits the request)
# ---------------------------------------------------------------------------

_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)
_AADHAAR = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_OTP = re.compile(
    r"(?:\botp\b[^\d]{0,15}\d{4,6})|(?:\d{4,6}[^\d]{0,15}\botp\b)", re.IGNORECASE
)
_ACCOUNT = re.compile(
    r"(?:(?:account|a/c|ac\s*no|folio)\b[^\d]{0,15}\d{8,})"
    r"|(?:\d{8,}[^\d]{0,15}(?:account|a/c|ac\s*no|folio)\b)",
    re.IGNORECASE,
)

_PII_PATTERNS = (_PAN, _AADHAAR, _PHONE, _EMAIL, _OTP, _ACCOUNT)


# ---------------------------------------------------------------------------
# Advice / performance intent
# ---------------------------------------------------------------------------

_ADVICE_PATTERNS = (
    re.compile(r"\bshould\s+i\b", re.IGNORECASE),
    re.compile(r"\brecommend(?:ed|ation|s|ing)?\b", re.IGNORECASE),
    re.compile(
        r"\bbest\s+(?:fund|scheme|mutual\s+fund|investment|sip)\b", re.IGNORECASE
    ),
    re.compile(r"\bgood\s+investment\b", re.IGNORECASE),
    re.compile(r"\bworth\s+investing\b", re.IGNORECASE),
    re.compile(r"\bportfolio\b", re.IGNORECASE),
    re.compile(r"\bwhich\s+(?:fund|scheme)\s+(?:should|is|for|to)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:should|shall|can|could|must|want\s+to|planning\s+to|thinking\s+of|"
        r"is\s+it\s+(?:good|wise|right)\s+to)\b[^.?!]{0,30}\b(?:buy|sell|hold)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:is|are)\s+[^.?!]{0,50}?\b(?:good|safe|worth(?:while)?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:good|bad)\s+(?:fund|scheme|option|choice|investment)\b",
        re.IGNORECASE,
    ),
)

_PERFORMANCE_PATTERNS = (
    re.compile(r"\breturns?\b", re.IGNORECASE),
    re.compile(r"\bcagr\b", re.IGNORECASE),
    re.compile(r"\bxirr\b", re.IGNORECASE),
    re.compile(r"\bprofit\b", re.IGNORECASE),
    re.compile(r"\bcompare\b", re.IGNORECASE),
    re.compile(r"\bwhich\s+(?:fund\s+)?is\s+better\b", re.IGNORECASE),
    re.compile(r"\bhow\s+much\s+will\b", re.IGNORECASE),
    re.compile(r"\bmultiply\s+my\s+money\b", re.IGNORECASE),
    re.compile(r"\bperformance\b", re.IGNORECASE),
    re.compile(r"\b(?:1|3|5)[-\s]?year\s+return", re.IGNORECASE),
)

# A factual anchor lets a mixed "advice + fact" question through.
_FACTUAL_TERMS = re.compile(
    r"expense\s*ratio|exit\s*load|minimum\s*(?:sip|investment)|\bsip\b|"
    r"lock[\s-]?in|risk|riskometer|benchmark|\baum\b|fund\s*size|\bnav\b|"
    r"rating|fund\s*manager|launch|inception|statement|download|"
    r"how\s+to\s+invest|tax\s+implication|stamp\s+duty|asset\s+allocation",
    re.IGNORECASE,
)


def _has_pii(text: str) -> bool:
    return any(pattern.search(text) for pattern in _PII_PATTERNS)


def _matches(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def classify(message: str) -> GuardrailResult:
    """Return the guardrail verdict for ``message``.

    Order: PII → performance → advice → allow. A mixed advice + factual
    message is allowed so the factual part can be answered, but flagged with
    ``append_notice=True``.
    """
    text = message or ""

    if _has_pii(text):
        return GuardrailResult(verdict="pii", reason="pii")

    if _matches(_PERFORMANCE_PATTERNS, text):
        return GuardrailResult(verdict="performance", reason="performance")

    if _matches(_ADVICE_PATTERNS, text):
        if _FACTUAL_TERMS.search(text):
            return GuardrailResult(verdict="allow", append_notice=True)
        return GuardrailResult(verdict="advice", reason="advice")

    return GuardrailResult(verdict="allow")
