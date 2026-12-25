"""Collect the public Nyon category into a resumable file, outside the price lock."""
import argparse
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from price_tracker.nyon_pages import PER_PAGE, check_pages, page_digest

BASE = 'https://la-casa-del-habano-nyon.com/en/categorie-produit/cigares-cubains/'
CARDS = r"""() => Array.from(document.querySelectorAll('.product'), card => {
    const flags = ['instock', 'outofstock'].filter(s => card.classList.contains(s));
    return {
        name: card.querySelector('.woocommerce-loop-product__title')?.innerText.trim(),
        price: card.querySelector('.price')?.innerText.replace(/\s+/g, ' ').trim() || '',
        in_stock: flags.length === 1 ? flags[0] === 'instock' : null,
        url: card.querySelector('a[href*="/boutique/"]')?.href
    };
})"""


class CatalogBlocked(RuntimeError):
    pass


CHALLENGE_POLL_MS = 3000
CHALLENGE_MAX_POLLS = 20
BLOCKED_TITLE_RE = re.compile(
    r'access denied|just a moment|rate limited|error 1015|too many requests|attention required|403 forbidden',
    re.I,
)


def _last_navigation_response(responses, url, fallback):
    for response in reversed(responses):
        try:
            if str(response.url or '').rstrip('/') == url.rstrip('/'):
                return response
        except Exception:
            continue
    return responses[-1] if responses else fallback


def _is_challenge(response, title):
    lowered = (title or '').lower()
    if 'just a moment' in lowered or 'checking your browser' in lowered:
        return True
    if response is not None:
        try:
            mitigated = str((response.headers or {}).get('cf-mitigated') or '').lower()
        except Exception:
            mitigated = ''
        return mitigated == 'challenge'
    return False


def _settle_challenge(page, url, response, responses):
    """Wait for a managed Cloudflare challenge to reload the real page."""
    if not _is_challenge(response, page.title()):
        return response
    for _ in range(CHALLENGE_MAX_POLLS):
        latest = _last_navigation_response(responses, url, response)
        title = page.title()
        if not _is_challenge(latest, title):
            if getattr(latest, 'status', None) == 200:
                return latest
            if getattr(latest, 'status', None) in (403, 429, 503) or BLOCKED_TITLE_RE.search(title or ''):
                return latest
        page.wait_for_timeout(CHALLENGE_POLL_MS)
    return _last_navigation_response(responses, url, response)


def read_page(page, number, total, *, tracker=False):
    url = BASE if number == 1 else f'{BASE}page/{number}/'
    responses = []

    def observe(response):
        try:
            if response.request.is_navigation_request() and response.frame == page.main_frame:
                responses.append(response)
        except Exception:
            pass

    page.on('response', observe)
    try:
        response = page.goto(url, timeout=45000, wait_until='domcontentloaded')
        response = _settle_challenge(page, url, response, responses)
    finally:
        page.remove_listener('response', observe)
    if response:
        reason = {403: '拒绝访问', 429: '限流'}.get(response.status)
        if str((response.headers or {}).get('cf-mitigated') or '').lower() == 'challenge':
            reason = 'Cloudflare 验证页'
        if reason:
            raise CatalogBlocked(f'第 {number} 页 HTTP {response.status}，{reason}')
    if not response or response.status != 200:
        raise RuntimeError(f'第 {number} 页 HTTP {response.status if response else "无响应"}，停止本轮')
    if page.url.rstrip('/') != url.rstrip('/'):
        raise RuntimeError(f'第 {number} 页发生跳转')
    if BLOCKED_TITLE_RE.search(page.title() or ''):
        raise CatalogBlocked(f'第 {number} 页访问受限')
    page.locator('.product').first.wait_for(state='attached', timeout=15000)
    current = page.locator('.woocommerce-pagination .current').first
    count = page.locator('.woocommerce-result-count').first
    declared = None
    if count.count():
        declared = re.search(r'([\d,]+)\s+results?\b', count.inner_text(), re.I)
    if declared:
        reported = int(declared[1].replace(',', ''))
        if total is not None and reported != total:
            raise RuntimeError('目录总数变化，停止本轮')
        total = reported
    elif tracker or total is None:
        raise RuntimeError('无法确认目录总数')
    if total < 1 or total > 2400:
        raise RuntimeError('目录总数异常')
    if current.count():
        if current.inner_text().strip() != str(number):
            raise RuntimeError(f'第 {number} 页页码不符')
    elif tracker and total > PER_PAGE:
        raise RuntimeError('缺少当前页码')
    has_next = bool(page.locator('.woocommerce-pagination a.next').count())
    if has_next and number * PER_PAGE >= total:
        raise RuntimeError('预计末页仍有下一页')
    if tracker and not has_next and number * PER_PAGE < total:
        raise RuntimeError('目录中途缺少下一页')
    return page.evaluate(CARDS), total


