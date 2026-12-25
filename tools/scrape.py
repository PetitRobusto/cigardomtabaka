#!/usr/bin/env python3
"""爬取所有活跃源的价格数据 → 存入本地开发库。不推送！

用法:
  python3 tools/scrape.py              # 并行爬全部活跃源
  python3 tools/scrape.py -s cigarone  # 爬指定源（调试用）

退出码：
  0 = 全部成功
  1 = 部分或全部失败
  2 = 无活跃源

爬取完成后写 tools/.scrape_status.json，push_prices.py 用 --after-scrape 读取。
"""

import os
import sys
import time
import json
import argparse
import tempfile
from pathlib import Path
import urllib.error
import urllib.request
import concurrent.futures

BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, BASE_DIR)

from dotenv import dotenv_values, load_dotenv
load_dotenv(os.path.join(BASE_DIR, '.env'))


def _load_scraper_credentials():
    path = Path(__file__).with_name('.price_tracker.env')
    if (path.parents[1] / '.price-release').is_file():
        path = path.parents[1] / '.runtime-tools' / path.name
        if not path.is_file():
            raise FileNotFoundError('Missing private worker config')
    if not path.exists():
        return
    if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid():
        raise PermissionError('Private scraper config must be owner-only (chmod 600)')
    values = dotenv_values(path, interpolate=False)
    for key in ('COH_USERNAME', 'COH_PASSWORD', 'LCDH_DL_EMAIL', 'LCDH_DL_PW'):
        if values.get(key):
            os.environ.setdefault(key, values[key])


os.environ['DJANGO_DEBUG'] = 'True'
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'cigardomtabaka_backend.settings')
import django
django.setup()

from price_tracker.scraper import run_scrape_sync
from price_tracker.scrapers import list_scrapers
from price_tracker.models import PriceSource

SKIP_SLUGS = {'egm', 'ihavanas', 'online_cigars', 'coh'}
SKIP_SCRAPERS = {'test'}  # 去掉测试源，防止拖慢全量爬取
RETRY_COUNT = 1
STATUS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.scrape_status.json')

CDP_URL = 'http://127.0.0.1:9222'
NYON_HOST = 'la-casa-del-habano-nyon.com'


def _is_stale_nyon_target(target: dict) -> bool:
    """Return True for old Nyon tabs that can make CDP attach sluggish."""
    if target.get('type') != 'page':
        return False
    url = str(target.get('url') or '').lower()
    title = str(target.get('title') or '').lower()
    if not url or url == 'about:blank':
        return False
    return NYON_HOST in url or ('429' in title and NYON_HOST in url)


def _cdp_json(path: str, timeout: float = 5):
    with urllib.request.urlopen(f'{CDP_URL}{path}', timeout=timeout) as resp:
        body = resp.read().decode('utf-8')
    return json.loads(body) if body else None


def _cleanup_stale_nyon_tabs() -> int:
    """Close stale Nyon page targets before the cron scrape attaches Playwright."""
    try:
        targets = _cdp_json('/json/list') or []
    except (OSError, urllib.error.URLError, TimeoutError) as e:
        print(f'⚠️  CDP 9222 不可用，跳过 Nyon tab 清理: {e}')
        return 0

    closed = 0
    for target in targets:
        if not _is_stale_nyon_target(target):
            continue
        target_id = target.get('id')
        if not target_id:
            continue
        try:
            urllib.request.urlopen(f'{CDP_URL}/json/close/{target_id}', timeout=5).read()
            closed += 1
        except (OSError, urllib.error.URLError, TimeoutError) as e:
            print(f'⚠️  关闭旧 Nyon tab 失败 {target_id}: {e}')
    if closed:
        print(f'🧹 已关闭 {closed} 个旧 Nyon CDP tab')
        time.sleep(2)
    return closed


