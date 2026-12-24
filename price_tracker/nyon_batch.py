"""Nyon publishes a complete verified set in one transaction, never in slices."""
import hashlib
import json

# 459 verified offers in the reviewed 684-card sample. Leave room for growth
# while bounding JSON size and lock duration. Re-evaluate before raising this cap.
MAX_OFFERS = 1200
MIN_OFFERS = 368


def manifest(items):
    """Bind the set to the original cards, independent of local snapshot IDs."""
    cards = {}
    for item in items:
        url = item.url.rstrip('/')
        raw = item.raw_data
        if not url or url in cards or raw.get('delisted'):
            raise ValueError('Duplicate or invalid Nyon offer')
        cards[url] = [raw['title_original'], raw['price_original'], item.in_stock, raw['nyon_target']]
    data = json.dumps(cards, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return {'count': len(cards), 'sha256': hashlib.sha256(data.encode()).hexdigest()}


def validate_batch(source, items, observed, expected):
    """Called under the source lock before any snapshot or watermark update."""
    config = source.config or {}
    minimum = max(config.get('nyon_minimum_items', MIN_OFFERS), config.get('_nyon_size', 0) * 0.8)
    if not minimum <= len(items) <= MAX_OFFERS:
        raise ValueError('Incomplete or oversized Nyon batch')
    actual = manifest(items)
    if actual != expected or type(expected.get('count')) is not int:
        raise ValueError('Nyon batch does not match collection manifest')
    if source.last_scraped == observed and config.get('_nyon_batch') != actual:
        raise ValueError('Conflicting Nyon batch at the same observation time')
    return actual
