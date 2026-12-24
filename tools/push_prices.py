#!/usr/bin/env python3
"""将本地价格数据推送到生产服务器 API

用法:
  python3 tools/push_prices.py                 # 推送本轮已确认的来源
  python3 tools/push_prices.py -s coh_china    # 推送指定 source
  python3 tools/push_prices.py -a              # 同上
  python3 tools/push_prices.py -a --after-scrape  # 只推爬取成功的源
"""
import os
import sys
import json
import argparse
import hashlib
import tempfile
from time import monotonic
import requests

BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, BASE_DIR)

# 加载 .env（cron 环境没有预设环境变量）
from dotenv import load_dotenv
load_dotenv(os.path.join(BASE_DIR, '.env'))

os.environ['DJANGO_DEBUG'] = 'True'
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'cigardomtabaka_backend.settings')
import django
django.setup()

from price_tracker.models import PriceSource, PriceSnapshot
from datetime import datetime, timedelta
from django.utils import timezone
from price_tracker.presentation import product_name

API_URL = "https://cigardomtabaka.com/api/prices/push-bulk-v2/"
API_KEY = os.environ.get('PRICE_PUSH_API_KEY', '')
STATUS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.scrape_status.json')


def load_status():
    with open(STATUS_FILE) as file:
        status = json.load(file)
    if not isinstance(status, dict) or not status:
        raise ValueError('No completed scrape')
    run_id = os.environ.get('PRICE_PIPELINE_RUN_ID')
    if run_id and any(not isinstance(row, dict) or row.get('run_id') != run_id for row in status.values()):
        raise ValueError('Scrape manifest does not belong to this pipeline run')
    return status


def checkpoint(status, slug, digest, count):
    """Both CLI entry points hold the scrape lock for this entire operation."""
    current = load_status()
    if current != status:
        raise ValueError('Scrape manifest changed during push')
    current[slug].setdefault('acknowledged', {})[digest] = count
    with tempfile.NamedTemporaryFile('w', dir=os.path.dirname(STATUS_FILE), delete=False) as file:
        json.dump(current, file)
    os.replace(file.name, STATUS_FILE)
    status[slug] = current[slug]


