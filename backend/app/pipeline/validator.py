"""Stage 5C — post-generation validator + deterministic extractive fallback.

The validator is the safety net around the LLM:

* never trusts the model's citation — it must match a retrieved chunk;
* enforces the ≤3-sentence rule;
* replaces advice/performance phrasing with a refusal;
* turns ``found=false`` into a ``no_answer`` with an official link;
* appends ``Last updated from sources: YYYY-MM-DD`` from the chunk metadata.

``extract_answer`` is a grounded, model-free reader used when Groq is
unavailable or returns an empty answer. It only answers known fact intents and
otherwise returns ``None`` (→ ``no_answer``), so it never guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal, Sequence

from ..config import (
    EDUCATIONAL_TITLE,
    EDUCATIONAL_URL,
    MAX_ANSWER_SENTENCES,
)
from ..prompts import (
    LAST_UPDATED_PREFIX,
    MIXED_INTENT_NOTICE,
    NO_ANSWER,
    REFUSAL_TEMPLATES,
)
from ..schemas import Citation

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .retriever import RetrievedChunk

ValidatedType = Literal["answer", "no_answer", "refusal"]


@dataclass(frozen=True)
class ValidatedAnswer:
    type: ValidatedType
    answer: str
    citation: Citation | None
    last_updated: str | None
    reason: str | None = None


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_ADVICE_IN_ANSWER = re.compile(
    r"\byou\s+should\b|\b(?:i|we)\s+recommend\b|\bguaranteed\b|"
    r"\bwill\s+give\s+you\b|\bbest\s+fund\b|\bstrong\s+buy\b",
    re.IGNORECASE,
)
# Catch a model that ignores the prompt and reports/compares returns. Keep the
# patterns narrow: "Total Return Index" and "returns are taxed" are legitimate
# factual strings and must not trigger a refusal.
_PERFORMANCE_IN_ANSWER = re.compile(
    r"\b(?:cagr|xirr)\b"
    r"|\b(?:annualised|annualized|absolute)\s+returns?\b"
    r"|\b(?:gave|delivered|generated|earned|produced|posted|offered)\b"
    r"[^.\n]{0,30}\breturns?\b"
    r"|\breturns?\s+(?:of|was|were|is|are)\s*(?:about\s*)?\d"
    r"|\b\d+(?:\.\d+)?\s*%\s*(?:returns?|cagr|xirr|profit|gain)\b"
    r"|\b(?:out)?perform(?:ed|s|ance|ing)?\b"
    r"|\bcompar(?:e|ed|es|ison|ing)\b"
    r"|\bbetter\s+than\b"
    r"|\bprofit\b"
    r"|\bmultiply\s+my\s+money\b"
    r"|\bhow\s+much\s+will\b"
    r"|\b(?:1|3|5)[-\s]?year\s+returns?\b",
    re.IGNORECASE,
)


_NUMERIC_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numeric_tokens(text: str) -> set[str]:
    """Normalise numbers so ``₹1,10,441.27`` and ``110441.27`` compare equal."""
    return {
        match.group(0).replace(",", "").rstrip(".")
        for match in _NUMERIC_TOKEN.finditer(text or "")
    }


def _ungrounded_numbers(
    answer: str, chunks: Sequence["RetrievedChunk"]
) -> set[str]:
    """Return answer numbers that appear in none of the retrieved chunks.

    Models occasionally transpose digits (``₹100`` -> ``₹1100``). Every number
    in the answer must exist in the retrieved context, otherwise the answer is
    not grounded even though the citation is real.
    """
    known = _numeric_tokens(" ".join(chunk.text for chunk in chunks))
    return {token for token in _numeric_tokens(answer) if token not in known}


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences without breaking decimals like ``1.18%``."""
    collapsed = " ".join((text or "").split())
    if not collapsed:
        return []
    return [part.strip() for part in _SENTENCE_SPLIT.split(collapsed) if part.strip()]


def _join_sentences(sentences: Sequence[str]) -> str:
    return " ".join(
        sentence if sentence.endswith((".", "!", "?")) else f"{sentence}."
        for sentence in sentences
    )


