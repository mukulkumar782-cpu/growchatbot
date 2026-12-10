"""Tests for Stage 5C — validator and extractive fallback."""

from __future__ import annotations

import pytest

from app.pipeline.retriever import RetrievedChunk
from app.pipeline.validator import (
    extract_answer,
    split_sentences,
    validate,
)
from app.prompts import MIXED_INTENT_NOTICE

ELSS_URL = "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"
AMC_URL = "https://groww.in/mutual-funds/amc/hdfc-mutual-funds"
LOADED_AT = "2026-12-05T04:01:37Z"


def make_chunk(
    text: str,
    *,
    section: str = "HDFC ELSS Tax Saver Fund Direct Plan Growth",
    scheme: str = "HDFC ELSS Tax Saver Fund Direct Plan Growth",
    page_type: str = "scheme",
    url: str = ELSS_URL,
    loaded_at: str = LOADED_AT,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id="abc123",
        text=text,
        scheme_name=scheme,
        section=section,
        source_url=url,
        page_type=page_type,
        distance=0.2,
        loaded_at=loaded_at,
    )


# ---------------------------------------------------------------------------
# Validation rules
# ---------------------------------------------------------------------------


def test_grounded_numbers_are_kept() -> None:
    chunk = make_chunk("Scheme: X\nExpense ratio: 0.74%")

    result = validate("The expense ratio is 0.74%.", [chunk], question="expense ratio?")

    assert result.type == "answer"
    assert "0.74%" in result.answer


def test_indian_grouping_numbers_match_chunk() -> None:
    chunk = make_chunk("Scheme: X\nFund size (AUM): ₹1,10,441.27 Cr")

    result = validate(
        "The fund size (AUM) is ₹1,10,441.27 Cr.", [chunk], question="What is the AUM?"
    )

    assert result.type == "answer"
    assert "1,10,441.27" in result.answer


def test_transposed_number_falls_back_to_extractive_answer() -> None:
    chunk = make_chunk("Scheme: X\nMin. for SIP: ₹100")

    result = validate(
        "The minimum SIP is ₹1100.", [chunk], question="What is the minimum SIP?"
    )

    assert result.type == "answer"
    assert "₹100" in result.answer
    assert "1100" not in result.answer
    assert result.citation is not None


def test_hallucinated_number_without_extractor_becomes_no_answer() -> None:
    chunk = make_chunk("Scheme: X\nExpense ratio: 1.18%")

    result = validate(
        "The fund charges a ₹999 fee.", [chunk], question="What fee is charged?"
    )

    assert result.type == "no_answer"
    assert result.reason == "not_in_sources"


def test_answer_is_capped_at_three_sentences() -> None:
    result = validate(
        "One is good. Two is good. Three is good. Four is good.",
        [make_chunk("Scheme: X")],
    )

    body = result.answer.split("Last updated from sources:")[0]
    assert result.type == "answer"
    assert len(split_sentences(body)) == 3
    assert "Four" not in body


def test_last_updated_comes_from_chunk_metadata() -> None:
    result = validate(
        "The expense ratio is 1.18%.", [make_chunk("Scheme: X\nExpense ratio: 1.18%")]
    )

    assert result.last_updated == "2026-12-05"
    assert result.answer.endswith("Last updated from sources: 2026-12-05")


def test_invalid_citation_is_replaced_with_chunk_url() -> None:
    result = validate(
        "The expense ratio is 1.18%.",
        [make_chunk("Scheme: X\nExpense ratio: 1.18%")],
        cited_url="https://evil.example/not-approved",
    )

    assert result.citation is not None
    assert result.citation.url == ELSS_URL


def test_allowed_but_unretrieved_citation_falls_back_to_chunk() -> None:
    result = validate(
        "The expense ratio is 1.18%.",
        [make_chunk("Scheme: X\nExpense ratio: 1.18%")],
        cited_url=AMC_URL,
    )

    assert result.citation is not None
    assert result.citation.url == ELSS_URL


def test_found_false_becomes_no_answer_with_link() -> None:
    result = validate("", [make_chunk("Scheme: X")], found=False)

    assert result.type == "no_answer"
    assert result.citation is not None
    assert result.citation.url == ELSS_URL


def test_no_chunks_becomes_no_answer_with_amc_link() -> None:
    result = validate("", [])

    assert result.type == "no_answer"
    assert result.citation is not None
    assert result.citation.url == AMC_URL


def test_advice_phrasing_in_answer_becomes_refusal() -> None:
    result = validate("You should buy this fund now.", [make_chunk("Scheme: X")])

    assert result.type == "refusal"
    assert result.reason == "advice"
    assert "can't give" in result.answer
    assert result.citation is not None
    assert result.citation.url == AMC_URL


@pytest.mark.parametrize(
    "answer",
    [
        "HDFC ELSS gave 15% returns last year.",
        "The fund has a 5-year CAGR of 12%.",
        "This fund is better than the others.",
        "The fund outperformed its benchmark.",
        "The fund delivered 12% annualised returns.",
    ],
)
def test_performance_phrasing_in_answer_becomes_refusal(answer: str) -> None:
    result = validate(answer, [make_chunk("Scheme: X")])

    assert result.type == "refusal"
    assert result.reason == "performance"
    assert "can't calculate or compare returns" in result.answer
    assert result.citation is not None
    assert result.citation.url == AMC_URL


