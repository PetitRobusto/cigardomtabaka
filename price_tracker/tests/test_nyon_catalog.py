import json
from io import StringIO
from datetime import timedelta
from unittest.mock import MagicMock, Mock, call

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from cigars.models import Cigar
from price_tracker.models import PriceSnapshot, PriceSource
from price_tracker.nyon_catalog import ingest_export, parse_export
from price_tracker.nyon_matching import NyonIndex
from price_tracker.scrapers.lcdh_nyon import BASE_URL, LCDHNyonScraper
from tools.collect_nyon import BASE, collect


def row(n=1, **changes):
    return {**dict(name='Cohiba Club (5 x 20)', price='CHF 132.50', in_stock=True,
                   url=f'{BASE_URL}/en/boutique/cigares-cubains/cohiba/club-{n}/'), **changes}


def browser_page():
    manager = MagicMock()
    page = manager.return_value.__enter__.return_value.new_page.return_value
    page.goto.return_value.status = 200
    page.title.return_value = 'Nyon'
    page.inner_text.return_value = 'Products'
    page.locator.return_value.count.return_value = 1
    page.locator.side_effect = lambda selector: (
        Mock(count=Mock(return_value=0)) if 'a.next' in selector else page.locator.return_value
    )
    page.locator.return_value.first.count.return_value = 0
    return manager, page


def test_resume_and_retry_same_page_without_replaying_completed_catalog(tmp_path):
    path = tmp_path / 'nyon.json'
    path.write_text(json.dumps([row(i) for i in range(168)]))
    browser, page = browser_page()
    page.url = BASE + 'page/8/'
    page.inner_text.side_effect = ['Access denied Error code: 1015', 'Products']
    page.evaluate.return_value = [row(168)]
    collect(path, 169, browser)
    assert [c.args[0] for c in page.goto.call_args_list] == [page.url, page.url]
    assert page.wait_for_timeout.call_args_list == [call(12000), call(2000), call(420000), call(2000)]
    rows = json.loads(path.read_text())
    assert len(rows) == 169 and rows[-1]['brand'] == 'cohiba'
    collect(path, 169, browser)
    browser.assert_called_once()


def test_new_catalog_size_does_not_publish_a_truncated_last_page(tmp_path):
    browser, page = browser_page()
    page.url = BASE
    page.locator.side_effect = None
    path = tmp_path / 'catalog.json'
    with pytest.raises(RuntimeError, match='下一页'):
        collect(path, 24, browser)
    assert not path.exists()


@pytest.mark.parametrize('failure', ['short', 'duplicate', 'stock', 'limited', 'redirect'])
def test_failure_leaves_last_good_page(tmp_path, failure):
    path = tmp_path / 'nyon.json'
    data = json.dumps([row(i) for i in range(24)])
    path.write_text(data)
    browser, page = browser_page()
    page.url = BASE if failure == 'redirect' else BASE + 'page/2/'
    page.evaluate.return_value = [row(24), row(25)]
    if failure == 'short':
        page.evaluate.return_value.pop()
    if failure == 'duplicate':
        page.evaluate.return_value[0] = row(1)
    if failure == 'stock':
        page.evaluate.return_value[0]['in_stock'] = None
    if failure == 'limited':
        page.goto.return_value.status = 429
    with pytest.raises((ValueError, RuntimeError)):
        collect(path, 26, browser)
    assert path.read_text() == data
    assert page.goto.call_count == (3 if failure == 'limited' else 1)


@pytest.fixture
def scraper():
    return LCDHNyonScraper(PriceSource(name='Nyon', slug='lcdh_nyon'))


