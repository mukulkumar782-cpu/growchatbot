"""Chroma-free retrieval for the deployed API.

ChromaDB needs a writable, persistent directory, which a Vercel Function does
not have. The corpus is only 44 chunks, so the index ships as a precomputed
matrix (``deploy/data/index.npz``) and this module answers the same
``collection.query`` call that ``app.pipeline.retriever`` makes.

Distances are cosine distances over L2-normalised vectors - ``1 - dot`` - which
is exactly Chroma's ``hnsw:space="cosine"`` metric. ``where`` filters are applied
before ranking, matching ``{"scheme_name": ...}`` semantics.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Sequence

import numpy as np

_DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_INDEX_PATH = _DATA_DIR / "index.npz"


class LocalCollection:
    """The subset of the Chroma collection API used by ``retrieve``."""

    def __init__(self, path: Path = DEFAULT_INDEX_PATH) -> None:
        archive = np.load(path, allow_pickle=False)
        self.ids = [str(value) for value in archive["ids"]]
        self.embeddings = np.asarray(archive["embeddings"], dtype=np.float32)
        self.documents = [str(value) for value in archive["documents"]]
        self.metadatas = json.loads(str(archive["metadatas"]))

        if len(self.ids) != len(self.embeddings):
            raise ValueError("index.npz: ids/embeddings length mismatch")
        if len(self.ids) != len(self.documents) or len(self.ids) != len(
            self.metadatas
        ):
            raise ValueError("index.npz: ids/documents/metadatas length mismatch")
        if self.embeddings.ndim != 2 or self.embeddings.shape[1] != 384:
            raise ValueError(
                f"index.npz: expected 384-dim vectors, got {self.embeddings.shape}"
            )

    def count(self) -> int:
        return int(self.embeddings.shape[0])

    def query(
        self,
        *,
        query_embeddings: Sequence[Sequence[float]],
        n_results: int = 10,
        include: Sequence[str] | None = None,  # noqa: ARG002 - Chroma parity
        where: dict[str, Any] | None = None,
    ) -> dict[str, list[list[Any]]]:
        empty: dict[str, list[list[Any]]] = {
            "ids": [[]],
            "documents": [[]],
            "metadatas": [[]],
            "distances": [[]],
        }
        if not self.count():
            return empty

        vector = np.asarray(query_embeddings[0], dtype=np.float32)
        distances = 1.0 - self.embeddings @ vector
        positions = np.arange(self.count())

        if where:
            keep = np.ones(self.count(), dtype=bool)
            for key, value in where.items():
                keep &= np.array(
                    [str(metadata.get(key, "")) == str(value) for metadata in self.metadatas]
                )
            positions = positions[keep]
            distances = distances[keep]
            if not positions.size:
                return empty

        ranking = np.argsort(distances, kind="stable")[: int(n_results)]
        selected = positions[ranking]

        return {
            "ids": [[self.ids[int(index)] for index in selected]],
            "documents": [[self.documents[int(index)] for index in selected]],
            "metadatas": [[dict(self.metadatas[int(index)]) for index in selected]],
            "distances": [[float(distances[int(index)]) for index in ranking]],
        }


_lock = threading.Lock()
_collection: LocalCollection | None = None


def get_store() -> LocalCollection:
    """Load the precomputed index once per warm function instance."""
    global _collection
    if _collection is None:
        with _lock:
            if _collection is None:
                _collection = LocalCollection()
    return _collection
