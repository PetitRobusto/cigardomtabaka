"""
LCDH Nyon 爬虫 (la-casa-del-habano-nyon.com)
瑞士雪茄店，WooCommerce + Flatsome主题
访问受限时中止本次采集
"""
import re, json, logging
from typing import Optional

from . import register_scraper
from ..scraper import BaseScraper, ScrapedItem

logger = logging.getLogger(__name__)

BASE_URL = 'https://la-casa-del-habano-nyon.com'
def _detect_display_currency(price_text: str) -> str:
    text = (price_text or '').lower()
    if '€' in text or 'eur' in text:
        return 'EUR'
    if 'chf' in text or 'swiss' in text or 'franc' in text:
        return 'CHF'
    if text.strip():
        raise ValueError('Unknown Nyon currency')
    return 'CHF'


def _parse_money(price_text: str) -> Optional[float]:
    text = re.sub(r"['’\s]", '', price_text or '')
    match = re.search(r'\d+(?:[.,]\d+)*', text)
    if not match:
        return None
    value = match.group()
    if re.search(r',\d{1,2}$', value):
        value = value.replace('.', '').replace(',', '.')
    elif re.fullmatch(r'\d{1,3}(?:\.\d{3})+', value):
        value = value.replace('.', '')
    return float(value.replace(',', ''))


def _product_cards_js(root_expr: str) -> str:
    return f'''
                const products = [];
                {root_expr}.querySelectorAll('.product-small, li.product').forEach(card => {{
                    const titleEl = card.querySelector('.product-title a, .woocommerce-loop-product__title');
                    const priceEl = card.querySelector('.price');
                    const linkEl = card.querySelector('a[href*="/boutique/"]');
                    const cardClass = (card.className || '').toLowerCase();
                    const oosLabel = card.querySelector('.out-of-stock-label');
                    const oosBadgeText = (oosLabel?.textContent || '').trim().toLowerCase();
                    const isOOS = cardClass.includes('out-of-stock') || cardClass.includes('outofstock')
                        || oosBadgeText.includes('rupture') || oosBadgeText.includes('out of stock');
                    if (!titleEl) return;
                    const delAmount = priceEl?.querySelector('del .woocommerce-Price-amount, del .amount');
                    const insAmount = priceEl?.querySelector('ins .woocommerce-Price-amount, ins .amount');
                    const normalAmount = priceEl?.querySelector('.woocommerce-Price-amount, .amount');
                    const priceText = (delAmount && insAmount) ? insAmount.textContent.trim() : (normalAmount?.textContent?.trim() || priceEl?.textContent?.trim() || '');
                    const origPriceText = delAmount ? delAmount.textContent.trim() : '';
                    products.push({{
                        title: titleEl.textContent.trim(),
                        price: priceText,
                        originalPrice: origPriceText,
                        url: linkEl?.getAttribute('href') || '',
                        badge: oosLabel?.textContent?.trim() || (isOOS ? 'Out of stock' : ''),
                        inStock: !isOOS
                    }});
                }});
    '''


def _brand_parse_script() -> str:
    return f'''
            () => {{
{_product_cards_js('document')}
                return JSON.stringify(products);
            }}
        '''




def _nyon_delay_ms(index: int) -> int:
    return 10000 + (index % 5) * 3000


def _brand_parse_from_html_script(cat_slug: str) -> str:
    if not re.fullmatch(r'[a-z0-9-]+', cat_slug):
        raise ValueError('invalid Nyon category slug')
    category_path = json.dumps(f'/en/product-category/cigares-cubains/{cat_slug}/')
    return f'''
            async () => {{
                const resp = await fetch({category_path});
                const html = await resp.text();
                const div = document.createElement('div');
                div.innerHTML = html;
{_product_cards_js('div')}
                return JSON.stringify({{
                    status: resp.status,
                    title: div.querySelector('title')?.textContent || '',
                    bodyHead: (div.textContent || '').slice(0, 800),
                    count: products.length,
                    products
                }});
            }}
        '''


