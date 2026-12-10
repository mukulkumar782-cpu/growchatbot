"""Unit tests for Stage 1 — Loading. No network access required."""

from __future__ import annotations

import pytest

from app.config import ALLOWED_URLS
from app.pipeline import loader as loader_module
from app.pipeline.loader import (
    FetchedPage,
    UrlNotAllowedError,
    assert_allowed,
    build_manifest,
    extract_blocks,
    parse_page,
)

FIXTURE_HTML = """
<!doctype html>
<html>
  <head>
    <title>Test Fund Direct Growth - Groww</title>
    <script>window.__DATA__ = {"secret": "not content"};</script>
    <style>.x { color: red; }</style>
  </head>
  <body>
    <div class="pw14ContentWrapper">
      <header>
        <h1>Test Fund Direct Growth</h1>
        <div>ELSS • 3Y Lock-in</div>
      </header>

      <div class="fundDetails_gap4"><div>Expense ratio</div><div>1.18%</div></div>
      <div class="fundDetails_gap4"><div>Min. for SIP</div><div>₹500</div></div>
      <div class="fundDetails_gap4"><div>Fund size (AUM)</div><div>₹1,000 Cr</div></div>
      <div class="fundDetails_gap4"><div>NAV: 04 Dec '26</div><div>₹1,590.96</div></div>
      <div>+12.55 %</div>
      <div>3Y annualised</div>
      <div>+0.42 % 1D</div>

      <h2>Holdings ( 2 )</h2>
      <div>ICICI Bank Ltd</div>
      <div>9.48%</div>

      <h3>Minimum investments</h3>
      <div>Min. for 1st investment</div>
      <div>₹500</div>
      <div>Min. for 2nd investment</div>
      <div>₹500</div>

      <h3>Returns and rankings</h3>
      <div>Fund returns</div>
      <div>+12.6%</div>

      <h3>Exit load, stamp duty and tax</h3>
      <h4>Exit load</h4>
      <div>Nil</div>

      <table>
        <tr><th>Fund benchmark</th><td>NIFTY 500 Total Return Index</td></tr>
      </table>

      <div class="rodal">
        <h5>Expense ratio</h5>
        <p>Definition from a hidden modal that must be removed.</p>
      </div>
    </div>
  </body>
</html>
"""


def _paragraph_texts(blocks: list[dict]) -> list[str]:
    return [block["text"] for block in blocks if block["type"] == "paragraph"]


def test_assert_allowed_accepts_approved_url() -> None:
    assert_allowed(ALLOWED_URLS["hdfc-elss"])


def test_assert_allowed_rejects_foreign_url() -> None:
    with pytest.raises(UrlNotAllowedError):
        assert_allowed("https://groww.in/mutual-funds/some-other-fund")
    with pytest.raises(UrlNotAllowedError):
        assert_allowed("https://example.com/")


def test_extract_blocks_merges_labels_and_drops_noise() -> None:
    blocks, _ = extract_blocks(FIXTURE_HTML)
    texts = _paragraph_texts(blocks)

    assert "Expense ratio: 1.18%" in texts
    assert "Min. for SIP: ₹500" in texts
    assert "Fund size (AUM): ₹1,000 Cr" in texts
    assert "NAV: 04 Dec '26 ₹1,590.96" in texts
    assert "Nil" in texts

    # Standalone performance snippets are dropped (PRD: no performance claims).
    assert "+12.55 %" not in texts
    assert "3Y annualised" not in texts
    assert "+0.42 % 1D" not in texts
    assert "Min. for 1st investment: ₹500" in texts
    assert "Min. for 2nd investment: ₹500" in texts

    joined = "\n".join(texts)
    assert "ICICI Bank Ltd" not in joined  # holdings skipped
    assert "Fund returns" not in joined  # returns skipped
    assert "Definition from a hidden modal" not in joined  # modal removed
    assert "secret" not in joined  # script removed

    headings = [b for b in blocks if b["type"] == "heading"]
    heading_texts = [b["text"] for b in headings]
    assert "Minimum investments" in heading_texts
    assert "Exit load" in heading_texts
    assert "Holdings ( 2 )" not in heading_texts
    assert "Returns and rankings" not in heading_texts

    tables = [b for b in blocks if b["type"] == "table"]
    assert tables
    assert ["Fund benchmark", "NIFTY 500 Total Return Index"] == tables[0]["rows"][0]


def test_fetch_page_falls_back_to_playwright(monkeypatch: pytest.MonkeyPatch) -> None:
    url = ALLOWED_URLS["hdfc-elss"]

    def fail_static(_: str) -> FetchedPage:
        raise RuntimeError("403 from static fetch")

    def fake_playwright(target: str) -> FetchedPage:
        return FetchedPage(
            url=target, html=FIXTURE_HTML, http_status=200, method="playwright"
        )

    monkeypatch.setattr(loader_module, "fetch_with_httpx", fail_static)
    monkeypatch.setattr(loader_module, "fetch_with_playwright", fake_playwright)

    page = loader_module.fetch_page(url)

    assert page.method == "playwright"
    assert page.html == FIXTURE_HTML


def test_fetch_page_falls_back_when_static_is_thin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = ALLOWED_URLS["hdfc-elss"]

    monkeypatch.setattr(
        loader_module,
        "fetch_with_httpx",
        lambda target: FetchedPage(
            url=target, html="<html><body></body></html>", http_status=200, method="httpx"
        ),
    )
    monkeypatch.setattr(
        loader_module,
        "fetch_with_playwright",
        lambda target: FetchedPage(
            url=target, html=FIXTURE_HTML, http_status=200, method="playwright"
        ),
    )

    page = loader_module.fetch_page(url)

    assert page.method == "playwright"


def test_parse_page_contract() -> None:
    entry = {
        "slug": "hdfc-test",
        "url": ALLOWED_URLS["hdfc-elss"],
        "scheme_name": "Test Fund Direct Growth",
        "page_type": "scheme",
        "title": "Test Fund Direct Growth",
    }
    fetched = FetchedPage(
        url=entry["url"], html=FIXTURE_HTML, http_status=200, method="httpx"
    )

    page = parse_page(entry, fetched)

    assert page["slug"] == "hdfc-test"
    assert page["scheme_name"] == "Test Fund Direct Growth"
    assert page["page_type"] == "scheme"
    assert page["http_status"] == 200
    assert page["fetched_with"] == "httpx"
    assert page["fetched_at"].endswith("Z")
    assert len(page["content_sha256"]) == 64
    assert page["blocks"]

    for heading in page["headings"]:
        block = page["blocks"][heading["block_index"]]
        assert block["type"] == "heading"
        assert block["text"] == heading["text"]


def test_build_manifest_shape() -> None:
    entry = {
        "slug": "hdfc-test",
        "url": ALLOWED_URLS["hdfc-elss"],
        "scheme_name": "Test Fund Direct Growth",
        "page_type": "scheme",
        "title": "Test Fund Direct Growth",
    }
    page = parse_page(
        entry,
        FetchedPage(
            url=entry["url"], html=FIXTURE_HTML, http_status=200, method="httpx"
        ),
    )

    manifest = build_manifest([page])

    assert manifest["corpus"] == list(ALLOWED_URLS.values())
    assert manifest["pages"][0]["slug"] == "hdfc-test"
    assert manifest["pages"][0]["block_count"] == len(page["blocks"])
