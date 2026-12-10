"""Tests for Stage 4 — Retrieval.

Fast tests use a fake Chroma collection and a fake embedder; the real smoke
test is marked ``slow`` and needs the Phase 3 artifacts.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.config import CHROMA_PATH
from app.pipeline.retriever import detect_scheme, retrieve

ELSS = "HDFC ELSS Tax Saver Fund Direct Plan Growth"
LARGE = "HDFC Large Cap Fund Direct Growth"
FLEXI = "HDFC Flexi Cap Direct Plan Growth"
MID = "HDFC Mid Cap Fund Direct Growth"
AMC = "HDFC Mutual Fund"

URLS = {
    ELSS: "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
    LARGE: "https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
    FLEXI: "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
    MID: "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
    AMC: "https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
}


class FakeCollection:
    def __init__(self, results: dict[str, Any]) -> None:
        self.results = results
        self.calls: list[dict[str, Any]] = []

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.results


def make_results(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "ids": [[row["id"] for row in rows]],
        "documents": [[row.get("text", "") for row in rows]],
        "metadatas": [
            [
                {
                    "scheme_name": row["scheme"],
                    "section": row["section"],
                    "source_url": row.get("url", URLS.get(row["scheme"], "https://x")),
                    "page_type": row.get(
                        "page_type", "amc" if row["scheme"] == AMC else "scheme"
                    ),
                    "chunk_id": row["id"],
                }
                for row in rows
            ]
        ],
        "distances": [[row["distance"] for row in rows]],
    }


def fake_embedder(_: str) -> list[float]:
    return [0.1, 0.2, 0.3]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("What is the ELSS lock-in period?", ELSS),
        ("tax saver fund exit load", ELSS),
        ("80C investment details", ELSS),
        ("What is the expense ratio of the large cap fund?", LARGE),
        ("large-cap fund minimum sip", LARGE),
        ("midcap fund risk", MID),
        ("mid cap fund minimum sip", MID),
        ("flexi cap exit load", FLEXI),
        ("flexicap expense ratio", FLEXI),
        ("HDFC equity fund details", FLEXI),
        ("HDFC AMC AUM", AMC),
        ("fund house information", AMC),
        ("HDFC mutual fund key information", AMC),
    ],
)
def test_detect_scheme_aliases(query: str, expected: str) -> None:
    assert detect_scheme(query) == expected


@pytest.mark.parametrize(
    "query",
    [
        "what is a mutual fund",
        "how do I download my capital gains statement",
        "best crypto fund",
        "what is an expense ratio",
    ],
)
def test_detect_scheme_returns_none(query: str) -> None:
    assert detect_scheme(query) is None


def test_detect_scheme_prefers_specific_over_amc() -> None:
    assert detect_scheme("HDFC mutual fund large cap fund") == LARGE


def test_retrieve_applies_scheme_filter() -> None:
    collection = FakeCollection(
        make_results(
            [
                {
                    "id": "a",
                    "scheme": LARGE,
                    "section": f"{LARGE} > Overview",
                    "distance": 0.2,
                    "text": "Expense ratio: 1.18%",
                }
            ]
        )
    )

    result = retrieve(
        "large cap expense ratio",
        collection=collection,
        embedder=fake_embedder,
    )

    assert result.scheme_filter == LARGE
    assert collection.calls[0]["where"] == {"scheme_name": LARGE}


def test_retrieve_omits_filter_for_generic_query() -> None:
    collection = FakeCollection(make_results([]))

    retrieve(
        "what is an expense ratio",
        collection=collection,
        embedder=fake_embedder,
    )

    assert "where" not in collection.calls[0]


def test_retrieve_dedupes_sections_and_limits() -> None:
    collection = FakeCollection(
        make_results(
            [
                {
                    "id": "a",
                    "scheme": ELSS,
                    "section": f"{ELSS} > Exit load",
                    "distance": 0.10,
                    "text": "Nil",
                },
                {
                    "id": "b",
                    "scheme": ELSS,
                    "section": f"{ELSS} > Exit load",
                    "distance": 0.20,
                    "text": "Nil",
                },
                {
                    "id": "c",
                    "scheme": ELSS,
                    "section": f"{ELSS} > Minimum investments",
                    "distance": 0.30,
                    "text": "Min. for SIP: Rs 500",
                },
                {
                    "id": "d",
                    "scheme": ELSS,
                    "section": f"{ELSS} > Fund house",
                    "distance": 0.40,
                    "text": "Fund house details",
                },
            ]
        )
    )

    result = retrieve(
        "ELSS exit load",
        collection=collection,
        embedder=fake_embedder,
        max_sections=2,
    )

    assert [chunk.chunk_id for chunk in result.chunks] == ["a", "c"]
    assert len({chunk.section for chunk in result.chunks}) == 2


def test_generic_confidence_gate_rejects_far_match() -> None:
    collection = FakeCollection(
        make_results(
            [
                {
                    "id": "a",
                    "scheme": ELSS,
                    "section": f"{ELSS} > Exit load",
                    "distance": 0.71,
                    "text": "Nil",
                }
            ]
        )
    )

    result = retrieve(
        "best crypto fund",
        collection=collection,
        embedder=fake_embedder,
        sim_threshold=0.45,
    )

    assert result.status == "low_confidence"
    assert result.best_distance == pytest.approx(0.71)
    assert result.threshold == pytest.approx(0.45)


def test_retrieve_confidence_gate_ok() -> None:
    collection = FakeCollection(
        make_results(
            [
                {
                    "id": "a",
                    "scheme": ELSS,
                    "section": f"{ELSS} > Exit load",
                    "distance": 0.32,
                    "text": "Nil",
                }
            ]
        )
    )

    result = retrieve(
        "ELSS exit load",
        collection=collection,
        embedder=fake_embedder,
        sim_threshold=0.45,
    )

    assert result.status == "ok"


def test_scheme_queries_use_looser_threshold() -> None:
    """Same distance: accepted when a corpus scheme is named, rejected otherwise.

    This is the calibration that lets terse-but-valid queries such as
    "ELSS lock-in?" (cosine distance ~0.72) pass while "best crypto fund"
    (~0.51) is still rejected. The explicit-scheme filter already constrains
    the candidate set, so the looser bound does not widen the corpus.
    """
    rows = [
        {
            "id": "a",
            "scheme": ELSS,
            "section": f"{ELSS} > Exit load",
            "distance": 0.72,
            "text": "Nil",
        }
    ]

    scheme_result = retrieve(
        "ELSS lock-in?",
        collection=FakeCollection(make_results(rows)),
        embedder=fake_embedder,
        sim_threshold=0.45,
        sim_threshold_scheme=0.75,
    )
    generic_result = retrieve(
        "best crypto fund",
        collection=FakeCollection(make_results(rows)),
        embedder=fake_embedder,
        sim_threshold=0.45,
        sim_threshold_scheme=0.75,
    )

    assert scheme_result.status == "ok"
    assert scheme_result.threshold == pytest.approx(0.75)
    assert generic_result.status == "low_confidence"
    assert generic_result.threshold == pytest.approx(0.45)


def test_retrieve_empty_results_is_low_confidence() -> None:
    collection = FakeCollection(
        {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
    )

    result = retrieve(
        "unknown question", collection=collection, embedder=fake_embedder
    )

    assert result.status == "low_confidence"
    assert result.chunks == []
    assert result.best_distance is None


def test_retrieve_empty_query_short_circuits() -> None:
    def explode(_: str) -> list[float]:
        raise AssertionError("embedder must not be called for an empty query")

    result = retrieve("   ", collection=FakeCollection({}), embedder=explode)

    assert result.status == "low_confidence"
    assert result.chunks == []
    assert result.elapsed_ms == 0


def test_retrieve_maps_metadata_and_carries_embedding() -> None:
    collection = FakeCollection(
        make_results(
            [
                {
                    "id": "abc",
                    "scheme": FLEXI,
                    "section": f"{FLEXI} > Investment Objective",
                    "distance": 0.25,
                    "text": "Fund benchmark NIFTY 500 Total Return Index",
                }
            ]
        )
    )

    def embedder(text: str) -> list[float]:
        assert text == "flexi cap benchmark"
        return [1.0, 2.0, 3.0]

    result = retrieve(
        "flexi cap benchmark", collection=collection, embedder=embedder
    )

    assert collection.calls[0]["query_embeddings"] == [[1.0, 2.0, 3.0]]
    chunk = result.chunks[0]
    assert chunk.chunk_id == "abc"
    assert chunk.scheme_name == FLEXI
    assert chunk.section.endswith("Investment Objective")
    assert chunk.source_url == URLS[FLEXI]
    assert chunk.page_type == "scheme"
    assert chunk.distance == pytest.approx(0.25)


@pytest.mark.slow
def test_real_retrieval_smoke() -> None:
    pytest.importorskip("sentence_transformers")
    if not CHROMA_PATH.exists():
        pytest.skip("Phase 3 Chroma store not built yet")

    result = retrieve("What is the expense ratio of HDFC Large Cap Fund?")

    assert result.status == "ok"
    assert result.scheme_filter == LARGE
    assert result.chunks
    assert any(
        "expense ratio" in f"{chunk.section}\n{chunk.text}".lower()
        for chunk in result.chunks
    )
