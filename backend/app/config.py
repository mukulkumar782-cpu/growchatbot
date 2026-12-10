"""Central configuration for the Groww Mutual Fund FAQ Assistant.

Every tunable and every externally visible constant lives here. The URL
allow-list is the single source of truth for the corpus: no other module may
fetch from the network.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# backend/app/config.py -> backend/
BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent

load_dotenv(BASE_DIR / ".env")

# ---------------------------------------------------------------------------
# Corpus: exactly these five public pages, nothing else.
# ---------------------------------------------------------------------------

ALLOWED_URLS: dict[str, str] = {
    "hdfc-amc-overview": "https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
    "hdfc-large-cap": "https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
    "hdfc-flexi-cap": "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
    "hdfc-elss": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
    "hdfc-mid-cap": "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
}

CORPUS: list[dict[str, str]] = [
    {
        "slug": "hdfc-amc-overview",
        "title": "HDFC Mutual Fund — AMC overview",
        "scheme_name": "HDFC Mutual Fund",
        "page_type": "amc",
        "url": ALLOWED_URLS["hdfc-amc-overview"],
    },
    {
        "slug": "hdfc-large-cap",
        "title": "HDFC Large Cap Fund Direct Growth",
        "scheme_name": "HDFC Large Cap Fund Direct Growth",
        "page_type": "scheme",
        "url": ALLOWED_URLS["hdfc-large-cap"],
    },
    {
        "slug": "hdfc-flexi-cap",
        "title": "HDFC Flexi Cap Direct Plan Growth",
        "scheme_name": "HDFC Flexi Cap Direct Plan Growth",
        "page_type": "scheme",
        "url": ALLOWED_URLS["hdfc-flexi-cap"],
    },
    {
        "slug": "hdfc-elss",
        "title": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "page_type": "scheme",
        "url": ALLOWED_URLS["hdfc-elss"],
    },
    {
        "slug": "hdfc-mid-cap",
        "title": "HDFC Mid Cap Fund Direct Growth",
        "scheme_name": "HDFC Mid Cap Fund Direct Growth",
        "page_type": "scheme",
        "url": ALLOWED_URLS["hdfc-mid-cap"],
    },
]

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def _resolve_path(value: str, default: Path) -> Path:
    """Resolve env-supplied paths relative to the project root, not the CWD."""
    if not value:
        return default
    path = Path(value)
    return path if path.is_absolute() else PROJECT_ROOT / path


ARTIFACTS_DIR = _resolve_path(
    os.getenv("ARTIFACTS_DIR", ""), PROJECT_ROOT / "artifacts"
)
RAW_DIR = ARTIFACTS_DIR / "raw"
CHUNKS_DIR = ARTIFACTS_DIR / "chunks"
CHUNKS_PATH = CHUNKS_DIR / "chunks.jsonl"
MANIFEST_PATH = ARTIFACTS_DIR / "manifest.json"

STORAGE_DIR = _resolve_path(os.getenv("STORAGE_DIR", ""), PROJECT_ROOT / "storage")
CHROMA_PATH = _resolve_path(
    os.getenv("CHROMA_PATH", ""), STORAGE_DIR / "chroma"
)
CHROMA_COLLECTION = os.getenv("CHROMA_COLLECTION", "hdfc_mf_faq")

# ---------------------------------------------------------------------------
# Models & retrieval
# ---------------------------------------------------------------------------

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")
GROQ_TEMPERATURE = float(os.getenv("GROQ_TEMPERATURE", "0.1"))
GROQ_MAX_TOKENS = int(os.getenv("GROQ_MAX_TOKENS", "300"))
GROQ_MAX_ATTEMPTS = int(os.getenv("GROQ_MAX_ATTEMPTS", "2"))
EMBEDDING_MODEL = os.getenv(
    "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
)
EMBEDDING_DIM = 384
EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "64"))

TOP_K = int(os.getenv("TOP_K", "10"))
# Scheme pages have eight distinct sections and the page header carries NAV,
# AUM, expense ratio and rating. A seven-section cap keeps every corpus fact in
# context even when a fact name (NAV) scores worse than the scheme name; see the
# Phase 7 tuning note in Implementation.md.
MAX_SECTIONS = int(os.getenv("MAX_SECTIONS", "7"))
# Two-tier confidence gate. Naming a scheme that exists in the corpus is a
# strong in-scope signal, so explicit-scheme queries get a looser distance
# bound than generic queries (which must clear a stricter bar).
SIM_THRESHOLD = float(os.getenv("SIM_THRESHOLD", "0.45"))
SIM_THRESHOLD_SCHEME = float(os.getenv("SIM_THRESHOLD_SCHEME", "0.75"))
MAX_ANSWER_SENTENCES = int(os.getenv("MAX_ANSWER_SENTENCES", "3"))
EDUCATIONAL_URL = ALLOWED_URLS["hdfc-amc-overview"]
EDUCATIONAL_TITLE = "HDFC Mutual Fund — AMC overview"

# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

CORS_ORIGINS: list[str] = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]

ENABLE_ADMIN_INGEST = os.getenv("ENABLE_ADMIN_INGEST", "false").lower() == "true"

EXAMPLE_QUESTIONS: list[str] = [
    "What is the lock-in period for HDFC ELSS Tax Saver Fund?",
    "What is the expense ratio of HDFC Large Cap Fund?",
    "How do I download my capital gains statement?",
]
