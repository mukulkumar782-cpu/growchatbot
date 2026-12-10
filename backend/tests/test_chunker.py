"""Unit tests for Stage 2 — Chunking. No network or artifact files required."""

from __future__ import annotations

import copy

import pytest

from app.config import ALLOWED_URLS
from app.pipeline.chunker import (
    MAX_CHUNK_TOKENS,
    count_tokens,
    chunk_page,
    normalize_facts,
    row_text,
    split_sections,
    split_sentences,
)
from app.pipeline.qa_chunks import validate_chunks, validate_table_atomicity

LONG_SECTION = " ".join(
    f"Sentence {index} records a factual detail about this scheme and its "
    "documented rules."
    for index in range(1, 41)
)


def make_page() -> dict:
    return {
        "slug": "hdfc-test",
        "url": ALLOWED_URLS["hdfc-elss"],
        "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "page_type": "scheme",
        "title": "Test Fund Direct Growth",
        "fetched_at": "2026-12-05T00:00:00Z",
        "blocks": [
            {"type": "heading", "level": 1, "text": "Test Fund Direct Growth"},
            {"type": "paragraph", "text": "Expense ratio: 1.18%"},
            {"type": "heading", "level": 3, "text": "Exit load"},
            {"type": "paragraph", "text": "Nil"},
            {"type": "heading", "level": 3, "text": "Minimum investments"},
            {"type": "paragraph", "text": "Min. for SIP: ₹500"},
            {"type": "heading", "level": 3, "text": "Notes"},
            {"type": "paragraph", "text": LONG_SECTION},
            {"type": "heading", "level": 3, "text": "Key information"},
            {
                "type": "table",
                "rows": [
                    ["Fund name", "Test Fund Direct Growth"],
                    ["Benchmark", "NIFTY 500 Total Return Index"],
                ],
            },
            {"type": "heading", "level": 3, "text": "Empty section"},
        ],
    }


def body_of(chunk: dict) -> str:
    return chunk["text"].split("\n", 1)[1]


@pytest.fixture()
def chunks() -> list[dict]:
    return chunk_page(make_page())


def test_section_paths_follow_heading_hierarchy() -> None:
    sections = split_sections(make_page()["blocks"])
    paths = [section.path for section in sections]

    assert "Test Fund Direct Growth" in paths
    assert "Test Fund Direct Growth > Exit load" in paths
    assert "Test Fund Direct Growth > Key information" in paths
    assert len([path for path in paths if path == "Test Fund Direct Growth"]) == 1


def test_context_header_and_metadata(chunks: list[dict]) -> None:
    assert chunks

    for chunk in chunks:
        text = chunk["text"]
        metadata = chunk["metadata"]

        assert text.startswith(
            "Scheme: HDFC ELSS Tax Saver Fund Direct Plan Growth "
            "| Page: scheme | "
        )
        assert " | Section: " in text
        assert text.count("Source:") == 1
        assert ALLOWED_URLS["hdfc-elss"] in text

        assert (
            metadata["scheme_name"]
            == "HDFC ELSS Tax Saver Fund Direct Plan Growth"
        )
        assert metadata["page_type"] == "scheme"
        assert metadata["source_url"] == ALLOWED_URLS["hdfc-elss"]
        assert metadata["chunk_id"] == chunk["id"]
        assert metadata["token_count"] == count_tokens(text)
        assert metadata["loaded_at"] == "2026-12-05T00:00:00Z"


def test_short_fact_section_is_kept(chunks: list[dict]) -> None:
    exit_load = [
        chunk
        for chunk in chunks
        if chunk["metadata"]["section"].endswith("> Exit load")
    ]

    assert len(exit_load) == 1
    assert "Nil" in body_of(exit_load[0])
    assert exit_load[0]["metadata"]["token_count"] >= 25


