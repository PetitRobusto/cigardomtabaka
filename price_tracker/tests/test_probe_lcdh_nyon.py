"""Local tests for the standalone diagnostic. No browser or external requests."""
import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from price_tracker.scraper import ScrapedItem
from price_tracker.scrapers import lcdh_nyon
from tools.probe_lcdh_nyon import run_diagnostic


@pytest.mark.parametrize('case,code,status', [
    ('blocked_homepage', 2, 'blocked'), ('blocked_brand', 2, 'blocked'),
    ('empty', 3, 'no_valid_offer'), ('valid', 0, 'sample_ok'),
    ('missing_box', 3, 'no_valid_offer'), ('blocked_compare', 2, 'blocked'),
    ('compare_ok', 0, 'sample_ok'), ('compare_price', 3, 'no_matching_offer'),
    ('compare_missing', 3, 'invalid_offer_or_response'),
    ('compare_box', 3, 'no_matching_offer'), ('compare_stock', 3, 'no_matching_offer'),
    ('compare_currency', 3, 'no_matching_offer'),
    ('close_failure', 1, 'error'), ('exit_failure', 1, 'error'),
])
def test_diagnostic(monkeypatch, case, code, status, capsys):
    manager = AsyncMock()
    browser = Mock()
    manager.__aenter__.return_value.chromium.connect_over_cdp.return_value = browser
    context = AsyncMock()
    browser.new_context = AsyncMock(return_value=context)
    page = context.new_page.return_value
    page.goto.return_value.status = 403
    page.title.return_value = 'Just a moment...'
    page.locator = Mock(return_value=AsyncMock())
    page.locator.return_value.inner_text.return_value = 'private page contents'

    blocked = RuntimeError('Nyon blocked (status=403, title=private page contents)')
    visit = AsyncMock(side_effect=blocked if case == 'blocked_homepage' else None)
    item = ScrapedItem('Cohiba Robustos', price=599, currency='CHF',
                       url=lcdh_nyon.BASE_URL + '/en/boutique/robustos/',
                       box_size=None if case == 'missing_box' else 25)
    brand = AsyncMock(side_effect=blocked if case == 'blocked_brand' else None,
                      return_value=[] if case == 'empty' else [item])
    monkeypatch.setattr(lcdh_nyon, '_open_catalog', visit)
    monkeypatch.setattr(lcdh_nyon.LCDHNyonScraper, '_scrape_brand', brand)
    if case.startswith('compare_'):
        page.goto.return_value.status = 200
        page.title.return_value = 'Cohiba'
        row = dict(title='Cohiba Robustos (25)', url=item.url, price='CHF 599', inStock=True)
        row.update({
            'compare_price': dict(price='CHF 600'), 'compare_missing': dict(price=''),
            'compare_box': dict(title='Cohiba Robustos'), 'compare_stock': dict(inStock=False),
            'compare_currency': dict(price='EUR 599'),
        }.get(case, {}))
        page.evaluate.return_value = json.dumps([row])
    if case == 'close_failure':
        context.close.side_effect = RuntimeError('private page contents')
    if case == 'exit_failure':
        manager.__aexit__.side_effect = RuntimeError('private page contents')
    assert asyncio.run(run_diagnostic(lambda: manager, 'compare' in case)) == code
    output = capsys.readouterr().out
    assert json.loads(output)['status'] == status
    assert 'private page contents' not in output
    if case == 'blocked_homepage':
        brand.assert_not_called()
    context.close.assert_awaited_once()
    browser.close.assert_not_called()


@pytest.mark.django_db
def test_blocked_scrape_keeps_previous_observation(monkeypatch):
    from django.utils import timezone
    from price_tracker.scraper import run_scrape_sync
    from price_tracker.models import PriceSource
    from cigars.models import Cigar

    source = PriceSource.objects.create(name='Nyon', slug='lcdh_nyon', active=True,
                                        scraper_class='lcdh_nyon', last_scraped=timezone.now())
    cigar = Cigar.objects.create(brand='Cohiba', english_name='Robustos')
    source.snapshots.create(cigar=cigar, price=599, currency='CHF', box_size=25, in_stock=True)
    before = (source.last_scraped, list(source.snapshots.values()))
    monkeypatch.setattr(lcdh_nyon.LCDHNyonScraper, 'scrape_catalog',
                        AsyncMock(side_effect=RuntimeError('Nyon blocked (status=403)')))
    result = run_scrape_sync(source.slug)
    assert 'Nyon blocked' in result['error'] and not result.get('snapshot_ids')
    source.refresh_from_db()
    assert (source.last_scraped, list(source.snapshots.values())) == before
