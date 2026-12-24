import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from cigars.models import Cigar
from price_tracker.models import PriceSnapshot, PriceSource
from price_tracker.nyon_catalog import match_label, parse_export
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
    cigar = SimpleNamespace(brand='Partagás', english_name='Serie D No.6', status='Current',
                            packagings={'box_sizes': [20]})
    key = ('partagas', 'seriedno6')
    assert match_label(d6, cigar, {key: 1}) == '同名同规'
    assert match_label(d6, cigar, {key: 2}) == '待复核'
    cigar.packagings = {'box_sizes': [10]}
    assert match_label(d6, cigar, {key: 1}) == '待复核'
    cigar.packagings = '[{"size":20}]'
    assert match_label(d6, cigar, {key: 1}) == '同名同规'
    d6.raw_data['product'] += ' Gran Reserva 2017'
    assert match_label(d6, cigar, {key: 1}) == '待复核'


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
                         packagings=json.dumps({'box_sizes': [100]}))
    monkeypatch.setattr(LCDHNyonScraper, 'scrape_catalog', Mock(side_effect=AssertionError))
    path = tmp_path / 'catalog.json'
    path.write_text(json.dumps([row()]))
    output = StringIO()
    call_command('probe_catalog', 'lcdh_nyon', catalog=path, stdout=output)
    assert '同名同规 1 条' in output.getvalue()
    source.refresh_from_db()
    assert source.last_scraped is None and not PriceSnapshot.objects.filter(source=source).exists()
    with pytest.raises(CommandError):
        call_command('probe_catalog', 'lcdh_nyon')
