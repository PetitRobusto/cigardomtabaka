"""已确认销售单增减商品。旧行连同已释放的分配保留，当前行继续走正常履约。"""
from dataclasses import replace

from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import DecimalField
from django.utils import timezone

from accounting.business_time import moscow_business_date
from accounting.guards import require_day1_completed
from accounting.services import _acquire_sqlite_writer_gate
from privnote.models import PaymentSubmission

from . import inventory
from .models import SalesOrder, SalesOrderItem, StockAllocation
from .preorders import has_reserved_inventory, reserve_arrived_items, validate_sources
from .receipt_totals import received_amount
from .sales_accounting import set_receipt_status
from .services import (
    MAX_SALES_AMOUNT, InsufficientStockError, OrderServiceError, _check_accessory_sale, _draft_items,
    _record_order_event, _require_operator, _sales_event_metadata, sales_price_revision,
)


class ItemConflictError(OrderServiceError):
    """订单状态或现有收款与修改冲突。"""


def _new_item(row):
    if row.keys() - {'cigar_id', 'accessory_id', 'sale_unit', 'sale_quantity', 'quantity', 'box_size',
                     'unit_price', 'fulfillment_type', 'source_purchase_order_id'}:
        raise OrderServiceError('新增商品包含不支持的字段')
    for key in ('cigar_id', 'accessory_id', 'sale_quantity', 'quantity', 'box_size', 'source_purchase_order_id'):
        value = row.get(key)
        if value is not None and (type(value) is not int or not 0 < value <= 2**63 - 1):
            raise OrderServiceError('商品、数量、盒规和采购来源必须为正整数')
    try:
        DecimalField(min_value=0, max_digits=12, decimal_places=2).clean(row.get('unit_price'))
    except ValidationError as exc:
        raise OrderServiceError('商品单价须为非负人民币金额，最多两位小数') from exc
    items, _ = _draft_items([row], 0)
    item = items[0]
    if item.fulfillment_type == 'preorder' and not item.source_purchase_order_id:
        raise OrderServiceError('新增预售商品须选择来源采购单')
    return item


def _units(item):
    return item.sale_quantity if item.sale_unit == 'box' else item.quantity


def _summary(item):
    if item.accessory_id:
        return f'{item.accessory.name} × {item.quantity} {item.accessory.unit}'
    unit = f'盒（{item.box_size} 支/盒）' if item.sale_unit == 'box' else '支'
    return f'{item.cigar.name or item.cigar.english_name} × {_units(item)} {unit}'


def _changes(rows, current):
    """提交完整列表。保留的旧行只传 ID 和销售单位数量，省略的旧行即移除。"""
    if not isinstance(rows, list) or not rows:
        raise OrderServiceError('至少保留一个商品，清空请取消订单')
    kept, added, seen = [], [], set()
    legacy_reserved = []
    for row in rows:
        if not isinstance(row, dict):
            raise OrderServiceError('商品明细格式错误')
        if 'id' not in row:
            added.append(_new_item(row))
            continue
        pk, units = row['id'], row.get('sale_quantity')
        if type(pk) is not int or pk not in current or pk in seen:
            raise OrderServiceError('商品明细不属于当前订单或重复提交')
        seen.add(pk)
        if row.keys() != {'id', 'sale_quantity'} or type(units) is not int or not 0 < units <= 2**31 - 1:
            raise OrderServiceError('已有商品只允许修改数量，数量必须为正整数')
        item = current[pk]
        if units == _units(item):
            kept.append(item)
            continue
        replacement = _new_quantity(item, units)
        added.append(replacement)
        if item.fulfillment_type == 'preorder' and not item.source_purchase_order_id and has_reserved_inventory(item):
            legacy_reserved.append(replacement)
    removed = [item for item in current.values() if item not in kept]
    if not added and not removed:
        raise OrderServiceError('商品没有变化')
    return kept, removed, added, legacy_reserved


def _new_quantity(item, units, *, previous_units=None):
    if previous_units is None:
        previous_units = _units(item)
    if item.accessory_id and units > previous_units:
        _check_accessory_sale(item.accessory, item.fulfillment_type == 'preorder', item.source_purchase_order_id)
    quantity = units * (item.box_size if item.sale_unit == 'box' else 1)
    revenue = item.unit_price * units
    if quantity > 2**31 - 1 or revenue > MAX_SALES_AMOUNT:
        raise OrderServiceError('商品数量或金额超出可记录范围')
    return SalesOrderItem(
        cigar=item.cigar, accessory=item.accessory, sale_unit=item.sale_unit or 'stick', box_size=item.box_size,
        quantity=quantity, sale_quantity=units, unit_price=item.unit_price,
        fulfillment_type=item.fulfillment_type, source_purchase_order_id=item.source_purchase_order_id,
        unit_cost=0, cost=0, profit=0, revenue=revenue,
    )


