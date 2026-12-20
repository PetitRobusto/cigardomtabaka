"""员工整盒定价。采购、库存和订单只作为读取来源。"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.http import JsonResponse
from django.views.decorators.cache import never_cache

from accounting.business_time import moscow_business_date
from .constants import BRAND_CN_MAP
from .models import Brand, Cigar, CigarPrice, IdempotencyRecord, PurchaseBatch, PurchaseOrderItem
from .sales_pricing import PriceConflictError
from .services import OrderServiceError

COMMAND = 'update_product_prices'
FIELDS = {
    'wholesale': 'wholesale_price', 'retail': 'retail_price', 'rub': 'retail_price_rub',
    'active': 'is_active', 'presale': 'can_preorder', 'ord': 'sort_order',
}


def latest_costs(cigar_ids=None):
    # 付款业务日期决定先后。实付卢布总额含同单散支，不能只按整盒分摊。
    items = PurchaseOrderItem.objects.filter(
        purchase_order__deleted_at__isnull=True, purchase_order__legacy_received=False,
        purchase_order__status__in=['received', 'in_transit'],
        purchase_order__purchasepayment__status='posted',
        purchase_order__purchasepayment__rub_amount__gt=0,
        purchase_order__purchasepayment__cny_cost__gt=0,
        purchase_unit='box', box_size__gt=0, box_quantity__gt=0, unit_price_rub_per_box__gte=0,
    ).select_related('purchase_order__purchasepayment').order_by(
        '-purchase_order__purchasepayment__business_date', '-purchase_order_id', 'id')
    if cigar_ids is not None:
        items = items.filter(cigar_id__in=cigar_ids)
    totals = {}
    for item in items.iterator():
        key = (item.cigar_id, item.box_size)
        order = item.purchase_order
        payment = order.purchasepayment
        if key in totals and totals[key]['order']['id'] != order.pk:
            continue
        row = totals.setdefault(key, dict(
            order=dict(id=order.pk, date=payment.business_date.isoformat()),
            boxes=0, rub=Decimal(0), amount=Decimal(0), transit=order.status == 'in_transit',
        ))
        row['boxes'] += item.box_quantity
        row['rub'] += item.box_quantity * item.unit_price_rub_per_box
        if row['transit']:
            row['amount'] = payment.cny_cost * row['rub'] / payment.rub_amount
        else:
            row['amount'] += item.actual_cost_cny
    for row in totals.values():
        amount = row.pop('amount')
        row['fen'] = int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        row['cost'] = float((amount / row['boxes']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        row['rub'] = float(row['rub'])
    return totals


def price_references(cigar_ids):
    """只给员工开单和报价编辑器使用，不传入客户文档。"""
    costs = latest_costs(cigar_ids)
    result = defaultdict(dict)
    for (cigar_id, size), cost in costs.items():
        result[cigar_id][size] = dict(wholesale=None, retail=None, cost=cost['cost'], transit=cost['transit'])
    for price in CigarPrice.objects.filter(cigar_id__in=cigar_ids, is_active=True, box_size__gt=0).order_by():
        key = (price.cigar_id, price.box_size)
        cost = costs.get(key)
        result[price.cigar_id][price.box_size] = {
            'wholesale': price.wholesale_price if price.wholesale_price > 0 else None,
            'retail': price.retail_price if (price.retail_price or 0) > 0 else None,
            'cost': cost['cost'] if cost else None, 'transit': bool(cost and cost['transit']),
        }
    return result


def values(price):
    result = {field: getattr(price, attr) for field, attr in FIELDS.items()}
    if result['rub'] is not None:
        result['rub'] = float(result['rub'])
    return result


def version(price):
    if price is None:
        return None
    data = [price.pk, price.updated_at.isoformat(), values(price)]
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def directory():
    names = dict(Brand.objects.values_list('english_name', 'name'))
    catalog = {}
    for cigar in Cigar.objects.only('brand', 'english_name', 'name').order_by('brand', 'english_name', 'pk'):
        brand = names.get(cigar.brand) or BRAND_CN_MAP.get(cigar.brand) or cigar.brand
        name = (cigar.name or cigar.english_name).strip()
        if name.startswith(brand):
            name = name[len(brand):].lstrip(' ·')
        catalog[cigar.pk] = dict(cigarId=cigar.pk, brand=cigar.brand, brandCn=brand,
                                  cn=brand + name, en=cigar.english_name)
    prices = {(p.cigar_id, p.box_size): p for p in CigarPrice.objects.filter(box_size__gt=0)}
    stock = {(r['cigar_id'], r['box_size']): r['total'] * r['box_size'] for r in
             PurchaseBatch.objects.filter(available_box_quantity__gt=0, box_size__gt=0, reversed_at__isnull=True)
             .values('cigar_id', 'box_size').annotate(total=Sum('available_box_quantity')).order_by()}
    costs = latest_costs()
    rows = []
    for key in dict.fromkeys([*prices, *stock, *costs]):
        cigar_id, size = key
        price = prices.get(key)
        fields = values(price) if price else dict(wholesale=None, retail=None, rub=None,
                                                  ord=0, active=True, presale=False)
        rows.append(dict(**catalog[cigar_id], id=f'{cigar_id}:{size}', boxQty=size,
                         stock=stock.get(key, 0), version=version(price), latest=costs.get(key), **fields))
    return {'catalog': list(catalog.values()), 'rows': rows}


def validated(row):
    if not isinstance(row, dict) or row.keys() != FIELDS.keys() | {'cigarId', 'boxQty', 'version'}:
        raise OrderServiceError('请提交完整规格及原版本')
    for field, low, high in [('cigarId', 1, 2**31-1), ('boxQty', 1, 1000), ('ord', 0, 999999999),
                             ('wholesale', 1, 999999999), ('retail', 1, 999999999)]:
        value = row[field]
        if field == 'retail' and value is None:
            continue
        if type(value) is not int or not low <= value <= high:
            raise OrderServiceError('商品、盒规或排序无效，人民币盒价须为正整数')
    if not all(type(row[field]) is bool for field in ['active', 'presale']):
        raise OrderServiceError('启用和预购必须是开关值')
    data = {attr: row[field] for field, attr in FIELDS.items()}
    if row['rub'] is not None:
        try:
            rub = Decimal(str(row['rub']))
            if not rub.is_finite() or not 0 < rub < 10**10 or rub != rub.quantize(Decimal('0.01')):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise OrderServiceError('商城价须为正数，最多两位小数')
        data['retail_price_rub'] = rub
    return data


def save_prices(body, operator, context):
    # sales_api._write 在同一事务内持有写锁并保存以下逐规格审计结果。
    rows = body.get('rows')
    if body.keys() != {'rows'} or not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise OrderServiceError('请每次提交 1 至 1000 个规格')
    updates = {}
    for row in rows:
        data = validated(row)
        key = (row['cigarId'], row['boxQty'])
        if key in updates:
            raise OrderServiceError('存在重复规格')
        updates[key] = (row['version'], data)
    ids = {key[0] for key in updates}
    if Cigar.objects.filter(pk__in=ids).count() != len(ids):
        raise OrderServiceError('商品不存在')
    locked = CigarPrice.objects.select_for_update().filter(cigar_id__in=ids).order_by('pk')
    prices = {(p.cigar_id, p.box_size): p for p in locked}
    changes = {}
    for (cigar_id, size), (expected, data) in updates.items():
        price = prices.get((cigar_id, size))
        if expected != version(price):
            raise PriceConflictError('价格已被其他人修改，请刷新后重新核对')
        before = values(price) if price else None
        if price is None:
            price = CigarPrice(cigar_id=cigar_id, box_size=size)
        for attr, value in data.items():
            setattr(price, attr, value)
        after = values(price)
        if before == after:
            continue
        try:
            with transaction.atomic():
                price.save()
        except IntegrityError as exc:
            raise PriceConflictError('该规格已存在，请刷新后重新核对') from exc
        changes[f'{cigar_id}:{size}'] = dict(before=before, after=after, version=version(price))
    return dict(date=moscow_business_date().isoformat(), changes=changes, operator=operator.display_name)


@never_cache
def product_prices(request):
    from .sales_api import _denied, _method, _write
    error = _denied(request) or _method(request, {'GET', 'POST'})
    if error:
        return error
    if request.method == 'POST':
        return _write(request, COMMAND, save_prices)
    if request.GET.get('references') == '1':
        ids = Cigar.objects.order_by().values_list('pk', flat=True)
        return JsonResponse(dict(price_references(ids)))
    spec = request.GET.get('history')
    if spec:
        records = IdempotencyRecord.objects.filter(command_name=COMMAND, status_code=200)
        history = []
        for record in records.select_related('operator').only(
                'response_body', 'operator__username', 'operator__first_name', 'operator__last_name').iterator():
            body = record.response_body
            if not isinstance(body, dict) or not isinstance(body.get('changes'), dict):
                continue
            if spec in body['changes']:
                history.append(dict(date=body['date'], operator=record.operator.display_name, **body['changes'][spec]))
                if len(history) == 50:
                    break
        return JsonResponse({'history': history})
    return JsonResponse(directory())