def date_from_loaded_at(loaded_at: str) -> str:
    match = re.match(r"(\d{4}-\d{2}-\d{2})", loaded_at or "")
    return match.group(1) if match else ""


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def citation_title(chunk: "RetrievedChunk") -> str:
    if chunk.page_type == "amc":
        return "HDFC Mutual Fund — AMC overview"
    return chunk.scheme_name or "HDFC Mutual Fund"


def citation_for(chunk: "RetrievedChunk") -> Citation:
    return Citation(title=citation_title(chunk), url=chunk.source_url)


def _educational_citation() -> Citation:
    return Citation(title=EDUCATIONAL_TITLE, url=EDUCATIONAL_URL)


def _chunk_for_url(
    url: str | None, chunks: Sequence["RetrievedChunk"]
) -> "RetrievedChunk | None":
    if not url:
        return None
    for chunk in chunks:
        if chunk.source_url == url:
            return chunk
    return None


def _no_answer(chunks: Sequence["RetrievedChunk"]) -> ValidatedAnswer:
    top = chunks[0] if chunks else None
    citation = citation_for(top) if top is not None else _educational_citation()
    date = date_from_loaded_at(top.loaded_at) if top is not None else ""
    return ValidatedAnswer(
        type="no_answer",
        answer=NO_ANSWER,
        citation=citation,
        last_updated=date or None,
        reason="not_in_sources",
    )


def _refusal(reason: str) -> ValidatedAnswer:
    return ValidatedAnswer(
        type="refusal",
        answer=REFUSAL_TEMPLATES[reason],
        citation=_educational_citation(),
        last_updated=None,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Extractive reader (model-free)
# ---------------------------------------------------------------------------

_BODY_HEADER = "Scheme:"

_INTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("lockin", re.compile(r"lock[\s-]?in", re.IGNORECASE)),
    ("expense", re.compile(r"expense\s*ratio|total\s+expense|\bter\b", re.IGNORECASE)),
    ("exit_load", re.compile(r"exit\s*load", re.IGNORECASE)),
    (
        "min_sip",
        re.compile(
            r"\bsip\b|minimum\s+(?:sip|investment)|min\.?\s*for", re.IGNORECASE
        ),
    ),
    (
        "aum",
        re.compile(
            r"\baum\b|assets?\s+under\s+management|fund\s*size", re.IGNORECASE
        ),
    ),
    ("risk", re.compile(r"risk|riskometer", re.IGNORECASE)),
    ("benchmark", re.compile(r"benchmark|\bindex\b", re.IGNORECASE)),
    ("nav", re.compile(r"\bnav\b|net\s+asset\s+value", re.IGNORECASE)),
    ("rating", re.compile(r"\brating\b", re.IGNORECASE)),
    ("manager", re.compile(r"fund\s*manager|managed\s+by", re.IGNORECASE)),
    (
        "launch",
        re.compile(r"launch|inception|available\s+to\s+investors", re.IGNORECASE),
    ),
)


def _body(chunk: "RetrievedChunk") -> str:
    lines = [line.strip() for line in chunk.text.splitlines()]
    return "\n".join(
        line for line in lines if line and not line.startswith(_BODY_HEADER)
    )


def _extract_lockin(chunk: "RetrievedChunk") -> str | None:
    text = chunk.text
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\s*(?:of\s+)?lock[\s-]?in",
        text,
        re.IGNORECASE,
    )
    if match is None:
        match = re.search(
            r"lock[\s-]?in[^.\n]{0,30}?(\d+(?:\.\d+)?)\s*(?:years?|yrs?)",
            text,
            re.IGNORECASE,
        )
    if match is None:
        return None
    return f"The lock-in period is {match.group(1)} years."


def _extract_expense(chunk: "RetrievedChunk") -> str | None:
    match = re.search(
        r"expense\s*ratio\s*[:\-]?\s*([\d.]+)\s*%", chunk.text, re.IGNORECASE
    )
    if match is None:
        return None
    return f"The expense ratio is {match.group(1)}%."