def test_parse_uses_current_price_and_title_for_nonbrand_paths(scraper):
    sale = 'CHF 132.50 Original price was: CHF 132.50. CHF 105.00 Current price is: CHF 105.00.'
    rows = [
        row(price=sale, url=BASE_URL + '/en/boutique/cigares/cohiba-club/'),
        row(name='Partagas Serie D No. 6 SBN (20)', price='CHF 1,080.00', in_stock=False,
            url=BASE_URL + '/en/boutique/cigares-cubains/cigares-cubains-notes-90/d6/'),
    ]
    (club, d6), excluded = parse_export(scraper, rows)
    assert not excluded
    assert (club.price, club.original_price, club.currency, club.box_size) == (105, 132.5, 'CHF', 100)
    assert (d6.raw_data['brand'], d6.box_size, d6.price, d6.in_stock) == ('Partagás', 20, 1080, False)
    cigar = Cigar(brand='Partagás', english_name='Serie D No.6', status='Current',
                  packagings={'box_sizes': [20]})
    assert NyonIndex([cigar]).resolve(d6)[0] == cigar
    assert NyonIndex([cigar, cigar]).resolve(d6)[0] is None
    cigar.packagings = {'box_sizes': [10]}
    assert NyonIndex([cigar]).resolve(d6)[0] is None
    cigar.packagings = '[{"size":20}]'
    assert NyonIndex([cigar]).resolve(d6)[0] == cigar
    d6.raw_data['product'] += ' Gran Reserva 2017'
    assert NyonIndex([cigar]).resolve(d6)[0] is None


def test_exclude_unpriced_mixed_or_conflicting_products(scraper):
    rows = [row(1, price=''), row(2, name='Cohiba Discovery Pack (3×2)'),
            row(3, name='Trinidad Reyes (24)'), row(4, name='Cohiba Club')]
    items, excluded = parse_export(scraper, rows)
    assert not items
    assert excluded == {'无标价': 1, '保湿盒或组合装': 1, '品牌待核': 1, '盒规待核': 1}


@pytest.mark.parametrize('rows', [
    [row(), row()], [row(price='CHF 123.00 CHF 50.00')], [row(price='EUR 20.00')],
    [row(url='https://example.org/en/boutique/a/')], [row(in_stock='false')], [],
])
def test_invalid_inputs_are_rejected(scraper, rows):
    with pytest.raises(ValueError):
        parse_export(scraper, rows)


@pytest.mark.django_db
def test_probe_never_refreshes_snapshots_or_calls_browser(tmp_path, monkeypatch):
    source = PriceSource.objects.create(name='Nyon', slug='lcdh_nyon')
    Cigar.objects.create(brand='Cohiba', english_name='Club', status='Current',
                         packagings=json.dumps({'box_sizes': [20]}))
    monkeypatch.setattr(LCDHNyonScraper, 'scrape_catalog', Mock(side_effect=AssertionError))
    path = tmp_path / 'catalog.json'
    path.write_text(json.dumps([row()]))
    output = StringIO()
    call_command('probe_catalog', 'lcdh_nyon', catalog=path, stdout=output)
    assert '通过 1 条' in output.getvalue()
    source.refresh_from_db()
    assert source.last_scraped is None and not PriceSnapshot.objects.filter(source=source).exists()
    with pytest.raises(CommandError):
        call_command('probe_catalog', 'lcdh_nyon')


@pytest.mark.parametrize('brand,product,english,pack,expected', [
    ('Cohiba', 'Siglo 2 SLB (25)', 'Siglo II', [25], 25),
    ('Cohiba', 'Siglo 2 SLB (25)', 'Siglo III', [25], None),
    ('Montecristo', 'Open Junior Tubos (5×3)', 'Junior', [15], None),
    ('Montecristo', 'No. 4 (5×3)', 'Montecristo No.4', [15], None),
    ('Montecristo', 'No. 4 (5×3)', 'Montecristo No.4', [3], 15),
    ('Trinidad', 'Wide Short (10×6)', 'Wide Short', [{'size': 60}], 60),
    ('Trinidad', 'Wide Short (6×10)', 'Wide Short', [{'size': 60}], None),
    ('Montecristo', 'Open Club (5×20)', 'Club', [20], None),
    ('Montecristo', 'Open Club (5×20)', 'Open Club', [20], 100),
    ('Montecristo', 'Petit Tubos (25)', 'Petit Tubos',
     {'raw': 'Box of 25 cigars in aluminium tubes.', 'box_sizes': [25]}, 25),
    ('Cohiba', 'Robustos – The Vault 2020 (25)', 'Robustos', [25], None),
    ('Cohiba', 'Robustos (3)', 'Robustos', [15], None),
    ('Cohiba', 'Robustos (3)', 'Robustos', {'raw': '5 cardboard packs of 3', 'box_sizes': [15]}, 3),
    ('Cohiba', 'Robustos (3)', 'Robustos', {'raw': '5 cardboard packs of 30', 'box_sizes': [15]}, None),
    ('Montecristo', 'Elba Edición Limitada 2026 (20)', 'Elba', [20], None),
])
def test_exact_catalog_identity(scraper, brand, product, english, pack, expected):
    rows = [row(name=f'{brand} {product}', url=BASE_URL + '/en/boutique/cigares/test/')]
    (item,), _ = parse_export(scraper, rows)
    cigar = Cigar(brand=brand, english_name=english, status='Current', packagings=json.dumps(pack))
    target, _ = NyonIndex([cigar]).resolve(item)
    assert (item.box_size if target else None) == expected


