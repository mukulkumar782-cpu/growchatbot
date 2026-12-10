"""Stage 4 CLI — retrieve top-3 sections and check the confidence gate.

Run from the ``backend`` directory, after ``03_embed.py``:

    python scripts/04_retrieve.py "What is the lock-in for HDFC ELSS?"
    python scripts/04_retrieve.py            # runs the Gate 4 probe set
"""

from __future__ import annotations

import argparse
import logging
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import (  # noqa: E402
    MAX_SECTIONS,
    SIM_THRESHOLD,
    SIM_THRESHOLD_SCHEME,
    TOP_K,
)
from app.pipeline.embedder import get_collection, get_model  # noqa: E402
from app.pipeline.retriever import RetrievalResult, retrieve  # noqa: E402

logger = logging.getLogger("retrieve")

# Ten corpus-grounded probes used by the Gate 4 check. ``keyword`` is matched
# against the combined section + text of each top-3 chunk.
PROBES: tuple[dict[str, str], ...] = (
    {
        "query": "What is the lock-in period for HDFC ELSS Tax Saver Fund?",
        "scheme": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "keyword": "lock-in",
    },
    {
        "query": "What is the expense ratio of HDFC ELSS Tax Saver Fund?",
        "scheme": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "keyword": "expense ratio",
    },
    {
        "query": "What is the exit load for HDFC ELSS Tax Saver Fund?",
        "scheme": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "keyword": "exit load",
    },
    {
        "query": "What is the expense ratio of HDFC Large Cap Fund?",
        "scheme": "HDFC Large Cap Fund Direct Growth",
        "keyword": "expense ratio",
    },
    {
        "query": "What is the minimum SIP for HDFC Large Cap Fund?",
        "scheme": "HDFC Large Cap Fund Direct Growth",
        "keyword": "min. for sip",
    },
    {
        "query": "What is the exit load for HDFC Flexi Cap Fund?",
        "scheme": "HDFC Flexi Cap Direct Plan Growth",
        "keyword": "exit load",
    },
    {
        "query": "What is the fund benchmark for HDFC Flexi Cap Fund?",
        "scheme": "HDFC Flexi Cap Direct Plan Growth",
        "keyword": "benchmark",
    },
    {
        "query": "What is the minimum SIP for HDFC Mid Cap Fund?",
        "scheme": "HDFC Mid Cap Fund Direct Growth",
        "keyword": "min. for sip",
    },
    {
        "query": "What is the risk level of HDFC Mid Cap Fund?",
        "scheme": "HDFC Mid Cap Fund Direct Growth",
        "keyword": "risk",
    },
    {
        "query": "What is the AUM of HDFC Mutual Fund?",
        "scheme": "HDFC Mutual Fund",
        "keyword": "aum",
    },
)

NONSENSE_QUERY = "best crypto fund"


def _print_result(result: RetrievalResult) -> None:
    print(f"\nQuery: {result.query}")
    print(
        f"Status: {result.status} | scheme_filter={result.scheme_filter} | "
        f"best_distance={result.best_distance} | threshold={result.threshold} | "
        f"{result.elapsed_ms} ms"
    )
    if not result.chunks:
        print("  (no chunks returned)")
        return

    print("  rank | distance | scheme | section | url")
    for rank, chunk in enumerate(result.chunks, start=1):
        print(
            f"  {rank:>4} | {chunk.distance:>8.4f} | {chunk.scheme_name} | "
            f"{chunk.section} | {chunk.source_url}"
        )


def _probe_hit(probe: dict[str, str], result: RetrievalResult) -> bool:
    keyword = probe["keyword"].lower()
    expected_scheme = probe.get("scheme")
    for chunk in result.chunks:
        if expected_scheme and chunk.scheme_name != expected_scheme:
            continue
        haystack = f"{chunk.section}\n{chunk.text}".lower()
        if keyword in haystack:
            return True
    return False


def _run_probes(collection, args: argparse.Namespace) -> int:
    results: list[RetrievalResult] = []
    hits = 0
    filter_checks: list[bool] = []

    for probe in PROBES:
        result = retrieve(
            probe["query"],
            collection=collection,
            top_k=args.top_k,
            max_sections=args.max_sections,
            sim_threshold=args.threshold,
            sim_threshold_scheme=args.threshold_scheme,
        )
        results.append(result)
        hit = _probe_hit(probe, result)
        hits += int(hit)
        if probe.get("scheme"):
            filter_checks.append(result.scheme_filter == probe["scheme"])

    for result in results:
        _print_result(result)

    nonsense = retrieve(
        NONSENSE_QUERY,
        collection=collection,
        top_k=args.top_k,
        max_sections=args.max_sections,
        sim_threshold=args.threshold,
        sim_threshold_scheme=args.threshold_scheme,
    )
    _print_result(nonsense)

    latencies = [result.elapsed_ms for result in results]
    max_latency = max(latencies)
    median_latency = int(statistics.median(latencies))

    checks = [
        (hits >= 8, f"probe hits in top 3: {hits}/{len(PROBES)} (need 8)"),
        (
            all(filter_checks),
            f"scheme filter correct on alias probes: "
            f"{sum(filter_checks)}/{len(filter_checks)}",
        ),
        (
            nonsense.status == "low_confidence",
            f"out-of-corpus query -> low_confidence "
            f"(got {nonsense.status}, best={nonsense.best_distance})",
        ),
        (
            max_latency < 150,
            f"retrieval latency < 150 ms "
            f"(max={max_latency} ms, median={median_latency} ms)",
        ),
    ]

    print("\nGate 4 checklist:")
    for passed, label in checks:
        print(f"  [{'x' if passed else ' '}] {label}")

    if not all(passed for passed, _ in checks):
        print("\nGATE 4 FAILED")
        return 1

    print("\nGate 4 PASSED (model was warmed up before timing).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "query",
        nargs="*",
        help="Question to retrieve for. Omit to run the Gate 4 probe set.",
    )
    parser.add_argument("--top-k", type=int, default=TOP_K)
    parser.add_argument("--max-sections", type=int, default=MAX_SECTIONS)
    parser.add_argument("--threshold", type=float, default=SIM_THRESHOLD)
    parser.add_argument(
        "--threshold-scheme", type=float, default=SIM_THRESHOLD_SCHEME
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s | %(message)s"
    )

    # Warm up the model and collection so latency excludes the cold start.
    get_model()
    collection = get_collection()

    if args.query:
        result = retrieve(
            " ".join(args.query),
            collection=collection,
            top_k=args.top_k,
            max_sections=args.max_sections,
            sim_threshold=args.threshold,
            sim_threshold_scheme=args.threshold_scheme,
        )
        _print_result(result)
        return 0

    return _run_probes(collection, args)


if __name__ == "__main__":
    raise SystemExit(main())
