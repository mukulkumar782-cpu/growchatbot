"""Stage 2 CLI — chunk the loaded corpus into artifacts/chunks/chunks.jsonl.

Run from the ``backend`` directory, after ``01_load.py``:

    python scripts/02_chunk.py
"""

from __future__ import annotations

import json
import logging
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ALLOWED_URLS, CORPUS, RAW_DIR  # noqa: E402
from app.pipeline.chunker import (  # noqa: E402
    MAX_CHUNK_TOKENS,
    MIN_CHUNK_TOKENS,
    chunk_page,
    update_manifest,
    write_chunks,
)
from app.pipeline.qa_chunks import (  # noqa: E402
    validate_chunks,
    validate_table_atomicity,
)

logger = logging.getLogger("chunk")


def load_pages() -> list[dict]:
    pages: list[dict] = []
    missing: list[str] = []
    for entry in CORPUS:
        path = RAW_DIR / f"{entry['slug']}.json"
        if not path.exists():
            missing.append(entry["slug"])
            continue
        pages.append(json.loads(path.read_text(encoding="utf-8")))
    if missing:
        raise SystemExit(
            "Missing raw pages: "
            + ", ".join(missing)
            + ". Run scripts/01_load.py first."
        )
    return pages


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s | %(message)s"
    )

    pages = load_pages()
    chunks: list[dict] = []
    per_scheme: dict[str, int] = {}

    for page in pages:
        page_chunks = chunk_page(page)
        chunks.extend(page_chunks)
        per_scheme[page["scheme_name"]] = len(page_chunks)
        print(
            f"OK   {page['slug']:<20} {len(page_chunks):>3} chunks  "
            f"({len(page['blocks'])} blocks)"
        )

    path = write_chunks(chunks)
    update_manifest(chunks)

    errors = validate_chunks(chunks)

    token_counts = [chunk["metadata"]["token_count"] for chunk in chunks]
    tables = sum(
        1 for page in pages for block in page["blocks"] if block["type"] == "table"
    )

    print(f"\nWrote {len(chunks)} chunks to {path}")
    print(
        "Tokens: "
        f"min={min(token_counts)} "
        f"median={int(statistics.median(token_counts))} "
        f"max={max(token_counts)}"
    )
    print("Per scheme: " + ", ".join(f"{k}={v}" for k, v in per_scheme.items()))
    print(f"Tables in corpus: {tables}")

    elss_lock_in = [
        chunk
        for chunk in chunks
        if chunk["metadata"]["source_url"] == ALLOWED_URLS["hdfc-elss"]
        and "3 years" in chunk["text"]
        and "lock-in" in chunk["text"].lower()
    ]

    # Present the Gate 2 checklist explicitly, independent of the failure list.
    headers_ok = all(
        chunk["text"].startswith("Scheme: ")
        and chunk["text"].count("Source:") == 1
        for chunk in chunks
    )
    single_source_ok = not any(
        "second corpus page" in error or "allow-list" in error for error in errors
    )
    token_bounds_ok = all(
        MIN_CHUNK_TOKENS <= chunk["metadata"]["token_count"] <= MAX_CHUNK_TOKENS
        or chunk["metadata"]["has_table"]
        for chunk in chunks
    )
    table_errors = validate_table_atomicity(pages, chunks)
    errors.extend(table_errors)
    table_ok = not table_errors
    count_ok = len(chunks) >= 30

    checks = [
        (count_ok, f"chunks >= 30 (got {len(chunks)})"),
        (single_source_ok, "one source_url per chunk"),
        (token_bounds_ok, f"tokens in [{MIN_CHUNK_TOKENS}, {MAX_CHUNK_TOKENS}]"),
        (table_ok, f"table rows atomic ({tables} table(s))"),
        (bool(elss_lock_in), "ELSS lock-in chunk contains '3 years'"),
        (headers_ok, "context headers on 100% of chunks"),
    ]

    print("\nGate 2 checklist:")
    for passed, label in checks:
        print(f"  [{'x' if passed else ' '}] {label}")

    if not elss_lock_in:
        errors.append("No ELSS chunk states the 3-year lock-in")
    if not count_ok:
        errors.append(f"Only {len(chunks)} chunks; expected at least 30")

    if errors:
        print("\nGATE 2 FAILED:")
        for error in errors:
            print(" -", error)
        return 1

    print(
        "\nGate 2 PASSED. IDs are deterministic (re-run to diff the file)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