def _is_blocked_response(payload: dict) -> bool:
    status = payload.get('status')
    title = str(payload.get('title') or '').lower()
    body_head = str(payload.get('bodyHead') or '').lower()
    if isinstance(status, int) and status >= 400:
        return True
    blocked_text = f'{title} {body_head}'
    return (
        bool(re.search(r'\b429\b', title))
        or 'too many requests' in blocked_text
        or 'just a moment' in blocked_text
        or 'security verification' in blocked_text
        or '安全验证' in blocked_text
        or 'challenge' in blocked_text
    )


async def _open_catalog(page):
    """Allow a normal browser navigation to finish, tracking the final document."""
    status = None

    def observe(response):
        nonlocal status
        if response.request.is_navigation_request() and response.frame == page.main_frame:
            status = response.status

    page.on('response', observe)
    try:
        await page.goto(f'{BASE_URL}/en/', wait_until='domcontentloaded', timeout=30000)
        for attempt in range(4):
            await page.wait_for_timeout(3000)
            title = await page.title()
            body = await page.locator('body').inner_text(timeout=5000)
            if status and not _is_blocked_response(dict(status=status, title=title, bodyHead=body[:800])):
                return
            if status not in (200, 403, 503) or attempt == 3:
                raise RuntimeError(f'Nyon blocked (status={status}, title={title[:80]})')
    finally:
        page.remove_listener('response', observe)


BRAND_CATEGORIES = {
    'bolivar': 'Bolívar',
    'cohiba': 'Cohiba',
    'cuaba': 'Cuaba',
    'diplomaticos': 'Diplomáticos',
    'el-rey-del-mundo': 'El Rey del Mundo',
    'fonseca': 'Fonseca',
    'guantanamera': 'Guantanamera',
    'h-upmann': 'H. Upmann',
    'hoyo-de-monterrey': 'Hoyo de Monterrey',
    'jose-l-piedra': 'José L. Piedra',
    'juan-lopez': 'Juan López',
    'la-flor-de-cano': 'La Flor de Cano',
    'la-gloria-cubana': 'La Gloria Cubana',
    'montecristo': 'Montecristo',
    'partagas': 'Partagás',
    'por-larranaga': 'Por Larrañaga',
    'punch': 'Punch',
    'quai-dorsay': 'Quai d\'Orsay',
    'quintero': 'Quintero',
    'rafael-gonzalez': 'Rafael González',
    'ramon-allones': 'Ramón Allones',
    'romeo-y-julieta': 'Romeo y Julieta',
    'saint-luis-rey': 'Saint Luis Rey',
    'san-cristobal': 'San Cristóbal',
    'sancho-panza': 'Sancho Panza',
    'trinidad': 'Trinidad',
    'vegas-robaina': 'Vegas Robaina',
    'vegueros': 'Vegueros',
}


