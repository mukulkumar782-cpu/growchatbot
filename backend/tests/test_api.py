"""Tests for the Phase 5 chat API (JSON + SSE).

Retrieval and generation are monkeypatched so these run fast and offline. One
real end-to-end test is marked ``slow`` and uses the built Chroma store with a
forced extractive fallback.
"""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.main import app
from app.pipeline.generator import GenerationOutput
from app.pipeline.retriever import RetrievalResult, RetrievedChunk

ELSS_URL = "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"
AMC_URL = "https://groww.in/mutual-funds/amc/hdfc-mutual-funds"
ELSS = "HDFC ELSS Tax Saver Fund Direct Plan Growth"
LOADED_AT = "2026-12-05T04:01:37Z"

client = TestClient(app)


def make_chunk(text: str = "Scheme: X\nELSS • 3 years Lock-in") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id="abc123",
        text=text,
        scheme_name=ELSS,
        section=f"{ELSS} > Lock-in",
        source_url=ELSS_URL,
        page_type="scheme",
        distance=0.21,
        loaded_at=LOADED_AT,
    )


def make_result(
    chunks: list[RetrievedChunk], *, status: str = "ok", scheme: str | None = ELSS
) -> RetrievalResult:
    return RetrievalResult(
        query="q",
        status=status,  # type: ignore[arg-type]
        scheme_filter=scheme,
        chunks=chunks,
        best_distance=chunks[0].distance if chunks else None,
        threshold=0.75 if scheme else 0.45,
        elapsed_ms=1,
    )


def _forbid_retrieval(_: str):
    raise AssertionError("retrieval must not run for a guardrail refusal")


# ---------------------------------------------------------------------------
# Deterministic refusals
# ---------------------------------------------------------------------------


def test_advice_refusal_skips_retrieval(monkeypatch) -> None:
    monkeypatch.setattr(routes, "retrieve", _forbid_retrieval)

    response = client.post(
        "/api/chat", json={"message": "Should I buy HDFC ELSS?"}
    )
    data = response.json()

    assert response.status_code == 200
    assert data["type"] == "refusal"
    assert data["reason"] == "advice"
    assert data["citation"]["url"] == AMC_URL
    assert data["trace"]["guardrail"] == "advice"


def test_pii_refusal_does_not_echo_identifiers(monkeypatch, caplog) -> None:
    monkeypatch.setattr(routes, "retrieve", _forbid_retrieval)
    pan = "ABCDE1234F"

    with caplog.at_level(logging.DEBUG):
        response = client.post(
            "/api/chat", json={"message": f"My PAN is {pan}"}
        )

    data = response.json()
    assert data["type"] == "refusal"
    assert data["reason"] == "pii"
    assert pan not in response.text
    assert pan not in caplog.text


def test_performance_refusal(monkeypatch) -> None:
    monkeypatch.setattr(routes, "retrieve", _forbid_retrieval)

    response = client.post(
        "/api/chat", json={"message": "Which fund gives best returns?"}
    )
    data = response.json()

    assert data["type"] == "refusal"
    assert data["reason"] == "performance"
    assert data["citation"]["url"] == AMC_URL


# ---------------------------------------------------------------------------
# Factual answers
# ---------------------------------------------------------------------------


def test_factual_answer_has_citation_and_last_updated(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="The lock-in period is 3 years.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )

    response = client.post(
        "/api/chat",
        json={"message": "What is the lock-in period for HDFC ELSS Tax Saver Fund?"},
    )
    data = response.json()

    assert data["type"] == "answer"
    assert "3 years" in data["answer"]
    assert "Last updated from sources: 2026-12-05" in data["answer"]
    assert data["citation"]["url"] == ELSS_URL
    assert set(data["trace"]["timings_ms"]) == {
        "guardrail",
        "retrieval",
        "generation",
        "validation",
    }


def test_model_citation_is_not_trusted(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="The lock-in period is 3 years.",
            cited_url="https://evil.example/fake",
            found=True,
        ),
    )

    data = client.post(
        "/api/chat", json={"message": "What is the lock-in period for HDFC ELSS?"}
    ).json()

    assert data["citation"]["url"] == ELSS_URL


def test_found_false_returns_no_answer(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="", cited_url=None, found=False
        ),
    )

    data = client.post(
        "/api/chat", json={"message": "What is the lock-in for HDFC ELSS?"}
    ).json()

    assert data["type"] == "no_answer"
    assert data["citation"]["url"] == ELSS_URL


