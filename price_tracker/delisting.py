"""Only a complete local catalog can establish that an offer disappeared."""
from django.utils import timezone

from .models import PriceSnapshot
from .offers import mismatched_offer


def detect_delistings(source, scraped_combos, *, observed_at=None, snapshot_ids=None):
    observed_at = observed_at or timezone.now()
    today = timezone.localdate(observed_at)
    result = {'newly_delisted': 0, 'already_delisted': 0, 'retried': 0}
    history = PriceSnapshot.objects.filter(source=source, cigar__deleted_at__isnull=True)
    anchor = (source.config or {}).get('_catalog_since')
    if anchor:
        previous = history.filter(scraped_at__gte=anchor, scraped_at__lt=observed_at)
    elif source.last_scraped:
        # All rows verified by one run carry its exact observation timestamp.
        # A legacy timestamp without a matching run safely bootstraps a baseline.
        previous = history.filter(scraped_at=source.last_scraped)
    else:
        # Compatibility for an initial import without a run timestamp.
        day = history.filter(in_stock=True, scraped_date__lt=today).order_by(
            '-scraped_date').values_list('scraped_date', flat=True).first()
        if not day:
            return result
        previous = history.filter(scraped_date=day)

    seen = set()
    for prev in previous.select_related('source', 'cigar').order_by('-scraped_at', '-id'):
        key = (prev.cigar_id, prev.box_size, prev.url)
        if key in seen or key in scraped_combos or key[:2] in scraped_combos:
            continue
        seen.add(key)
        pending = (prev.raw_data or {}).get('_pending_delisting') is True
        if (not prev.in_stock and not pending) or mismatched_offer(prev):
            continue
        latest = history.filter(cigar_id=prev.cigar_id, box_size=prev.box_size,
                                url=prev.url).order_by('-scraped_at', '-id').first()
        if latest.pk != prev.pk:
            result['already_delisted'] += 1
            continue
        raw = dict(prev.raw_data or {})
        if pending and not prev.in_stock:
            # A new complete catalog confirms the continued absence. Retry
            # until the receiving API acknowledges, preserving event time.
            raw.setdefault('_event_at', prev.scraped_at.isoformat())
            history.filter(pk=prev.pk).update(scraped_at=observed_at, raw_data=raw)
            if snapshot_ids is not None:
                snapshot_ids[key] = prev.pk
            result['retried'] += 1
            continue
        raw.pop('_event_at', None)
        raw.update(delisted=True, _pending_delisting=True, delisted_at=observed_at.isoformat(), last_seen=prev.scraped_at.isoformat())
        snap = PriceSnapshot.objects.create(
            source=source, cigar_id=prev.cigar_id, price=prev.price,
            original_price=prev.original_price, currency=prev.currency, price_cny=prev.price_cny,
            box_size=prev.box_size, box_price=prev.box_price, in_stock=False,
            url=prev.url, scraped_date=today, raw_data=raw,
        )
        history.filter(pk=snap.pk).update(scraped_at=observed_at)
        if snapshot_ids is not None:
            snapshot_ids[key] = snap.pk
        result['newly_delisted'] += 1
    return result
