"""Check page ownership without contacting the shop or a live CDP browser."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from price_tracker.scrapers import lcdh_brussels


@pytest.mark.parametrize("case", ["success", "timeout", "cancel", "fetch_error", "parse_error"])
def test_brussels_releases_own_tab(case, monkeypatch):
    scraper = lcdh_brussels.LcdhBrusselsScraper(None)
    monkeypatch.setattr(lcdh_brussels, "CIGAR_COLLECTIONS", ["sample"])
    page = MagicMock()
    page.goto = AsyncMock()
    page.close = AsyncMock()
    page.locator.return_value.first.click = AsyncMock()
    page.wait_for_timeout = AsyncMock()
    page.evaluate = AsyncMock(return_value=[{"handle": "sample"}])
    parse = MagicMock(return_value=["result"])
    monkeypatch.setattr(scraper, "_parse_variants", parse)

    if case == "timeout":
        page.goto.side_effect = TimeoutError
    elif case == "cancel":
        page.evaluate.side_effect = asyncio.CancelledError
    elif case == "fetch_error":
        page.evaluate.side_effect = ValueError
    elif case == "parse_error":
        parse.side_effect = ValueError

    browser = AsyncMock()
    browser.new_page.return_value = page
    with patch("playwright.async_api.async_playwright") as start:
        pw = start.return_value.__aenter__.return_value
        pw.chromium.connect_over_cdp = AsyncMock(return_value=browser)
        if case == "success":
            assert asyncio.run(scraper.scrape_catalog()) == ["result"]
        else:
            error = {"timeout": TimeoutError, "cancel": asyncio.CancelledError,
                     "fetch_error": RuntimeError, "parse_error": ValueError}[case]
            with pytest.raises(error):
                asyncio.run(scraper.scrape_catalog())
    page.close.assert_awaited_once_with()
    browser.close.assert_not_called()
