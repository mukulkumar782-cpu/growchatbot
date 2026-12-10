"""Stage 1 — Loading.

Fetches the five approved Groww pages, extracts a clean ordered list of
headings, paragraphs and tables, and writes one JSON file per page.

Design notes
------------
* The allow-list is enforced here as well as in ``config``; a URL that is not
  one of the five approved pages can never be fetched.
* ``httpx`` is tried first; if the static HTML is too thin (JS-rendered or
  blocked), the page is re-fetched with headless Chromium via Playwright.
* No links are followed. The final URL after redirects must still be one of
  the approved URLs.
* Sections that would introduce performance claims (returns calculator,
  returns rankings) or noise (holdings table) are excluded from the corpus.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup, Tag

from ..config import ALLOWED_URLS, MANIFEST_PATH, RAW_DIR

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}
REQUEST_TIMEOUT = 40.0
PLAYWRIGHT_TIMEOUT_MS = 60_000
MIN_USEFUL_CHARS = 800

# Markers that tell us the static HTML actually contains scheme facts.
KEY_FACT_MARKERS = (
    "expense ratio",
    "exit load",
    "min. for sip",
    "fund benchmark",
    "nav",
)

NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "button",
    "form",
    "input",
    "select",
    "textarea",
)
NOISE_SELECTORS = (
    ".rodal",
    "[role='dialog']",
    "[class*='cookie']",
    "[class*='Cookie']",
)

HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCK_TAGS = HEADING_TAGS | {
    "p",
    "li",
    "table",
    "td",
    "th",
    "dt",
    "dd",
    "div",
    "section",
    "header",
    "article",
}
INLINE_TAGS = {
    "span",
    "a",
    "b",
    "strong",
    "em",
    "i",
    "small",
    "sup",
    "sub",
    "br",
    "time",
}

# Sections excluded from the corpus. "Holdings" only skips the table that sits
# directly under it; the following "Minimum investments" subsection is kept.
SKIP_NEXT_HEADING_SECTIONS = {"holdings"}


def _is_skipped_section(lowered: str) -> bool:
    """Sections that would add performance claims/comparisons or noise."""
    return (
        ("return" in lowered and "calculator" in lowered)
        or lowered.startswith("returns and rankings")
        or lowered.startswith("compare similar funds")
        or lowered.startswith("list of hdfc")
        or lowered.startswith("why invest with groww")
        or "closer look" in lowered
    )

# Labels that are followed by their value in a separate DOM block.
LABEL_TEXTS = {
    "nav",
    "expense ratio",
    "min. for sip",
    "min. for 1st investment",
    "min. for 2nd investment",
    "fund size (aum)",
    "rating",
    "fund benchmark",
    "minimum sip",
    "minimum investment",
    "exit load",
    "aum",
    "no of schemes",
    "no. of schemes",
    "amc age",
}

# Standalone performance snippets (e.g. "+12.55 %", "3Y annualised",
# "+0.42 % 1D") are dropped: the PRD forbids performance claims.
PERFORMANCE_FRAGMENT = re.compile(
    r"^(?:[+-]?\d+(?:\.\d+)?\s*%\s*(?:1D|1W|1M|3M|6M|1Y|3Y|5Y|10Y)?"
    r"|(?:1D|1W|1M|3M|6M|1Y|3Y|5Y|10Y)(?:\s+annualised)?)$",
    re.IGNORECASE,
)


class UrlNotAllowedError(ValueError):
    """Raised when a URL is outside the approved five-page corpus."""


@dataclass(frozen=True)
class FetchedPage:
    url: str
    html: str
    http_status: int
    method: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _normalise(url: str) -> str:
    return url.rstrip("/")


_ALLOWED_NORMALISED = {_normalise(url) for url in ALLOWED_URLS.values()}


def assert_allowed(url: str) -> None:
    """Raise unless ``url`` is one of the five approved corpus pages."""
    if _normalise(url) not in _ALLOWED_NORMALISED:
        raise UrlNotAllowedError(
            f"URL is not in the approved corpus: {url!r}. "
            "Only the five pages listed in config.ALLOWED_URLS may be fetched."
        )


def _assert_allowed_final(final_url: str) -> None:
    """Redirects may change the URL, but the destination must stay in-corpus."""
    assert_allowed(final_url)
    if urlsplit(final_url).scheme not in {"http", "https"}:
        raise UrlNotAllowedError(f"Unexpected redirect scheme: {final_url!r}")


def fetch_with_httpx(url: str) -> FetchedPage:
    assert_allowed(url)
    with httpx.Client(
        follow_redirects=True,
        timeout=REQUEST_TIMEOUT,
        headers=HEADERS,
    ) as client:
        response = client.get(url)
        response.raise_for_status()
        final_url = str(response.url)
        _assert_allowed_final(final_url)
        return FetchedPage(
            url=final_url,
            html=response.text,
            http_status=response.status_code,
            method="httpx",
        )


async def _fetch_with_playwright_async(url: str) -> FetchedPage:
    assert_allowed(url)
    from playwright.async_api import async_playwright  # noqa: PLC0415

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                user_agent=USER_AGENT,
                locale="en-IN",
                viewport={"width": 1440, "height": 1200},
            )
            page = await context.new_page()
            await page.goto(
                url, wait_until="domcontentloaded", timeout=PLAYWRIGHT_TIMEOUT_MS
            )
            try:
                await page.wait_for_load_state("networkidle", timeout=15_000)
            except Exception:  # pragma: no cover - networkidle is best effort
                pass
            await page.wait_for_timeout(1_000)
            final_url = page.url
            html = await page.content()
        finally:
            await browser.close()

    _assert_allowed_final(final_url)
    return FetchedPage(
        url=final_url, html=html, http_status=200, method="playwright"
    )


def fetch_with_playwright(url: str) -> FetchedPage:
    return asyncio.run(_fetch_with_playwright_async(url))


def _usefulness(html: str) -> tuple[int, int]:
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    lowered = text.lower()
    markers = sum(1 for marker in KEY_FACT_MARKERS if marker in lowered)
    return len(text), markers


def fetch_page(url: str) -> FetchedPage:
    """Fetch a page, escalating to Playwright when static HTML is thin."""
    try:
        fetched = fetch_with_httpx(url)
    except Exception as exc:
        logger.warning(
            "Static fetch failed for %s (%s); retrying with Playwright", url, exc
        )
        return fetch_with_playwright(url)

    text_len, markers = _usefulness(fetched.html)

    if text_len >= MIN_USEFUL_CHARS and markers >= 1:
        return fetched

    logger.warning(
        "Static HTML looks incomplete for %s (chars=%d, markers=%d); "
        "retrying with Playwright",
        url,
        text_len,
        markers,
    )
    try:
        rendered = fetch_with_playwright(url)
    except Exception as exc:  # pragma: no cover - depends on browser availability
        logger.error("Playwright fallback failed for %s: %s", url, exc)
        return fetched

    rendered_len, rendered_markers = _usefulness(rendered.html)
    if rendered_len > text_len or rendered_markers > markers:
        return rendered
    return fetched


def _select_container(soup: BeautifulSoup) -> Tag:
    selectors = (
        ".pw14ContentWrapper",
        "[class*='pw14ContentWrapper']",
        "main",
        "article",
        ".layout-main",
    )
    for selector in selectors:
        for element in soup.select(selector):
            if element.get_text(" ", strip=True):
                return element
    return soup.body or soup


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _own_text(element: Tag) -> str:
    """Text directly owned by ``element``, excluding nested block children."""
    parts: list[str] = []
    for child in element.children:
        if isinstance(child, str):
            parts.append(child)
        elif isinstance(child, Tag) and child.name in INLINE_TAGS:
            parts.append(child.get_text(" ", strip=True))
    return _clean_text(" ".join(parts))


def _table_block(table: Tag) -> dict[str, Any] | None:
    rows: list[list[str]] = []
    for row in table.find_all("tr"):
        cells = [
            _clean_text(cell.get_text(" ", strip=True))
            for cell in row.find_all(["td", "th"])
        ]
        cells = [cell for cell in cells if cell]
        if cells:
            rows.append(cells)
    return {"type": "table", "rows": rows} if rows else None


def _merge_label_values(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join patterns like ``Expense ratio`` + ``1.18%`` into one block."""
    merged: list[dict[str, Any]] = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        nxt = blocks[index + 1] if index + 1 < len(blocks) else None
        label = block["text"].lower() if block["type"] == "paragraph" else ""
        if (
            label
            and (label in LABEL_TEXTS or label.startswith("nav"))
            and nxt is not None
            and nxt["type"] == "paragraph"
            and 0 < len(nxt["text"]) <= 60
        ):
            separator = " " if label.startswith("nav") else ": "
            merged.append(
                {
                    "type": "paragraph",
                    "text": f"{block['text']}{separator}{nxt['text']}",
                }
            )
            index += 2
            continue
        merged.append(block)
        index += 1
    return merged


