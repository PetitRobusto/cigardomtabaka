import asyncio
from unittest.mock import Mock

from bs4 import BeautifulSoup
import pytest

from price_tracker.scrapers import get_scraper


ONLINE = """
<div id="switcher-currency-trigger"><strong class="language-USD">USD</strong></div>
<div class="pages"><span class="current">Page 1</span><a class="action next"></a></div>
<table><tr><td class="product-name"><a href="https://online-cigars.com/cohiba-robustos.html">
Cohiba Robustos</a></td><td class="packaging">Box of 25</td>
<td><span data-price-type="oldPrice" data-price-amount="2499">$2,499</span>
<span data-price-type="finalPrice" data-price-amount="2377">$2,377</span></td>
<td><button class="tocart" title="Add to Cart"></button></td></tr></table>"""

EGM = """
<div class="page-numbers"><span class="page current">1</span></div>
<article class="variant-card">
<h3 class="product-title"><a href="/collections/regular-production/products/cohiba-robusto-slb?variant=123">
Cohiba Robustos Cigar</a></h3>
<div class="product-variant-badges">Pack of 3 AT</div>
<div class="price"><span class="money">CHF 190.55</span></div>
<button class="egm-fast-btn" disabled>Out of stock</button></article>"""


def parse(slug, html, page=1):
    scraper = get_scraper(slug)(None)
    items, more = scraper.parse_page(BeautifulSoup(html, 'html.parser'), page)
    assert not scraper.catalog_complete
    return items, more


@pytest.mark.parametrize('label,count', [('Box of 25', 25), ('5 x packs of 20', 100), ('5 x pack of 3', 15)])
def test_online_quick_order(label, count):
    (item,), more = parse('online_cigars', ONLINE.replace('Box of 25', label))
    assert more and item.in_stock
    assert (item.name, item.price, item.original_price, item.box_size, item.currency) == (
        'Cohiba Robustos', 2377, 2499, count, 'USD')


@pytest.mark.parametrize('old,new', [
    ('<button', '<button disabled'), ('Box of 25', '52 x 140 mm'),
    ('2377', '2,37'), ('online-cigars.com/', 'example.org/'), ('Cohiba Robustos', 'Cohiba Sampler'),
])
def test_online_unknown_or_ambiguous_rows_skipped(old, new):
    assert not parse('online_cigars', ONLINE.replace(old, new))[0]


def test_wrong_page_or_currency_fail_closed():
    with pytest.raises(ValueError):
        parse('online_cigars', ONLINE.replace('USD', 'GBP'))
    with pytest.raises(ValueError):
        parse('online_cigars', ONLINE, 2)
    with pytest.raises(ValueError):
        parse('egm', '<html>blocked</html>')


def test_egm_stock_requires_explicit_variant_state():
    (item,), more = parse('egm', EGM)
    assert not more and not item.in_stock
    assert item.url.endswith('?variant=123') and item.box_size == 3
    assert (item.name, item.currency, item.price) == ('Cohiba Robustos', 'CHF', 190.55)
    active = EGM.replace(' disabled>Out of stock', '>Add to cart').replace('190.55', '1,524.25')
    assert parse('egm', active)[0][0].in_stock and parse('egm', active)[0][0].price == 1524.25
    assert not parse('egm', EGM.replace('CHF', 'USD'))[0]
    assert not parse('egm', EGM.replace(' disabled', ''))[0]


def test_public_page_error_does_not_return_an_earlier_page(monkeypatch):
    client = Mock()
    client.headers = {}
    client.get.side_effect = [Mock(status_code=200, content=ONLINE.encode()), Mock(status_code=403)]
    monkeypatch.setattr('requests.Session.__enter__', lambda self: client)
    monkeypatch.setattr('price_tracker.scrapers.public_catalog.time.sleep', lambda _: None)
    with pytest.raises(RuntimeError, match='403'):
        asyncio.run(get_scraper('online_cigars')(None).scrape_catalog())
