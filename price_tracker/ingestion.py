"""Unified Price Snapshot ingestion pipeline."""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from math import isfinite
from typing import Iterable

from django.db import connection
from django.db.models import Count
from django.utils import timezone

from .match_cache import MatchCache
from .offers import canonical_url, match_offer, prepare_offer
from .models import PriceSnapshot, PriceSource
from .pricing import convert_to_cny
from .scraper import BaseScraper, ScrapedItem
from .snapshot_decision import decide_snapshot, latest_for_urls

logger = logging.getLogger(__name__)


@dataclass
class IngestionResult:
    source: str
    total_items: int
    matched: int = 0
    created: int = 0
    skipped: int = 0
    delisted: int = 0
    repeated_delistings: int = 0
    errors: int = 0
    complete: bool = False
    error_summary: dict[str, int] = field(default_factory=dict)
    cache_hits: int = 0
    cache_misses: int = 0
    snapshot_ids: dict[tuple, int] = field(default_factory=dict)
    observed_at: datetime | None = None
    unmatched: list[str] = field(default_factory=list)


def ingest_items(
    source: PriceSource,
    items: Iterable[ScrapedItem],
    *,
    mode: str,
    run_delisting: bool = True,
    nyon_batch: dict | None = None,
    today: date | None = None,
    observed_at: datetime | None = None,
) -> IngestionResult:
    """Ingest normalized scraped/pushed/imported price items."""
    item_list = list(items)
    result = IngestionResult(source=source.slug, total_items=len(item_list))
    if not item_list:
        return result
    observed_at = observed_at or timezone.now()
    today = today or timezone.localdate(observed_at)
    if source.last_scraped and observed_at < source.last_scraped:
        raise ValueError('stale observation')
    verified_nyon = False
    if source.slug == 'lcdh_nyon':
        tagged = [isinstance(i.raw_data, dict) and 'nyon_target' in i.raw_data for i in item_list]
        if any(tagged) or (source.config or {}).get('_nyon_verified'):
            # Once switched, an old cron run must not restore a fuzzy URL
            # mapping or mark the intentionally withheld releases as gone.
            if not all(tagged):
                _record_error(result, 'nyon_evidence_required')
                return result
            from .nyon_batch import validate_batch
            try:
                nyon_batch = validate_batch(source, item_list, observed_at, nyon_batch)
            except (ValueError, KeyError, TypeError, AttributeError):
                _record_error(result, 'invalid_nyon_batch')
                return result
            verified_nyon = True
            run_delisting = False
    missing_identity = False
    matcher = BaseScraper(source)
    # The API and the local scraper lock the source before ingestion.
    # Keep imports, large catalogs and URL-less box inference sequential.
    urls = None
    latest = None
    counts = Counter()
    bounded = (verified_nyon or (mode == 'push' and len(item_list) <= 500)
               or (mode == 'scrape' and len(item_list) <= 2000 and all(i.url for i in item_list)))
    if bounded and connection.in_atomic_block:
        try:
            counts = Counter((canonical_url(source.slug, i.url, i.raw_data, i.name), i.box_size)
                             for i in item_list)
        except (ValueError, TypeError, AttributeError):
            # Malformed fields still go through normal per-item validation.
            pass
        else:
            urls = {url for url, _ in counts}
            latest = {}
            ordered_urls = list(urls)
            for start in range(0, len(ordered_urls), 500):
                latest.update(latest_for_urls(source, ordered_urls[start:start + 500]))
    match_cache = MatchCache.for_source(source, urls=urls)
    rates = {}
    refresh_ids = set()
    inserts = {}
    anomaly_groups: set[tuple[int, int | None]] = set()

    for item in item_list:
        try:
            if not item.name:
                result.skipped += 1
                _record_error(result, 'missing_name')
                continue

            if isinstance(item.raw_data, dict) and not isinstance(item.raw_data.get('box_info') or '', str):
                raise ValueError('invalid box info')
            if not prepare_offer(source, item):
                result.skipped += 1
                continue
            if not isinstance(item.in_stock, bool):
                raise TypeError('invalid stock flag')
            if item.price is None and item.in_stock:
                result.skipped += 1
                _record_error(result, 'missing_price')
                continue
            for amount in (item.price, item.original_price, item.box_price):
                if amount is not None and (isinstance(amount, bool) or not isfinite(amount) or amount <= 0):
                    raise ValueError('invalid price')
            if item.box_size is not None and (type(item.box_size) is not int or item.box_size <= 0):
                raise ValueError('invalid box size')
            item.currency = (item.currency or source.currency).strip().upper()
            cigar = match_offer(source, item, match_cache, matcher)

            if cigar is None:
                result.skipped += 1
                result.unmatched.append(_item_label(item))
                _record_error(result, 'unmatched')
                continue

            result.matched += 1

            box_size = _resolve_box_size(cigar, item, mode, result)
            if box_size is _SKIP_ITEM:
                _increment_error(result, 'missing_box_size')
                missing_identity = True
                continue

            key = (cigar.id, box_size, item.url)
            price_cny = _get_price_cny(item, source, rates)
            # Repeated URLs with the same size can mix named and unnamed
            # packages. Keep every read and write for these in input order.
            use_preload = counts[item.url, box_size] == 1
            decision = decide_snapshot(
                source=source,
                cigar=cigar,
                box_size=box_size,
                item=item,
                price_cny=price_cny,
                preloaded=latest if use_preload else None,
            )

            if (mode == 'push' and item.raw_data.get('delisted')
                    and PriceSnapshot.objects.filter(source=source, url=item.url, box_size=box_size,
                                                     cigar__deleted_at__isnull=False).exists()):
                # A shared URL alone cannot identify which model disappeared.
                previous = decision.latest
                last_seen = item.raw_data.get('last_seen')
                prior = (previous.raw_data or {}) if previous else {}
                retry = (prior.get('delisted') and prior.get('last_seen') == last_seen
                         and prior.get('delisted_at') == item.raw_data.get('delisted_at'))
                ambiguous = PriceSnapshot.objects.filter(
                    source=source, url=item.url, box_size=box_size, cigar__deleted_at__isnull=False,
                    scraped_at=last_seen,
                ).exists()
                if (not previous or not last_seen or ambiguous
                        or (not retry and previous.scraped_at.isoformat() != last_seen)):
                    raise ValueError('cannot transfer delisting from deleted model')
            if decision.latest and decision.latest.scraped_at > observed_at:
                raise ValueError('older than latest observation')
            if (mode == 'push' and decision.latest
                    and decision.latest.scraped_at == observed_at
                    and decision.should_create):
                raise ValueError('conflicting observation at same time')
            if not decision.should_create:
                result.skipped += 1
                existing = decision.latest
                raw = dict(existing.raw_data or {})
                # A previously unchanged legacy price still needs the new
                # evidence when the sender serializes this snapshot for push.
                if source.slug == 'hyhpuro' and item.raw_data.get('variant_id'):
                    # Quantity can change without changing the in-stock flag or price.
                    for field in ('title', 'product_id', 'variant_id', 'variant_title', 'product_stock', 'stock'):
                        if field in item.raw_data:
                            raw[field] = item.raw_data[field]
                        else:
                            raw.pop(field, None)
                if verified_nyon:
                    anomaly_groups.add((cigar.id, box_size))
                    for field in ('nyon_target', 'brand', 'product', 'title_original', 'price_original', 'stock_original',
                                  'original_price_text', 'display_currency', 'display_price'):
                        raw[field] = item.raw_data.get(field)
                raw.setdefault('_event_at', existing.scraped_at.isoformat())
                raw['_match_name'] = item.name
                if use_preload and raw == existing.raw_data:
                    if existing.scraped_at != observed_at:
                        refresh_ids.add(existing.pk)
                else:
                    PriceSnapshot.objects.filter(pk=existing.pk).update(scraped_at=observed_at, raw_data=raw)
                result.snapshot_ids[key] = existing.pk
                continue

            decision.raw_data['_event_at'] = observed_at.isoformat()
            decision.raw_data['_match_name'] = item.name
            snap = PriceSnapshot(
                source=source,
                cigar=cigar,
                price=item.price,
                original_price=item.original_price,
                currency=getattr(item, 'currency', None) or source.currency or 'USD',
                price_cny=price_cny,
                box_size=box_size,
                box_price=item.box_price,
                url=item.url,
                in_stock=item.in_stock,
                scraped_date=today,
                scraped_at=timezone.now(),
                raw_data=decision.raw_data,
            )
            if use_preload and connection.features.can_return_rows_from_bulk_insert:
                inserts[key] = snap
            else:
                snap.save(force_insert=True)
                PriceSnapshot.objects.filter(pk=snap.pk).update(scraped_at=observed_at)
                result.snapshot_ids[key] = snap.pk
            result.created += 1
            anomaly_groups.add((cigar.id, box_size))
        except Exception as exc:
            logger.exception('Error ingesting item %s', getattr(item, 'name', '?'))
            result.errors += 1
            _increment_error(result, type(exc).__name__)

    if inserts:
        PriceSnapshot.objects.bulk_create(list(inserts.values()))
        for key, snap in inserts.items():
            result.snapshot_ids[key] = snap.pk
            refresh_ids.add(snap.pk)  # override auto_now_add with the observation time
    refresh = list(refresh_ids)
    for start in range(0, len(refresh), 500):
        PriceSnapshot.objects.filter(pk__in=refresh[start:start + 500]).update(scraped_at=observed_at)
    result.complete = run_delisting and not result.errors and not missing_identity
    if mode == 'scrape' and result.snapshot_ids and result.complete:
        from .delisting import detect_delistings

        delisting_result = detect_delistings(
            source, set(result.snapshot_ids), observed_at=observed_at, snapshot_ids=result.snapshot_ids,
        )
        result.delisted = delisting_result['newly_delisted']
        result.repeated_delistings = delisting_result['retried']

    if urls is not None and len(anomaly_groups) > 1:
        from .anomaly import detect_and_mark_groups

        groups = list(anomaly_groups)
        for start in range(0, len(groups), 250):
            detect_and_mark_groups(set(groups[start:start + 250]))
    elif anomaly_groups:
        from .anomaly import detect_and_mark_group

        for cigar_id, box_size in anomaly_groups:
            detect_and_mark_group(cigar_id, box_size)

    if result.snapshot_ids:
        result.observed_at = observed_at
        fields = ['last_scraped']
        config = dict(source.config or {})
        if mode == 'scrape':
            # Carry a complete baseline through partial runs. The snapshot
            # timestamps for unchanged offers move forward on every sighting.
            if result.complete or not config.get('_catalog_since'):
                config['_catalog_since'] = observed_at.isoformat()
            count = len(result.snapshot_ids) - result.delisted - result.repeated_delistings
            if result.complete or count > config.get('_catalog_size', 0):
                config['_catalog_size'] = count
        if verified_nyon:
            config['_nyon_verified'] = True
            config['_nyon_batch'] = nyon_batch
            config['_nyon_size'] = max(config.get('_nyon_size', 0), len(item_list))
        if config != source.config and (mode == 'scrape' or verified_nyon):
            source.config = config
            fields.append('config')
        source.last_scraped = observed_at
        source.save(update_fields=fields)

    result.cache_hits = match_cache.hits
    result.cache_misses = match_cache.misses
    return result