def extract_blocks(html: str) -> tuple[list[dict[str, Any]], BeautifulSoup]:
    """Turn page HTML into an ordered list of heading/paragraph/table blocks."""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()
    for selector in NOISE_SELECTORS:
        for element in soup.select(selector):
            element.decompose()

    container = _select_container(soup)
    blocks: list[dict[str, Any]] = []
    previous_text: str | None = None
    skip_level: int | None = None
    skip_until_next_heading = False

    for element in container.find_all(BLOCK_TAGS):
        if element.name in HEADING_TAGS:
            level = int(element.name[1])
            text = _clean_text(element.get_text(" ", strip=True))
            if not text:
                continue

            if skip_until_next_heading:
                skip_until_next_heading = False
                skip_level = None
            elif skip_level is not None:
                if level <= skip_level:
                    skip_level = None
                else:
                    continue

            lowered = text.lower()
            if _is_skipped_section(lowered):
                skip_level = level
                continue
            if any(
                lowered.startswith(name) for name in SKIP_NEXT_HEADING_SECTIONS
            ):
                skip_until_next_heading = True
                continue

            if text != previous_text:
                blocks.append({"type": "heading", "level": level, "text": text})
            previous_text = text
            continue

        if skip_until_next_heading or skip_level is not None:
            continue

        if element.name in {"td", "th"} and element.find_parent("table"):
            continue

        if element.name == "table":
            table = _table_block(element)
            if table is not None:
                serialised = json.dumps(table, ensure_ascii=False)
                if serialised != previous_text:
                    blocks.append(table)
                    previous_text = serialised
            continue

        text = _own_text(element)
        if not text or len(text) > 2_000 or text == previous_text:
            continue
        blocks.append({"type": "paragraph", "text": text})
        previous_text = text

    merged = _merge_label_values(blocks)
    filtered = [
        block
        for block in merged
        if not (
            block["type"] == "paragraph"
            and PERFORMANCE_FRAGMENT.match(block["text"])
        )
    ]
    return filtered, soup


