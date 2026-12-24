"""价格数据推送 API — 仅 DEBUG=False 时可用"""
import json
import logging
import os
from datetime import timedelta
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from functools import wraps

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from price_tracker.ingestion import ingest_items
from price_tracker.models import PriceSource
from price_tracker.nyon_batch import MAX_OFFERS
from price_tracker.scraper import ScrapedItem

logger = logging.getLogger(__name__)


def require_api_key(view_func):
    """X-API-Key 认证装饰器"""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        api_key = os.environ.get('PRICE_PUSH_API_KEY', '')
        if not api_key:
            return JsonResponse({'error': 'Forbidden'}, status=403)
        request_key = request.headers.get('X-API-Key', '')
        if request_key != api_key:
            return JsonResponse({'error': 'Invalid API key'}, status=403)
        return view_func(request, *args, **kwargs)
    return wrapper


@csrf_exempt
@require_POST
@require_api_key
def push_bulk(request, *, nyon_catalog=False):
    """批量接收爬虫价格数据

    POST /api/prices/push-bulk-v2/
    Header: X-API-Key: <secret>
    Body: {"source_slug": "coh_china", "items": [...]}
    """
    try:
        body = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    if not isinstance(body, dict) or not isinstance(body.get('source_slug'), str):
        return JsonResponse({'error': 'Invalid source'}, status=400)
    source_slug = body.get('source_slug', '').strip()
    items_data = body.get('items', [])

    if not source_slug:
        return JsonResponse({'error': 'source_slug is required'}, status=400)
    if not isinstance(items_data, list):
        return JsonResponse({'error': 'items must be a list'}, status=400)
    limit = MAX_OFFERS if nyon_catalog else 500
    if len(items_data) > limit:
        return JsonResponse({'error': f'Too many items (max {limit})'}, status=400)
    if nyon_catalog and not isinstance(body.get('nyon_batch'), dict):
        return JsonResponse({'error': 'Missing Nyon manifest'}, status=400)

    try:
        observed = parse_datetime(body.get('observed_at', ''))
    except (ValueError, TypeError):
        observed = None
    if not observed or timezone.is_naive(observed) or not (
        (timedelta() if nyon_catalog else -timedelta(minutes=1)) <= timezone.now() - observed <= timedelta(minutes=45)
    ):
        return JsonResponse({'error': 'Invalid or expired observation'}, status=400)
    if not items_data or any(not isinstance(row, dict) or type(row.get('in_stock')) is not bool
                             for row in items_data):
        return JsonResponse({'error': 'Explicit stock state required'}, status=400)

    source = PriceSource.objects.filter(slug=source_slug, active=True).first()
    if not source:
        return JsonResponse({'error': f'Unknown source: {source_slug}'}, status=400)

    for row in items_data:
        raw = row.get('raw_data') or {}
        if (not nyon_catalog and source_slug == 'lcdh_nyon' and isinstance(raw, dict)
                and 'nyon_target' in raw):
            return JsonResponse({'error': 'Use verified Nyon endpoint'}, status=400)
        if nyon_catalog and (source_slug != 'lcdh_nyon' or not isinstance(raw, dict) or 'nyon_target' not in raw):
            return JsonResponse({'error': 'Verified Nyon catalog required'}, status=400)
        if (not isinstance(raw, dict) or (row['in_stock'] and raw.get('delisted'))
                or not isinstance(row.get('url', ''), str)
                or not isinstance(row.get('name'), str)
                or not isinstance(row.get('currency'), str)
                or not row['currency'].strip()):
            return JsonResponse({'error': 'Invalid observation'}, status=400)
    items = [_parse_push_item(item_data, source) for item_data in items_data]
    with transaction.atomic():
        # Acquire SQLite's write lock before testing the watermark.
        PriceSource.objects.filter(pk=source.pk).update(last_scraped=F('last_scraped'))
        source.refresh_from_db()
        if observed and source.last_scraped and observed < source.last_scraped:
            return JsonResponse({'error': 'Superseded observation'}, status=409)
        result = ingest_items(source, items, mode='push', run_delisting=False, observed_at=observed,
                              nyon_batch=body.get('nyon_batch') if nyon_catalog else None)
        if result.errors or result.matched != len(items):
            transaction.set_rollback(True)
            result.created = 0

    return JsonResponse({
        'ok': not result.errors and result.matched == len(items),
        'source': source_slug,
        'received': len(items_data),
        'matched': result.matched,
        'created': result.created,
        'skipped': result.skipped,
        'delisted': result.delisted,
        'errors': result.errors,
        'error_summary': result.error_summary,
        'cache_hits': result.cache_hits,
        'cache_misses': result.cache_misses,
    })


def _parse_push_item(item_data, source: PriceSource) -> ScrapedItem:
    """Convert one push payload row to ScrapedItem."""
    data = item_data if isinstance(item_data, dict) else {}
    raw_data = data.get('raw_data', {})
    if not isinstance(raw_data, dict):
        raw_data = {}

    item = ScrapedItem(
        name=data.get('name', ''),
        price=data.get('price'),
        original_price=data.get('original_price'),
        box_size=data.get('box_size'),
        box_price=data.get('box_price'),
        url=data.get('url', ''),
        in_stock=data.get('in_stock', True),
        currency=data.get('currency', source.currency or 'USD'),
        raw_data=raw_data,
    )
    raw_data.pop('price_cny', None)
    raw_data.pop('_pending_delisting', None)
    return item