@transaction.atomic
def change_sales_items(*, order_id, items, expected_revision, operator, context):
    operator = _require_operator(operator)
    _acquire_sqlite_writer_gate()
    require_day1_completed()
    order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
    if not context.idempotency_key or not expected_revision:
        raise OrderServiceError('修改商品须提供幂等键和订单版本')
    if (order.fulfillment_status != SalesOrder.FulfillmentStatus.CONFIRMED
            or hasattr(order, 'sales_shipment') or hasattr(order, 'sales_return')
            or StockAllocation.objects.filter(sales_order_item__sales_order=order,
                status__in=['fulfilled', 'returned']).exists()):
        raise ItemConflictError('仅已确认且未出库的订单可修改商品')
    if expected_revision != sales_price_revision(order):
        raise ItemConflictError('订单或收款已更新，请重新打开订单后核对')
    current = {i.pk: i for i in order.items.select_for_update().select_related('cigar').prefetch_related('allocations').order_by('pk')}
    for item in current.values():
        if (item.fulfillment_type == 'in_stock' or item.allocations.exists()) and not has_reserved_inventory(item):
            raise ItemConflictError('原订单库存预留不完整，请先核对库存')
    previous_due = order.amount_due_cny
    fee = order.customer_transport_fee_cny
    if (sum(item.revenue for item in current.values()) != order.goods_amount_cny
            or order.goods_amount_cny + fee != previous_due):
        raise ItemConflictError('原订单金额与明细不符，请核对历史订单')
    kept, removed, added, legacy_reserved = _changes(items, current)
    final = kept + added
    goods = sum(item.revenue for item in final)
    due = goods + fee
    if due > MAX_SALES_AMOUNT:
        raise OrderServiceError('订单金额超出可记录范围')
    paid = received_amount(order)
    previous_status = order.payment_status
    set_receipt_status(order, paid)
    if order.payment_status != previous_status or paid > previous_due:
        raise ItemConflictError('原订单收款状态异常，请核对历史收款')
    if due < paid:
        raise ItemConflictError('修改后订单金额不能低于累计有效实收')
    if due != previous_due and order.payment_submissions.filter(status=PaymentSubmission.Status.PENDING).exists():
        raise ItemConflictError('有待核实的付款凭证，请先处理凭证再修改订单总额')
    validate_sources(final, confirming=True, allow_received=True, sales_order_id=order.pk)
    day = moscow_business_date()
    removed_ids = [item.pk for item in removed]
    try:
        if removed_ids:
            inventory.release_order(order=order, item_ids=removed_ids, operator=operator,
                                    context=context, note='修改商品释放原预留')
            order.items.filter(pk__in=removed_ids).update(archived_at=timezone.now())
        for item in added:
            item.sales_order = order
            item.save()
            if item.fulfillment_type == 'in_stock':
                inventory.reserve_order_item(order=order, item=item, operator=operator, context=context)
        reservation = replace(context, command_name='reserve_sales_preorder')
        reserve_arrived_items(order=order, items=added, business_date=day, operator=operator,
            context=reservation, note='修改已到货预售，自动预留')
        if legacy_reserved:
            for item in legacy_reserved:
                inventory.reserve_preorder_item(order=order, item=item, operator=operator, context=reservation)
            _record_order_event(order, operator=operator, context=reservation, note='调整历史预售预留', metadata={
                'business_date': day.isoformat(), 'idempotency_key': context.idempotency_key,
                'item_ids': [item.pk for item in legacy_reserved],
            })
    except inventory.InventoryInsufficientError as exc:
        raise InsufficientStockError(str(exc), details=exc.details) from exc
    except inventory.InventoryError as exc:
        raise OrderServiceError(str(exc), details=exc.details) from exc

    order.goods_amount_cny = order.total_revenue = goods
    order.amount_due_cny = due
    set_receipt_status(order, paid)
    order.save(update_fields=['goods_amount_cny', 'total_revenue', 'amount_due_cny', 'payment_status', 'status'])
    _record_order_event(order, operator=operator, context=context, metadata={
        **_sales_event_metadata(order, day), 'idempotency_key': context.idempotency_key,
        'old_amount_due_cny': str(previous_due), 'new_amount_due_cny': str(due),
        'received_amount_cny': str(paid), 'removed_ids': removed_ids, 'added_ids': [i.pk for i in added],
        'before': [_summary(i) for i in current.values()],
        'removed': [_summary(i) for i in removed], 'added': [_summary(i) for i in added],
    })
    return order
