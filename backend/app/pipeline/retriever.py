"""Stage 4 — Retrieval.

Turns a natural-language question into the best 3 distinct sections from
ChromaDB, with a confidence verdict. No LLM is involved; the function is pure
aside from the shared model/collection, so the API can reuse it directly.

Contract
--------
* Detect an explicit scheme alias before searching and apply a Chroma
  ``where={"scheme_name": ...}`` filter when one is present.
* Query ``TOP_K`` neighbours with the same MiniLM model used for indexing.
* Deduplicate by ``(scheme_name, section)`` and keep ``MAX_SECTIONS``.
* ``status`` is ``low_confidence`` when the best cosine distance exceeds the
  applicable threshold, or nothing is returned. Explicit-scheme queries use the
  looser ``SIM_THRESHOLD_SCHEME`` because naming an in-corpus fund is itself a
  strong in-scope signal; generic queries must clear ``SIM_THRESHOLD``.

The distance gate measures *topical relevance*, not whether the retrieved text
actually contains the asked fact. Deciding "the sources do not answer this" is
the generator/validator's job in Phase 5.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal, Sequence

from ..config import (
    CORPUS,
    MAX_SECTIONS,
    SIM_THRESHOLD,
    SIM_THRESHOLD_SCHEME,
    TOP_K,
)
from .embedder import embed_query, get_collection

RetrievalStatus = Literal["ok", "low_confidence"]

_CANONICAL_BY_SLUG = {entry["slug"]: entry["scheme_name"] for entry in CORPUS}

# Most specific first: an explicit scheme always wins over the generic AMC
# alias ("HDFC mutual fund") that often appears in the same sentence.
_ALIAS_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\belss\b|\btax[\s-]?saver\b|\b80\s?c\b", re.IGNORECASE),
        "hdfc-elss",
    ),
    (re.compile(r"\blarge[\s-]?cap\b", re.IGNORECASE), "hdfc-large-cap"),
    (re.compile(r"\bmid[\s-]?cap\b", re.IGNORECASE), "hdfc-mid-cap"),
    (
        re.compile(r"\bflexi(?:\s*cap)?\b|\bequity\s+fund\b", re.IGNORECASE),
        "hdfc-flexi-cap",
    ),
    (
        re.compile(
            r"\bamc\b|\bfund\s+house\b|\bhdfc\s+mutual\s+fund\b|\bhdfc\s+mf\b",
            re.IGNORECASE,
        ),
        "hdfc-amc-overview",
    ),
)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    text: str
    scheme_name: str
    section: str
    source_url: str
    page_type: str
    distance: float
    loaded_at: str = ""


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    status: RetrievalStatus
    scheme_filter: str | None
    chunks: list[RetrievedChunk]
    best_distance: float | None
    threshold: float
    elapsed_ms: int


def detect_scheme(query: str) -> str | None:
    """Return the canonical scheme name named in the query, if any."""
    for pattern, slug in _ALIAS_RULES:
        if pattern.search(query):
            return _CANONICAL_BY_SLUG[slug]
    return None


def _parse_results(results: dict[str, Any]) -> list[RetrievedChunk]:
    ids = (results.get("ids") or [[]])[0]
    documents = (results.get("documents") or [[]])[0]
    metadatas = (results.get("metadatas") or [[]])[0]
    distances = (results.get("distances") or [[]])[0]

    chunks: list[RetrievedChunk] = []
    for chunk_id, document, metadata, distance in zip(
        ids, documents, metadatas, distances
    ):
        metadata = metadata or {}
        chunks.append(
            RetrievedChunk(
                chunk_id=str(chunk_id),
                text=document or "",
                scheme_name=str(metadata.get("scheme_name", "")),
                section=str(metadata.get("section", "")),
                source_url=str(metadata.get("source_url", "")),
                page_type=str(metadata.get("page_type", "")),
                distance=float(distance),
                loaded_at=str(metadata.get("loaded_at", "")),
            )
        )
    return chunks


def _dedupe_by_section(
    chunks: Sequence[RetrievedChunk], limit: int
) -> list[RetrievedChunk]:
    """Keep the nearest chunk per (scheme, section), preserving rank order."""
    seen: set[tuple[str, str]] = set()
    kept: list[RetrievedChunk] = []
    for chunk in chunks:
        key = (chunk.scheme_name, chunk.section)
        if key in seen:
            continue
        seen.add(key)
        kept.append(chunk)
        if len(kept) >= limit:
            break
    return kept


def retrieve(
    query: str,
    *,
    collection: Any | None = None,
    embedder: Callable[[str], Sequence[float]] | None = None,
    top_k: int = TOP_K,
    max_sections: int = MAX_SECTIONS,
    sim_threshold: float = SIM_THRESHOLD,
    sim_threshold_scheme: float = SIM_THRESHOLD_SCHEME,
) -> RetrievalResult:
    """Retrieve the best distinct sections for ``query``.

    ``collection`` and ``embedder`` are injectable for tests; production calls
    use the persistent Chroma collection and the MiniLM encoder.
    """
    started = time.perf_counter()
    cleaned = " ".join(query.split())

    if not cleaned:
        return RetrievalResult(
            query=query,
            status="low_confidence",
            scheme_filter=None,
            chunks=[],
            best_distance=None,
            threshold=sim_threshold,
            elapsed_ms=0,
        )

    scheme = detect_scheme(cleaned)
    embedder = embedder or embed_query
    vector = list(embedder(cleaned))

    collection = collection or get_collection()
    query_kwargs: dict[str, Any] = {
        "query_embeddings": [vector],
        "n_results": top_k,
        "include": ["documents", "metadatas", "distances"],
    }
    if scheme:
        query_kwargs["where"] = {"scheme_name": scheme}

    raw = _parse_results(collection.query(**query_kwargs))
    chunks = _dedupe_by_section(raw, max_sections)
    best_distance = chunks[0].distance if chunks else None
    threshold = sim_threshold_scheme if scheme else sim_threshold

    status: RetrievalStatus = (
        "ok"
        if best_distance is not None and best_distance <= threshold
        else "low_confidence"
    )

    return RetrievalResult(
        query=query,
        status=status,
        scheme_filter=scheme,
        chunks=chunks,
        best_distance=best_distance,
        threshold=threshold,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )
