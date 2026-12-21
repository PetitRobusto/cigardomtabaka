"""Regression cases from the catalog and push audit. No external I/O."""
import json
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from django.test import RequestFactory
from django.utils import timezone

from cigars.models import Cigar
from price_tracker.ingestion import ingest_items
from price_tracker.match_cache import MatchCache
from price_tracker.models import PriceSource, PriceSnapshot
from price_tracker.offers import match_offer, prepare_offer
from price_tracker.pricing import convert_to_cny, event_time
from price_tracker.push_api import push_bulk
from price_tracker.scraper import BaseScraper, ScrapedItem, run_scrape_sync
from price_tracker.scrapers import get_scraper
from price_tracker.scrapers.coh_china import _parse_text_lines


@pytest.fixture
def source(db, monkeypatch):
    cigar = Cigar.objects.create(brand='Test', english_name='Known Product')
    monkeypatch.setattr(BaseScraper, 'match_cigar', lambda self, item: cigar)
    return PriceSource.objects.create(name='Test', slug='fixture')


def offer(path='a', price=100, stock=True, currency='USD'):
    return ScrapedItem('Known Product', price=price, box_size=10, currency=currency,
                       in_stock=stock, url='https://example.org/' + path)


def test_cigarone_accepts_cuba_url_and_reads_amount_instead_of_percentage():
    html = """
    <div class="product-table"><h2><a href="/cuba/cohiba/ambar">Ambar</a></h2>
    <div class="column">Pack of 3</div><span class="price-discounted">-15%</span>
    <strike>266.00 CHF</strike><strong><span class="price-discounted">226.10 CHF</span></strong>
    <button class="add-to-cart"></button></div>"""
    scraper = get_scraper('cigarone')(None)
    item, = scraper._parse_html(html, 'Cohiba', '')
    assert (item.price, item.original_price, item.currency, item.box_size, item.in_stock) == (
        226.1, 266, 'CHF', 3, True)
    assert not scraper._parse_html(html.replace('/cuba/', 'https://other.example/cuba/'), 'Cohiba', '')


def test_coh_headers_sharing_one_table_do_not_share_prices():
    from price_tracker.scrapers.coh_china import _parse_coh_page
    html = """<table><tbody>
      <tr><td><span class="product_header">Montecristo - No.2</span></td></tr>
      <tr><td>25 Box</td><td>$980</td></tr>
      <tr><td>10 Box</td><td>$412</td></tr>
      <tr><td><span class="product_header">Montecristo - Especial No.2</span></td></tr>
      <tr><td>25 Box</td><td>$850</td></tr>
      <tr><td><span class="product_header">Montecristo - Unpriced</span></td></tr>
    </tbody></table>"""
    missing = []
    assert [i.price for i in _parse_coh_page(html, 'Montecristo', missing)] == [980, 412, 850]
    assert missing == ['Montecristo Unpriced']


def test_coh_fallback_prices_belong_to_their_own_product():
    rows = _parse_text_lines(['Montecristo - No.2', '25 Box', '$980',
                              'Montecristo - Especial No.2', '25 Box', '$850'], 'Montecristo')
    assert [(r.price, r.box_size) for r in rows] == [(980, 25), (850, 25)]


@pytest.mark.parametrize('name,expected', [
    ('Especial No.2', 'Montecristo Especiales No.2'), ('No.2', 'Montecristo No.2'),
    ('Petit Edmundos A/T', 'Petit Edmundo'), ('Petit Tubos', 'Petit Tubos'),
])
def test_coh_known_names_override_wrong_history(db, name, expected):
    src = PriceSource(slug='coh_china')
    cigar = Cigar.objects.create(brand='Montecristo', english_name=expected)
    item = ScrapedItem(name, url='https://example.org/cigars-montecristo',
                       raw_data={'brand': 'Montecristo', 'product': name, 'box_info': '25 Box'})
    assert prepare_offer(src, item)
    assert '#' in item.url
    first = item.url
    assert prepare_offer(src, item) and item.url == first
    assert match_offer(src, item, Mock(), Mock()) == cigar