_SKIP_ITEM = object()


def _resolve_box_size(cigar, item: ScrapedItem, mode: str, result: IngestionResult):
    if item.box_size is not None:
        return item.box_size

    if mode == 'push':
        return None
    if item.url:
        # Product URLs can contain both individual sticks and boxes. A size
        # from another store cannot establish this offer's actual package.
        result.skipped += 1
        return _SKIP_ITEM

    known_sizes = (
        PriceSnapshot.objects
        .filter(cigar=cigar, box_size__isnull=False)
        .values('box_size')
        .annotate(cnt=Count('id'))
        .order_by('-cnt')
    )
    unique_sizes = [s['box_size'] for s in known_sizes]
    if len(unique_sizes) == 1:
        logger.info(
            '[boxsize-infer] %s -> %s box_size=%s',
            item.name,
            cigar.english_name,
            unique_sizes[0],
        )
        return unique_sizes[0]

    result.skipped += 1
    if not unique_sizes:
        logger.debug('[boxsize-skip] %s: no known box_size in DB', item.name)
    else:
        logger.debug('[boxsize-skip] %s: multiple box_size %s', item.name, unique_sizes)
    return _SKIP_ITEM


def _get_price_cny(item: ScrapedItem, source: PriceSource, rates=None) -> float | None:
    price_cny = getattr(item, 'price_cny', None)
    if price_cny is None and isinstance(item.raw_data, dict):
        price_cny = item.raw_data.get('price_cny')
    if price_cny is not None:
        return price_cny
    if item.price is None:
        return None
    currency = getattr(item, 'currency', None) or source.currency or 'USD'
    return convert_to_cny(item.price, currency, rates=rates)


def _record_error(result: IngestionResult, error_type: str) -> None:
    result.errors += 1
    _increment_error(result, error_type)


def _increment_error(result: IngestionResult, error_type: str) -> None:
    classified = sum(
        count for key, count in result.error_summary.items()
        if key != 'other'
    )
    if classified >= 5:
        result.error_summary['other'] = result.error_summary.get('other', 0) + 1
        return

    result.error_summary[error_type] = result.error_summary.get(error_type, 0) + 1


def _item_label(item: ScrapedItem) -> str:
    if isinstance(item.raw_data, dict):
        brand = item.raw_data.get('brand')
        if brand:
            return f'{brand}: {item.name}'
    return item.name