def _write_scrape_status(results: dict) -> None:
    status = {}
    for slug, r in results.items():
        if isinstance(r, dict):
            status[slug] = {
                'run_id': os.environ.get('PRICE_PIPELINE_RUN_ID'),
                'worker_sha': os.environ.get('PRICE_WORKER_SHA'),
                'success': 'error' not in r and bool(r.get('snapshot_ids') and r.get('observed_at')),
                'catalog_complete': r.get('catalog_complete', False),
                'error': r.get('error'),
                'observed_at': r.get('observed_at'),
                'snapshot_ids': r.get('snapshot_ids', []),
                'errors': r.get('errors', 0),
                'error_summary': r.get('error_summary', {}),
                'time': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'new': r.get('created', 0),
                'matched': r.get('matched', 0),
                'skipped': r.get('skipped', 0),
            }
    with tempfile.NamedTemporaryFile('w', dir=Path(STATUS_FILE).parent, delete=False) as f:
        json.dump(status, f)
    os.replace(f.name, STATUS_FILE)


def _begin_run():
    # Caller holds the lock. Even a local configuration error invalidates the last run.
    _write_scrape_status({})
    _load_scraper_credentials()


def scrape_source(slug: str) -> dict:
    """爬取单个源，带重试。Nyon 用独立 asyncio 避免死锁。"""
    for attempt in range(RETRY_COUNT + 1):
        try:
            result = run_scrape_sync(slug)
        except Exception as e:
            result = {'error': str(e)}

        if 'error' not in result:
            if not result.get('catalog_complete'):
                print(f'[{slug}] 目录不完整，仅同步确认记录，未推断下架。错误 {result.get("error_summary")}')
            return result

        if slug == 'lcdh_nyon' and 'Nyon blocked' in result['error']:
            print(f"[{slug}] {result['error']}，等待下次计划任务")
            return result
        if attempt < RETRY_COUNT:
            print(f'[{slug}] 重试 {attempt+1}/{RETRY_COUNT}: {result["error"]}')
            time.sleep(5)
        else:
            print(f'[{slug}] 失败: {result["error"]}')
            return result

    return {'error': 'unknown'}


MIN_FREE_GB = 2


def _check_disk():
    """返回根分区空闲 GB，失败返回 None"""
    try:
        stat = os.statvfs('/')
        return (stat.f_bavail * stat.f_frsize) / (1024 ** 3)
    except Exception:
        return None