def test_ambiguous_history_has_no_cache_winner(source):
    item = offer()
    item.raw_data = {'product': 'A'}
    for name in ['one', 'two']:
        cigar = Cigar.objects.create(brand='Test', english_name=name)
        PriceSnapshot.objects.create(cigar=cigar, source=source, url=item.url, raw_data=item.raw_data)
    assert MatchCache.for_source(source).get(item) is None


def test_humidor_and_sampler():
    dl = get_scraper('lcdh_dl')(None)
    item = dl._parse(dict(title='Cohiba Humidor of 88 Cigars', price='9,850',
                          url='/en_US/shop/345-cohiba?page=3', in_stock=False))
    assert prepare_offer(PriceSource(slug='lcdh_dl'), item)
    assert item.url.endswith('/shop/345-cohiba') and item.box_size == 88 and not item.in_stock
    assert not prepare_offer(PriceSource(slug='hyhpuro'), ScrapedItem('多品牌品鉴包'))


@pytest.mark.parametrize('text,amount', [('€ 3.163,50', 3163.5), ('CHF 1’003.10', 1003.1)])
def test_nyon_local_separators(text, amount):
    scraper = get_scraper('lcdh_nyon')(None)
    row = dict(title='Cohiba Ambar (10)', price=text, inStock=True)
    assert scraper._parse_product(row, 'Cohiba').price == amount
    with pytest.raises(ValueError):
        scraper._parse_product({**row, 'price': '$ 123'}, 'Cohiba')


def test_ambiguous_stock_never_creates_an_outage():
    scraper = get_scraper('vipcigars')(None)
    html = '<article><h3>Cohiba Ambar</h3><a href="/p">Box of 10</a><button>Add to cart</button></article>'
    assert not scraper._parse_html(html, 'Cohiba', '')
    assert not scraper.catalog_complete
    scraper = get_scraper('lcdh_brussels')(None)
    assert not scraper._parse_product({'title': 'Example', 'handle': 'test', 'variants': [{'price': '123', 'available': 'false'}]})
    assert not scraper.catalog_complete


def test_reobservation_preserves_event_and_url_scoped_delisting(source):
    at = timezone.now() - timedelta(days=5)
    original = ingest_items(source, [offer(), offer('b')], mode='scrape', observed_at=at)
    refreshed = ingest_items(source, [offer(), offer('b')], mode='scrape')
    assert original.snapshot_ids == refreshed.snapshot_ids
    assert refreshed.created == 0
    snap = source.snapshots.get(url=offer().url)
    assert event_time(snap) == at and snap.scraped_at == refreshed.observed_at
    assert snap.scraped_date == timezone.localdate(at)
    missing = ingest_items(source, [offer()], mode='scrape')
    assert missing.delisted == 1 and len(missing.snapshot_ids) == 2
    assert source.snapshots.get(in_stock=False).url == offer('b').url
    assert ingest_items(source, [offer()], mode='scrape').delisted == 0


def test_bad_rows_do_not_delist_and_currency_transitions_are_retained(source):
    ingest_items(source, [offer(), offer('b')], mode='scrape')
    partial = ingest_items(source, [offer(price=100.01), offer('b', price=None)], mode='scrape')
    assert partial.errors and partial.created == partial.delisted == 0
    updated = ingest_items(source, [offer(currency='EUR')], mode='scrape', run_delisting=False)
    assert updated.created == 1 and updated.delisted == 0
    assert not source.snapshots.filter(in_stock=False).exists()
    assert convert_to_cny(10, 'CNY') == 10
    assert convert_to_cny(10, 'XYZ') is None


def test_empty_and_collapsed_runs_do_not_refresh_or_write(source, monkeypatch):
    rows = []
    class FixtureScraper(BaseScraper):
        async def scrape_catalog(self):
            return rows
    monkeypatch.setattr('price_tracker.scrapers.get_scraper', lambda slug: FixtureScraper)
    assert 'error' in run_scrape_sync(source.slug)
    initial = ingest_items(source, [offer(str(i)) for i in range(5)], mode='scrape')
    rows.extend([offer(price=115)] * 5)
    assert 'error' in run_scrape_sync(source.slug)
    source.refresh_from_db()
    assert source.last_scraped == initial.observed_at
    assert source.snapshots.count() == 5
    assert not source.snapshots.filter(in_stock=False).exists()