def parse_page(entry: dict[str, str], fetched: FetchedPage) -> dict[str, Any]:
    """Build the raw JSON contract for one corpus page."""
    blocks, _ = extract_blocks(fetched.html)
    if not blocks:
        raise ValueError(f"No content blocks extracted for {entry['slug']}")

    title_tag = BeautifulSoup(fetched.html, "html.parser").find("title")
    title = _clean_text(title_tag.get_text(" ", strip=True)) if title_tag else ""

    headings = [
        {"level": block["level"], "text": block["text"], "block_index": index}
        for index, block in enumerate(blocks)
        if block["type"] == "heading"
    ]

    return {
        "slug": entry["slug"],
        "url": entry["url"],
        "scheme_name": entry["scheme_name"],
        "page_type": entry["page_type"],
        "title": title or entry["title"],
        "fetched_at": _utc_now(),
        "http_status": fetched.http_status,
        "fetched_with": fetched.method,
        "content_sha256": hashlib.sha256(fetched.html.encode("utf-8")).hexdigest(),
        "blocks": blocks,
        "headings": headings,
    }


def write_raw_page(page: dict[str, Any]) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{page['slug']}.json"
    path.write_text(
        json.dumps(page, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return path


def build_manifest(pages: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "generated_at": _utc_now(),
        "corpus": list(ALLOWED_URLS.values()),
        "pages": [
            {
                "slug": page["slug"],
                "url": page["url"],
                "http_status": page["http_status"],
                "fetched_with": page["fetched_with"],
                "fetched_at": page["fetched_at"],
                "content_sha256": page["content_sha256"],
                "block_count": len(page["blocks"]),
            }
            for page in pages
        ],
    }


def write_manifest(pages: list[dict[str, Any]]) -> Path:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest(pages)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return MANIFEST_PATH


def load_page(entry: dict[str, str]) -> dict[str, Any]:
    """Fetch, parse and persist a single corpus page."""
    fetched = fetch_page(entry["url"])
    page = parse_page(entry, fetched)
    write_raw_page(page)
    return page
