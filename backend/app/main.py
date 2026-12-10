"""FastAPI application entry point.

Wires CORS, logging with PII redaction, and the API router. Run from the
``backend`` directory:

    uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import router
from .config import CORS_ORIGINS

# ---------------------------------------------------------------------------
# PII redaction for logs (PRD constraint C2)
# ---------------------------------------------------------------------------

_PII_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[REDACTED_PAN]"),
    (re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b"), "[REDACTED_AADHAAR]"),
    (re.compile(r"\b(?:\+91[\s-]?)?[6-9]\d{9}\b"), "[REDACTED_PHONE]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[REDACTED_EMAIL]"),
)


def _redact(value: str) -> str:
    for pattern, replacement in _PII_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


class PIIRedactionFilter(logging.Filter):
    """Strip identifiers from log messages before they reach a handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    key: _redact(str(value)) if isinstance(value, str) else value
                    for key, value in record.args.items()
                }
            else:
                record.args = tuple(
                    _redact(str(value)) if isinstance(value, str) else value
                    for value in record.args
                )
        return True


def _configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(PIIRedactionFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s | %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        root.addHandler(handler)


_configure_logging()

_lifespan_logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    """Warm the embedding model + Chroma so the first chat request is fast.

    Best-effort: a missing vector store must not stop the API from booting.
    """
    try:
        from .pipeline.embedder import get_collection, get_model  # noqa: PLC0415

        await asyncio.to_thread(get_model)
        await asyncio.to_thread(get_collection)
        _lifespan_logger.info("Retrieval warm-up complete")
    except Exception:  # pragma: no cover - depends on local artifacts
        _lifespan_logger.warning("Retrieval warm-up skipped; vector store not ready")
    yield


app = FastAPI(
    title="Groww Mutual Fund FAQ Assistant",
    description="Facts-only, source-cited answers about HDFC mutual fund schemes.",
    version="0.1.0",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)

app.include_router(router)


@app.get("/", tags=["meta"])
def root() -> dict[str, Any]:
    return {
        "service": "groww-mf-faq",
        "status": "ok",
        "docs": "/docs",
        "note": "Facts-only. No investment advice.",
    }
