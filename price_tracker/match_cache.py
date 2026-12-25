"""URL/product match cache for Price Snapshot ingestion."""
import logging
from collections import defaultdict
from typing import TYPE_CHECKING

from cigars.models import Cigar

from .matcher import _basic_normalize
from .models import PriceSnapshot, PriceSource
from .nyon_matching import portable_fields

if TYPE_CHECKING:
    from .scraper import ScrapedItem

logger = logging.getLogger(__name__)


class MatchCache:
    """Cache historical URL/product matches for one price source."""

    def __init__(self, cache: dict[tuple[str, str], int]):
        self._cache = cache
        self._archived = defaultdict(set)
        self._live_index = None
        self._cigars = None
        self._hits = 0
        self._misses = 0
        self._slug = None

    @classmethod
    def for_source(cls, source: PriceSource, *, urls=None) -> "MatchCache":
        """Build a cache from historical snapshots for one source."""
        cache: dict[tuple[str, str], int] = {}
        products = defaultdict(set)
        ids_by_url: dict[str, set[int]] = defaultdict(set)

        archived = defaultdict(set)
        snapshots = PriceSnapshot.objects.filter(source=source, url__gt='').order_by().values(
            'url', 'raw_data', 'cigar_id', 'cigar__deleted_at', 'cigar__brand',
            'cigar__english_name', 'cigar__status', 'cigar__release_type', 'cigar__release_name')
        if urls is None:
            rows = snapshots.iterator()
        else:
            urls = list(urls)
            rows = (row for start in range(0, len(urls), 500)
                    for row in snapshots.filter(url__in=urls[start:start + 500]).iterator())
        for snap in rows:
            url = snap['url']
            cigar_id = snap['cigar_id']
            ids_by_url[url].add(cigar_id)

            raw_data = snap['raw_data'] or {}
            product = raw_data.get('product', '') if isinstance(raw_data, dict) else ''
            if snap['cigar__deleted_at']:
                if source.slug == 'lcdh_nyon':
                    identity = portable_fields(
                        snap['cigar__brand'], snap['cigar__english_name'],
                        snap['cigar__status'], snap['cigar__release_type'])
                else:
                    identity = (_basic_normalize(snap['cigar__brand']),
                                _basic_normalize(snap['cigar__english_name']), snap['cigar__status'],
                                snap['cigar__release_type'], snap['cigar__release_name'])
                archived[(url, '')].add(identity)
                if product:
                    archived[(url, product)].add(identity)
            if product:
                products[(url, product)].add(cigar_id)
        for key, ids in products.items():
            if len(ids) == 1:
                cache[key] = next(iter(ids))

        # Legacy rows may not have raw_data["product"].  Only expose a pure URL
        # key when the URL maps to exactly one cigar; otherwise it can cross-match
        # brand/category pages that contain multiple products.
        for url, cigar_ids in ids_by_url.items():
            if len(cigar_ids) == 1:
                cache.setdefault((url, ''), next(iter(cigar_ids)))

        logger.info(
            '[match-cache] loaded %d URL/product mappings for %s',
            len(cache),
            source.slug,
        )
        result = cls(cache)
        result._archived = archived
        result._slug = source.slug
        if urls is not None:
            # Keep all IDs above for ambiguity checks, even after a deletion.
            result._cigars = Cigar.objects.filter(deleted_at__isnull=True).only('id').in_bulk(
                set(cache.values()))
        return result

    def get(self, item: "ScrapedItem") -> Cigar | None:
        """Return cached cigar for an item, or None on miss/stale entries."""
        if not item.url:
            self._misses += 1
            return None

        product = item.raw_data.get('product', '') if isinstance(item.raw_data, dict) else ''
        key = (item.url, product or '')
        cigar_id = self._cache.get(key)
        if cigar_id is None:
            self._misses += 1
            return None

        try:
            cigar = (self._cigars[cigar_id] if self._cigars is not None
                     else Cigar.objects.get(id=cigar_id, deleted_at__isnull=True))
        except (KeyError, Cigar.DoesNotExist):
            self._cache.pop(key, None)
            self._misses += 1
            logger.debug('[match-cache] stale cigar_id=%s for key=%s', cigar_id, key)
            return None

        self._hits += 1
        return cigar

    def accepts_replacement(self, item, candidate, catalog):
        # Never move a retired URL to a fuzzy sibling. Explicit vendor aliases
        # are resolved before cache lookup. Keep shared product keys separate.
        product = item.raw_data.get('product') or ''
        old = self._archived.get((item.url, product)) or self._archived.get((item.url, ''))
        if not old:
            return True

        if self._slug == 'lcdh_nyon':
            def identity(cigar):
                return portable_fields(cigar.brand, cigar.english_name,
                                       cigar.status, cigar.release_type)
        else:
            def identity(cigar):
                return (_basic_normalize(cigar.brand), _basic_normalize(cigar.english_name),
                        cigar.status, cigar.release_type, cigar.release_name)

        key = identity(candidate)
        if not key[0] or not key[1] or old != {key}:
            return False
        if self._live_index is None:
            self._live_index = defaultdict(set)
            for cigar in catalog:
                if cigar.deleted_at is None:
                    self._live_index[identity(cigar)].add(cigar.pk)
        return self._live_index[key] == {candidate.pk}

    @property
    def hits(self) -> int:
        return self._hits

    @property
    def misses(self) -> int:
        return self._misses