def test_push_requires_fresh_explicit_stock_and_never_delists_other_chunks(source, monkeypatch):
    monkeypatch.setenv('PRICE_PUSH_API_KEY', 'unit-test')
    before = ingest_items(source, [offer(), offer('b')], mode='scrape')
    now = timezone.now()

    def post(items, at=now):
        req = RequestFactory().post('/', data=json.dumps(dict(
            source_slug=source.slug, observed_at=at.isoformat(), items=items)),
            content_type='application/json', HTTP_X_API_KEY='unit-test')
        return push_bulk(req)

    row = vars(offer(stock=False))
    assert post([{**row, 'in_stock': 'false'}]).status_code == 400
    assert post([row], now - timedelta(hours=2)).status_code == 400
    assert post([row], before.observed_at - timedelta(seconds=1)).status_code == 409
    assert json.loads(post([row]).content)['created'] == 1
    assert json.loads(post([row]).content)['created'] == 0
    assert not json.loads(post([vars(offer())]).content)['ok']
    assert not json.loads(post([vars(offer('c')), vars(offer('d', price=-5))]).content)['ok']
    assert source.snapshots.count() == 3
    assert source.snapshots.get(in_stock=False).url == row['url']


def test_manifest_excludes_unseen_sources_superseded_and_expired_runs(source, monkeypatch, tmp_path):
    from tools import scrape, push_prices
    for module in (scrape, push_prices):
        monkeypatch.setattr(module, 'STATUS_FILE', str(tmp_path / 'status.json'))
    monkeypatch.setattr(push_prices, 'API_KEY', 'unit-test')
    http = Mock()
    http.return_value.status_code = 200
    monkeypatch.setattr(push_prices.requests, 'post', http)
    http.return_value.json.return_value = dict(ok=True, source=source.slug, received=1, matched=1, created=1, skipped=0, errors=0)

    def save(result):
        scrape._write_scrape_status({source.slug: dict(
            observed_at=result.observed_at.isoformat(), snapshot_ids=list(result.snapshot_ids.values()))})

    with pytest.raises(FileNotFoundError):
        push_prices.push_all()
    scrape._write_scrape_status({})
    with pytest.raises(ValueError):
        push_prices.push_all()
    save(ingest_items(source, [offer()], mode='scrape', observed_at=timezone.now() - timedelta(hours=2)))
    assert 'error' in push_prices.push_all()[source.slug]
    current = ingest_items(source, [offer(stock=False)], mode='scrape')
    assert 'error' in push_prices.push_all()[source.slug]
    assert not http.called
    save(current)
    assert list(push_prices.push_all()) == [source.slug]
    payload = http.call_args.kwargs['json']
    assert len(payload['items']) == 1 and payload['items'][0]['in_stock'] is False
    assert 'price_cny' not in payload['items'][0]
    assert 'error' in push_prices.push_all('lcdh_nyon')['lcdh_nyon']
    http.assert_called_once()


def test_partial_catalog_keeps_baseline_and_delisting_retries_until_ack(source, monkeypatch):
    from tools import push_prices
    ingest_items(source, [offer(), offer('b')], mode='scrape')
    partial = ingest_items(source, [offer()], mode='scrape', run_delisting=False)
    assert not partial.complete and partial.delisted == 0
    first = ingest_items(source, [offer()], mode='scrape')
    assert first.delisted == 1
    retry = ingest_items(source, [offer()], mode='scrape')
    assert retry.repeated_delistings == 1 and retry.snapshot_ids == first.snapshot_ids
    assert event_time(source.snapshots.get(in_stock=False)) == first.observed_at
    http = Mock()
    http.return_value.status_code = 200
    monkeypatch.setattr(push_prices, 'API_KEY', 'unit-test')
    monkeypatch.setattr(push_prices.requests, 'post', http)
    http.return_value.json.return_value = dict(ok=True, source=source.slug, received=2, matched=2, created=1, skipped=1, errors=0)
    response = push_prices.push_source(source.slug, dict(
        success=True, observed_at=retry.observed_at.isoformat(), snapshot_ids=list(retry.snapshot_ids.values())))
    assert response['matched'] == 2
    assert '_pending_delisting' not in source.snapshots.get(in_stock=False).raw_data
    confirmed = ingest_items(source, [offer()], mode='scrape')
    assert len(confirmed.snapshot_ids) == 1
    assert source.snapshots.filter(in_stock=False).count() == 1


