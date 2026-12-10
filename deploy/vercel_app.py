"""Vercel entrypoint for the HDFC mutual fund FAQ assistant.

Vercel's FastAPI preset loads ``app`` from this module and routes every request
to it, so the HTTP contract is identical to the local server (``app.main:app``).
Two seams are swapped for the serverless environment:

* retrieval reads a precomputed matrix instead of ChromaDB;
* query embedding runs on onnxruntime instead of torch.

The FastAPI app, Pydantic schemas, guardrails, prompts, generator and validator
all come from ``backend/app`` unchanged, so the citation and refusal guarantees
are the same code path that the test suite exercises.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api import routes  # noqa: E402
from app.main import app  # noqa: E402
from app.pipeline.retriever import retrieve as _retrieve  # noqa: E402
from deploy.onnx_embedder import embed_query  # noqa: E402
from deploy.serverless_retrieval import get_store  # noqa: E402

logger = logging.getLogger(__name__)


def _serverless_retrieve(query: str):
    """Reuse the production retriever with the serverless stores injected."""
    return _retrieve(query, collection=get_store(), embedder=embed_query)


def _collection_count() -> int:
    return get_store().count()


# ``_handle_chat`` resolves ``retrieve`` and ``_collection_count`` from this
# module's globals, so these assignments are the only wiring change needed.
routes.retrieve = _serverless_retrieve
routes._collection_count = _collection_count


@asynccontextmanager
async def _lifespan(_: object) -> AsyncIterator[None]:
    """Warm the index and the ONNX session so the first chat is not a cold hit."""
    try:
        await asyncio.to_thread(get_store)
        await asyncio.to_thread(embed_query, "warm up the encoder")
        logger.info("Serverless retrieval warm-up complete")
    except Exception as exc:  # noqa: BLE001 - boot must survive a bad bundle
        logger.warning("Serverless warm-up skipped: %s", type(exc).__name__)
    yield


# Replace the local lifespan (which warms torch + Chroma) with the serverless one.
app.router.lifespan_context = _lifespan

__all__ = ["app"]