@register_scraper('lcdh_nyon')
class LCDHNyonScraper(BaseScraper):
    """LCDH Nyon 爬虫 — 优先 CDP（9222），超时则自起 Chromium"""

    source_slug = 'lcdh_nyon'

    async def scrape_catalog(self) -> list[ScrapedItem]:
        from playwright.async_api import async_playwright

        all_items = []
        brand_list = list(BRAND_CATEGORIES.items())

        async with async_playwright() as p:
            browser, owns_browser = await self._get_browser(p)
            context = await browser.new_context(
                viewport={'width': 1920, 'height': 1080},
                locale='en-US',
            )
            try:
                page = await context.new_page()
                await _open_catalog(page)

                await page.evaluate('''() => {
                    document.cookie = "woocs=CHF;path=/;max-age=86400";
                    document.cookie = "currency=CHF;path=/;max-age=86400";
                }''')

                await page.wait_for_timeout(5000)

                for index, (cat_slug, brand_name) in enumerate(brand_list):
                    try:
                        items = await self._scrape_brand(page, brand_name, cat_slug)
                        if not items:
                            self.catalog_complete = False
                        all_items.extend(items)
                        logger.info(f'  {brand_name}: {len(items)} products')
                        if index < len(brand_list) - 1:
                            await page.wait_for_timeout(_nyon_delay_ms(index))
                    except Exception as e:
                        err_msg = str(e)
                        if 'Nyon blocked' in err_msg or 'rate limited' in err_msg.lower() or '429' in err_msg or 'cloudflare' in err_msg.lower():
                            raise RuntimeError(err_msg) from e
                        raise RuntimeError(f'Nyon {brand_name} incomplete') from e
            finally:
                try:
                    await context.close()
                except Exception:
                    pass
                if owns_browser:
                    try:
                        await browser.close()
                    except Exception:
                        pass

        if not all_items:
            raise RuntimeError('Nyon returned no products; likely blocked or rate limited')

        seen = set()
        unique = []
        for item in all_items:
            if not item.url:
                self.catalog_complete = False
                continue
            key = (item.url, item.box_size)
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return unique

    async def _get_browser(self, p):
        """获取浏览器 & 是否自管：先试 CDP（1s 超时），失败则自起 Chromium"""
        import asyncio as aio

        # 先试 CDP
        try:
            browser = await aio.wait_for(
                p.chromium.connect_over_cdp('http://127.0.0.1:9222'),
                timeout=1.0,
            )
            logger.info('Nyon: using CDP browser (9222)')
            return browser, False
        except Exception as e:
            logger.info(f'Nyon: CDP unavailable ({e}), launching standalone Chromium')

        return await p.chromium.launch(headless=True), True

    async def _scrape_brand(self, page, brand_name: str, cat_slug: str) -> list[ScrapedItem]:
        """Fetch brand page via JS fetch() from already-CF-authenticated page context."""
        result = await page.evaluate(_brand_parse_from_html_script(cat_slug))
        payload = json.loads(result)

        if _is_blocked_response(payload):
            status = payload.get('status')
            title = payload.get('title') or ''
            raise RuntimeError(f'Nyon blocked (status={status}, title={title[:80]})')

        items = []
        for p in payload.get('products', []):
            item = self._parse_product(p, brand_name)
            if item:
                items.append(item)
        return items

    def _parse_product(self, raw: dict, brand: str) -> Optional[ScrapedItem]:
        """解析单个产品"""
        title = raw.get('title', '')
        price_str = raw.get('price', '')
        url = raw.get('url', '')
        in_stock = raw.get('inStock')
        if type(in_stock) is not bool:
            raise ValueError('Missing Nyon stock state')
        
        if not title:
            return None
        if in_stock and not price_str:
            raise ValueError('Nyon in-stock item has no price')
        
        # 去掉品牌前缀
        name = title
        for prefix in [brand, brand.replace('á','a'), brand.replace('í','i')]:
            if name.lower().startswith(prefix.lower()):
                name = name[len(prefix):].strip()
                break
        
        # 提取盒装支数
        box_size = None
        m = re.search(r'\((\d+)\s*[×xX]\s*(\d+)\)', name)
        if m:
            box_size = int(m.group(1)) * int(m.group(2))
            name = re.sub(r'\s*\(\d+\s*[×xX]\s*\d+\)', '', name).strip()
        else:
            m = re.search(r'\((\d+)\)', name)
            if m:
                box_size = int(m.group(1))
                name = re.sub(r'\s*\(\d+\)', '', name).strip()
        
        display_currency = _detect_display_currency(price_str)
        display_price = _parse_money(price_str)
        if in_stock and not display_price:
            raise ValueError('Invalid Nyon price')
        item_price = display_price
        item_currency = display_currency

        orig_price_str = raw.get('originalPrice', '')
        original_display_currency = _detect_display_currency(orig_price_str) if orig_price_str else display_currency
        original_display_price = _parse_money(orig_price_str) if orig_price_str else None
        item_original_price = original_display_price if original_display_currency == display_currency else None
        
        full_name = f'{brand} {name}'
        
        return ScrapedItem(
            name=full_name,
            price=item_price,
            original_price=item_original_price,
            currency=item_currency,
            url=url,
            box_size=box_size,
            in_stock=in_stock,
            raw_data={
                'brand': brand,
                'product': name,
                'title_original': title,
                'price_original': price_str,
                'display_currency': display_currency,
                'display_price': display_price,
                'original_price_text': orig_price_str,
            }
        )
