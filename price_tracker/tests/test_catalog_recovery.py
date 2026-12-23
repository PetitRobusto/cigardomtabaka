import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from django.utils import timezone

from cigars.models import Cigar
from price_tracker.models import PriceSource
from price_tracker.offers import match_offer, mismatched_offer
from price_tracker.pricing import is_stale
from price_tracker.scraper import ScrapedItem
from price_tracker.scrapers.hyhpuro import HYHPUROScraper, _collection, _page, _product
from price_tracker.scrapers.lcdh_nyon import _open_catalog


HTML = '''<script>window.C_SETTINGS={currency_code:"USD", "market_currency":"USD"}</script>
<spz-list id="search-list" initial-total="2" src="/api/collections/a-b/cps"></spz-list>'''


def product():
    return dict(id='a', title='Cohiba Wide Short 60s 高希霸 60支/盒', url='/products/short',
                available=True, inventory_tracking=True, inventory_policy='deny', published=True,
                inventory_quantity=815, price='154', compare_at_price='199', variants_count=1,
                price_varies=False, variants=[dict(id='v', price='154', available=True, inventory_quantity=815)])


def test_hyh_public_collection_and_product():
    assert _collection(HTML) == ('https://www.hyhcigar.com/api/collections/a-b/cps', 2)
    for broken in (HTML.replace('USD', 'EUR'), HTML.replace('/api/', '//example.org/api/'), '<html/>'):
        with pytest.raises(ValueError):
            _collection(broken)
    row = product()
    item = _product(row)
    assert (item.price, item.original_price, item.currency, item.in_stock, item.box_size) == (154, 199, 'USD', True, 60)
    assert item.raw_data['variant_id'] == 'v'
    row.update(available=False, inventory_quantity=0)
    row['variants'][0].update(available=False, inventory_quantity=0)
    assert _product(row).in_stock is False


@pytest.mark.parametrize('change', [
    dict(available='false'), dict(inventory_quantity=0), dict(price='NaN'),
    dict(price='199'), dict(published=False), dict(url='//example.org/products/a'),
])
def test_hyh_conflicting_evidence_is_rejected(change):
    with pytest.raises(ValueError):
        _product({**product(), **change})


@pytest.mark.parametrize('change', [
    dict(variants_count=2), dict(price_varies=True), dict(title='Cohiba Wide Short 60s 破损样盒'),
    dict(url='/products/short-预售'), dict(title='Cohiba Wide Short 60s 品鉴包'),
])
def test_hyh_excludes_ambiguous_packages(change):
    assert _product({**product(), **change}) is None


def test_hyh_explicit_pagination_and_identity():
    data = dict(products=[product(), product()], page=1, count=2, limit=100, has_more=0)
    assert len(_page(data, 0, 2)) == 2
    for change in (dict(page=2), dict(count=3), dict(has_more=1), dict(products=[product()])):
        with pytest.raises(ValueError):
            _page({**data, **change}, 0, 2)
    with patch('curl_cffi.requests.AsyncSession') as client:
        session = client.return_value.__aenter__.return_value
        session.get = AsyncMock(side_effect=[Mock(text=HTML), Mock(**{'json.return_value': {'data': data}})])
        scraper = HYHPUROScraper(None)
        with pytest.raises(ValueError, match='duplicate'):
            asyncio.run(scraper.scrape_catalog())
        assert not scraper.catalog_complete


@pytest.mark.django_db
@pytest.mark.parametrize('brand,name,model,status', [
    ('Montecristo', 'Montecristo Elba Limited Edition 2025 5s', 'Elba', 'Special Releases'),
    ('Montecristo', 'MONTECRISTO Carmen 250 Aniversario Real Fábrica de Tabacos de Sevilla 10s',
     'Carmen', 'Special Releases'),
    ('Cohiba', 'Cohiba Wide Short Humidor Limited Edition 2024 50s', 'Wide Short Humidor 2024LE', 'Current'),
])
def test_known_editions_do_not_fall_back_to_bad_history(brand, name, model, status):
    source = PriceSource(slug='hyhpuro')
    item = ScrapedItem(name, raw_data={'brand': brand})
    assert match_offer(source, item, None, None) is None
    cigar = Cigar.objects.create(brand=brand, english_name=model, status=status)
    assert match_offer(source, item, None, None) == cigar
    snap = SimpleNamespace(source=source, raw_data={'_match_name': name}, cigar=cigar)
    assert not mismatched_offer(snap)
    cigar.english_name = 'Club Limited Edition'
    assert mismatched_offer(snap)


@pytest.mark.parametrize('slug,hours', [('lcdh_nyon', 12), ('coh_china', 2), ('hyhpuro', 2)])
def test_schedule_overrides_legacy_source_interval(slug, hours):
    now = timezone.now()
    snap = SimpleNamespace(source=PriceSource(slug=slug, scrape_interval_hours=24), url='', raw_data={},
                           scraped_at=now - timedelta(hours=hours))
    assert not is_stale(snap, now)
    assert is_stale(snap, now + timedelta(seconds=1))


@pytest.mark.parametrize('recovers', [True, False])
def test_nyon_observes_final_navigation_and_detaches_listener(recovers):
    page = Mock()
    page.wait_for_timeout = AsyncMock()
    page.title = AsyncMock(return_value='Just a moment...')
    page.locator.return_value.inner_text = AsyncMock(return_value='')

    async def navigate(*args, **kwargs):
        observe = page.on.call_args.args[1]
        observe(Mock(frame=page.main_frame, status=403))
        if recovers:
            observe(Mock(frame=page.main_frame, status=200))
            page.title.return_value = 'LCDH Nyon'

    page.goto = navigate
    if recovers:
        asyncio.run(_open_catalog(page))
    else:
        with pytest.raises(RuntimeError, match='Nyon blocked .*403'):
            asyncio.run(_open_catalog(page))
    page.remove_listener.assert_called_once_with(*page.on.call_args.args)


@pytest.mark.parametrize('title,expected', [
    ('MONTECRISTOS No.4 15s 蒙特 四号纸盒 3支×5盒 15支/盒', 15),
    ('GUANTANAMERA PURITOS 5s 普列图 5支×10盒 50支／盒', None),
    ('GUANTANAMERA CORONAS 5s 金筒 5支/盒X15盒', None),
    ('MONTECRISTOS SHORT SNAKE ED 2025 66s 蒙特 66支/盒', None),
])
def test_conflicting_pack_totals_and_unconfirmed_editions(title, expected):
    item = _product({**product(), 'title': title})
    assert (item.box_size if item else None) == expected
