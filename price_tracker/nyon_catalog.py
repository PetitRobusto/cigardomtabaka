"""Preview category exports and prepare only verified, fresh offers for ingestion."""
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from django.utils import timezone

from .match_cache import MatchCache
from .matcher import _basic_normalize
from .nyon_matching import NyonIndex, link_matches, portable_fields
from .offers import prepare_offer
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
        url = url.rstrip('/') + '/'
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
        item.raw_data.update(title_original=title, price_original=row['price'], stock_original=row['in_stock'])
        if not item.price or (original and item.original_price <= item.price):
            raise ValueError(f'第 {n} 条价格无效')
        if prepare_offer(scraper.source, item):
            items.append(item)
        else:
            excluded['公共过滤'] += 1
    return items, excluded


def _signature(cigar):
    # Local primary keys are not portable across the sender and receiver;
    # normalized brand and model also tolerate metadata drift between them.
    brand, model, _, _ = portable_fields(cigar.brand, cigar.english_name)
    return [brand, model]


def preview_export(source, rows):
    scraper = LCDHNyonScraper(source)
    items, excluded = parse_export(scraper, rows)
    cache = MatchCache.for_source(source, urls={item.url for item in items})
    index = NyonIndex(scraper._catalog)
    offers = []
    for item in items:
        cigar, reason = index.resolve(item)
        if cigar and not link_matches(item):
            cigar, reason = None, '商品链接待核'
        if cigar and not cache.accepts_replacement(item, cigar, scraper._catalog):
            cigar, reason = None, '历史链接冲突'
        if cigar:
            item.raw_data['nyon_target'] = _signature(cigar)
        offers.append((item, cigar, reason))
    return offers, excluded


def original_card(item):
    raw = item.raw_data
    return dict(name=raw.get('title_original'), price=raw.get('price_original'),
                in_stock=raw.get('stock_original'), url=item.url)


def verified_target(item, cache, matcher):
    """Recheck the original card before URL cache lookup, including during push."""
    raw = item.raw_data
    if (raw.get('stock_original') is not item.in_stock or item.box_price is not None
            or raw.get('box_info') or raw.get('delisted')):
        return None
    parsed, _ = parse_export(LCDHNyonScraper(matcher.source), [original_card(item)])
    if not parsed:
        return None
    expected = parsed[0]
    if any(getattr(expected, field) != getattr(item, field)
           for field in ('name', 'box_size', 'currency', 'price', 'original_price', 'url')):
        return None
    if not link_matches(expected):
        return None
    if any(raw.get(k) != expected.raw_data[k] for k in ('product', 'brand')):
        return None
    if not hasattr(matcher, '_nyon_index'):
        matcher._nyon_index = NyonIndex(matcher._catalog)
    cigar, _ = matcher._nyon_index.resolve(expected)
    target = raw['nyon_target']
    if isinstance(target, list) and len(target) == 5:
        target = list(portable_fields(target[0], target[1])[:2])
    if (cigar and _signature(cigar) == target
            and cache.accepts_replacement(expected, cigar, matcher._catalog)):
        # Never accept caller-supplied lifecycle flags or event dates.
        item.raw_data = dict(expected.raw_data, nyon_target=_signature(cigar))
        return cigar
    return None


def ingest_export(path):
    """Only a complete timestamped collection can enter the normal scrape pipeline."""
    from .models import PriceSource
    from .scraper import store_scrape
    from .nyon_batch import manifest

    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(payload, dict) or not isinstance(payload.get('rows'), list):
        raise ValueError('无采集时间的历史文件只能只读核对')
    rows = payload['rows']
    if not rows or type(payload.get('total')) is not int or payload['total'] != len(rows):
        raise ValueError('尼翁目录尚未完成')
    if not isinstance(payload.get('started_at'), str):
        raise ValueError('尼翁目录缺少采集时间')
    observed = datetime.fromisoformat(payload.get('started_at', ''))
    if timezone.is_naive(observed) or not timedelta() <= timezone.now() - observed <= timedelta(minutes=45):
        raise ValueError('尼翁采集时间无效或超过 45 分钟')
    from .nyon_pages import check_pages
    check_pages(payload)
    source = PriceSource.objects.get(slug='lcdh_nyon', active=True)
    offers, excluded = preview_export(source, rows)
    verified = [item for item, cigar, _ in offers if cigar]
    excluded.update(reason for _, cigar, reason in offers if not cigar)
    result = store_scrape(source, verified, observed_at=observed, run_delisting=False,
                          require_all=True, nyon_batch=manifest(verified))
    result['withheld'] = dict(excluded)
    return result