@pytest.mark.parametrize(
    "answer",
    [
        "The fund benchmark is NIFTY 500 Total Return Index.",
        "If you redeem within one year, returns are taxed at 20%.",
        "Returns exceeding Rs 1.25 lakh are taxed at 12.5%.",
    ],
)
def test_factual_return_and_tax_strings_are_not_refused(answer: str) -> None:
    chunk = make_chunk(
        "Scheme: X\nFund benchmark: NIFTY 500 Total Return Index\n"
        "Exit load of 1% if redeemed within 1 year\n"
        "Returns exceeding Rs 1.25 lakh are taxed at 12.5%"
        "\nShort-term returns are taxed at 20%"
    )

    result = validate(answer, [chunk])

    assert result.type == "answer"


def test_empty_answer_uses_extractive_fallback() -> None:
    chunk = make_chunk("Scheme: X\nELSS • 3 years Lock-in\nEquity ELSS Very High Risk")

    result = validate("", [chunk], question="What is the lock-in period?")

    assert result.type == "answer"
    assert "3 years" in result.answer


def test_mixed_intent_appends_notice_within_limit() -> None:
    result = validate(
        "The expense ratio is 1.18%. It is a factual detail. Another sentence.",
        [make_chunk("Scheme: X\nExpense ratio: 1.18%")],
        append_notice=True,
    )

    body = result.answer.split("Last updated from sources:")[0]
    assert MIXED_INTENT_NOTICE in body
    assert len(split_sentences(body)) <= 3


# ---------------------------------------------------------------------------
# Extractive reader
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "text", "section", "expected"),
    [
        (
            "What is the lock-in period?",
            "Scheme: X\nELSS • 3 years Lock-in",
            "X",
            "The lock-in period is 3 years.",
        ),
        (
            "What is the expense ratio?",
            "Scheme: X\nExpense ratio: 1.18%",
            "X",
            "The expense ratio is 1.18%.",
        ),
        (
            "What is the exit load?",
            "Scheme: X\nExit load of 1% if redeemed within 1 year",
            "X > Exit load",
            "Exit load of 1% if redeemed within 1 year.",
        ),
        (
            "What is the exit load?",
            "Scheme: X\nNil",
            "X > Exit load",
            "The exit load is Nil.",
        ),
        (
            "What is the minimum SIP?",
            "Scheme: X\nMin. for SIP: ₹500",
            "X",
            "The minimum SIP is ₹500.",
        ),
        (
            "What is the AUM?",
            "Scheme: X\nAUM: ₹9,33,671.14Cr",
            "X",
            "The fund size (AUM) is ₹9,33,671.14 Cr.",
        ),
        (
            "What is the risk level?",
            "Scheme: X\nEquity Large Cap Very High Risk",
            "X",
            "The riskometer classifies this scheme as Very High Risk.",
        ),
        (
            "What is the benchmark?",
            "Scheme: X\nFund benchmark NIFTY 500 Total Return Index",
            "X",
            "The fund benchmark is NIFTY 500 Total Return Index.",
        ),
        (
            "What is the NAV?",
            "Scheme: X\nNAV: 04 Dec '26 ₹1,590.96",
            "X",
            "The latest NAV is ₹1,590.96 (as of 04 Dec '26).",
        ),
        (
            "What is the rating?",
            "Scheme: X\nRating: 5",
            "X",
            "The fund is rated 5.",
        ),
        (
            "Who is the fund manager?",
            "Scheme: X\nAmar Kalkundrikar is the Current Fund Manager of X.",
            "X",
            "The fund manager is Amar Kalkundrikar.",
        ),
        (
            "When was the fund launched?",
            "Scheme: X\nThis scheme was made available to investors on 10 Dec 1999.",
            "X",
            "The scheme was launched on 10 Dec 1999.",
        ),
    ],
)
def test_extract_answer_known_intents(
    question: str, text: str, section: str, expected: str
) -> None:
    extracted = extract_answer(question, [make_chunk(text, section=section)])

    assert extracted is not None
    assert extracted[0] == expected


def test_aum_prefers_scheme_header_over_about_prose() -> None:
    about = make_chunk(
        "Scheme: X\nHDFC ELSS Tax Saver Fund Direct Plan Growth has an Asset "
        "Under Management(AUM) of ₹9,33,671 Cr.",
        section="HDFC ELSS Tax Saver Fund Direct Plan Growth > About",
    )
    header = make_chunk(
        "Scheme: X\nFund size (AUM): ₹15,108.43 Cr",
        section="HDFC ELSS Tax Saver Fund Direct Plan Growth",
    )

    extracted = extract_answer("What is the AUM?", [about, header])

    assert extracted is not None
    assert extracted[0] == "The fund size (AUM) is ₹15,108.43 Cr."
    assert extracted[1] is header


def test_extract_answer_returns_none_for_unknown_intent() -> None:
    chunk = make_chunk("Scheme: X\nCapital appreciation from equity instruments.")

    assert extract_answer("How do I download a capital gains statement?", [chunk]) is None


def test_citation_title_for_amc_page() -> None:
    chunk = make_chunk(
        "Scheme: HDFC Mutual Fund",
        scheme="HDFC Mutual Fund",
        page_type="amc",
        url=AMC_URL,
    )

    result = validate("The AUM is large.", [chunk])

    assert result.citation is not None
    assert result.citation.title == "HDFC Mutual Fund — AMC overview"
