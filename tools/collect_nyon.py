"""Collect the public Nyon category into a resumable file, outside the price lock."""
import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BASE = 'https://la-casa-del-habano-nyon.com/en/categorie-produit/cigares-cubains/'
PER_PAGE = 24
CARDS = r"""() => Array.from(document.querySelectorAll('.product'), card => {
    const flags = ['instock', 'outofstock'].filter(s => card.classList.contains(s));
    return {
        name: card.querySelector('.woocommerce-loop-product__title')?.innerText.trim(),
        price: card.querySelector('.price')?.innerText.replace(/\s+/g, ' ').trim() || '',
        in_stock: flags.length === 1 ? flags[0] === 'instock' : null,
        url: card.querySelector('a[href*="/boutique/"]')?.href
    };
})"""


def read_page(page, number, total):
    url = BASE if number == 1 else f'{BASE}page/{number}/'
    for attempt in range(3):
        response = page.goto(url, timeout=90000, wait_until='domcontentloaded')
        for _ in range(12):
            page.wait_for_timeout(2000)
            body = page.inner_text('body')[:1000].lower()
            if ((response and response.status == 429) or re.search(r'error\s*(?:code:?\s*)?1015\b', body)
                    or 'rate limited' in body):
                if attempt == 2:
                    raise RuntimeError(f'第 {number} 页持续限流，保留进度')
                print(f'第 {number} 页限流，420 秒后重试本页', flush=True)
                page.wait_for_timeout(420000)
                break
            if 'access denied' in page.title().lower():
                raise RuntimeError(f'第 {number} 页拒绝访问，保留进度')
            if page.locator('.product').count():
                current = page.locator('.woocommerce-pagination .current').first
                if current.count() and current.inner_text().strip() != str(number):
                    raise RuntimeError(f'第 {number} 页页码不符')
                if page.url.rstrip('/') != url.rstrip('/'):
                    raise RuntimeError(f'第 {number} 页发生跳转')
                count = page.locator('.woocommerce-result-count').first
                if count.count():
                    declared = re.search(r'([\d,]+)\s+results?\b', count.inner_text(), re.I)
                    if declared and int(declared[1].replace(',', '')) != total:
                        raise RuntimeError('目录总数已变化，请使用新的输出文件重新采集')
                if number * PER_PAGE >= total and page.locator('.woocommerce-pagination a.next').count():
                    raise RuntimeError('预计末页仍有下一页，请重新核对总数')
                return page.evaluate(CARDS)
        else:
            raise RuntimeError(f'第 {number} 页没有商品，保留进度')


def validate(rows):
    if not isinstance(rows, list):
        raise ValueError('目录不是数组')
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('name'), str)
                or not row['name'].strip() or type(row.get('in_stock')) is not bool
                or not isinstance(row.get('price'), str) or not isinstance(row.get('url'), str)
                or not row['url'].startswith('https://la-casa-del-habano-nyon.com/en/boutique/')):
            raise ValueError('商品字段不完整，保留上个断点')
        url = row['url'].rstrip('/')
        if url in seen:
            raise ValueError('商品链接重复，保留上个断点')
        seen.add(url)


def save(path, rows):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as f:
        try:
            json.dump(rows, f, ensure_ascii=False, indent=1)
            f.flush()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def collect(path, total, browser_factory=None, *, tracker=False):
    payload = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
    if tracker:
        if payload is None:
            payload = dict(started_at=datetime.now(timezone.utc).isoformat(), total=total, rows=[])
        if not isinstance(payload, dict) or payload.get('total') != total or not payload.get('started_at'):
            raise ValueError('请为本轮带时间戳的采集使用新文件')
        rows = payload.get('rows')
    else:
        rows = payload if path.exists() else []
    validate(rows)
    if total < 1 or len(rows) > total or (len(rows) < total and len(rows) % PER_PAGE):
        raise ValueError('目录数量与断点不符，请核对总数和已完成页')
    if len(rows) == total:
        print(f'已完成 {total} 条，无需重复访问')
        return
    if browser_factory is None:
        from invisible_playwright import InvisiblePlaywright
        browser_factory = InvisiblePlaywright
    with browser_factory() as browser:
        page = browser.new_page()
        while len(rows) < total:
            number = len(rows) // PER_PAGE + 1
            if rows:
                page.wait_for_timeout(12000)
            batch = read_page(page, number, total)
            if len(batch) != min(PER_PAGE, total - len(rows)):
                raise ValueError(f'第 {number} 页商品数量不符，保留上个断点')
            validate(rows + batch)
            for row in batch:
                category = re.search(r'/cigares-cubains/([^/]+)/', row['url'])
                row['brand'] = category[1] if category else ''
            rows.extend(batch)
            save(path, payload if tracker else rows)
            print(f'第 {number} 页，累计 {len(rows)}/{total}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('/tmp/lcdh_cigars.json'))
    parser.add_argument('--total', type=int, default=684, help='本轮分类页标注的商品总数')
    parser.add_argument('--tracker', action='store_true', help='保留首屏采集时间，供 Price Tracker 校验')
    args = parser.parse_args()
    collect(args.output, args.total, tracker=args.tracker)
