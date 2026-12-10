"""Tests for Stage 5B — Groq generation, parsing and the repair pass."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.pipeline import generator
from app.pipeline.generator import (
    GenerationOutput,
    generate,
    parse_generation,
    repair,
)
from app.pipeline.retriever import RetrievedChunk


def make_chunk() -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id="abc123",
        text="Scheme: X\nELSS • 3 years Lock-in",
        scheme_name="HDFC ELSS Tax Saver Fund Direct Plan Growth",
        section="HDFC ELSS Tax Saver Fund Direct Plan Growth",
        source_url=(
            "https://groww.in/mutual-funds/"
            "hdfc-elss-tax-saver-fund-direct-plan-growth"
        ),
        page_type="scheme",
        distance=0.2,
        loaded_at="2026-12-05T04:01:37Z",
    )


class FakeCompletions:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))]
        )


class FakeClient:
    def __init__(self, replies):
        self.completions = FakeCompletions(replies)
        self.chat = SimpleNamespace(completions=self.completions)


def test_parse_generation_reads_strict_json() -> None:
    parsed = parse_generation(
        '{"answer": "The lock-in is 3 years.", '
        '"cited_url": "https://groww.in/x", "found": true}'
    )

    assert parsed is not None
    assert parsed.answer == "The lock-in is 3 years."
    assert parsed.cited_url == "https://groww.in/x"
    assert parsed.found is True


def test_parse_generation_repairs_fenced_json() -> None:
    parsed = parse_generation(
        '```json\n{"answer": "Three years.", "cited_url": "", "found": true}\n```'
    )

    assert parsed is not None
    assert parsed.answer == "Three years."
    assert parsed.cited_url is None


def test_parse_generation_repairs_stray_prose() -> None:
    parsed = parse_generation(
        'Here you go: {"answer": "Three years.", "found": true} Thanks.'
    )

    assert parsed is not None
    assert parsed.answer == "Three years."


def test_parse_generation_rejects_non_json() -> None:
    assert parse_generation("not json at all") is None
    assert parse_generation("") is None


def test_generate_retries_once_after_bad_json(monkeypatch) -> None:
    monkeypatch.setattr(generator.time, "sleep", lambda _: None)
    client = FakeClient(
        [
            "not json",
            '{"answer": "The lock-in is 3 years.", '
            '"cited_url": "https://groww.in/x", "found": true}',
        ]
    )

    result = generate("What is the lock-in?", [make_chunk()], client=client)

    assert result is not None
    assert result.answer == "The lock-in is 3 years."
    assert len(client.completions.calls) == 2
    first_call = client.completions.calls[0]
    assert first_call["model"]
    assert first_call["response_format"] == {"type": "json_object"}


def test_generate_returns_none_after_all_attempts_fail(monkeypatch) -> None:
    monkeypatch.setattr(generator.time, "sleep", lambda _: None)
    client = FakeClient(["bad", "still bad"])

    assert generate("q", [make_chunk()], client=client, max_attempts=2) is None
    assert len(client.completions.calls) == 2


def test_generate_returns_none_without_chunks() -> None:
    assert generate("q", []) is None


def test_repair_sends_draft_and_returns_shorter_answer() -> None:
    client = FakeClient(
        [
            '{"answer": "The lock-in period is 3 years.", '
            '"cited_url": "https://groww.in/x", "found": true}'
        ]
    )
    draft = GenerationOutput(
        answer="One. Two. Three. Four.",
        cited_url="https://groww.in/x",
        found=True,
    )

    result = repair("What is the lock-in?", [make_chunk()], draft, client=client)

    assert result is not None
    assert result.answer == "The lock-in period is 3 years."
    messages = client.completions.calls[0]["messages"]
    assert messages[-1]["content"].startswith("Rewrite the draft answer")
    assistant_payload = json.loads(messages[-2]["content"])
    assert assistant_payload["answer"] == draft.answer
    assert assistant_payload["found"] is True


def test_repair_returns_none_on_failure() -> None:
    client = FakeClient([RuntimeError("timeout")])
    draft = GenerationOutput(answer="One. Two. Three. Four.", cited_url=None, found=True)

    assert repair("q", [make_chunk()], draft, client=client) is None


def test_repair_skips_empty_draft() -> None:
    client = FakeClient([])
    draft = GenerationOutput(answer="", cited_url=None, found=False)

    assert repair("q", [make_chunk()], draft, client=client) is None
    assert client.completions.calls == []


def test_generate_returns_none_when_client_cannot_be_created(monkeypatch) -> None:
    monkeypatch.setattr(generator, "_get_client", lambda: None)

    assert generate("q", [make_chunk()], client=None) is None


@pytest.mark.parametrize(
    ("content", "expected_found"),
    [
        ('{"answer": "x"}', True),
        ('{"answer": "", "found": false}', False),
    ],
)
def test_parse_generation_infers_found(content: str, expected_found: bool) -> None:
    parsed = parse_generation(content)

    assert parsed is not None
    assert parsed.found is expected_found