@contextmanager
def public_browser():
    """Use a fresh direct patched-Firefox session; Nyon rejects shared CDP Chrome."""
    from importlib.metadata import version
    from invisible_playwright import InvisiblePlaywright
    print(f'[lcdh_nyon] category / invisible-playwright {version("invisible-playwright")} / Firefox direct', flush=True)
    with InvisiblePlaywright(headless=True, locale='en-US') as browser:
        context = browser.new_context(locale='en-US')
        try:
            yield context
        finally:
            context.close()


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


def collect(path, total=None, browser_factory=None, *, tracker=False):
    payload = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
    if tracker:
        if payload is None:
            payload = dict(started_at=datetime.now(timezone.utc).isoformat(), total=total, rows=[], pages=[])
        else:
            if not isinstance(payload, dict) or not payload.get('started_at') or not payload.get('rows'):
                raise ValueError('请为本轮带时间戳的采集使用新文件')
            check_pages(payload)
            if total is not None and payload['total'] != total:
                raise ValueError('断点总数不符')
            total = payload['total']
        rows = payload.get('rows')
    else:
        rows = payload if path.exists() else []
    validate(rows)
    if total is None and rows:
        raise ValueError('非正式目录续采请指定总数')
    if total is not None and (total < 1 or len(rows) > total or (len(rows) < total and len(rows) % PER_PAGE)):
        raise ValueError('目录数量与断点不符，请核对总数和已完成页')
    if len(rows) == total:
        print(f'已完成 {total} 条，无需重复访问')
        return
    with (browser_factory or public_browser)() as browser:
        page = browser.new_page()
        while total is None or len(rows) < total:
            number = len(rows) // PER_PAGE + 1
            if rows:
                page.wait_for_timeout(12000)
            batch, total = read_page(page, number, total, tracker=tracker)
            if len(batch) != min(PER_PAGE, total - len(rows)):
                raise ValueError(f'第 {number} 页商品数量不符，保留上个断点')
            validate(rows + batch)
            for row in batch:
                category = re.search(r'/cigares-cubains/([^/]+)/', row['url'])
                row['brand'] = category[1] if category else ''
            if tracker:
                payload['total'] = total
                payload['pages'].append(page_digest(payload['started_at'], total, number, batch))
            rows.extend(batch)
            save(path, payload if tracker else rows)
            print(f'第 {number} 页，累计 {len(rows)}/{total}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('/tmp/lcdh_cigars.json'))
    parser.add_argument('--total', type=int, help='本轮分类页标注的商品总数')
    parser.add_argument('--tracker', action='store_true', help='保留首屏采集时间，供 Price Tracker 校验')
    args = parser.parse_args()
    try:
        collect(args.output, args.total, tracker=args.tracker)
    except CatalogBlocked as exc:
        sys.exit(f'[lcdh_nyon] Nyon blocked: {exc}，本轮停止，未导入或推送')
