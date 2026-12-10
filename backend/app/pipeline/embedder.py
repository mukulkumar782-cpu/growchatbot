"""Stage 3 — Embedding.

Embeds every chunk with ``all-MiniLM-L6-v2`` and upserts the result into a
persistent ChromaDB collection.

Contract
--------
* One embedding per chunk, 384 dimensions, L2-normalised (cosine space).
* ``documents`` = full chunk text (with context header).
* ``metadatas`` = the chunk metadata, including ``source_url`` and
  ``section`` so citations never depend on the LLM.
* Upserts are idempotent: re-running the stage keeps ``count()`` equal to the
  number of lines in ``chunks.jsonl``. Stale IDs from an older chunk set are
  removed.
* The model is loaded lazily so importing this module (e.g. from the API)
  does not pull in torch.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from ..config import (
    CHROMA_COLLECTION,
    CHROMA_PATH,
    CHUNKS_PATH,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
    MANIFEST_PATH,
    PROJECT_ROOT,
)

logger = logging.getLogger(__name__)

# Chroma only accepts scalar metadata values; None is rejected outright.
_METADATA_TYPES = (str, int, float, bool)


class EmbeddingError(RuntimeError):
    """Raised when the chunk set or the vector store violates the contract."""


@dataclass(frozen=True)
class EmbeddingStats:
    chunk_count: int
    collection_count: int
    model_name: str
    dimension: int
    batches: int
    stale_ids_removed: int
    elapsed_ms: int


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


# ---------------------------------------------------------------------------
# Chunk loading & validation
# ---------------------------------------------------------------------------


def load_chunks(path: Path = CHUNKS_PATH) -> list[dict[str, Any]]:
    """Read ``chunks.jsonl`` and validate the embedding contract."""
    if not path.exists():
        raise EmbeddingError(
            f"Chunks file not found: {path}. Run scripts/02_chunk.py first."
        )

    chunks: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                chunks.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise EmbeddingError(
                    f"{path}:{line_number}: invalid JSON ({exc})"
                ) from exc

    validate_chunks(chunks)
    return chunks


def validate_chunks(chunks: Sequence[dict[str, Any]]) -> None:
    """Fail loudly if a chunk cannot be embedded or cited correctly."""
    # Imported lazily: chunker pulls in ``tiktoken``, and the API imports this
    # module on a cold start where token counting is never used.
    from .chunker import REQUIRED_METADATA  # noqa: PLC0415

    if not chunks:
        raise EmbeddingError("No chunks to embed.")

    seen_ids: set[str] = set()
    for index, chunk in enumerate(chunks):
        where = f"chunk[{index}]"
        if not isinstance(chunk, dict):
            raise EmbeddingError(f"{where}: expected an object")
        for field in ("id", "text", "metadata"):
            if not chunk.get(field):
                raise EmbeddingError(f"{where}: missing {field!r}")

        chunk_id = chunk["id"]
        text = chunk["text"]
        metadata = chunk["metadata"]

        if not isinstance(chunk_id, str) or not isinstance(text, str):
            raise EmbeddingError(f"{where}: id/text must be strings")
        if not isinstance(metadata, dict):
            raise EmbeddingError(f"{where}: metadata must be an object")
        if chunk_id in seen_ids:
            raise EmbeddingError(f"{where}: duplicate chunk id {chunk_id!r}")
        seen_ids.add(chunk_id)

        if not text.startswith("Scheme: "):
            raise EmbeddingError(
                f"{where}: text must start with the context header"
            )
        if metadata.get("chunk_id") != chunk_id:
            raise EmbeddingError(
                f"{where}: metadata.chunk_id does not match id"
            )

        for field in REQUIRED_METADATA:
            if not metadata.get(field):
                raise EmbeddingError(f"{where}: missing metadata {field!r}")

        for key, value in metadata.items():
            if value is None or not isinstance(value, _METADATA_TYPES):
                raise EmbeddingError(
                    f"{where}: metadata {key!r} must be a scalar "
                    "(str/int/float/bool), got "
                    f"{type(value).__name__}"
                )


# ---------------------------------------------------------------------------
# Model & encoding
# ---------------------------------------------------------------------------


_MODEL_CACHE: dict[str, Any] = {}


def get_model(model_name: str = EMBEDDING_MODEL) -> Any:
    """Load the SentenceTransformer once and verify its dimension."""
    if model_name in _MODEL_CACHE:
        return _MODEL_CACHE[model_name]

    from sentence_transformers import SentenceTransformer  # noqa: PLC0415

    logger.info("Loading embedding model %s", model_name)
    model = SentenceTransformer(model_name)
    dimension = model.get_sentence_embedding_dimension()
    if dimension != EMBEDDING_DIM:
        raise EmbeddingError(
            f"{model_name} produced {dimension} dims; expected {EMBEDDING_DIM}"
        )
    logger.info(
        "Model ready: %s (%d dims, max_seq=%s)",
        model_name,
        dimension,
        getattr(model, "max_seq_length", "?"),
    )
    _MODEL_CACHE[model_name] = model
    return model


def clear_model_cache() -> None:
    """Drop the cached model (used by tests to force a reload)."""
    _MODEL_CACHE.clear()


def encode_texts(
    model: Any,
    texts: Sequence[str],
    batch_size: int = EMBEDDING_BATCH_SIZE,
) -> Any:
    """Encode with the same normalisation used for queries in Phase 4."""
    if not texts:
        return []
    return model.encode(
        list(texts),
        batch_size=batch_size,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )


def embed_query(text: str, model: Any | None = None) -> list[float]:
    """Embed a single query so retrieval can use the identical model."""
    model = model or get_model()
    vector = encode_texts(model, [text])[0]
    return vector.tolist() if hasattr(vector, "tolist") else list(vector)


# ---------------------------------------------------------------------------
# ChromaDB
# ---------------------------------------------------------------------------


def get_client(path: Path = CHROMA_PATH) -> Any:
    import chromadb  # noqa: PLC0415

    path.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(path))


def get_collection(
    path: Path = CHROMA_PATH, name: str = CHROMA_COLLECTION
) -> Any:
    client = get_client(path)
    return client.get_or_create_collection(
        name=name, metadata={"hnsw:space": "cosine"}
    )


def reset_collection(
    path: Path = CHROMA_PATH, name: str = CHROMA_COLLECTION
) -> None:
    """Drop the collection so the next run rebuilds it from scratch."""
    client = get_client(path)
    try:
        client.delete_collection(name)
        logger.info("Deleted Chroma collection %s", name)
    except Exception:  # noqa: BLE001 - missing collection is not an error
        logger.info("No existing Chroma collection %s to delete", name)


def _vector_to_list(vector: Any) -> list[float]:
    return vector.tolist() if hasattr(vector, "tolist") else list(vector)


def upsert_chunks(
    collection: Any,
    chunks: Sequence[dict[str, Any]],
    embeddings: Sequence[Any],
    batch_size: int = EMBEDDING_BATCH_SIZE,
) -> int:
    """Upsert ids/embeddings/documents/metadatas in aligned batches."""
    if len(chunks) != len(embeddings):
        raise EmbeddingError(
            f"{len(chunks)} chunks but {len(embeddings)} embeddings"
        )

    batches = 0
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        vectors = embeddings[start : start + batch_size]
        collection.upsert(
            ids=[chunk["id"] for chunk in batch],
            embeddings=[_vector_to_list(vector) for vector in vectors],
            documents=[chunk["text"] for chunk in batch],
            metadatas=[dict(chunk["metadata"]) for chunk in batch],
        )
        batches += 1
    return batches


def reconcile_collection(collection: Any, current_ids: Sequence[str]) -> int:
    """Delete IDs left over from an older chunk set so count is exact."""
    existing = collection.get()
    existing_ids = set(existing.get("ids") or [])
    stale = sorted(existing_ids - set(current_ids))
    if stale:
        collection.delete(ids=stale)
        logger.info("Removed %d stale chunk(s) from Chroma", len(stale))
    return len(stale)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def embed_corpus(
    chunks: Sequence[dict[str, Any]] | None = None,
    *,
    model: Any | None = None,
    collection: Any | None = None,
    chunks_path: Path = CHUNKS_PATH,
    chroma_path: Path = CHROMA_PATH,
    collection_name: str = CHROMA_COLLECTION,
    batch_size: int = EMBEDDING_BATCH_SIZE,
    manifest_path: Path = MANIFEST_PATH,
    model_name: str = EMBEDDING_MODEL,
) -> EmbeddingStats:
    """Embed all chunks and upsert them; return verified stats."""
    started = time.perf_counter()
    records = list(chunks) if chunks is not None else load_chunks(chunks_path)
    validate_chunks(records)

    if model is None:
        model = get_model(model_name)
    dimension = int(model.get_sentence_embedding_dimension())

    max_seq = getattr(model, "max_seq_length", None)
    if max_seq:
        oversized = [
            chunk["id"]
            for chunk in records
            if int(chunk["metadata"].get("token_count", 0)) > int(max_seq)
        ]
        if oversized:
            logger.warning(
                "%d chunk(s) exceed the model's %d-token limit and will be "
                "truncated for the vector only (full text is still stored): %s",
                len(oversized),
                int(max_seq),
                ", ".join(oversized[:6]) + (" ..." if len(oversized) > 6 else ""),
            )

    if collection is None:
        collection = get_collection(chroma_path, collection_name)

    vectors = encode_texts(
        model, [chunk["text"] for chunk in records], batch_size=batch_size
    )
    if len(vectors) != len(records):
        raise EmbeddingError(
            f"Encoded {len(vectors)} vectors for {len(records)} chunks"
        )

    actual_dim = (
        int(vectors.shape[1])
        if hasattr(vectors, "shape")
        else len(_vector_to_list(vectors[0]))
    )
    if actual_dim != dimension:
        raise EmbeddingError(
            f"Model reports {dimension} dims but encoded {actual_dim}"
        )

    batches = upsert_chunks(collection, records, vectors, batch_size=batch_size)
    stale_removed = reconcile_collection(
        collection, [chunk["id"] for chunk in records]
    )

    count = int(collection.count())
    if count != len(records):
        raise EmbeddingError(
            f"Chroma holds {count} documents but {len(records)} chunks were "
            "expected"
        )

    stats = EmbeddingStats(
        chunk_count=len(records),
        collection_count=count,
        model_name=model_name,
        dimension=dimension,
        batches=batches,
        stale_ids_removed=stale_removed,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )
    update_manifest(
        stats,
        manifest_path=manifest_path,
        chroma_path=chroma_path,
        collection_name=collection_name,
        batch_size=batch_size,
    )
    return stats


def update_manifest(
    stats: EmbeddingStats,
    *,
    manifest_path: Path = MANIFEST_PATH,
    chroma_path: Path = CHROMA_PATH,
    collection_name: str = CHROMA_COLLECTION,
    batch_size: int = EMBEDDING_BATCH_SIZE,
) -> Path:
    manifest: dict[str, Any] = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    try:
        chroma_rel = chroma_path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        chroma_rel = str(chroma_path)

    manifest["embedding"] = {
        "generated_at": _utc_now(),
        "model": stats.model_name,
        "dimension": stats.dimension,
        "collection": collection_name,
        "chroma_path": chroma_rel,
        "chunk_count": stats.chunk_count,
        "collection_count": stats.collection_count,
        "batch_size": batch_size,
        "stale_ids_removed": stats.stale_ids_removed,
        "elapsed_ms": stats.elapsed_ms,
    }

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest_path
