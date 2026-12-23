"""共享定价工具 — 均价算法、CNY 换算

本模块是 price_tracker 所有价格计算的唯一入口，禁止在 views/scraper/commands 中
各自实现除法或汇率换算。

Usage:
    from price_tracker.pricing import per_stick, avg_per_stick, convert_to_cny

    # 单支 CNY 价格
    ps = per_stick(price_cny=6857.19, box_size=25)  # → round(6857.19/25, 2) = 274.29

    # 多来源均价
    sources = [
        {'price_cny': 700, 'box_size': 25},
        {'price_cny': 685, 'box_size': 25},
    ]
    avg = avg_per_stick(sources)  # → round((28.0 + 27.4) / 2, 2) = 27.7

    # CNY 换算（按有效来源汇率）
    cny = convert_to_cny(price=100, currency='USD')  # → 725.0 (假设汇率 7.25)
"""

from datetime import timedelta
from math import isfinite

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import ExchangeRate

RATE_MAX_AGE = timedelta(hours=48)
HOURLY_SOURCES = {'cigarone', 'coh_china', 'lcdh_brussels', 'lcdh_dl', 'vipcigars', 'hyhpuro'}


# ── 单支价 ──────────────────────────────────────────────────────────

def per_stick(price_cny: float, box_size: int | None) -> float | None:
    """整盒人民币价 ÷ 支数 → 单支 CNY（精度 2 位小数）

    如果 box_size 为 None/0 或 price_cny 为 None，返回 None。
    """
    if price_cny is None or not box_size or box_size <= 0:
        return None
    return round(price_cny / box_size, 2)


# ── 多来源均价 ──────────────────────────────────────────────────────

def avg_per_stick(sources: list[dict]) -> float | None:
    """多来源单支价的算术平均（精度 2 位小数）

    sources 列表中每项应包含 'price_cny' 和 'box_size' 键。

    算法（与前端详情页 VariantTable/PriceChart 一致）：
      1. 每来源：先 round(price_cny / box_size, 2) → 获得该来源的 per_stick
      2. 所有来源的 per_stick 求算术平均
      3. 最终 round(avg, 2)

    Returns:
        均价 float，或 None（无有效来源）
    """
    sticks = []
    for s in sources:
        ps = per_stick(s.get('price_cny'), s.get('box_size'))
        if ps is not None:
            sticks.append(ps)
    if not sticks:
        return None
    return round(sum(sticks) / len(sticks), 2)


# ── CNY 换算 ────────────────────────────────────────────────────────

def convert_to_cny(price: float, currency: str, *, rates=None) -> float | None:
    """只使用来源时间有效的汇率，批量入库时共享一次查询。"""
    if price is None or not currency or not isfinite(price) or price <= 0:
        return None
    code = currency.upper()
    if code == 'CNY':
        return round(price, 2)
    if rates is None:
        rates = current_rates()
    elif not rates:
        rates.update(current_rates())
    rate = rates.get(code)
    return round(price * rate, 2) if rate and isfinite(rate) and rate > 0 else None


def current_rates():
    now = timezone.now()
    rates = {'CNY': 1.0}
    rows = ExchangeRate.objects.filter(
        date__lte=timezone.localdate(), rate__gt=0, source_updated_at__range=(now - RATE_MAX_AGE, now),
    )
    for currency, rate in rows.order_by('-source_updated_at', '-date').values_list('currency', 'rate'):
        if isfinite(rate):
            rates.setdefault(currency.upper(), rate)
    return rates


def current_cny(snap, rates):
    return convert_to_cny(snap.price, snap.currency, rates=rates)


def is_stale(snap, now):
    from .offers import mismatched_offer
    if getattr(getattr(snap, 'cigar', None), 'deleted_at', None) or mismatched_offer(snap):
        return True
    source = snap.source
    if source.slug in HOURLY_SOURCES or source.slug == 'lcdh_nyon':
        # A partial run confirms only the offers actually observed in it.
        if source.last_scraped and snap.scraped_at < source.last_scraped:
            return True
        hours = 12 if source.slug == 'lcdh_nyon' else 2
    else:
        hours = max(48, 2 * source.scrape_interval_hours)
    if snap.source.slug == 'lcdh_brussels' and '?variant=' not in snap.url:
        return True
    # Legacy COH category matches include known product collisions.
    if snap.source.slug in {'coh', 'coh_china'} and '/cigars-' in snap.url and '#' not in snap.url:
        return True
    return not snap.source.active or snap.scraped_at < now - timedelta(hours=hours)


def event_time(snap):
    """A repeated observation refreshes freshness but does not move a price event."""
    raw = snap.raw_data
    if isinstance(raw, dict):
        value = raw.get('_event_at')
        if raw.get('delisted') and not snap.in_stock:
            value = raw.get('delisted_at') or value
        if not value:
            return snap.scraped_at
        try:
            event = parse_datetime(value)
            if event and timezone.is_aware(event) and event <= snap.scraped_at:
                return event
        except (TypeError, ValueError):
            pass
    return snap.scraped_at
