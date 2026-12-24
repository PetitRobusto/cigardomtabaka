"""价格异常检测 — IQR（四分位距）方法"""

import logging
from collections import defaultdict

logger = logging.getLogger(__name__)


def detect_and_mark_group(cigar_id: int, box_size: int) -> int:
    """
    对指定 (cigar_id, box_size) 组内所有 snapshot 做 IQR 异常检测。
    返回标记为异常的条数。
    """
    return detect_and_mark_groups({(cigar_id, box_size)})


def detect_and_mark_groups(groups):
    """Use one rate table for verified Nyon comparisons and preserve other sources."""
    from django.db.models import BooleanField, Case, Value, When
    from price_tracker.models import PriceSnapshot
    from price_tracker.pricing import convert_to_cny, current_rates

    rates = current_rates()
    by_group = defaultdict(list)
    rows = PriceSnapshot.objects.filter(
        cigar_id__in={cid for cid, _ in groups},
    ).annotate(verified=Case(
        When(source__slug='lcdh_nyon', raw_data__has_key='nyon_target', then=Value(True)),
        # Legacy Nyon matches cannot establish a baseline for verified prices.
        When(source__slug='lcdh_nyon', then=Value(None)),
        default=Value(False), output_field=BooleanField(),
    )).order_by('price_cny').values_list(
        'cigar_id', 'box_size', 'id', 'price_cny', 'is_anomalous', 'price', 'currency', 'verified')
    for cid, size, pk, price, marked, amount, currency, verified in rows.iterator():
        if (cid, size) in groups:
            by_group[cid, size].append((pk, price, marked, amount, currency, verified))

    changed = {False: [], True: []}
    for key, observations in by_group.items():
        prices = [row[1] for row in observations if row[1] is not None]
        bounds = _bounds(prices) if len(prices) >= 4 else None
        # Compare verified Nyon offers at a single FX date even when another
        # vendor triggers this recalculation. Never rewrite historical amounts.
        normalized = {}
        if any(row[-1] for row in observations):
            normalized = {pk: convert_to_cny(amount, currency, rates=rates)
                          for pk, _, _, amount, currency, verified in observations if verified is not None}
        comparable = sorted(x for x in normalized.values() if x is not None)
        # Repeated identical quotes (including stock changes) can collapse
        # IQR to zero. Require a >10% deviation from the median as well
        # as an IQR outlier for verified cross-store comparisons only.
        common_bounds = _bounds(comparable, relative_floor=0.10) if len(comparable) >= 4 else None
        for pk, price, marked, _, _, verified in observations:
            if verified:
                price = normalized[pk]
                if price is None or common_bounds is None:
                    continue
                anomalous = price < common_bounds[0] or price > common_bounds[1]
            elif bounds is None:
                anomalous = False
            elif price is None:
                continue
            else:
                anomalous = price < bounds[0] or price > bounds[1]
            if anomalous != marked:
                changed[anomalous].append(pk)
                if anomalous:
                    logger.info('[anomaly] cigar=%s box=%s snap=%s price_cny=%.0f', *key, pk, price)

    for flag, ids in changed.items():
        for pos in range(0, len(ids), 500):
            PriceSnapshot.objects.filter(pk__in=ids[pos:pos + 500]).update(is_anomalous=flag)
    return len(changed[True])


def _bounds(prices, *, relative_floor=0):
    def percentile(data, p):
        """线性插值分位数"""
        k = (len(data) - 1) * p
        f = int(k)
        c = k - f
        if f + 1 < len(data):
            return data[f] + c * (data[f + 1] - data[f])
        return data[f]

    q1 = percentile(prices, 0.25)
    q3 = percentile(prices, 0.75)
    iqr = q3 - q1
    low, high = q1 - 3 * iqr, q3 + 3 * iqr
    if relative_floor:
        median = percentile(prices, 0.5)
        low = min(low, median * (1 - relative_floor))
        high = max(high, median * (1 + relative_floor))
    return low, high


def recalc_all():
    """全量重算所有分组的异常标记"""
    from price_tracker.models import PriceSnapshot

    # 找所有有足够数据的 (cigar_id, box_size) 组合
    groups = (
        PriceSnapshot.objects
        .filter(price_cny__isnull=False)
        .values('cigar_id', 'box_size')
        .distinct()
    )

    total_anomalous = 0
    for g in groups:
        cid = g['cigar_id']
        bs = g['box_size']
        total_anomalous += detect_and_mark_group(cid, bs)

    return total_anomalous


def recalc_for_snapshot(snapshot):
    """单个 snapshot 变更后，重算其所在组"""
    return detect_and_mark_group(snapshot.cigar_id, snapshot.box_size)
