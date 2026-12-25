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
    dict(options=[{'name': '盒数'}]), dict(variants=[{**product()['variants'][0], 'option1': '5盒'}]),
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


def single_box(stock=669):
    row = product()
    row.update(title='GUANTANAMERA  CRISTALES 10s 关塔纳摩 水晶筒塑料装 10支/盒', price='26',
               price_min='26', price_max='26', compare_at_price='43.00',
               inventory_quantity=697 if stock else 0, available=bool(stock))
    variant = row['variants'][0]
    variant.update(title='1盒', option1='1盒', options=[dict(name='盒数', value='1盒')],
                   price='26', compare_at_price='43', inventory_quantity=stock, available=bool(stock))
    row['min_price_variant'] = variant.copy()
    return row


def test_hyh_box_variant_uses_its_own_stock():
    item = _product(single_box())
    assert (item.box_size, item.price, item.original_price, item.in_stock) == (10, 26, 43, True)
    assert item.raw_data['stock'] == 669 and item.raw_data['product_stock'] == 697
    row = single_box(0)
    row.update(title='GUANTANAMERA CORONAS TUBO GOLD EDITION 5s 关塔纳摩 高朗拿 金筒限定版 5支/盒',
               price='24', price_min='24', price_max='24', compare_at_price='24.00')
    for variant in (row['min_price_variant'], row['variants'][0]):
        variant.update(price='24', compare_at_price='24')
    item = _product(row)
    assert (item.box_size, item.price, item.original_price, item.in_stock) == (5, 24, None, False)


@pytest.mark.parametrize('suffix', ['1盒', '5s 10支/盒', '10s 5支/盒', '5s Box of 10 5支/盒',
                                    '5s 10s 5支/盒', '5支/盒X15盒', '5×10支/盒', '10支 5支/盒',
                                    '10.5支／盒', '10s 5 Box Set 10支／盒', '10s 5 packs 10支/盒'])
def test_hyh_box_variant_needs_unambiguous_size(suffix):
    with pytest.raises(ValueError):
        _product({**single_box(), 'title': 'Cohiba ' + suffix})


@pytest.mark.parametrize('change', [dict(title='5盒'), dict(title=''), dict(option1='10盒'), dict(options=[]),
                                    dict(id='another'), dict(inventory_quantity=698), dict(price=True),
                                    dict(inventory_quantity=True), dict(inventory_quantity=-1),
                                    dict(available=False), dict(compare_at_price='44')])
def test_hyh_box_rejects_conflicting_variant(change):
    row = single_box()
    row['variants'][0].update(change)
    with pytest.raises(ValueError):
        _product(row)


def hyh_client(client, rows):
    data = dict(products=rows, page=1, count=2, limit=100, has_more=0)
    session = client.return_value.__aenter__.return_value
    session.get = AsyncMock(side_effect=[Mock(text=HTML), Mock(**{'json.return_value': {'data': data}})])


@pytest.mark.django_db
def test_hyh_quarantines_bad_row_without_lowering_floor():
    from price_tracker.scraper import run_scrape_sync

    source = PriceSource.objects.create(slug='hyhpuro', name='HYH', currency='USD',
                                        config={'minimum_items': 1, '_catalog_size': 2})
    Cigar.objects.create(brand='Cohiba', english_name='Wide Short', status='Current')
    bad = single_box()
    bad.update(id='b', url='/products/b')
    bad['variants'][0].update(id='b', title='5盒')
    with patch('curl_cffi.requests.AsyncSession') as client:
        hyh_client(client, [bad, product()])
        result = run_scrape_sync('hyhpuro')
        assert 'catalog incomplete' in result['error']
        source.refresh_from_db()
        assert source.last_scraped is None
        source.config['_catalog_size'] = 1
        source.save()
        hyh_client(client, [bad, product()])
        result = run_scrape_sync('hyhpuro')
        assert result['matched'] == 1 and result['errors'] == 1
        assert result['error_summary'] == {'rejected_rows': 1}
        assert not result['catalog_complete'] and not result['marked_oos']
        bad['variants'][0].update(id='v')
        hyh_client(client, [bad, product()])
        with pytest.raises(ValueError, match='duplicate HYHPURO variant'):
            asyncio.run(HYHPUROScraper(source).scrape_catalog())


@pytest.mark.django_db
def test_hyh_stock_evidence_refreshes_without_a_new_price():
    from price_tracker.scraper import store_scrape

    source = PriceSource.objects.create(slug='hyhpuro', name='HYH', currency='USD', config={'minimum_items': 1})
    Cigar.objects.create(brand='Guantanamera', english_name='Cristales', status='Current')
    for count in (669, 660):
        result = store_scrape(source, [_product(single_box(count))], observed_at=timezone.now(), run_delisting=False)
        assert result['matched'] == 1
        snap = source.snapshots.get()
        assert snap.raw_data['stock'] == count
    assert result['created'] == 0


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