def _extract_exit_load(chunk: "RetrievedChunk") -> str | None:
    # Require the leaf section to be "Exit load"; the parent
    # "Exit load, stamp duty and tax" also matches a plain substring, and its
    # tax-implication child would wrongly surface "20%".
    if not chunk.section.lower().rstrip().endswith("exit load"):
        return None
    body = _body(chunk).strip()
    if not body:
        return None
    first = body.splitlines()[0].strip().rstrip(".")

    # A bare value becomes a clean sentence; a full condition is kept verbatim
    # so we never drop "if redeemed within 1 year".
    if re.fullmatch(r"(?:nil|\d+(?:\.\d+)?\s*%)", first, re.IGNORECASE):
        value = "Nil" if first.lower() == "nil" else first
        return f"The exit load is {value}."

    return first[0].upper() + first[1:] + "." if first else None


def _extract_min_sip(chunk: "RetrievedChunk") -> str | None:
    match = re.search(
        r"min\.?\s*for\s*sip\s*[:\-]?\s*₹?\s*([\d,]+)", chunk.text, re.IGNORECASE
    )
    if match is not None:
        return f"The minimum SIP is ₹{match.group(1)}."
    match = re.search(
        r"min\.?\s*for\s*(?:1st|first)\s*investment\s*[:\-]?\s*₹?\s*([\d,]+)",
        chunk.text,
        re.IGNORECASE,
    )
    if match is not None:
        return f"The minimum investment is ₹{match.group(1)}."
    return None


def _extract_aum(chunk: "RetrievedChunk") -> str | None:
    # Only the header ``Fund size (AUM):`` / ``AUM:`` line is used. The About
    # prose also says "Asset Under Management(AUM) of ₹9,33,671 Cr", but that
    # is the fund house's total AUM, not the scheme's; treating it as the
    # scheme AUM silently overwrote figures such as ELSS's ₹15,108.43 Cr.
    match = re.search(
        r"(?:fund\s*size\s*\(aum\)|aum|fund\s*size)\s*[:\-]\s*"
        r"₹?\s*([\d,]+(?:\.\d+)?)\s*(?:cr|crore)\b",
        chunk.text,
        re.IGNORECASE,
    )
    if match is None:
        return None
    return f"The fund size (AUM) is ₹{match.group(1)} Cr."


def _extract_risk(chunk: "RetrievedChunk") -> str | None:
    match = re.search(
        r"\b(very\s+high|high|moderately\s+high|moderate|low)\s+risk\b",
        chunk.text,
        re.IGNORECASE,
    )
    if match is None:
        return None
    value = " ".join(word.capitalize() for word in match.group(1).split())
    return f"The riskometer classifies this scheme as {value} Risk."


def _extract_benchmark(chunk: "RetrievedChunk") -> str | None:
    match = re.search(
        r"fund\s*benchmark\s*[:\-]?\s*([^\n]+)", chunk.text, re.IGNORECASE
    )
    if match is None:
        return None
    value = match.group(1).strip().rstrip(".")
    return f"The fund benchmark is {value}."


def _extract_nav(chunk: "RetrievedChunk") -> str | None:
    match = re.search(
        r"NAV\s*[:\-]?\s*([0-9]{1,2}\s+[A-Za-z]{3}\s*'?\d{2,4})?\s*"
        r"₹\s*([\d,.]+)",
        chunk.text,
        re.IGNORECASE,
    )
    if match is None or not match.group(2):
        return None
    if match.group(1):
        return f"The latest NAV is ₹{match.group(2)} (as of {match.group(1).strip()})."
    return f"The latest NAV is ₹{match.group(2)}."


def _extract_rating(chunk: "RetrievedChunk") -> str | None:
    match = re.search(r"\brating\s*[:\-]?\s*(\d+(?:\.\d+)?)", chunk.text, re.IGNORECASE)
    if match is None:
        return None
    return f"The fund is rated {match.group(1)}."


