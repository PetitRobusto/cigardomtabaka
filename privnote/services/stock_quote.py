"""Live stock quotes shared by the bot and public Privnote. No internal fields in public rows."""
from collections import defaultdict
from datetime import timedelta
import hashlib
import json

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounting.services import _acquire_sqlite_writer_gate, _retry_sqlite_locked
from cigars.display_names import branded_name
from cigars.models import Cigar, CigarPrice, IdempotencyRecord, PurchaseBatch, User
from privnote.helpers import get_brand_info_map, get_quote_thumb_url
from privnote.models import Privnote

TIERS = {'w': '批发', 'r': '零售'}
DURATIONS = {1: '1小时', 6: '6小时', 24: '24小时', 72: '3天', 168: '7天', 720: '30天'}


def inventory_rows(brand=None, cigar_id=None, *, images=False):
    """Each product has one loose bucket, independent of the boxes' source sizes."""
    qs = PurchaseBatch.objects.filter(
        reversed_at__isnull=True, physical_remaining__gt=0,
        cigar_id__isnull=False, cigar__deleted_at__isnull=True,
    )
    if brand is not None:
        qs = qs.filter(cigar__brand=brand)
    if cigar_id is not None:
        qs = qs.filter(cigar_id=cigar_id)
    totals = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for row in qs.values('cigar_id', 'box_size').annotate(
        boxes=Sum('available_box_quantity'), physical=Sum('physical_box_quantity'),
        sticks=Sum('available_stick_quantity'), loose=Sum('physical_stick_quantity'),
    ):
        if row['physical'] and row['box_size']:
            totals[row['cigar_id']][row['box_size']] = [row['physical'], row['boxes']]
        if row['loose']:
            bucket = totals[row['cigar_id']][None]
            bucket[0] += row['loose']
            bucket[1] += row['sticks']
    cigars = Cigar.objects.filter(pk__in=totals).order_by('brand', 'english_name', 'pk')
    if images:
        cigars = cigars.prefetch_related('images')
    return [(c, totals[c.pk]) for c in cigars]


def live_quote(tier, brand=None, shipping=False, *, cigar_id=None, images=True):
    inventory = inventory_rows(brand, cigar_id, images=images)
    price_field = {'w': 'wholesale_price', 'r': 'retail_price'}[tier]
    prices = {(pk, size): price for pk, size, price in CigarPrice.objects.filter(
        is_active=True, cigar_id__in=[c.pk for c, _ in inventory]
    ).values_list('cigar_id', 'box_size', price_field) if price and price > 0}
    brands = get_brand_info_map({c.brand for c, _ in inventory})
    groups = {}
    count = 0
    for cigar, sizes in inventory:
        info = brands[cigar.brand]
        for size in sorted(sizes, key=lambda n: n or 0, reverse=True):
            available = sizes[size][1]
            if not available:
                continue
            group = groups.setdefault(cigar.brand, {
                'brand': cigar.brand, 'brand_cn': info['name'], 'logo_url': info['logo_url'], 'items': [],
            })
            price = prices.get((cigar.pk, size))
            if price and shipping:
                price += 20 * size
            group['items'].append({
                'cigar_id': cigar.pk, 'brand': cigar.brand, 'brand_cn': info['name'],
                'name': branded_name(cigar.name or cigar.english_name, cigar.brand, info['name']),
                'english_name': branded_name(cigar.english_name, cigar.brand),
                'vitola': cigar.vitola or '—', 'box_size': size,
                'box_price': price, 'per_stick_price': round(price / size) if price else None,
                'available_boxes': available if size else 0, 'available_sticks': 0 if size else available,
                'in_stock': True, 'can_preorder': False,
                'thumb_url': get_quote_thumb_url(cigar) if images else None,
            })
            count += 1
    return {
        'mode': 'quote', 'quote_view': 'simple', 'price_type': 'retail' if tier == 'r' else 'wholesale',
        'brand_groups': list(groups.values()), 'total_items': count,
        'shipping_included': shipping, 'shipping_fee_per_stick': 20 if shipping else 0,
    }


@_retry_sqlite_locked
@transaction.atomic
def create_stock_quote(operator, request_id, tier, brand, duration, burn, shipping):
    if tier not in TIERS or duration not in DURATIONS:
        raise ValueError('无效报价参数')
    _acquire_sqlite_writer_gate()
    operator = User.objects.get(pk=operator.pk, is_active=True, is_staff=True, telegram_id=operator.telegram_id)
    data = {'stock_only': True, 'tier': tier, 'brand': brand, 'shipping_included': shipping}
    params = dict(data, duration=duration, burn=burn)
    digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    record, created = IdempotencyRecord.objects.get_or_create(
        key=f'telegram:quote:{request_id}', defaults={
            'operator': operator, 'agent_name': 'telegram', 'agent_request_id': request_id,
            'command_name': 'telegram_stock_quote', 'request_body': params, 'request_hash': digest,
            'response_body': {},
        })
    if not created:
        if (record.operator_id != operator.pk or record.request_hash != digest
                or record.command_name != 'telegram_stock_quote'):
            raise ValueError('请求冲突')
        return Privnote.objects.get(pk=record.response_body['id'], created_by=operator)
    note = Privnote.create(
        note_type='quote', created_by=operator, data_json=data,
        title=f'现货{TIERS[tier]}报价单 · {timezone.localdate()}',
        burn_after_read=burn, max_views=1 if burn else 0, expires_at=timezone.now() + timedelta(hours=duration),
    )
    record.response_body = {'id': note.pk}
    record.save(update_fields=['response_body'])
    return note