def test_long_section_splits_with_overlap(chunks: list[dict]) -> None:
    notes = [
        chunk for chunk in chunks if chunk["metadata"]["section"].endswith("> Notes")
    ]

    assert len(notes) > 1
    for chunk in notes:
        assert chunk["metadata"]["token_count"] <= MAX_CHUNK_TOKENS
        assert chunk["text"].startswith("Scheme: ")

    first_sentences = set(split_sentences(body_of(notes[0])))
    second_sentences = set(split_sentences(body_of(notes[1])))
    assert first_sentences & second_sentences, "expected sentence overlap"

    assert "Sentence 1 records" in body_of(notes[0])
    assert "Sentence 40 records" in body_of(notes[-1])


def test_table_rows_stay_in_one_chunk(chunks: list[dict], ) -> None:
    rows = [
        ["Fund name", "Test Fund Direct Growth"],
        ["Benchmark", "NIFTY 500 Total Return Index"],
    ]

    for row in rows:
        needle = row_text(row)
        hits = [chunk for chunk in chunks if needle in chunk["text"]]
        assert len(hits) == 1, f"row split or duplicated: {needle}"

    table_chunk = next(
        chunk for chunk in chunks if "Benchmark: NIFTY 500" in chunk["text"]
    )
    assert table_chunk["metadata"]["has_table"] is True
    assert validate_table_atomicity([make_page()], chunks) == []


def test_lock_in_abbreviation_is_expanded() -> None:
    assert normalize_facts("ELSS • 3Y Lock-in") == "ELSS • 3 years Lock-in"
    # Unrelated abbreviations are left untouched.
    assert normalize_facts("3Y annualised") == "3Y annualised"


def test_ids_are_deterministic() -> None:
    first = [chunk["id"] for chunk in chunk_page(make_page())]
    second = [chunk["id"] for chunk in chunk_page(make_page())]

    assert first == second
    assert len(first) == len(set(first))


def test_repeated_header_fragments_are_deduped() -> None:
    page = make_page()
    page["blocks"] = [
        {"type": "heading", "level": 1, "text": "Test Fund Direct Growth"},
        {"type": "paragraph", "text": "Equity Large Cap Very High Risk"},
        {"type": "paragraph", "text": "Equity"},
        {"type": "paragraph", "text": "Large Cap"},
        {"type": "paragraph", "text": "Very High Risk"},
        {"type": "paragraph", "text": "NAV: 04 Dec '26 ₹1,286.99"},
    ]

    lines = body_of(chunk_page(page)[0]).splitlines()

    assert lines[0] == "Equity Large Cap Very High Risk"
    assert "Equity" not in lines
    assert "Large Cap" not in lines
    assert "Very High Risk" not in lines
    assert "NAV: 04 Dec '26 ₹1,286.99" in lines


def test_empty_section_is_dropped(chunks: list[dict]) -> None:
    assert not any(
        chunk["metadata"]["section"].endswith("> Empty section") for chunk in chunks
    )


def test_validate_chunks_accepts_valid_corpus(chunks: list[dict]) -> None:
    assert validate_chunks(chunks) == []


def test_validate_chunks_catches_foreign_source(chunks: list[dict]) -> None:
    bad = copy.deepcopy(chunks)
    bad[0]["metadata"]["source_url"] = "https://example.com/mutual-funds"

    errors = validate_chunks(bad)
    assert any("allow-list" in error for error in errors)


def test_validate_chunks_catches_second_corpus_url(chunks: list[dict]) -> None:
    bad = copy.deepcopy(chunks)
    other_url = ALLOWED_URLS["hdfc-large-cap"]
    bad[0]["text"] = bad[0]["text"] + f"\nSee also {other_url}"

    errors = validate_chunks(bad)
    assert any("second corpus page" in error for error in errors)


def test_validate_chunks_catches_token_mismatch(chunks: list[dict]) -> None:
    bad = copy.deepcopy(chunks)
    bad[0]["metadata"]["token_count"] += 10

    errors = validate_chunks(bad)
    assert any("token_count" in error for error in errors)
