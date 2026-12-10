"""Stage 1 CLI — load the five approved pages into artifacts/raw/.

Run from the ``backend`` directory:

    python scripts/01_load.py
    python scripts/01_load.py --slug hdfc-elss
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

# Make ``app`` importable when running ``python scripts/01_load.py``.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import CORPUS, RAW_DIR  # noqa: E402
from app.pipeline.loader import load_page, write_manifest  # noqa: E402

CORE_FIELDS = ("slug", "url", "scheme_name", "page_type", "fetched_at", "blocks")
KEY_FACT_MARKERS = {
    "expense ratio": "expense-ratio",
    "exit load": "exit-load",
    "min. for sip": "minimum-sip",
    "risk": "riskometer",
    "benchmark": "benchmark",
    "lock-in": "lock-in",
    "capital gain": "statement",
}

logger = logging.getLogger("load")


def _page_text(page: dict) -> str:
    parts: list[str] = []
    for block in page["blocks"]:
        if block["type"] == "heading":
            parts.append(block["text"])
        elif block["type"] == "paragraph":
            parts.append(block["text"])
        elif block["type"] == "table":
            parts.extend(" | ".join(row) for row in block["rows"])
    return "\n".join(parts).lower()


def validate_pages(pages: list[dict]) -> list[str]:
    """Return a list of validation errors for the loaded pages."""
    errors: list[str] = []

    for page in pages:
        for field in CORE_FIELDS:
            if not page.get(field):
                errors.append(f"{page.get('slug', '?')}: missing field {field!r}")

    elss = next((page for page in pages if page["slug"] == "hdfc-elss"), None)
    if elss is None:
        errors.append("hdfc-elss page was not loaded")
    elif "lock-in" not in _page_text(elss):
        errors.append("hdfc-elss: no block mentions lock-in")

    for page in pages:
        if page["page_type"] != "scheme":
            continue
        text = _page_text(page)
        missing = [
            label
            for marker, label in KEY_FACT_MARKERS.items()
            if marker not in text
        ]
        if missing:
            logger.warning(
                "%s: fact markers not found (may be absent on the page): %s",
                page["slug"],
                ", ".join(missing),
            )

    return errors


def rebuild_manifest_from_disk() -> None:
    """Manifest reflects every raw page currently on disk."""
    pages: list[dict] = []
    for entry in CORPUS:
        path = RAW_DIR / f"{entry['slug']}.json"
        if path.exists():
            pages.append(json.loads(path.read_text(encoding="utf-8")))
    if pages:
        write_manifest(pages)
        logger.info("Manifest updated with %d page(s)", len(pages))


def main() -> int:
    parser = argparse.ArgumentParser(description="Load the approved corpus pages")
    parser.add_argument(
        "--slug",
        choices=[entry["slug"] for entry in CORPUS],
        help="Load a single page instead of the whole corpus",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s | %(message)s",
    )

    entries = (
        [entry for entry in CORPUS if entry["slug"] == args.slug]
        if args.slug
        else CORPUS
    )

    loaded: list[dict] = []
    failures: list[tuple[str, Exception]] = []

    for entry in entries:
        try:
            page = load_page(entry)
            loaded.append(page)
            print(
                f"OK   {entry['slug']:<20} "
                f"{len(page['blocks']):>4} blocks  "
                f"{page['fetched_with']:<10} {entry['url']}"
            )
        except Exception as exc:
            failures.append((entry["slug"], exc))
            logger.error("FAIL %s: %s", entry["slug"], exc)
            logger.debug("Traceback for %s", entry["slug"], exc_info=True)

    rebuild_manifest_from_disk()

    errors = validate_pages(loaded) if not args.slug else []
    for error in errors:
        logger.error("VALIDATION %s", error)

    total_blocks = sum(len(page["blocks"]) for page in loaded)
    print(
        f"\nLoaded {len(loaded)}/{len(entries)} page(s), "
        f"{total_blocks} total blocks."
    )

    if failures or errors:
        print(f"FAILED: {len(failures)} fetch error(s), {len(errors)} validation error(s)")
        return 1
    print("Gate 1 checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