def test_low_confidence_returns_no_answer_with_link(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(
        routes,
        "retrieve",
        lambda _: make_result([chunk], status="low_confidence", scheme=None),
    )

    data = client.post(
        "/api/chat", json={"message": "best crypto fund"}
    ).json()

    assert data["type"] == "no_answer"
    assert data["citation"]["url"] == ELSS_URL


@pytest.mark.parametrize(
    "message",
    [
        "What is the expense ratio of SBI Small Cap Fund?",
        "What is the exit load of HDFC Small Cap Fund?",
        "What is the AUM of HDFC Defence Fund?",
        "Minimum SIP?",
        "What is the benchmark?",
    ],
)
def test_scheme_fact_without_a_covered_scheme_asks_for_one(
    monkeypatch, message: str
) -> None:
    # Scope check runs before retrieval, so an unknown scheme can never be
    # answered with a similar corpus scheme's facts.
    monkeypatch.setattr(routes, "retrieve", _forbid_retrieval)

    data = client.post("/api/chat", json={"message": message}).json()

    assert data["type"] == "no_answer"
    assert data["reason"] == "scheme_required"
    assert "Please name one of those schemes" in data["answer"]
    assert data["citation"]["url"] == AMC_URL
    assert set(data["trace"]["timings_ms"]) == {
        "guardrail",
        "retrieval",
        "generation",
        "validation",
    }


def test_groq_failure_uses_extractive_fallback(monkeypatch) -> None:
    chunk = make_chunk("Scheme: X\nELSS • 3 years Lock-in\nVery High Risk")
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(routes, "generate", lambda _q, _chunks: None)

    data = client.post(
        "/api/chat",
        json={"message": "What is the lock-in period for HDFC ELSS?"},
    ).json()

    assert data["type"] == "answer"
    assert "3 years" in data["answer"]
    assert data["citation"]["url"] == ELSS_URL


def test_mixed_intent_answers_fact_and_appends_notice(monkeypatch) -> None:
    chunk = make_chunk("Scheme: X\nExpense ratio: 1.18%")
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="The expense ratio is 1.18%.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )

    data = client.post(
        "/api/chat",
        json={
            "message": "What is the expense ratio of HDFC ELSS and should I buy?"
        },
    ).json()

    assert data["type"] == "answer"
    assert "1.18%" in data["answer"]
    assert "not investment advice" in data["answer"]


def test_overlong_generation_is_repaired_once(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="One is good. Two is good. Three is good. Four is good.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )
    drafts: list[GenerationOutput] = []

    def fake_repair(_question, _chunks, draft):
        drafts.append(draft)
        return GenerationOutput(
            answer="The lock-in period is 3 years.",
            cited_url=ELSS_URL,
            found=True,
        )

    monkeypatch.setattr(routes, "repair", fake_repair)

    data = client.post(
        "/api/chat",
        json={"message": "What is the lock-in period for HDFC ELSS?"},
    ).json()

    assert len(drafts) == 1
    assert data["type"] == "answer"
    assert "3 years" in data["answer"]
    assert "Four" not in data["answer"]


def test_model_advice_phrasing_returns_advice_refusal(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="You should buy this fund now.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )

    data = client.post(
        "/api/chat",
        json={"message": "What is the expense ratio of HDFC ELSS?"},
    ).json()

    assert data["type"] == "refusal"
    assert data["reason"] == "advice"
    assert data["citation"]["url"] == AMC_URL


def test_model_performance_phrasing_returns_performance_refusal(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="HDFC ELSS gave 15% returns last year.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )

    data = client.post(
        "/api/chat",
        json={"message": "What is the expense ratio of HDFC ELSS?"},
    ).json()

    assert data["type"] == "refusal"
    assert data["reason"] == "performance"
    assert data["citation"]["url"] == AMC_URL


def test_transposed_number_uses_extractive_fallback(monkeypatch) -> None:
    chunk = make_chunk("Scheme: X\nMin. for SIP: ₹100")
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="The minimum SIP is ₹1100.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )

    data = client.post(
        "/api/chat",
        json={"message": "What is the minimum SIP for HDFC ELSS?"},
    ).json()

    assert data["type"] == "answer"
    assert "₹100" in data["answer"]
    assert "1100" not in data["answer"]


# ---------------------------------------------------------------------------
# Errors and streaming
# ---------------------------------------------------------------------------


def test_pipeline_error_returns_error_type(monkeypatch) -> None:
    def explode(_: str):
        raise RuntimeError("chroma down")

    monkeypatch.setattr(routes, "retrieve", explode)

    data = client.post(
        "/api/chat", json={"message": "What is the lock-in for HDFC ELSS?"}
    ).json()

    assert data["type"] == "error"
    assert data["reason"] == "internal_error"
    assert "timings_ms" in data["trace"]


def test_stream_emits_meta_delta_final_done(monkeypatch) -> None:
    chunk = make_chunk()
    monkeypatch.setattr(routes, "retrieve", lambda _: make_result([chunk]))
    monkeypatch.setattr(
        routes,
        "generate",
        lambda _q, _chunks: GenerationOutput(
            answer="The lock-in period is 3 years.",
            cited_url=ELSS_URL,
            found=True,
        ),
    )

    response = client.post(
        "/api/chat/stream",
        json={"message": "What is the lock-in period for HDFC ELSS?"},
    )
    text = response.text

    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    for event in ("event: meta", "event: delta", "event: final", "event: done"):
        assert event in text

    final_payload = [
        line.removeprefix("data: ")
        for line in text.splitlines()
        if line.startswith("data: ") and '"type"' in line
    ]
    assert final_payload
    final = json.loads(final_payload[-1])
    assert final["citation"]["url"] == ELSS_URL


# ---------------------------------------------------------------------------
# Real end-to-end (slow)
# ---------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.integration
def test_real_pipeline_factual_and_no_answer(monkeypatch) -> None:
    """Exercise the real retriever + extractive fallback against Chroma."""
    pytest.importorskip("sentence_transformers")
    monkeypatch.setattr(routes, "generate", lambda _q, _chunks: None)

    answer = routes._handle_chat(
        "What is the lock-in period for HDFC ELSS Tax Saver Fund?"
    )
    assert answer.type == "answer"
    assert "3 years" in answer.answer
    assert answer.citation is not None
    assert answer.citation.url == ELSS_URL

    terse = routes._handle_chat("ELSS lock-in?")
    assert terse.type == "answer"
    assert "3 years" in terse.answer

    aum = routes._handle_chat("What is the AUM of HDFC ELSS Tax Saver Fund?")
    assert aum.type == "answer"
    assert "15,108.43" in aum.answer

    unknown = routes._handle_chat(
        "What is the expense ratio of HDFC Small Cap Fund?"
    )
    assert unknown.type == "no_answer"
    assert unknown.reason == "scheme_required"
    assert unknown.citation is not None

    missing = routes._handle_chat("How do I download my capital gains statement?")
    assert missing.type == "no_answer"
    assert missing.citation is not None