def test_pack_and_tubes_require_same_declaration(scraper):
    (item,), _ = parse_export(scraper, [row(name='H. Upmann Magnum 50 Tubos (5×3)',
                                          url=BASE_URL + '/en/boutique/cigares/upmann/')])
    regular = Cigar(brand='H. Upmann', english_name='Magnum 50', status='Current', packagings={
        'box_sizes': [15, 25],
        'raw': 'Box of 25 tubed cigars. Display box of 15 cigars in 5 cardboard packs of 3.',
    })
    reserve = Cigar(brand='H. Upmann', english_name='Magnum 50', status='Special Releases',
                    packagings={'box_sizes': [15], 'raw': 'Numbered box of 15 cigars.'})
    index = NyonIndex([regular, reserve])
    assert index.resolve(item)[0] is None
    regular.packagings['raw'] = 'Display box of 15 aluminium tubed cigars in 5 cardboard packs of 3.'
    assert index.resolve(item)[0] is regular
    item.raw_data['product'] = 'Magnum 50'
    item.raw_data['title_original'] = 'H. Upmann Magnum 50 (5×3)'
    assert index.resolve(item)[0] is None
    regular.packagings['raw'] += ' Display box of 15 cigars in 5 cardboard packs of 3.'
    assert index.resolve(item)[0] is regular


def test_year_and_line_both_required(scraper):
    (item,), _ = parse_export(scraper, [row(name='Montecristo Mini Tin Limited Edition 2024 (5×20)',
                                          url=BASE_URL + '/en/boutique/cigares/mini/')])
    def edition(name):
        return Cigar(brand='Montecristo', english_name=name, status='Current',
                     release_type='Limited Edition Series', packagings=[20])
    wrong = [edition('Mini 2023 Edition'), edition('Club 2024 Edition')]
    assert NyonIndex(wrong).resolve(item)[0] is None
    target = edition('Mini 2024 Edition 蒙特迷你')
    assert NyonIndex([*wrong, target]).resolve(item)[0] is target


def test_special_release_must_match_series(scraper):
    (item,), _ = parse_export(scraper, [row(name='Cohiba Esplendidos Gran Reserva Cosecha 2017 (2)')])
    regular = Cigar(brand='Cohiba', english_name='Espléndidos', status='Current', packagings=[2])
    special = Cigar(brand='Cohiba', english_name='Espléndidos', status='Special Releases',
                    release_type='Grand Reserve Series', packagings=[2])
    assert NyonIndex([regular]).resolve(item)[0] is None
    assert NyonIndex([regular, special]).resolve(item)[0] is special
    item.raw_data['product'] = 'Esplendidos'
    assert NyonIndex([regular, special]).resolve(item)[0] is None


def test_tracker_checkpoint_preserves_first_timestamp(tmp_path):
    browser, page = browser_page()
    path = tmp_path / 'catalog.json'
    start = timezone.now().isoformat()
    path.write_text(json.dumps(dict(started_at=start, total=25, rows=[row(i) for i in range(24)])))
    page.url = BASE + 'page/2/'
    page.evaluate.return_value = [row(24)]
    collect(path, 25, browser, tracker=True)
    data = json.loads(path.read_text())
    assert data['started_at'] == start and len(data['rows']) == 25
    path.write_text(json.dumps(data['rows']))
    with pytest.raises(ValueError):
        collect(path, 25, browser, tracker=True)


