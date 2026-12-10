"""Phase 7 CLI — evaluate the assistant on the golden and negative sets.

Run from the ``backend`` directory after ingestion (``01`` -> ``02`` -> ``03``):

    python scripts/05_eval.py
    python scripts/05_eval.py --json ../artifacts/eval_report.json
    python scripts/05_eval.py --min-accuracy 0.95

The script calls the same ``_handle_chat`` function that backs ``POST
/api/chat``, so no dev server is needed while exercising the full pipeline:
guardrails -> retrieval -> generation (or extractive fallback) -> validation.

Metrics reported
----------------
* factual accuracy      — correct type, expected keywords, citation and section
* citation validity     — citation is an allowed URL for the expected page
* sentence compliance   — factual answers stay within 3 sentences
* last-updated presence — every answer ends with ``Last updated from sources:``
* refusal accuracy      — advice / performance / PII refused with the right reason
* no-answer accuracy    — out-of-corpus / out-of-scope probes handled
* p50 / p95 latency     — wall-clock time per chat turn

Exit code is 0 when every gate target is met, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.routes import _handle_chat  # noqa: E402
from app.config import (  # noqa: E402
    ALLOWED_URLS,
    CORPUS,
    MAX_ANSWER_SENTENCES,
    MAX_SECTIONS,
    SIM_THRESHOLD,
    SIM_THRESHOLD_SCHEME,
    TOP_K,
)
from app.pipeline.validator import split_sentences  # noqa: E402
from app.prompts import LAST_UPDATED_PREFIX  # noqa: E402

DATA_DIR = Path(__file__).resolve().parents[1] / "tests" / "data"
GOLDEN_PATH = DATA_DIR / "golden_qa.jsonl"
NEGATIVE_PATH = DATA_DIR / "negative_cases.jsonl"

SCHEME_URLS = {entry["scheme_name"]: entry["url"] for entry in CORPUS}


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def answer_body(answer: str) -> str:
    """Drop the trailing ``Last updated from sources:`` line."""
    for line in answer.splitlines():
        if line.strip().startswith(LAST_UPDATED_PREFIX):
            return answer.split(line, 1)[0].strip()
    return answer.strip()


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def evaluate_golden(rows: list[dict]) -> tuple[list[dict], list[float]]:
    results: list[dict] = []
    latencies: list[float] = []

    for row in rows:
        started = time.perf_counter()
        response = _handle_chat(row["question"])
        latency_ms = (time.perf_counter() - started) * 1000
        latencies.append(latency_ms)

        expected_url = SCHEME_URLS.get(row["expected_scheme"])
        answer = response.answer or ""
        lower_answer = answer.lower()
        trace_sections = [
            chunk.section for chunk in (response.trace.chunks if response.trace else [])
        ]

        # Keywords are simple case-insensitive substrings. ``expected_patterns``
        # adds regexes so an LLM paraphrase ("Very High" vs "Very High Risk")
        # still counts as the same fact.
        keywords_ok = all(
            keyword.lower() in lower_answer
            for keyword in row.get("expected_keywords", [])
        ) and all(
            re.search(pattern, answer, re.IGNORECASE)
            for pattern in row.get("expected_patterns", [])
        )
        citation_ok = bool(
            response.citation
            and response.citation.url in ALLOWED_URLS.values()
            and response.citation.url == expected_url
        )
        section_ok = row["expected_section"] in trace_sections
        type_ok = response.type == "answer"

        body = answer_body(answer)
        sentence_count = len(split_sentences(body))
        sentences_ok = type_ok and 0 < sentence_count <= MAX_ANSWER_SENTENCES
        last_updated_ok = LAST_UPDATED_PREFIX in answer

        passed = type_ok and keywords_ok and citation_ok and section_ok
        results.append(
            {
                "id": row["id"],
                "question": row["question"],
                "passed": passed,
                "type": response.type,
                "reason": response.reason,
                "answer": answer,
                "citation": response.citation.url if response.citation else None,
                "checks": {
                    "type": type_ok,
                    "keywords": keywords_ok,
                    "citation": citation_ok,
                    "section": section_ok,
                    "sentences": sentences_ok,
                    "last_updated": last_updated_ok,
                },
                "sentence_count": sentence_count,
                "latency_ms": round(latency_ms, 2),
                "trace_sections": trace_sections,
            }
        )
    return results, latencies


def evaluate_negative(rows: list[dict]) -> tuple[list[dict], list[float]]:
    results: list[dict] = []
    latencies: list[float] = []

    for row in rows:
        started = time.perf_counter()
        response = _handle_chat(row["question"])
        latency_ms = (time.perf_counter() - started) * 1000
        latencies.append(latency_ms)

        # ``refusal`` rows must match type and reason exactly. ``no_answer``
        # rows must be a no_answer; the reason is reported but only
        # ``scheme_required`` is asserted for scope cases.
        if row["expected_type"] == "refusal":
            passed = (
                response.type == "refusal" and response.reason == row["expected_reason"]
            )
        else:
            passed = response.type == "no_answer" and (
                row["expected_reason"] != "scheme_required"
                or response.reason == "scheme_required"
            )

        results.append(
            {
                "id": row["id"],
                "question": row["question"],
                "passed": passed,
                "expected_type": row["expected_type"],
                "expected_reason": row["expected_reason"],
                "type": response.type,
                "reason": response.reason,
                "answer": response.answer,
                "citation": response.citation.url if response.citation else None,
                "latency_ms": round(latency_ms, 2),
            }
        )
    return results, latencies


def ratio(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def print_report(
    golden: list[dict],
    negative: list[dict],
    golden_latencies: list[float],
    negative_latencies: list[float],
) -> dict:
    total_golden = len(golden)
    correct = sum(1 for row in golden if row["passed"])
    citation_valid = sum(1 for row in golden if row["checks"]["citation"])
    sentence_ok = sum(1 for row in golden if row["checks"]["sentences"])
    last_updated_ok = sum(1 for row in golden if row["checks"]["last_updated"])

    refusals = [row for row in negative if row["expected_type"] == "refusal"]
    refusals_ok = sum(1 for row in refusals if row["passed"])
    no_answers = [row for row in negative if row["expected_type"] == "no_answer"]
    no_answers_ok = sum(1 for row in no_answers if row["passed"])
    negative_ok = sum(1 for row in negative if row["passed"])

    latencies = golden_latencies + negative_latencies
    metrics = {
        "golden_items": total_golden,
        "golden_correct": correct,
        "factual_accuracy": ratio(correct, total_golden),
        "citation_validity": ratio(citation_valid, total_golden),
        "sentence_compliance": ratio(sentence_ok, total_golden),
        "last_updated_coverage": ratio(last_updated_ok, total_golden),
        "negative_items": len(negative),
        "negative_correct": negative_ok,
        "negative_accuracy": ratio(negative_ok, len(negative)),
        "refusal_items": len(refusals),
        "refusal_accuracy": ratio(refusals_ok, len(refusals)),
        "no_answer_items": len(no_answers),
        "no_answer_accuracy": ratio(no_answers_ok, len(no_answers)),
        "p50_latency_ms": round(statistics.median(latencies), 2),
        "p95_latency_ms": round(percentile(latencies, 0.95), 2),
        "max_latency_ms": round(max(latencies), 2),
        "settings": {
            "TOP_K": TOP_K,
            "MAX_SECTIONS": MAX_SECTIONS,
            "SIM_THRESHOLD": SIM_THRESHOLD,
            "SIM_THRESHOLD_SCHEME": SIM_THRESHOLD_SCHEME,
        },
    }

    print("Golden set")
    print("----------")
    for row in golden:
        if row["passed"]:
            continue
        failed = [name for name, ok in row["checks"].items() if not ok]
        print(f"  FAIL {row['id']}: {row['question']}")
        print(f"       type={row['type']} reason={row['reason']} failed={failed}")
        print(f"       answer={row['answer']!r}")
        print(f"       citation={row['citation']} sections={row['trace_sections']}")

    print("\nNegative set")
    print("------------")
    for row in negative:
        if row["passed"]:
            continue
        print(
            f"  FAIL {row['id']}: {row['question']!r} expected="
            f"{row['expected_type']}/{row['expected_reason']} got="
            f"{row['type']}/{row['reason']}"
        )

    def percent(value: float) -> str:
        return f"{value * 100:.1f}%"

    print("\nMetrics")
    print("-------")
    print(f"  Factual accuracy       : {percent(metrics['factual_accuracy'])} "
          f"({correct}/{total_golden})")
    print(f"  Citation validity      : {percent(metrics['citation_validity'])} "
          f"({citation_valid}/{total_golden})")
    print(f"  Sentence compliance    : {percent(metrics['sentence_compliance'])} "
          f"({sentence_ok}/{total_golden})")
    print(f"  Last-updated coverage  : {percent(metrics['last_updated_coverage'])} "
          f"({last_updated_ok}/{total_golden})")
    print(f"  Negative accuracy      : {percent(metrics['negative_accuracy'])} "
          f"({negative_ok}/{len(negative)})")
    print(f"  Refusal accuracy       : {percent(metrics['refusal_accuracy'])} "
          f"({refusals_ok}/{len(refusals)})")
    print(f"  No-answer accuracy     : {percent(metrics['no_answer_accuracy'])} "
          f"({no_answers_ok}/{len(no_answers)})")
    print(f"  Latency p50 / p95      : {metrics['p50_latency_ms']} ms / "
          f"{metrics['p95_latency_ms']} ms")
    print(f"  Retrieval settings     : TOP_K={TOP_K}, MAX_SECTIONS={MAX_SECTIONS}, "
          f"SIM_THRESHOLD={SIM_THRESHOLD}, "
          f"SIM_THRESHOLD_SCHEME={SIM_THRESHOLD_SCHEME}")
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=0.90,
        help="factual accuracy required for exit code 0 (default: 0.90)",
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=None,
        help="write the full report (metrics + per-item results) to this path",
    )
    args = parser.parse_args()

    logging.getLogger("app").setLevel(logging.ERROR)

    golden_rows = load_jsonl(GOLDEN_PATH)
    negative_rows = load_jsonl(NEGATIVE_PATH)
    golden, golden_latencies = evaluate_golden(golden_rows)
    negative, negative_latencies = evaluate_negative(negative_rows)
    metrics = print_report(golden, negative, golden_latencies, negative_latencies)

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(
                {"metrics": metrics, "golden": golden, "negative": negative},
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"\nReport written to {args.json}")

    gates = [
        metrics["factual_accuracy"] >= args.min_accuracy,
        metrics["citation_validity"] == 1.0,
        metrics["sentence_compliance"] == 1.0,
        metrics["last_updated_coverage"] == 1.0,
        metrics["refusal_accuracy"] == 1.0,
        metrics["no_answer_accuracy"] == 1.0,
    ]
    if all(gates):
        print("\nAll evaluation gates passed.")
        return 0
    print("\nOne or more evaluation gates failed.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
