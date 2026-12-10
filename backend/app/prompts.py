"""Prompt templates and deterministic response copy.

All user-facing refusal / no-answer text lives here so it is consistent
across the JSON and streaming endpoints. Generation prompts are kept from
ARCHITECTURE §6.6.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .pipeline.retriever import RetrievedChunk

LAST_UPDATED_PREFIX = "Last updated from sources:"

PII_REFUSAL = (
    "Please don't share PAN, Aadhaar, account numbers, OTPs, email or phone "
    "numbers. This demo never stores them."
)
ADVICE_REFUSAL = (
    "I can only share factual scheme details and can't give buy/sell or "
    "portfolio advice. Here's the official HDFC Mutual Fund page for factual "
    "information."
)
PERFORMANCE_REFUSAL = (
    "I can only share factual scheme details from the approved pages and can't "
    "calculate or compare returns. Here's the official HDFC Mutual Fund page "
    "for factual information."
)
NO_ANSWER = (
    "I couldn't find that in the approved HDFC Mutual Fund pages. Please check "
    "the official HDFC Mutual Fund page for more information."
)
SCHEME_REQUIRED = (
    "I can only answer facts about the five approved HDFC pages: ELSS Tax "
    "Saver, Large Cap, Flexi Cap, Mid Cap and the HDFC Mutual Fund overview. "
    "Please name one of those schemes, for example \"What is the expense ratio "
    "of HDFC Large Cap Fund?\""
)
ERROR = "Something went wrong while answering. Please try again."
MIXED_INTENT_NOTICE = "This is factual information only, not investment advice."

REFUSAL_TEMPLATES: dict[str, str] = {
    "pii": PII_REFUSAL,
    "advice": ADVICE_REFUSAL,
    "performance": PERFORMANCE_REFUSAL,
}

SYSTEM_PROMPT = """You answer facts about mutual fund schemes using ONLY the provided CONTEXT.
Rules:
1. Answer in at most 3 short sentences.
2. Use only facts present in CONTEXT. Never infer or compute returns.
3. Never give advice, recommendations, or comparisons.
4. Cite exactly one URL from CONTEXT metadata.
5. If CONTEXT does not contain the answer, set found=false.
Return strict JSON: {"answer": string, "cited_url": string, "found": boolean}"""

REPAIR_PROMPT = """Rewrite the draft answer in at most 3 short sentences using only CONTEXT.
Do not add facts, advice, recommendations, comparisons or return figures.
Keep the same JSON schema: {"answer": string, "cited_url": string, "found": boolean}"""


def build_context(chunks: Sequence["RetrievedChunk"]) -> str:
    """Render retrieved chunks as numbered, citation-readable context."""
    lines: list[str] = ["CONTEXT:"]
    for index, chunk in enumerate(chunks, start=1):
        lines.append(f"[{index}] Section: {chunk.section}")
        lines.append(f"URL: {chunk.source_url}")
        lines.append(chunk.text)
        lines.append("")
    return "\n".join(lines).strip()


def build_messages(
    question: str, chunks: Sequence["RetrievedChunk"]
) -> list[dict[str, str]]:
    """Build the Groq chat messages for one question."""
    user_content = f"QUESTION: {question}\n\n{build_context(chunks)}"
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