@pytest.mark.parametrize('case', ['legacy', 'partial', 'future', 'expired'])
def test_ingest_rejects_unusable_observations_before_db(tmp_path, case):
    path = tmp_path / 'catalog.json'
    now = timezone.now() + timedelta(minutes=1 if case == 'future' else -46)
    payload = dict(started_at=now.isoformat(), rows=[row()], total=2 if case == 'partial' else 1)
    path.write_text(json.dumps([row()] if case == 'legacy' else payload))
    with pytest.raises(ValueError):
        ingest_export(path)


@pytest.mark.django_db
def test_ingest_verified_only_rechecks_on_push_and_preserves_unseen(tmp_path, monkeypatch):
    from django.test import RequestFactory
    from price_tracker.ingestion import ingest_items
    from price_tracker.push_api import push_bulk
    from price_tracker.scraper import ScrapedItem
    from tools import push_prices

    source = PriceSource.objects.create(name='Nyon', slug='lcdh_nyon', currency='CHF', active=True,
                                        config={'minimum_items': 1})
    good = Cigar.objects.create(brand='Cohiba', english_name='Club', status='Current', packagings='[20]')
    wrong = Cigar.objects.create(brand='Cohiba', english_name='Mini', status='Current', packagings='[20]')
    old = PriceSnapshot.objects.create(source=source, cigar=wrong, url=row()['url'], box_size=100,
                                       price=120, raw_data={'product': 'Club'}, in_stock=True)
    path = tmp_path / 'catalog.json'
    observed = timezone.now()
    rows = [row(), row(2, name='Cohiba Club – The Vault 2020 (100)')]
    path.write_text(json.dumps(dict(started_at=observed.isoformat(), rows=rows, total=2)))
    first = ingest_export(path)
    assert first['matched'] == 1 and first['marked_oos'] == 0 and not first['catalog_complete']
    assert first['withheld'] == {'版本待核': 1}
    rows[0]['price'] = 'CHF 132.51'
    observed = timezone.now()
    path.write_text(json.dumps(dict(started_at=observed.isoformat(), rows=rows, total=2)))
    replay = ingest_export(path)
    assert replay['created'] == 0
    monkeypatch.setattr(push_prices, 'API_KEY', 'offline')
    monkeypatch.setenv('PRICE_PUSH_API_KEY', 'offline')
    post = Mock(return_value=Mock(status_code=404))
    assert push_prices.push_source(source.slug, dict(replay, success=True), post=post)['status'] == 404
    post.assert_called_once()
    assert post.call_args.args[0].endswith('/push-bulk-v2/nyon/')
    batch = post.call_args.kwargs['json']

    def receive():
        request = RequestFactory().post('/', batch, content_type='application/json', HTTP_X_API_KEY='offline')
        return push_bulk(request, nyon_catalog=True)

    assert json.loads(receive().content)['ok']
    del batch['items'][0]['raw_data']['nyon_target']
    assert receive().status_code == 400
    old.refresh_from_db()
    assert old.in_stock and old.scraped_at < observed
    snap = PriceSnapshot.objects.get(pk=first['snapshot_ids'][0])
    assert snap.cigar_id == good.pk and snap.box_size == 100 and snap.price == 132.50
    assert snap.raw_data['price_original'] == 'CHF 132.51'
    source.refresh_from_db()
    assert source.config['_nyon_verified'] and source.config['minimum_items'] == 1
    legacy, _ = parse_export(LCDHNyonScraper(source), [row()])
    for mode in ('scrape', 'push'):
        refused = ingest_items(source, legacy, mode=mode)
        assert refused.error_summary == {'nyon_evidence_required': 1} and not refused.snapshot_ids
    pushed = ScrapedItem(name=snap.raw_data['_match_name'], box_size=100, price=snap.price,
                         currency='CHF', url=snap.url, raw_data=snap.raw_data)
    assert ingest_items(source, [pushed], mode='push', observed_at=observed).matched == 1
    pushed.price = 150
    assert ingest_items(source, [pushed], mode='push', observed_at=observed).matched == 0
    pushed.price = snap.price
    pushed.raw_data['nyon_target'][1] = 'Mini'
    assert ingest_items(source, [pushed], mode='push', observed_at=observed).matched == 0
    assert PriceSnapshot.objects.count() == 2
