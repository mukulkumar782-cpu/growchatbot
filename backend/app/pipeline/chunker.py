"""Stage 2 — Chunking.

Converts raw page blocks into metadata-enriched, section-aware chunks
(PRD §8.4) and writes ``artifacts/chunks/chunks.jsonl``.

Strategy
--------
1. Walk the heading hierarchy; each leaf section becomes a candidate chunk.
2. Prepend a context header carrying scheme, page type, section path and URL.
3. Sections longer than ~400 tokens are split at sentence boundaries into
   ~300-token pieces with ~50-token overlap (within the same section only).
4. Tables are atomic: rows are serialized as ``key: value`` lines and never
   split across chunks.
5. Repeated short DOM fragments (Groww renders some header badges twice) are
   dropped when a short text line is already contained in an earlier line of
   the same section. Table rows are never deduplicated.
6. Chunks never cross a scheme or page boundary; IDs are deterministic.

Deviation from the plan worth calling out: short but complete fact sections
such as ``Exit load -> Nil`` are kept standalone instead of being merged into
a neighbouring section. Merging would put "Nil" under "Stamp duty", which
misattributes the fact. The context header keeps every chunk above the
25-token floor, so the intent of the rule (no orphan fragments) still holds.
Truly empty sections are dropped.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import tiktoken

from ..config import CHUNKS_PATH, MANIFEST_PATH, PROJECT_ROOT

logger = logging.getLogger(__name__)

ENCODING = tiktoken.get_encoding("cl100k_base")

HEADER_TEMPLATE = (
    "Scheme: {scheme_name} | Page: {page_type} | Section: {section} | "
    "Source: {source_url}"
)

SPLIT_THRESHOLD = 400
TARGET_CHUNK_TOKENS = 300
OVERLAP_TOKENS = 50
MAX_CHUNK_TOKENS = 450
MIN_CHUNK_TOKENS = 25

REQUIRED_METADATA = (
    "source_url",
    "scheme_name",
    "page_type",
    "section",
    "chunk_id",
    "token_count",
    "loaded_at",
)


def count_tokens(text: str) -> int:
    return len(ENCODING.encode(text))


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


@dataclass
class Section:
    path: str
    level: int
    units: list[dict[str, Any]] = field(default_factory=list)

    @property
    def has_table(self) -> bool:
        return any(unit["kind"] == "table" for unit in self.units)

    def body_text(self) -> str:
        # Groww renders some header badges twice: once as a combined line and
        # again as individual spans. Drop short text lines that merely repeat
        # an earlier text line, but never touch table rows (they stay atomic).
        rendered: list[str] = []
        text_lines: list[str] = []
        for unit in self.units:
            text = _unit_text(unit)
            if unit["kind"] == "table":
                rendered.append(text)
                continue

            line = text.strip()
            if not line:
                continue
            if count_tokens(line) <= 12 and any(
                line in earlier for earlier in text_lines
            ):
                continue
            text_lines.append(line)
            rendered.append(line)

        return "\n".join(rendered)


# Groww abbreviates the ELSS lock-in as "3Y Lock-in". Expand the unit so the
# chunk reads naturally and answers questions phrased as "three years".
LOCK_IN_YEARS = re.compile(r"\b(\d+)\s*Y\b(?=\s+Lock-in)", re.IGNORECASE)


def normalize_facts(text: str) -> str:
    """Expand abbreviations without adding or changing any fact."""
    return LOCK_IN_YEARS.sub(lambda match: f"{match.group(1)} years", text)


def row_text(row: list[str]) -> str:
    if len(row) == 2:
        return f"{row[0]}: {row[1]}"
    return " | ".join(row)


def _unit_text(unit: dict[str, Any]) -> str:
    if unit["kind"] == "text":
        return normalize_facts(unit["text"])
    return "\n".join(row_text(row) for row in unit["rows"])


def split_sections(blocks: Iterable[dict[str, Any]]) -> list[Section]:
    """Build heading-delimited sections in document order."""
    stack: list[tuple[int, str]] = []
    sections: list[Section] = []
    current: Section | None = None

    for block in blocks:
        if block["type"] == "heading":
            level = block["level"]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, block["text"]))
            path = " > ".join(text for _, text in stack)
            current = Section(path=path, level=level)
            sections.append(current)
            continue

        if current is None:
            # Content before any heading (not expected on Groww pages).
            current = Section(path="Untitled", level=1)
            sections.append(current)

        if block["type"] == "table":
            current.units.append({"kind": "table", "rows": block["rows"]})
        else:
            current.units.append({"kind": "text", "text": block["text"]})

    return sections


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [part.strip() for part in parts if part.strip()]


def split_body(body: str) -> list[str]:
    """Split a long section at sentence boundaries with a small overlap."""
    sentences = split_sentences(body)
    if not sentences:
        return []

    pieces: list[str] = []
    current: list[str] = []
    current_tokens = 0

    for sentence in sentences:
        sentence_tokens = count_tokens(sentence)

        if current and current_tokens + sentence_tokens > TARGET_CHUNK_TOKENS:
            pieces.append(" ".join(current))

            overlap: list[str] = []
            overlap_tokens = 0
            for previous in reversed(current):
                previous_tokens = count_tokens(previous)
                if overlap_tokens + previous_tokens > OVERLAP_TOKENS:
                    break
                overlap.insert(0, previous)
                overlap_tokens += previous_tokens
            current = overlap
            current_tokens = overlap_tokens

        current.append(sentence)
        current_tokens += sentence_tokens

    if current:
        pieces.append(" ".join(current))

    return pieces


def _make_chunk(
    *,
    page: dict[str, Any],
    section: Section,
    body: str,
    index: int,
) -> dict[str, Any]:
    header = HEADER_TEMPLATE.format(
        scheme_name=page["scheme_name"],
        page_type=page["page_type"],
        section=section.path,
        source_url=page["url"],
    )
    text = f"{header}\n{body}"
    chunk_id = hashlib.sha1(
        f"{page['url']}|{section.path}|{index}".encode("utf-8")
    ).hexdigest()[:16]

    return {
        "id": chunk_id,
        "text": text,
        "metadata": {
            "source_url": page["url"],
            "scheme_name": page["scheme_name"],
            "page_type": page["page_type"],
            "section": section.path,
            "chunk_id": chunk_id,
            "token_count": count_tokens(text),
            "loaded_at": page["fetched_at"],
            "has_table": section.has_table,
        },
    }


def chunk_page(page: dict[str, Any]) -> list[dict[str, Any]]:
    """Chunk one raw page into the JSONL contract."""
    chunks: list[dict[str, Any]] = []

    for section in split_sections(page["blocks"]):
        body = section.body_text().strip()
        if not body:
            continue  # heading-only / empty section

        body_tokens = count_tokens(body)
        if body_tokens > SPLIT_THRESHOLD and not section.has_table:
            bodies = split_body(body)
        else:
            bodies = [body]
            if body_tokens > MAX_CHUNK_TOKENS and section.has_table:
                logger.warning(
                    "Keeping oversized atomic table section (%d body tokens) "
                    "on %s: %s",
                    body_tokens,
                    page["slug"],
                    section.path,
                )

        for piece in bodies:
            chunks.append(
                _make_chunk(
                    page=page, section=section, body=piece, index=len(chunks)
                )
            )

    return chunks


def write_chunks(chunks: list[dict[str, Any]]) -> Path:
    CHUNKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CHUNKS_PATH.open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    return CHUNKS_PATH


def update_manifest(chunks: list[dict[str, Any]]) -> Path:
    manifest: dict[str, Any] = {}
    if MANIFEST_PATH.exists():
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    per_scheme: dict[str, int] = {}
    for chunk in chunks:
        scheme = chunk["metadata"]["scheme_name"]
        per_scheme[scheme] = per_scheme.get(scheme, 0) + 1

    token_counts = sorted(chunk["metadata"]["token_count"] for chunk in chunks)
    try:
        chunks_path = CHUNKS_PATH.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        chunks_path = str(CHUNKS_PATH)

    manifest["chunking"] = {
        "generated_at": _utc_now(),
        "strategy": "section-aware",
        "chunks_path": chunks_path,
        "chunk_count": len(chunks),
        "per_scheme": per_scheme,
        "token_stats": {
            "min": token_counts[0] if token_counts else 0,
            "median": token_counts[len(token_counts) // 2] if token_counts else 0,
            "max": token_counts[-1] if token_counts else 0,
        },
        "split_threshold": SPLIT_THRESHOLD,
        "target_tokens": TARGET_CHUNK_TOKENS,
        "overlap_tokens": OVERLAP_TOKENS,
        "max_chunk_tokens": MAX_CHUNK_TOKENS,
    }

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return MANIFEST_PATH
