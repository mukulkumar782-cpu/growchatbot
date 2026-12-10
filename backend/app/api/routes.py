"""HTTP routes for the FAQ assistant.

Phase 0 endpoints (health, sources, examples) plus the Phase 5 chat endpoints.
The pipeline is deliberately thin here: guardrail → retrieve → generate →
validate, with every step timed for the trace panel.

PII rule: the raw message is never logged. Refusals are built from fixed
templates, so identifiers cannot leak through logs or the response.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from ..config import (
    CHROMA_COLLECTION,
    CHROMA_PATH,
    CORPUS,
    EDUCATIONAL_TITLE,
    EDUCATIONAL_URL,
    EXAMPLE_QUESTIONS,
    MAX_ANSWER_SENTENCES,
)
from ..pipeline.generator import generate, repair
from ..pipeline.guardrails import classify as classify_guardrails
from ..pipeline.retriever import (
    RetrievalResult,
    RetrievedChunk,
    detect_scheme,
    retrieve,
)
from ..pipeline.validator import (
    detect_fact_intent,
    extract_answer,
    split_sentences,
    validate,
)
from ..prompts import ERROR, REFUSAL_TEMPLATES, SCHEME_REQUIRED
from ..schemas import (
    ChatRequest,
    ChatResponse,
    ChunkTrace,
    Citation,
    ExamplesResponse,
    HealthResponse,
    SourcesResponse,
    Timings,
    Trace,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["api"])


# ---------------------------------------------------------------------------
# Metadata / health
# ---------------------------------------------------------------------------


def _collection_count() -> int:
    """Return the Chroma document count, or 0 if the store is not ready."""
    if not CHROMA_PATH.exists():
        return 0
    try:
        import chromadb  # noqa: PLC0415 - optional at this phase

        client = chromadb.PersistentClient(path=str(CHROMA_PATH))
        return client.get_collection(CHROMA_COLLECTION).count()
    except Exception:  # pragma: no cover - defensive for demo environments
        logger.warning("Chroma collection unavailable; reporting 0 documents")
        return 0


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", collection_count=_collection_count())


@router.get("/sources", response_model=SourcesResponse)
def sources() -> SourcesResponse:
    return SourcesResponse(sources=CORPUS)


@router.get("/examples", response_model=ExamplesResponse)
def examples() -> ExamplesResponse:
    return ExamplesResponse(questions=EXAMPLE_QUESTIONS)


# ---------------------------------------------------------------------------
# Chat pipeline
# ---------------------------------------------------------------------------


def _new_id() -> str:
    return "resp_" + uuid.uuid4().hex[:20]


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _trace_chunks(chunks: list[RetrievedChunk]) -> list[ChunkTrace]:
    return [
        ChunkTrace(
            section=chunk.section,
            distance=round(chunk.distance, 4),
            source_url=chunk.source_url,
        )
        for chunk in chunks
    ]


def _error_response() -> ChatResponse:
    return ChatResponse(
        id=_new_id(),
        type="error",
        answer=ERROR,
        citation=None,
        last_updated=None,
        reason="internal_error",
        trace=Trace(guardrail="allow", chunks=[], timings_ms=Timings()),
    )


def _no_answer_response(
    result: RetrievalResult,
    response_id: str,
    timings: Timings,
    validated,
) -> ChatResponse:
    return ChatResponse(
        id=response_id,
        type="no_answer",
        answer=validated.answer,
        citation=validated.citation,
        last_updated=validated.last_updated,
        reason=validated.reason or "not_in_sources",
        trace=Trace(
            guardrail="allow",
            scheme_filter=result.scheme_filter,
            chunks=_trace_chunks(result.chunks),
            timings_ms=timings,
        ),
    )


def _handle_chat(message: str) -> ChatResponse:
    response_id = _new_id()
    t_guard = t_retrieval = t_generation = t_validation = 0

    # 1. Guardrails (no retrieval / no model on refusal). The message is never logged.
    started = time.perf_counter()
    verdict = classify_guardrails(message)
    t_guard = _elapsed_ms(started)

    if verdict.verdict in ("pii", "advice", "performance"):
        timings = Timings(guardrail=t_guard)
        return ChatResponse(
            id=response_id,
            type="refusal",
            answer=_refusal_text(verdict.verdict),
            citation=_educational_citation(),
            last_updated=None,
            reason=verdict.verdict,
            trace=Trace(
                guardrail=verdict.verdict,
                chunks=[],
                timings_ms=timings,
            ),
        )

    # 1b. Scheme scope. Scheme-level facts are only answered when the user
    # names one of the five approved pages. Otherwise an unknown scheme such as
    # "HDFC Small Cap" would be answered with a similar corpus scheme's facts.
    if detect_scheme(message) is None and detect_fact_intent(message):
        return ChatResponse(
            id=response_id,
            type="no_answer",
            answer=SCHEME_REQUIRED,
            citation=_educational_citation(),
            last_updated=None,
            reason="scheme_required",
            trace=Trace(
                guardrail="allow",
                chunks=[],
                timings_ms=Timings(guardrail=t_guard),
            ),
        )

    # 2. Retrieval.
    started = time.perf_counter()
    result = retrieve(message)
    t_retrieval = _elapsed_ms(started)

    if result.status == "low_confidence" or not result.chunks:
        started = time.perf_counter()
        validated = validate("", result.chunks, found=False)
        t_validation = _elapsed_ms(started)
        return _no_answer_response(
            result,
            response_id,
            Timings(
                guardrail=t_guard,
                retrieval=t_retrieval,
                generation=t_generation,
                validation=t_validation,
            ),
            validated,
        )

    # 3. Generation (returns None when Groq is unavailable / fails).
    started = time.perf_counter()
    generation = generate(message, result.chunks)
    # Task 5C: one repair prompt for an overlong draft, then the validator
    # trims if the repair still exceeds the limit.
    if (
        generation is not None
        and generation.found
        and len(split_sentences(generation.answer)) > MAX_ANSWER_SENTENCES
    ):
        repaired = repair(message, result.chunks, generation)
        if repaired is not None and repaired.found and repaired.answer.strip():
            generation = repaired
    t_generation = _elapsed_ms(started)

    # 4. Validation, or the grounded extractive fallback on generation failure.
    started = time.perf_counter()
    if generation is None:
        extracted = extract_answer(message, result.chunks)
        if extracted is None:
            validated = validate("", result.chunks, found=False)
        else:
            validated = validate(
                extracted[0],
                result.chunks,
                question=message,
                append_notice=verdict.append_notice,
            )
    else:
        validated = validate(
            generation.answer,
            result.chunks,
            question=message,
            cited_url=generation.cited_url,
            found=generation.found,
            append_notice=verdict.append_notice,
        )
    t_validation = _elapsed_ms(started)

    reason = validated.reason

    return ChatResponse(
        id=response_id,
        type=validated.type,
        answer=validated.answer,
        citation=validated.citation,
        last_updated=validated.last_updated,
        reason=reason,
        trace=Trace(
            guardrail="allow",
            scheme_filter=result.scheme_filter,
            chunks=_trace_chunks(result.chunks),
            timings_ms=Timings(
                guardrail=t_guard,
                retrieval=t_retrieval,
                generation=t_generation,
                validation=t_validation,
            ),
        ),
    )


def _refusal_text(reason: str) -> str:
    return REFUSAL_TEMPLATES[reason]


def _educational_citation() -> Citation:
    return Citation(title=EDUCATIONAL_TITLE, url=EDUCATIONAL_URL)


def _safe_handle(message: str) -> ChatResponse:
    try:
        return _handle_chat(message)
    except Exception as exc:  # noqa: BLE001 - never leak internals to the client
        # Log the exception type only; the payload may contain user text.
        logger.warning("Chat pipeline failed: %s", type(exc).__name__)
        return _error_response()


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    return _safe_handle(request.message)


# ---------------------------------------------------------------------------
# SSE stream
# ---------------------------------------------------------------------------

_STREAM_TOKEN = re.compile(r"\S+\s*")


def _stream_deltas(text: str, group: int = 3):
    tokens = _STREAM_TOKEN.findall(text or "")
    for index in range(0, len(tokens), group):
        yield "".join(tokens[index : index + group])


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat/stream")
def chat_stream(request: ChatRequest) -> StreamingResponse:
    response = _safe_handle(request.message)
    trace = response.trace.model_dump() if response.trace else None
    citation = response.citation.model_dump() if response.citation else None

    def events():
        yield _sse(
            "meta",
            {"id": response.id, "type": response.type, "trace": trace},
        )
        for piece in _stream_deltas(response.answer):
            yield _sse("delta", {"text": piece})
        yield _sse(
            "final",
            {
                "id": response.id,
                "type": response.type,
                "answer": response.answer,
                "citation": citation,
                "last_updated": response.last_updated,
                "reason": response.reason,
                "trace": trace,
            },
        )
        yield _sse("done", {})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
