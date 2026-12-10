"""Gate 2 assertions for the chunk corpus.

These checks are intentionally independent of the chunker so a regression in
generation cannot hide behind the same logic that produced the output.
"""

from __future__ import annotations

from typing import Any, Iterable

from ..config import ALLOWED_URLS, CORPUS
from .chunker import (
    MAX_CHUNK_TOKENS,
    MIN_CHUNK_TOKENS,
    REQUIRED_METADATA,
    count_tokens,
    row_text,
)

_EXPECTED_BY_URL = {entry["url"]: entry for entry in CORPUS}


def validate_chunks(chunks: Iterable[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    allowed_urls = set(ALLOWED_URLS.values())
    seen_ids: set[str] = set()

    for index, chunk in enumerate(chunks):
        where = f"chunk[{index}]"
        chunk_id = chunk.get("id")
        text = chunk.get("text", "")
        metadata = chunk.get("metadata", {})

        if not chunk_id or not text or not metadata:
            errors.append(f"{where}: missing id/text/metadata")
            continue

        if chunk_id in seen_ids:
            errors.append(f"{where}: duplicate chunk id {chunk_id}")
        seen_ids.add(chunk_id)

        for field_name in REQUIRED_METADATA:
            if not metadata.get(field_name):
                errors.append(f"{where}: missing metadata field {field_name!r}")

        if metadata.get("chunk_id") != chunk_id:
            errors.append(f"{where}: metadata.chunk_id does not match id")

        source_url = metadata.get("source_url")
        if source_url not in allowed_urls:
            errors.append(f"{where}: source_url is outside the allow-list")
            continue

        expected = _EXPECTED_BY_URL[source_url]
        if metadata.get("scheme_name") != expected["scheme_name"]:
            errors.append(f"{where}: scheme_name does not match its source URL")
        if metadata.get("page_type") != expected["page_type"]:
            errors.append(f"{where}: page_type does not match its source URL")

        if not text.startswith("Scheme: "):
            errors.append(f"{where}: chunk does not start with a context header")
        for marker in (" | Page: ", " | Section: ", " | Source: "):
            if marker not in text:
                errors.append(f"{where}: context header missing {marker!r}")
        if text.count("Source:") != 1:
            errors.append(f"{where}: expected exactly one 'Source:' marker")

        if source_url not in text:
            errors.append(f"{where}: header does not carry its own source URL")
        for other_url in allowed_urls - {source_url}:
            if other_url in text:
                errors.append(
                    f"{where}: chunk text references a second corpus page"
                )

        actual_tokens = count_tokens(text)
        if metadata.get("token_count") != actual_tokens:
            errors.append(
                f"{where}: token_count {metadata.get('token_count')} != "
                f"actual {actual_tokens}"
            )

        has_table = bool(metadata.get("has_table"))
        if actual_tokens > MAX_CHUNK_TOKENS and not has_table:
            errors.append(
                f"{where}: {actual_tokens} tokens exceeds {MAX_CHUNK_TOKENS}"
            )
        if actual_tokens < MIN_CHUNK_TOKENS and not has_table:
            errors.append(
                f"{where}: {actual_tokens} tokens is below {MIN_CHUNK_TOKENS}"
            )

        if not str(metadata.get("section", "")).strip():
            errors.append(f"{where}: empty section path")

    return errors


def validate_table_atomicity(
    pages: Iterable[dict[str, Any]], chunks: list[dict[str, Any]]
) -> list[str]:
    """Every serialized table row must appear intact in exactly one chunk."""
    errors: list[str] = []

    for page in pages:
        page_chunks = [
            chunk
            for chunk in chunks
            if chunk["metadata"]["source_url"] == page["url"]
        ]
        for block_index, block in enumerate(page["blocks"]):
            if block["type"] != "table":
                continue
            for row in block["rows"]:
                needle = row_text(row)
                hits = [chunk for chunk in page_chunks if needle in chunk["text"]]
                if len(hits) != 1:
                    errors.append(
                        f"{page['slug']} block {block_index}: table row appears "
                        f"in {len(hits)} chunks (expected 1): {needle[:80]!r}"
                    )

    return errors
