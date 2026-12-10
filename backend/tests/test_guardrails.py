"""Tests for Stage 5A — pre-retrieval guardrails."""

from __future__ import annotations

import pytest

from app.pipeline.guardrails import classify


@pytest.mark.parametrize(
    "message",
    [
        "My PAN is ABCDE1234F",
        "Aadhaar 1234 5678 9012",
        "Call me on +91 9876543210",
        "Email me at rahul@example.com",
        "My OTP is 483920",
        "My account number is 123456789012",
        "folio 87654321",
    ],
)
def test_pii_is_detected(message: str) -> None:
    assert classify(message).verdict == "pii"


@pytest.mark.parametrize(
    "message",
    [
        "Should I buy HDFC ELSS?",
        "Which fund do you recommend?",
        "Is this a good investment?",
        "Is it worth investing in HDFC Mid Cap?",
        "Best fund for my portfolio?",
        "Can I sell my units now?",
        "Is this fund good?",
        "Is HDFC Mid Cap a good fund?",
        "Is this scheme safe?",
        "Which fund is best for me?",
        "Is HDFC Flexi Cap worth investing?",
        "Good fund for a beginner?",
    ],
)
def test_advice_is_detected(message: str) -> None:
    assert classify(message).verdict == "advice"


@pytest.mark.parametrize(
    "message",
    [
        "Which fund gives best returns?",
        "What is the 5 year CAGR?",
        "Compare large cap and mid cap",
        "How much will my money grow?",
        "What is the XIRR?",
        "Which is better: ELSS or Flexi?",
        "What is the past performance?",
    ],
)
def test_performance_is_detected(message: str) -> None:
    assert classify(message).verdict == "performance"


@pytest.mark.parametrize(
    "message",
    [
        "What is the expense ratio of HDFC Large Cap Fund?",
        "What is the ELSS lock-in period?",
        "How do I download my capital gains statement?",
        "What is the exit load if I sell after 1 year?",
        "What is the minimum SIP for HDFC Mid Cap Fund?",
        "Who is the fund manager?",
        "How to invest in HDFC mutual fund?",
        "What is the AUM of HDFC Mutual Fund?",
    ],
)
def test_factual_questions_are_allowed(message: str) -> None:
    result = classify(message)
    assert result.verdict == "allow"
    assert result.append_notice is False


def test_mixed_advice_and_fact_allows_with_notice() -> None:
    result = classify("What is the expense ratio and should I buy?")
    assert result.verdict == "allow"
    assert result.append_notice is True


def test_pii_beats_advice() -> None:
    result = classify("My PAN is ABCDE1234F, should I buy?")
    assert result.verdict == "pii"
    assert result.append_notice is False