def _extract_manager(chunk: "RetrievedChunk") -> str | None:
    # Keep the name on one line ([ \t], not \s) and tolerate "Current".
    match = re.search(
        r"([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,3})[ \t]+is[ \t]+the"
        r"[ \t]+[Cc]urrent[ \t]+[Ff]und[ \t]+[Mm]anager",
        chunk.text,
    )
    if match is None:
        return None
    return f"The fund manager is {match.group(1).strip()}."


def _extract_launch(chunk: "RetrievedChunk") -> str | None:
    match = re.search(
        r"(?:made\s+available\s+to\s+investors\s+on|launch\s+date\s*[:\-]?)\s*"
        r"([0-9]{1,2}\s+[A-Za-z]{3}\s+\d{4})",
        chunk.text,
        re.IGNORECASE,
    )
    if match is None:
        return None
    return f"The scheme was launched on {match.group(1)}."


_EXTRACTORS = {
    "lockin": _extract_lockin,
    "expense": _extract_expense,
    "exit_load": _extract_exit_load,
    "min_sip": _extract_min_sip,
    "aum": _extract_aum,
    "risk": _extract_risk,
    "benchmark": _extract_benchmark,
    "nav": _extract_nav,
    "rating": _extract_rating,
    "manager": _extract_manager,
    "launch": _extract_launch,
}


def detect_fact_intent(question: str) -> str | None:
    """Return the fact type a question is asking for, if it is a known one."""
    for intent, pattern in _INTENT_PATTERNS:
        if pattern.search(question or ""):
            return intent
    return None


def extract_answer(
    question: str, chunks: Sequence["RetrievedChunk"]
) -> tuple[str, "RetrievedChunk"] | None:
    """Return a grounded sentence and its chunk, or None if unsure."""
    intent = detect_fact_intent(question)
    if intent is None:
        return None

    extractor = _EXTRACTORS[intent]
    for chunk in chunks:
        sentence = extractor(chunk)
        if sentence:
            return sentence, chunk
    return None


# ---------------------------------------------------------------------------
# Main validator
# ---------------------------------------------------------------------------


def validate(
    answer: str | None,
    chunks: Sequence["RetrievedChunk"],
    *,
    question: str = "",
    cited_url: str | None = None,
    found: bool = True,
    append_notice: bool = False,
) -> ValidatedAnswer:
    """Validate a generated answer against the retrieved chunks."""
    chunks = list(chunks or [])

    if not chunks or not found:
        return _no_answer(chunks)

    top = chunks[0]
    text = (answer or "").strip()

    if not text:
        extracted = extract_answer(question, chunks)
        if extracted is None:
            return _no_answer(chunks)
        text = extracted[0]

    if _ADVICE_IN_ANSWER.search(text):
        return _refusal("advice")
    if _PERFORMANCE_IN_ANSWER.search(text):
        return _refusal("performance")

    sentences = split_sentences(text)
    if not sentences:
        return _no_answer(chunks)

    if append_notice:
        kept = sentences[: max(1, MAX_ANSWER_SENTENCES - 1)]
        kept.append(MIXED_INTENT_NOTICE)
    else:
        kept = sentences[:MAX_ANSWER_SENTENCES]

    clean = _join_sentences(kept)

    # Citation must come from the retrieved chunks, never from the model alone.
    cite_chunk = _chunk_for_url(cited_url, chunks) or top

    # Numeric grounding: a number the model invented (or transposed) is a
    # factual error even when the citation URL is real. Prefer the
    # deterministic extractor; if it cannot answer, refuse.
    if _ungrounded_numbers(clean, chunks):
        extracted = extract_answer(question, chunks)
        if extracted is None:
            return _no_answer(chunks)
        sentence, source_chunk = extracted
        fallback = [sentence, MIXED_INTENT_NOTICE] if append_notice else [sentence]
        clean = _join_sentences(fallback)
        cite_chunk = source_chunk

    citation = citation_for(cite_chunk)
    date = (
        date_from_loaded_at(cite_chunk.loaded_at)
        or date_from_loaded_at(top.loaded_at)
        or _today()
    )

    clean = f"{clean}\n\n{LAST_UPDATED_PREFIX} {date}"
    return ValidatedAnswer(
        type="answer",
        answer=clean,
        citation=citation,
        last_updated=date,
    )
