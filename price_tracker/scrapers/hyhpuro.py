"""HYHPURO 的公开 Shoplazza 古巴雪茄目录。"""
import re
import logging
import asyncio
import math
from typing import Optional


from bs4 import BeautifulSoup

from . import register_scraper
from ..scraper import BaseScraper, ScrapedItem
from ..matcher import extract_brand_hint

logger = logging.getLogger(__name__)

BASE_URL = 'https://www.hyhcigar.com'
COLLECTION_URL = f'{BASE_URL}/collections/古巴雪茄'

PAGE_SIZE = 100
MAX_PAGES = 30
PAGE_DELAY_SEC = 4   # 分页间隔，防 429

# 保证集/多品牌包关键词（非单款雪茄，跳过）
_SAMPLER_PATTERNS = [
    r'\b(?:Selection|Sampler|Taster|Assortment|Collection)\b',
    r'\b(?:Classic|Flagship|Joyful|Tasting|Discover)\s+(?:Five|Pack|Set|Moment|Selection)\b',
    r'\b(?:Quintet|Duo|Trio|Combo|Bundle)\b',
    r'\b(?:Starter|Gift|Discovery|Intro)\s+(?:Pack|Set|Kit|Box)\b',
    r'\d+/\d+/\d+',
    r'(?:Combinaciones|Seleccion|Selección)\s+',
    r'Cuba\s+Habanos\s+The\s+',  # HYHPURO sampler packs
]
_SAMPLER_RE = re.compile('|'.join(_SAMPLER_PATTERNS), re.IGNORECASE)