def test_hyhpuro_uses_explicit_pagination():
    from bs4 import BeautifulSoup
    scraper = get_scraper('hyhpuro')(None)
    html = """<div id="turn_page"><span class="total_pages">共 26 页</span>
              <font class="page_item_current ">26</font></div>"""
    assert scraper._pagination(BeautifulSoup(html, 'html.parser')) == (26, 26)
    with pytest.raises(ValueError):
        scraper._pagination(BeautifulSoup('<html></html>', 'html.parser'))


def test_brussels_separates_variants_and_suppresses_delisting_on_missing_prices():
    scraper = get_scraper('lcdh_brussels')(None)
    prod = dict(title='Cohiba Ambar /10', handle='ambar', variants=[
        dict(id=1, title='Box of 10', price='210', available=False),
        dict(id=2, title='Box of 25', price='500', available=True),
        dict(id=3, title='Box of 5', price=None, available=True)])
    first, second = scraper._parse_variants(prod)
    assert first.url != second.url
    single, = scraper._parse_variants({**prod, 'variants': prod['variants'][:1]})
    assert single.url == first.url
    assert (first.box_size, first.in_stock, second.box_size, second.in_stock) == (10, False, 25, True)
    assert not scraper.catalog_complete


def test_large_push_batches_send_disjoint_ids_with_same_observation(source, monkeypatch):
    from tools import push_prices
    at = timezone.now()
    source.last_scraped = at
    source.save()
    cigar = Cigar.objects.get(english_name='Known Product')
    PriceSnapshot.objects.bulk_create([
        PriceSnapshot(cigar=cigar, source=source, price=123, currency='USD', box_size=25,
                      url=f'https://example.org/{idx}', in_stock=idx % 2 == 0)
        for idx in range(501)
    ])
    source.snapshots.update(scraped_at=at)
    ids = list(source.snapshots.values_list('pk', flat=True))
    http = Mock()
    http.return_value.status_code = 200
    monkeypatch.setattr(push_prices, 'API_KEY', 'unit-test')
    monkeypatch.setattr(push_prices.requests, 'post', http)
    http.return_value.json.side_effect = [
        dict(ok=True, source=source.slug, received=n, matched=n, created=n, skipped=0, errors=0) for n in [500, 1]
    ]
    result = push_prices.push_source(source.slug, dict(
        success=True, observed_at=at.isoformat(), snapshot_ids=ids))
    assert result['matched'] == 501
    first, second = (call.kwargs['json'] for call in http.call_args_list)
    assert first['observed_at'] == second['observed_at'] == at.isoformat()
    assert len(first['items']) == 500 and len(second['items']) == 1
    rows = first['items'] + second['items']
    assert len(set(r['url'] for r in rows)) == 501
    assert sum(r['in_stock'] for r in rows) == 251


def test_receiving_a_retried_delisting_keeps_original_event_date(source, monkeypatch):
    monkeypatch.setenv('PRICE_PUSH_API_KEY', 'unit-test')
    initial = timezone.now() - timedelta(days=2)
    now = timezone.now()
    item = offer(stock=False)
    item.raw_data.update(delisted=True, delisted_at=initial.isoformat())
    request = RequestFactory().post('/', data=json.dumps(dict(
        source_slug=source.slug, observed_at=now.isoformat(), items=[vars(item)])),
        content_type='application/json', HTTP_X_API_KEY='unit-test')
    assert json.loads(push_bulk(request).content)['ok']
    snap = source.snapshots.get()
    assert snap.scraped_at == now and event_time(snap) == initial


