"""EGM regular production collection, one observation per Shopify variant."""
import re

from price_tracker.matcher import extract_brand_hint
from price_tracker.scraper import ScrapedItem
from price_tracker.scrapers import register_scraper
from .public_catalog import PublicCatalog, amount, package_size


@register_scraper('egm')
class EGMCigarsScraper(PublicCatalog):
    catalog_url = 'https://egmcigars.com/collections/regular-production'
    page_key = 'page'

    def parse_page(self, doc, page):
        current = doc.select_one('.page-numbers .page.current')
        cards = doc.select('article.variant-card')
        if not cards or not current or current.get_text(strip=True) != str(page):
            raise ValueError('Unexpected EGM collection page')
        self.rows_seen += len(cards)
        items = []
        for card in cards:
            link = card.select_one('h3.product-title a[href]')
            badge = card.select_one('.product-variant-badges')
            prices = card.select('.price .money')
            button = card.select_one('button.egm-fast-btn')
            if not link or not badge or len(prices) != 1 or not button:
                continue
            path = re.fullmatch(r'/collections/regular-production(/products/[\w-]+\?variant=\d+)', link['href'])
            label = badge.get_text(' ', strip=True)
            size = package_size(label)
            title = link.get_text(' ', strip=True)
            name = re.sub(r' Cigar(?: AT)?$', '', title)
            name = re.sub(r'^Romeo y Julieta No\. ([123])$', r'Romeo y Julieta Romeo No.\1', name)
            brand = extract_brand_hint(name)
            money = prices[0].get_text(' ', strip=True)
            price = amount(money.removeprefix('CHF ')) if money.startswith('CHF ') else None
            if not path or not price or not size or not brand:
                continue
            action = button.get_text(' ', strip=True).lower()
            if button.has_attr('disabled') and action.startswith('out of stock'):
                available = False
            elif not button.has_attr('disabled') and action.startswith('add to cart'):
                available = True
            else:
                continue
            items.append(ScrapedItem(
                name=name, price=price, currency='CHF', box_size=size, in_stock=available,
                url='https://egmcigars.com' + path[1],
                raw_data={'title': title, 'brand': brand, 'packaging': label},
            ))
        return items, bool(doc.select_one('.page-numbers .next a'))
