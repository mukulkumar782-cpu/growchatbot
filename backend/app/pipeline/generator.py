"""Stage 5B — Groq generation.

The model is asked for strict JSON and is never trusted for citations: the
validator re-checks the URL against the retrieved chunks. Any failure (no key,
missing SDK, timeout, rate limit, malformed JSON) returns ``None`` so the route
can fall back to the deterministic extractive answer.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from ..config import (
    GROQ_API_KEY,
    GROQ_MAX_ATTEMPTS,
    GROQ_MAX_TOKENS,
    GROQ_MODEL,
    GROQ_TEMPERATURE,
)
from ..prompts import REPAIR_PROMPT, build_messages

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .retriever import RetrievedChunk

logger = logging.getLogger(__name__)

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


@dataclass(frozen=True)
class GenerationOutput:
    answer: str
    cited_url: str | None
    found: bool
    used_fallback: bool = False


def _get_client() -> Any | None:
    """Create a Groq client, or return None when generation is unavailable."""
    if not GROQ_API_KEY:
        logger.warning("GROQ_API_KEY is not set; using extractive fallback")
        return None
    try:
        from groq import Groq  # noqa: PLC0415 - optional dependency
    except Exception:  # pragma: no cover - depends on environment
        logger.warning("groq package unavailable; using extractive fallback")
        return None
    try:
        return Groq(api_key=GROQ_API_KEY)
    except Exception:  # pragma: no cover - defensive
        logger.warning("Could not initialise Groq client; using extractive fallback")
        return None


def _loads_json(content: str) -> dict[str, Any] | None:
    """Parse JSON, tolerating ``` fences and stray prose around the object."""
    text = (content or "").strip()
    if not text:
        return None
    text = _FENCE.sub("", text).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def parse_generation(content: str) -> GenerationOutput | None:
    """Turn raw model content into ``GenerationOutput`` (or None if invalid)."""
    data = _loads_json(content)
    if data is None:
        return None

    answer = data.get("answer")
    answer = answer.strip() if isinstance(answer, str) else ""
    cited = data.get("cited_url")
    cited_url = cited.strip() if isinstance(cited, str) and cited.strip() else None

    found = data.get("found")
    if not isinstance(found, bool):
        found = bool(answer) if found is None else bool(found)

    return GenerationOutput(answer=answer, cited_url=cited_url, found=found)


def generate(
    question: str,
    chunks: Sequence["RetrievedChunk"],
    *,
    client: Any | None = None,
    max_attempts: int = GROQ_MAX_ATTEMPTS,
) -> GenerationOutput | None:
    """Call Groq once (with one retry) and return a parsed answer or None."""
    if not chunks:
        return None

    client = client if client is not None else _get_client()
    if client is None:
        return None

    messages = build_messages(question, chunks)

    for attempt in range(max(1, max_attempts)):
        try:
            response = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=messages,
                temperature=GROQ_TEMPERATURE,
                max_tokens=GROQ_MAX_TOKENS,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content
            parsed = parse_generation(content)
            if parsed is not None:
                return parsed
            logger.warning(
                "Generation returned unparseable JSON (attempt %d)", attempt + 1
            )
        except Exception as exc:  # noqa: BLE001 - any provider failure means fallback
            # Log the exception type only; the payload may contain user text.
            logger.warning(
                "Generation attempt %d failed: %s", attempt + 1, type(exc).__name__
            )

        if attempt + 1 < max_attempts:
            time.sleep(0.5 * (2**attempt))

    return None


def repair(
    question: str,
    chunks: Sequence["RetrievedChunk"],
    draft: GenerationOutput,
    *,
    client: Any | None = None,
) -> GenerationOutput | None:
    """Ask the model once to shorten an overlong draft.

    Called by the route only when ``generate`` returned more than
    ``MAX_ANSWER_SENTENCES`` sentences. A failed repair returns ``None`` and the
    validator trims the original draft, so this can never make the answer
    longer or uncited.
    """
    if not chunks or not draft.answer:
        return None

    client = client if client is not None else _get_client()
    if client is None:
        return None

    messages = build_messages(question, chunks)
    messages.append(
        {
            "role": "assistant",
            "content": json.dumps(
                {
                    "answer": draft.answer,
                    "cited_url": draft.cited_url or "",
                    "found": draft.found,
                },
                ensure_ascii=False,
            ),
        }
    )
    messages.append({"role": "user", "content": REPAIR_PROMPT})

    try:
        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=messages,
            temperature=GROQ_TEMPERATURE,
            max_tokens=GROQ_MAX_TOKENS,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        return parse_generation(content)
    except Exception as exc:  # noqa: BLE001 - repair is best-effort
        logger.warning("Repair attempt failed: %s", type(exc).__name__)
        return None
