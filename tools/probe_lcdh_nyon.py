"""Read-only Nyon browser check. Never run ingestion or use a personal session."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import sys


def _result(stage, status, code, **details):
    return code, dict(stage=stage, status=status, **details)


def _offers(items):
    from price_tracker.scrapers.lcdh_nyon import BASE_URL

    return {
        (item.url, item.box_size, item.currency, item.price, item.in_stock)
        for item in items
        if item and item.url.startswith(BASE_URL + '/en/boutique/')
        and item.box_size and item.price and item.price > 0
    }


async def probe(browser, *, compare_goto=False):
    from price_tracker.scrapers.lcdh_nyon import (
        BASE_URL, LCDHNyonScraper, _brand_parse_script, _is_blocked_response,
        _open_catalog,
    )

    stage = 'browser'
    context = await browser.new_context(
        viewport={'width': 1920, 'height': 1080}, locale='en-US',
    )
    try:
        page = await context.new_page()
        stage = 'homepage'
        await _open_catalog(page)
        stage = 'cohiba'
        await page.wait_for_timeout(5000)
        scraper = LCDHNyonScraper(None)
        valid = _offers(await scraper._scrape_brand(page, 'Cohiba', 'cohiba'))
        if not valid:
            return _result(stage, 'no_valid_offer', 3)

        if compare_goto:
            stage = 'comparison'
            await page.wait_for_timeout(15000)
            result = await page.goto(
                BASE_URL + '/en/product-category/cigares-cubains/cohiba/',
                wait_until='domcontentloaded', timeout=30000,
            )
            if result is None:
                return _result(stage, 'no_response', 1)
            if _is_blocked_response(dict(status=result.status, title=await page.title(),
                                         bodyHead=(await page.locator('body').inner_text(timeout=5000))[:800])):
                return _result(stage, 'blocked', 2, http=result.status)
            rendered = json.loads(await page.evaluate(_brand_parse_script()))
            valid &= _offers(scraper._parse_product(row, 'Cohiba') for row in rendered)
            if not valid:
                return _result(stage, 'no_matching_offer', 3)
        return _result(stage, 'sample_ok', 0, priced_urls=len({row[0] for row in valid}))
    except RuntimeError as exc:
        if str(exc).startswith('Nyon blocked'):
            match = re.search(r'status=(\d{3})', str(exc))
            return _result(stage, 'blocked', 2, http=int(match[1]) if match else None)
        raise
    except ValueError:
        return _result(stage, 'invalid_offer_or_response', 3)
    finally:
        await context.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare-goto', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.update(DJANGO_SETTINGS_MODULE='cigardomtabaka_backend.settings',
                      DJANGO_DEBUG='True', TELEGRAM_NOTIFICATIONS_ENABLED='false',
                      TELEGRAM_COMMANDS_ENABLED='false', TELEGRAM_BOT_TOKEN='')
    import django
    django.setup()
    from playwright.async_api import async_playwright

    return await run_diagnostic(async_playwright, args.compare_goto)


async def run_diagnostic(async_playwright, compare_goto):
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp('http://127.0.0.1:9222', timeout=8000)
            code, report = await probe(browser, compare_goto=compare_goto)
    except Exception as exc:
        code, report = _result('probe', 'error', 1, reason=type(exc).__name__)
    print(json.dumps(report, ensure_ascii=False))
    return code


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