def scrape_all(exclude_sources: set[str] | None = None) -> dict:
    """Nyon 单独复用 CDP，其它活跃源继续并行爬取。"""
    exclude_sources = exclude_sources or set()
    # ⛔ 磁盘防线：< 2G 直接退出，避免 Chromium EPIPE
    free_gb = _check_disk()
    if free_gb is not None and free_gb < MIN_FREE_GB:
        print(f'⛔ 磁盘仅剩 {free_gb:.1f}G，低于 {MIN_FREE_GB}G 阈值，跳过爬取')
        sources = list(
            PriceSource.objects.filter(active=True)
            .exclude(slug__in=SKIP_SLUGS)
            .exclude(scraper_class__in=SKIP_SCRAPERS)
        )
        _write_scrape_status({s.slug: {'error': 'disk low'} for s in sources})
        return {}, len(sources)  # 返回全部失败

    sources = [
        s.slug for s in PriceSource.objects.filter(active=True)
        .exclude(slug__in=SKIP_SLUGS)
        .exclude(scraper_class__in=SKIP_SCRAPERS)
    ]
    sources = [slug for slug in sources if slug not in exclude_sources]
    if not sources:
        print('无活跃爬虫源')
        return {}, 1

    # Start slow paginated sources first within the hourly worker budget.
    sources.sort(key=lambda slug: slug not in {'hyhpuro', 'coh_china'})
    list_scrapers()  # load registry before starting parallel workers
    start = time.time()
    results = {}

    def checkpoint(slug, result):
        results[slug] = result
        if os.environ.get('PRICE_PIPELINE_RUN_ID'):
            # A killed worker must never erase its peers' completed observations.
            pending = {key: {'error': 'incomplete'} for key in sources if key not in results}
            _write_scrape_status({**results, **pending})

    # Nyon 依赖 Hermes CDP Chrome 的 Cloudflare 会话，先独占 9222 跑完，
    # 避免和其它 CDP 爬虫并发打开页面互相抢 context/tab。
    nyon_slug = 'lcdh_nyon'
    if nyon_slug in sources:
        sources.remove(nyon_slug)
        print('=== 单独爬取 lcdh_nyon（CDP 复用） ===')
        _cleanup_stale_nyon_tabs()
        r = scrape_source(nyon_slug)
        checkpoint(nyon_slug, r)
        elapsed = time.time() - start
        if 'error' in r:
            print(f'  [{nyon_slug}] ❌ {r["error"]} ({elapsed:.0f}s)')
        else:
            print(f'  [{nyon_slug}] ✅ new={r.get("created",0)} '
                  f'skip={r.get("skipped",0)} match={r.get("matched",0)} '
                  f'({elapsed:.0f}s)')

    print(f'=== 并行爬取 {len(sources)} 个源（max 2 workers） ===')
    max_workers = min(2, len(sources)) if sources else 1
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(scrape_source, slug): slug for slug in sources}
        for future in concurrent.futures.as_completed(futures):
            slug = futures[future]
            try:
                r = future.result()
            except Exception as e:
                r = {'error': str(e)}
            checkpoint(slug, r)

            elapsed = time.time() - start
            if 'error' in r:
                print(f'  [{slug}] ❌ {r["error"]} ({elapsed:.0f}s)')
            else:
                print(f'  [{slug}] ✅ new={r.get("created",0)} '
                      f'skip={r.get("skipped",0)} match={r.get("matched",0)} '
                      f'({elapsed:.0f}s)')

    elapsed = time.time() - start
    total_created = sum(
        r.get('created', 0) for r in results.values()
        if isinstance(r, dict)
    )
    errors = sum(
        1 for r in results.values()
        if isinstance(r, dict) and 'error' in r
    )

    # 写状态文件
    try:
        _write_scrape_status(results)
    except Exception as e:
        print(f'⚠️  写状态文件失败: {e}')
        errors += 1

    print(f'\n=== 爬取完成 ({elapsed:.0f}s) ===')
    print(f'  源: {len(results)}  新增: {total_created}  失败: {errors}')
    if errors:
        failed_list = [s for s, r in results.items() if isinstance(r, dict) and 'error' in r]
        print(f'  失败源: {", ".join(failed_list)}')
    return results, errors


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='爬取价格数据到本地DB')
    parser.add_argument('--source', '-s', help='只爬指定源')
    parser.add_argument('--exclude', action='append', default=[], help='排除指定源，可重复')
    parser.add_argument('--nyon-catalog', type=Path, help='使用本轮带采集时间的尼翁目录')
    args = parser.parse_args()
    if args.nyon_catalog and (args.source != 'lcdh_nyon' or args.exclude):
        parser.error('--nyon-catalog 只能搭配 -s lcdh_nyon')

    from tools.price_lock import run_lock
    with run_lock(STATUS_FILE):
        _begin_run()
        if args.source:
            free = _check_disk()
            if free is not None and free < MIN_FREE_GB:
                sys.exit('Insufficient disk space')
            if args.nyon_catalog:
                from price_tracker.nyon_catalog import ingest_export
                r = ingest_export(args.nyon_catalog)
            else:
                r = scrape_source(args.source)
            _write_scrape_status({args.source: r})
            print({k: v for k, v in r.items() if k != 'snapshot_ids'})
            sys.exit(1 if 'error' in r else 0)
        results, errors = scrape_all(exclude_sources=set(args.exclude))
        if errors and results and os.environ.get('PRICE_PIPELINE_LOCK') == '9':
            with open(STATUS_FILE) as manifest:
                if any(row['success'] for row in json.load(manifest).values()):
                    sys.exit(3)
        sys.exit(1 if errors else 0)
