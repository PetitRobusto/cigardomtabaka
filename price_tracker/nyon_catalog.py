"""Read the Nyon category export without treating a file as a fresh observation."""
import re
from collections import Counter

from cigars.packaging import declared_box_sizes

from .match_cache import MatchCache
from .matcher import _basic_normalize
from .offers import match_offer, prepare_offer
from .scrapers.lcdh_nyon import BASE_URL, BRAND_CATEGORIES, LCDHNyonScraper


_BRANDS = {_basic_normalize(name): name for name in BRAND_CATEGORIES.values()}
_BRANDS.update(florderafaelgonzalez='Rafael González', gloriacubana='La Gloria Cubana')
_CHF = r'CHF (?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.[0-9]{2}'
_SALE = re.compile(
    rf'(?P<original>{_CHF}) Original price was: (?P=original)\. '
    rf'(?P<current>{_CHF}) Current price is: (?P=current)\.'
)


def _brand_and_model(title):
    words = title.split()
    for end in range(min(5, len(words) - 1), 0, -1):
        brand = _BRANDS.get(_basic_normalize(' '.join(words[:end])))
        if brand:
            return brand, ' '.join(words[end:])
    return None, None


def parse_export(scraper, rows):
    """Return comparable offers and counts of rows withheld for inspection."""
    if not isinstance(rows, list) or not rows:
        raise ValueError('尼翁目录必须是非空数组')
    seen, items, excluded = set(), [], Counter()
    for n, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or type(row.get('in_stock')) is not bool
                or not all(isinstance(row.get(k), str) for k in ('name', 'price', 'url'))):
            raise ValueError(f'第 {n} 条字段或库存状态无效')
        url = row['url']
        title = row['name'].strip()
        if not title or not re.fullmatch(re.escape(BASE_URL) + r'/en/boutique/[^?#\s]+', url):
            raise ValueError(f'第 {n} 条标题或商品链接无效')
        if url.rstrip('/') in seen:
            raise ValueError(f'第 {n} 条商品链接重复')
        seen.add(url.rstrip('/'))
        price = ' '.join(row['price'].split())
        if not price:
            excluded['无标价'] += 1
            continue
        original = ''
        sale = _SALE.fullmatch(price)
        if sale:
            original, price = sale.groups()
        elif not re.fullmatch(_CHF, price):
            raise ValueError(f'第 {n} 条无法确定 CHF 现价')

        if re.search(r'\b(?:humidor|sampler|discovery pack|assortment|gift set|selection)\b|^Selección ', title, re.I):
            excluded['保湿盒或组合装'] += 1
            continue
        brand, model = _brand_and_model(title)
        category = re.search(r'/cigares-cubains/([^/]+)/', url)
        url_brand = BRAND_CATEGORIES.get(category[1]) if category else None
        if not brand or (url_brand and url_brand != brand):
            excluded['品牌待核'] += 1
            continue
        if not re.fullmatch(r'.+ \([1-9]\d{0,2}(?:\s*[×xX]\s*[1-9]\d{0,2})?\)', model):
            excluded['盒规待核'] += 1
            continue
        item = scraper._parse_product({
            'title': f'{brand} {model}', 'price': price, 'originalPrice': original,
            'url': url, 'inStock': row['in_stock'],
        }, brand)
        item.raw_data.update(title_original=title, price_original=row['price'])
        if not item.price or (original and item.original_price <= item.price):
            raise ValueError(f'第 {n} 条价格无效')
        if prepare_offer(scraper.source, item):
            items.append(item)
        else:
            excluded['公共过滤'] += 1
    return items, excluded


def _identity(cigar):
    english = re.split(r'\s+[\u4e00-\u9fff]', cigar.english_name)[0]
    return _basic_normalize(cigar.brand), _basic_normalize(english)


def match_label(item, cigar, identities):
    """A historical URL hit or a fuzzy match alone does not verify an edition."""
    if not cigar:
        return '未匹配'
    product = re.sub(r'\s+(SLB|SBN|BN)$', '', item.raw_data['product'], flags=re.I)
    key = _basic_normalize(item.raw_data['brand']), _basic_normalize(product)
    if key != _identity(cigar) or identities[key] != 1 or cigar.status != 'Current':
        return '待复核'
    return '同名同规' if item.box_size in declared_box_sizes(cigar.packagings) else '待复核'


def preview_export(source, rows):
    scraper = LCDHNyonScraper(source)
    items, excluded = parse_export(scraper, rows)
    cache = MatchCache.for_source(source, urls={item.url for item in items})
    catalog = {c.pk: c for c in scraper._catalog}
    identities = Counter(_identity(c) for c in catalog.values())
    offers = []
    for item in items:
        hit = match_offer(source, item, cache, scraper)
        cigar = catalog.get(hit.pk) if hit else None
        offers.append((item, cigar, match_label(item, cigar, identities)))
    return offers, excluded