def _extract_box_size(text: str) -> Optional[int]:
    """从品名提取盒装支数：'20s', '25支/盒', '10支'"""
    # Pattern 1: "20s" (space + digits + s)
    m = re.search(r'\b(\d+)s\b', text, re.I)
    pack = re.search(r'(\d+)\s*支(?:[/／]盒)?\s*[×xX*]\s*(\d+)\s*盒', text)
    sizes = {int(n) for n in re.findall(r'(\d+)\s*支[/／]盒', text)}
    if pack:
        sizes.add(int(pack[1]) * int(pack[2]))
    if m:
        sizes.add(int(m[1]))
    if len(sizes) > 1:
        return None
    if sizes:
        return sizes.pop()
    # Pattern 2: "25支/盒", "10支"
    m = re.search(r'(\d+)\s*支', text)
    if m:
        return int(m.group(1))
    # Pattern 3: "Box of 20"
    m = re.search(r'(?:Box|Cabinet|Pack)\s+(?:of\s+)?(\d+)', text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _clean_name(title: str) -> str:
    """从双语标题中提取英文名（中文之前的部分），合并多余空格，去 Tubo 后缀"""
    title = re.sub(r'^葡萄牙\s+(?=Ramon Allones )', '', title, flags=re.I)
    cn_match = re.search(r'[\u4e00-\u9fff]', title)
    if cn_match:
        name = title[:cn_match.start()]
    else:
        name = title
    # 合并不规则空格（非ASCII空格 + 多个空格 → 单个空格）
    name = re.sub(r'[\s\u3000]+', ' ', name).strip()
    # 清理特殊字符
    name = name.replace('–', '-').replace('—', '-')
    # TUBOS 是 Bolívar Tubos No.2 等编号型号的一部分。
    if re.match(r'^Bol[ií]var Tubos? No\.?\s*\d+\b', name, re.I):
        return name
    name = re.sub(r'\s+Tubos?\b', '', name, flags=re.IGNORECASE).strip()
    return name


def _is_sampler(title: str) -> bool:
    """检测是否为保证集/多品牌包（非单款雪茄）"""
    return any(word in title for word in ('品鉴包', '品鉴装', '组合包')) or bool(_SAMPLER_RE.search(title))


def _collection(html):
    soup = BeautifulSoup(html, 'html.parser')
    listing = soup.select_one('spz-list#search-list')
    if not listing or not re.search(r'\bcurrency_code:\s*"USD"', html) or not re.search(
            r'"market_currency":\s*"USD"', html):
        raise ValueError('missing HYHPURO collection or unconfirmed USD currency')
    path = listing.get('src', '')
    total = int(listing.get('initial-total', 0))
    if not re.fullmatch(r'/api/collections/[a-f0-9-]+/cps', path) or not 0 < total <= PAGE_SIZE * MAX_PAGES:
        raise ValueError('invalid HYHPURO collection')
    return BASE_URL + path, total


def _single_box(title, variant):
    # Product stock includes other box counts even when the API returns only one variant.
    counts = re.findall(r'\b(\d+)s\b|(\d+)\s*支|(?:Box|Cabinet|Pack)\s+(?:of\s+)?(\d+)', title, re.I)
    sizes = {int(n) for group in counts for n in group if n}
    return (variant.get('title') == variant.get('option1') == '1盒'
            and variant.get('options') == [{'name': '盒数', 'value': '1盒'}]
            and not variant.get('option2') and not variant.get('option3')
            and re.search(r'\d+\s*支[/／]盒$', title)
            and not re.search(r'[×*]|\d\s*x|x\s*\d|\d[.,]\d|\d+\s*(?:盒|套|包|box(?:es)?|packs?|cabinets?)',
                              title, re.I)
            and len(sizes) == 1 and 0 not in sizes)


def _amount(value):
    if isinstance(value, bool):
        raise ValueError('invalid HYHPURO amount')
    amount = float(value)
    if not math.isfinite(amount) or amount < 0:
        raise ValueError('invalid HYHPURO amount')
    return amount


def _product(product):
    if not isinstance(product['title'], str):
        raise ValueError('invalid HYHPURO title')
    title, path = product['title'].strip(), product['url']
    if not title or not re.fullmatch(r'/products/[^/?#\s]+', path):
        raise ValueError('invalid HYHPURO product')
    if re.search(r'\bSHORT SNAKE ED 2025\b', title, re.I):
        # No verified catalog identity for the Montecristo zodiac edition.
        return None
    if (_is_sampler(title) or '&' in title or any(word in title + path for word in
            ('品鉴', '组合', '破损', '样盒', '预售', '瑕疵'))):
        return None
    # Never assign a minimum across packages/vintages to an individual box.
    if not isinstance(product.get('variants'), list):
        raise ValueError('invalid HYHPURO variants')
    if (type(product['variants_count']) is not int or product['variants_count'] != 1
            or len(product['variants']) != 1 or product['price_varies'] is not False):
        return None
    variant = product['variants'][0]
    if not isinstance(variant, dict) or not isinstance(variant.get('id'), str) or not variant['id'].strip():
        raise ValueError('missing HYHPURO variant')
    named = variant.get('title') not in (None, '')
    if ((named and not _single_box(title, variant))
            or (not named and (product.get('options') or product.get('has_only_default_variant') is False
                               or any(variant.get(k) for k in ('options', 'option1', 'option2', 'option3'))))):
        raise ValueError('ambiguous HYHPURO variant')
    available, total = product['available'], product['inventory_quantity']
    quantity = variant['inventory_quantity']
    if (product['published'] is not True or product['inventory_tracking'] is not True
            or product['inventory_policy'] != 'deny' or type(quantity) is not int
            or type(total) is not int or not 0 <= quantity <= total or (not named and total != quantity)
            or available is not (total > 0) or variant['available'] is not available
            or available is not (quantity > 0)):
        raise ValueError('inconsistent HYHPURO stock')
    price = _amount(product['price'])
    if not price or _amount(variant['price']) != price:
        raise ValueError('inconsistent HYHPURO price')
    original = _amount(product.get('compare_at_price') or 0)
    if named:
        minimum = product['min_price_variant']
        if (minimum['id'] != variant['id'] or minimum['title'] != variant['title']
                or minimum['available'] is not available or minimum['inventory_quantity'] != quantity
                or _amount(minimum['price']) != price or _amount(variant['compare_at_price']) != original
                or _amount(product['price_min']) != price or _amount(product['price_max']) != price):
            raise ValueError('inconsistent HYHPURO box offer')
    name, size = _clean_name(title), _extract_box_size(title)
    if not name or not size:
        return None
    return ScrapedItem(
        name=name, price=price, box_size=size, url=BASE_URL + path, currency='USD',
        original_price=original if original > price else None,
        in_stock=available, raw_data={
            'title': title, 'product_id': product['id'], 'variant_id': variant['id'], 'stock': quantity,
            **({'variant_title': variant['title'], 'product_stock': total} if named else {}),
            'brand': extract_brand_hint(name) or name.split()[0],
        },
    )


def _page(data, index, total):
    rows = data['products']
    remaining = total - index * PAGE_SIZE
    # Server accepts a zero-based offset in pages but returns a one-based page.
    if (data['page'] != index + 1 or data['limit'] != PAGE_SIZE or data['count'] != total
            or data['has_more'] != int(remaining > PAGE_SIZE)
            or len(rows) != min(remaining, PAGE_SIZE)):
        raise ValueError('HYHPURO pagination changed or truncated')
    return rows


@register_scraper('hyhpuro')
class HYHPUROScraper(BaseScraper):
    source_slug = 'hyhpuro'

    async def scrape_catalog(self) -> list[ScrapedItem]:
        from curl_cffi import requests

        # The migrated collection excludes other categories and ambiguous offers.
        self.catalog_complete = False
        self.rejected_rows = 0
        items, ids, paths, variants = [], set(), set(), set()
        async with requests.AsyncSession(timeout=15, allow_redirects=False) as session:
            response = await session.get(COLLECTION_URL + '?page=1')
            response.raise_for_status()
            endpoint, total = _collection(response.text)
            for index in range(math.ceil(total / PAGE_SIZE)):
                if index:
                    await asyncio.sleep(PAGE_DELAY_SEC)
                response = await session.get(endpoint, params={'page': index, 'limit': PAGE_SIZE})
                response.raise_for_status()
                for pos, row in enumerate(_page(response.json()['data'], index, total), 1):
                    if (not isinstance(row.get('id'), str) or not row['id'].strip()
                            or not isinstance(row.get('url'), str) or not row['url'].strip()
                            or row['id'] in ids or row['url'] in paths):
                        raise ValueError('duplicate or missing HYHPURO product identity')
                    ids.add(row['id'])
                    paths.add(row['url'])
                    # Check identities even on offers we will quarantine.
                    for option in row['variants'] if isinstance(row.get('variants'), list) else ():
                        key = option.get('id') if isinstance(option, dict) else None
                        if isinstance(key, str) and key:
                            if key in variants:
                                raise ValueError('duplicate HYHPURO variant')
                            variants.add(key)
                    try:
                        item = _product(row)
                    except (ValueError, TypeError, KeyError, OverflowError) as exc:
                        self.rejected_rows += 1
                        if self.rejected_rows <= 5:
                            logger.warning('HYHPURO rejected page=%d row=%d (%s)', index + 1, pos, type(exc).__name__)
                        continue
                    if item:
                        items.append(item)
        logger.info('HYHPURO: %s comparable packages from %s products', len(items), total)
        return items
