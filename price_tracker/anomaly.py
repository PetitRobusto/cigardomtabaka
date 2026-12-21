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
    """Read only numeric fields, then apply the same IQR to each touched group."""
    from price_tracker.models import PriceSnapshot

    by_group = defaultdict(list)
    rows = PriceSnapshot.objects.filter(
        cigar_id__in={cid for cid, _ in groups},
    ).order_by('price_cny').values_list('cigar_id', 'box_size', 'id', 'price_cny', 'is_anomalous')
    for cid, size, pk, price, marked in rows.iterator():
        if (cid, size) in groups:
            by_group[cid, size].append((pk, price, marked))

    changed = {False: [], True: []}
    for key, observations in by_group.items():
        prices = [price for _, price, _ in observations if price is not None]
        bounds = _bounds(prices) if len(prices) >= 4 else None
        for pk, price, marked in observations:
            if bounds is None:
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


def _bounds(prices):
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
    return q1 - 3 * iqr, q3 + 3 * iqr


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