def test_config_failure_invalidates_earlier_manifest(tmp_path, monkeypatch):
    from tools import scrape
    status = tmp_path / 'status.json'
    monkeypatch.setattr(scrape, 'STATUS_FILE', str(status))
    monkeypatch.setattr(scrape, '__file__', str(tmp_path / 'scrape.py'))
    status.write_text('{"earlier": {"success": true}}')
    private = tmp_path / '.price_tracker.env'
    private.write_text('COH_USERNAME=fixture\nOTHER_NAME=unexpected\nCOH_PASSWORD=example')
    private.chmod(0o644)
    with pytest.raises(PermissionError):
        scrape._begin_run()
    assert json.loads(status.read_text()) == {}
    private.chmod(0o600)
    monkeypatch.setenv('COH_USERNAME', 'override')
    monkeypatch.setenv('OTHER_NAME', 'existing')
    monkeypatch.delenv('COH_PASSWORD', raising=False)
    with patch.dict(scrape.os.environ):
        scrape._begin_run()
        assert scrape.os.environ['COH_USERNAME'] == 'override'
        assert scrape.os.environ['COH_PASSWORD'] == 'example'
        assert scrape.os.environ['OTHER_NAME'] == 'existing'


def test_coh_missing_package_disables_delisting():
    from price_tracker.scrapers.coh_china import _parse_coh_page
    missing = []
    items = _parse_coh_page('''<table>
      <tr><td><span class="product_header">Montecristo - No.2</span></td></tr>
      <tr><td>25 Box</td><td>$980</td></tr><tr><td>10 Box</td><td>--</td></tr>
    </table>''', 'Montecristo', missing)
    assert len(items) == 1 and items[0].price == 980
    assert missing == ['Montecristo No.2']


@pytest.mark.parametrize('amount', ['1’234.00', "1'234.00", '1\u00a0234.00', '1,234.00'])
def test_dl_cigarillos_and_chf(amount, db):
    scraper = get_scraper('lcdh_dl')(None)
    raw = dict(title='Montecristo Mini - Pack of 20 Cigarillos', price=amount, brand='Montecristo',
               url='/shop/100-mini', in_stock=True)
    item = scraper._parse(raw)
    assert (item.name, item.price, item.box_size) == ('Montecristo Mini', 1234, 20)
    src = PriceSource(slug='lcdh_dl')
    Cigar.objects.create(brand='Montecristo', english_name='Mini 2024 Edition')
    assert match_offer(src, item, Mock(), Mock()) is None
    correct = Cigar.objects.create(brand='Montecristo', english_name='Mini 蒙特迷你')
    assert match_offer(src, item, Mock(), Mock()) == correct
    assert scraper._parse({**raw, 'price': '1,23'}) is None and not scraper.catalog_complete


def test_hyhpuro_current_alias_is_constrained_by_brand_and_source(db):
    from price_tracker.scrapers.hyhpuro import _clean_name
    assert _clean_name('葡萄牙 Ramon Allones Small Club Coronas 25S 雷蒙') == 'Ramon Allones Small Club Coronas 25S'
    src = PriceSource(slug='hyhpuro')
    item = ScrapedItem('ROMEO Y JULIETA No.3 10s', raw_data={'brand': 'Romeo y Julieta'})
    expected = Cigar.objects.create(brand='Romeo y Julieta', english_name='Romeo No.3')
    Cigar.objects.create(brand='Romeo y Julieta', english_name='Romeo No.3', status='Special Releases', release_name='Special Edition')
    assert match_offer(src, item, Mock(), Mock()) == expected
    item.raw_data['brand'] = 'Punch'
    assert match_offer(src, item, Mock(), Mock()) is None
    assert not prepare_offer(src, ScrapedItem('ROMEO Y JULIETA&MONTECRISTO 5s'))


def test_missing_receiver_stops_pushes(monkeypatch):
    from tools import push_prices
    monkeypatch.setattr(push_prices, 'load_status', lambda: {'one': {}, 'two': {}})
    push = Mock(return_value={'status': 404, 'error': 'missing endpoint'})
    monkeypatch.setattr(push_prices, 'push_source', push)
    assert push_prices.push_all()['one']['status'] == 404
    push.assert_called_once_with('one', {}, status={'one': {}, 'two': {}}, post=None)
