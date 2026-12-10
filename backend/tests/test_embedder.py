"""Tests for Stage 3 — Embedding.

The fast tests use a deterministic fake encoder/collection so they run without
torch. The real-model smoke test is marked ``slow`` and the Chroma round-trip is
marked ``integration``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from app.config import ALLOWED_URLS, EMBEDDING_DIM
from app.pipeline.embedder import (
    EmbeddingError,
    embed_corpus,
    encode_texts,
    load_chunks,
    upsert_chunks,
    validate_chunks,
)

DIM = 8


def make_chunk(index: int) -> dict[str, Any]:
    chunk_id = f"chunk{index:04d}"
    scheme = "HDFC ELSS Tax Saver Fund Direct Plan Growth"
    section = f"{scheme} > Exit load"
    text = (
        f"Scheme: {scheme} | Page: scheme | Section: {section} | "
        f"Source: {ALLOWED_URLS['hdfc-elss']}\nNil"
    )
    return {
        "id": chunk_id,
        "text": text,
        "metadata": {
            "source_url": ALLOWED_URLS["hdfc-elss"],
            "scheme_name": scheme,
            "page_type": "scheme",
            "section": section,
            "chunk_id": chunk_id,
            "token_count": 30,
            "loaded_at": "2026-12-05T00:00:00Z",
            "has_table": False,
        },
    }


class FakeModel:
    def __init__(self, dim: int = DIM) -> None:
        self._dim = dim
        self.max_seq_length = 256
        self.calls: list[dict[str, Any]] = []

    def get_sentence_embedding_dimension(self) -> int:
        return self._dim

    def encode(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        self.calls.append({"texts": list(texts), "kwargs": kwargs})
        return [
            [float(index % 5) + 0.5] + [0.0] * (self._dim - 1)
            for index, _ in enumerate(texts)
        ]


class FakeCollection:
    def __init__(self, seed: dict[str, Any] | None = None) -> None:
        self.store: dict[str, Any] = dict(seed or {})
        self.upsert_calls: list[dict[str, Any]] = []
        self.delete_calls: list[list[str]] = []

    def upsert(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None:
        self.upsert_calls.append(
            {
                "ids": list(ids),
                "embeddings": list(embeddings),
                "documents": list(documents),
                "metadatas": list(metadatas),
            }
        )
        for chunk_id, embedding, document, metadata in zip(
            ids, embeddings, documents, metadatas
        ):
            self.store[chunk_id] = {
                "embedding": embedding,
                "document": document,
                "metadata": metadata,
            }

    def get(self) -> dict[str, Any]:
        return {"ids": list(self.store)}

    def delete(self, ids: list[str]) -> None:
        self.delete_calls.append(list(ids))
        for chunk_id in ids:
            self.store.pop(chunk_id, None)

    def count(self) -> int:
        return len(self.store)

    def peek(self, n_results: int) -> dict[str, Any]:
        items = list(self.store.items())[:n_results]
        return {
            "ids": [chunk_id for chunk_id, _ in items],
            "documents": [value["document"] for _, value in items],
            "metadatas": [value["metadata"] for _, value in items],
        }


def write_jsonl(path: Path, chunks: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(chunk, ensure_ascii=False) for chunk in chunks) + "\n",
        encoding="utf-8",
    )


def test_load_chunks_reads_valid_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "chunks.jsonl"
    write_jsonl(path, [make_chunk(1), make_chunk(2)])

    chunks = load_chunks(path)

    assert [chunk["id"] for chunk in chunks] == ["chunk0001", "chunk0002"]


def test_load_chunks_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(EmbeddingError, match="Chunks file not found"):
        load_chunks(tmp_path / "missing.jsonl")


def test_validate_rejects_missing_field() -> None:
    chunk = make_chunk(1)
    chunk["text"] = ""

    with pytest.raises(EmbeddingError, match="missing 'text'"):
        validate_chunks([chunk])


def test_validate_rejects_non_scalar_metadata() -> None:
    chunk = make_chunk(1)
    chunk["metadata"]["tags"] = ["a", "b"]

    with pytest.raises(EmbeddingError, match="scalar"):
        validate_chunks([chunk])


def test_validate_rejects_duplicate_ids() -> None:
    chunk = make_chunk(1)

    with pytest.raises(EmbeddingError, match="duplicate chunk id"):
        validate_chunks([chunk, dict(chunk)])


def test_validate_rejects_headerless_text() -> None:
    chunk = make_chunk(1)
    chunk["text"] = "just a paragraph"

    with pytest.raises(EmbeddingError, match="context header"):
        validate_chunks([chunk])


def test_encode_texts_passes_model_contract() -> None:
    model = FakeModel()
    vectors = encode_texts(model, ["a", "b", "c"], batch_size=2)

    assert len(vectors) == 3
    assert model.calls == [
        {
            "texts": ["a", "b", "c"],
            "kwargs": {
                "batch_size": 2,
                "normalize_embeddings": True,
                "convert_to_numpy": True,
                "show_progress_bar": False,
            },
        }
    ]


def test_encode_texts_empty_skips_model() -> None:
    model = FakeModel()

    assert encode_texts(model, []) == []
    assert model.calls == []


def test_upsert_chunks_batches_and_maps_fields() -> None:
    model = FakeModel()
    chunks = [make_chunk(index) for index in range(1, 6)]
    vectors = encode_texts(model, [chunk["text"] for chunk in chunks])
    collection = FakeCollection()

    batches = upsert_chunks(collection, chunks, vectors, batch_size=2)

    assert batches == 3
    assert [len(call["ids"]) for call in collection.upsert_calls] == [2, 2, 1]
    assert [
        chunk_id for call in collection.upsert_calls for chunk_id in call["ids"]
    ] == [chunk["id"] for chunk in chunks]
    assert [
        document for call in collection.upsert_calls for document in call["documents"]
    ] == [chunk["text"] for chunk in chunks]
    assert all(
        len(embedding) == DIM
        for call in collection.upsert_calls
        for embedding in call["embeddings"]
    )


def test_upsert_chunks_rejects_length_mismatch() -> None:
    with pytest.raises(EmbeddingError, match="embeddings"):
        upsert_chunks(FakeCollection(), [make_chunk(1)], [])


def test_embed_corpus_writes_manifest_and_reconciles(tmp_path: Path) -> None:
    chunks = [make_chunk(index) for index in range(1, 4)]
    collection = FakeCollection(
        seed={
            "stale-row": {"document": "old", "embedding": [], "metadata": {}},
            "chunk0001": {"document": "old", "embedding": [], "metadata": {}},
        }
    )
    manifest_path = tmp_path / "manifest.json"

    stats = embed_corpus(
        chunks,
        model=FakeModel(),
        collection=collection,
        manifest_path=manifest_path,
        model_name="fake-model",
    )

    assert stats.chunk_count == 3
    assert stats.collection_count == 3
    assert stats.dimension == DIM
    assert stats.stale_ids_removed == 1
    assert collection.count() == 3
    assert collection.delete_calls == [["stale-row"]]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["embedding"]["model"] == "fake-model"
    assert manifest["embedding"]["dimension"] == DIM
    assert manifest["embedding"]["chunk_count"] == 3
    assert manifest["embedding"]["collection_count"] == 3


def test_embed_corpus_raises_when_count_mismatch(tmp_path: Path) -> None:
    class WrongCountCollection(FakeCollection):
        def count(self) -> int:
            return 999

    with pytest.raises(EmbeddingError, match="Chroma holds"):
        embed_corpus(
            [make_chunk(1)],
            model=FakeModel(),
            collection=WrongCountCollection(),
            manifest_path=tmp_path / "manifest.json",
            model_name="fake-model",
        )


@pytest.mark.integration
def test_embed_corpus_roundtrip_with_real_chroma(tmp_path: Path) -> None:
    chromadb = pytest.importorskip("chromadb")
    client = chromadb.PersistentClient(path=str(tmp_path / "chroma"))
    collection = client.get_or_create_collection(
        name="test_collection", metadata={"hnsw:space": "cosine"}
    )
    chunks = [make_chunk(1), make_chunk(2)]

    first = embed_corpus(
        chunks,
        model=FakeModel(),
        collection=collection,
        manifest_path=tmp_path / "manifest.json",
        model_name="fake-model",
    )
    second = embed_corpus(
        chunks,
        model=FakeModel(),
        collection=collection,
        manifest_path=tmp_path / "manifest.json",
        model_name="fake-model",
    )

    assert first.collection_count == second.collection_count == 2
    assert second.stale_ids_removed == 0
    assert collection.count() == 2
    peek = collection.peek(1)
    assert peek["documents"][0].startswith("Scheme: ")
    assert peek["metadatas"][0]["source_url"] == ALLOWED_URLS["hdfc-elss"]


@pytest.mark.slow
def test_real_model_is_384_dims_and_normalises() -> None:
    pytest.importorskip("sentence_transformers")
    from app.pipeline.embedder import clear_model_cache, encode_texts, get_model

    clear_model_cache()
    model = get_model()

    assert model.get_sentence_embedding_dimension() == EMBEDDING_DIM

    vector = encode_texts(model, ["ELSS lock in"])[0]
    vector = vector.tolist() if hasattr(vector, "tolist") else list(vector)
    assert len(vector) == EMBEDDING_DIM

    norm = math.sqrt(sum(value * value for value in vector))
    assert norm == pytest.approx(1.0, abs=1e-4)