def push_source(source_slug, run=None, *, status=None, post=None):
    if run is None:
        run = load_status().get(source_slug)
    if not run or run.get('success') is not True or not run.get('snapshot_ids'):
        return {'error': 'No successful scrape for this source'}
    source = PriceSource.objects.filter(slug=source_slug, active=True).first()
    observed = datetime.fromisoformat(run['observed_at'])
    if not source or source.last_scraped != observed:
        return {'error': 'Scrape superseded or source inactive'}
    ids = run['snapshot_ids']
    snapshots = PriceSnapshot.objects.filter(
        source=source, id__in=ids, scraped_at=observed, cigar__deleted_at__isnull=True,
    ).select_related('cigar').order_by('id')
    items = []
    pending = []
    for snap in snapshots:
        raw = dict(snap.raw_data or {})
        if raw.pop('_pending_delisting', False):
            pending.append(snap)
        raw.pop('_event_at', None)
        raw.pop('price_cny', None)
        items.append({
            'name': raw.pop('_match_name', '') or product_name(snap) or snap.cigar.english_name or snap.cigar.name,
            'price': snap.price, 'original_price': snap.original_price,
            'currency': snap.currency, 'box_size': snap.box_size, 'box_price': snap.box_price,
            'url': snap.url, 'in_stock': snap.in_stock, 'raw_data': raw,
        })
    if len(items) != len(ids):
        return {'error': 'Incomplete or superseded snapshot set'}
    if not API_KEY:
        return {'error': 'PRICE_PUSH_API_KEY missing'}

    # Older v2 servers silently ignore the identity evidence. A separate
    # path makes them reject this batch before writing any prices.
    api_url = API_URL
    batch_size = 500
    nyon_batch = None
    if source_slug == 'lcdh_nyon' and ((source.config or {}).get('_nyon_verified')
                                      or any('nyon_target' in item['raw_data'] for item in items)):
        from price_tracker.nyon_batch import MAX_OFFERS
        nyon_batch = (source.config or {}).get('_nyon_batch')
        if not isinstance(nyon_batch, dict) or nyon_batch.get('count') != len(items) or len(items) > MAX_OFFERS:
            return {'error': 'Missing or incomplete verified Nyon set'}
        batch_size = MAX_OFFERS
        # Rebuild the wire amounts from the latest observed card. A local
        # snapshot may retain yesterday's amount within the dedup tolerance.
        from price_tracker.nyon_catalog import parse_export
        from price_tracker.scrapers.lcdh_nyon import LCDHNyonScraper
        cards = [dict(name=i['raw_data'].get('title_original'), price=i['raw_data'].get('price_original'),
                      in_stock=i['raw_data'].get('stock_original'), url=i['url']) for i in items]
        parsed, excluded = parse_export(LCDHNyonScraper(source), cards)
        if excluded or len(parsed) != len(items):
            return {'error': 'Incomplete Nyon card evidence'}
        for wire, card in zip(items, parsed):
            wire.update(price=card.price, original_price=card.original_price,
                        raw_data=dict(card.raw_data, nyon_target=wire['raw_data'].get('nyon_target')))
        api_url += 'nyon/'

    totals = dict(received=0, matched=0, created=0, skipped=0, errors=0)
    for start in range(0, len(items), batch_size):
        if not timedelta(0) <= timezone.now() - observed <= timedelta(minutes=45):
            return {'error': 'Scrape outside freshness window'}
        if not PriceSource.objects.filter(pk=source.pk, active=True, last_scraped=observed).exists():
            return {'error': 'Superseded scrape'}
        batch = items[start:start + batch_size]
        payload = {'source_slug': source_slug, 'items': batch, 'observed_at': observed.isoformat()}
        if nyon_batch:
            payload['nyon_batch'] = nyon_batch
        digest = hashlib.sha256(json.dumps([api_url, payload], sort_keys=True).encode()).hexdigest()
        label = f'[{source_slug}] {start // batch_size + 1}/{(len(items) + batch_size - 1) // batch_size}'
        if status is not None and run.get('acknowledged', {}).get(digest) == len(batch):
            for key in ('received', 'matched', 'skipped'):
                totals[key] += len(batch)
            print(f'{label} confirmed earlier ({len(batch)})', flush=True)
            continue
        started = monotonic()
        print(f'{label} sending {len(batch)}', flush=True)
        response = (post or requests.post)(
            api_url, json=payload,
            headers={'X-API-Key': API_KEY}, timeout=120, allow_redirects=False,
        )
        if response.status_code == 404:
            return {'error': 'Price push v2 route not found. Check receiver deployment.', 'status': 404}
        response.raise_for_status()
        result = response.json()
        if response.status_code != 200 or not isinstance(result, dict):
            return {'error': 'Invalid push response'}
        if result.get('ok') is False:
            return {'error': 'Batch rejected', 'error_summary': result.get('error_summary', {})}
        if (result.get('ok') is not True or result.get('source') != source_slug
                or any(type(result.get(k)) is not int or result[k] < 0 for k in totals)
                or result['errors'] or result['received'] != len(batch)
                or result['matched'] != len(batch) or result['created'] + result['skipped'] != len(batch)):
            return {'error': 'Invalid push acknowledgement'}
        if status is not None:
            checkpoint(status, source_slug, digest, len(batch))
        print(f'{label} confirmed {len(batch)} in {monotonic() - started:.2f}s', flush=True)
        for key in totals:
            totals[key] += result[key]
    if totals['errors'] or totals['matched'] != totals['received']:
        totals['error'] = 'Some observations were not accepted'
    else:
        for snap in pending:
            raw = dict(snap.raw_data)
            raw.pop('_pending_delisting', None)
            PriceSnapshot.objects.filter(pk=snap.pk, scraped_at=observed).update(raw_data=raw)
    return totals


def push_all(source_slug=None, *, post=None):
    status = load_status()
    slugs = [source_slug] if source_slug else list(status)
    results = {}
    for slug in slugs:
        try:
            results[slug] = push_source(slug, status.get(slug, {}), status=status, post=post)
        except Exception as exc:
            results[slug] = {'error': str(exc)}
        print(f'[{slug}] {results[slug]}')
        if results[slug].get('status') == 404:
            break
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Push confirmed price observations')
    parser.add_argument('--source', '-s')
    parser.add_argument('--all', '-a', action='store_true')
    parser.add_argument('--after-scrape', action='store_true', help='Always enforced')
    args = parser.parse_args()

    from tools.price_lock import run_lock
    with run_lock(STATUS_FILE):
        try:
            with requests.Session() as session:
                results = push_all(args.source, post=session.post)
        except (ValueError, OSError) as exc:
            sys.exit(f'Cannot read scrape status: {exc}')
        sys.exit(1 if any('error' in r for r in results.values()) else 0)
