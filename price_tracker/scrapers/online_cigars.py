"""Online-Cigars quick order exposes a subset of purchasable products."""
import re

from price_tracker.matcher import extract_brand_hint
from price_tracker.scraper import ScrapedItem
from price_tracker.scrapers import register_scraper
from .public_catalog import PublicCatalog, amount, package_size


@register_scraper('online_cigars')
class OnlineCigarsScraper(PublicCatalog):
    catalog_url = 'https://online-cigars.com/quick/order/index/'
    page_key = 'p'

    def parse_page(self, doc, page):
        currency = doc.select_one('#switcher-currency-trigger .language-USD')
        if not currency or currency.get_text(strip=True) != 'USD':
            raise ValueError('Online-Cigars currency not confirmed as USD')
        current = doc.select_one('.pages .current')
        rows = [row for row in doc.find_all('tr') if row.select_one('td.product-name a')]
        if not rows or not current or current.get_text(' ', strip=True).split()[-1:] != [str(page)]:
            raise ValueError('Unexpected Online-Cigars page')
        self.rows_seen += len(rows)
        items = []
        for row in rows:
            link = row.select_one('td.product-name a')
            url = link.get('href', '')
            label = row.select_one('td.packaging')
            final = row.select('[data-price-type="finalPrice"]')
            old = row.select_one('[data-price-type="oldPrice"]')
            button = row.select_one('button.tocart[title="Add to Cart"]:not([disabled]):not([aria-disabled="true"])')
            if (not re.fullmatch(r'https://online-cigars\.com/(?:[\w-]+\.html|catalog/product/view/id/\d+/s/[\w-]+/)', url)
                    or not button or not label or len(final) != 1):
                continue
            title = link.get_text(' ', strip=True)
            brand = extract_brand_hint(title)
            packaging = label.get_text(' ', strip=True)
            size = package_size(packaging)
            price = amount(final[0].get('data-price-amount', ''))
            original = amount(old.get('data-price-amount', '')) if old else None
            if not brand or not size or not price or re.search(r'\b(?:sampler|assortment)\b', title, re.I):
                continue
            items.append(ScrapedItem(
                name=title, price=price, currency='USD', box_size=size, url=url, in_stock=True,
                original_price=original if original and original > price else None,
                raw_data={'title': title, 'brand': brand, 'packaging': packaging},
            ))
        return items, bool(doc.select_one('a.action.next'))
