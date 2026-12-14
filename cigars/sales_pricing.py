"""更正销售成交价，已出库订单按原出库日补记差额。"""
from decimal import Decimal
from hashlib import sha256

from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import DecimalField

from accounting.business_time import moscow_business_date
from accounting.guards import require_day1_completed
from accounting.models import LedgerPosting, LedgerTransaction
from accounting.services import _acquire_sqlite_writer_gate, _post_transaction_once
from privnote.models import PaymentSubmission

from .models import SalesOrder, SalesOrderItem, StockAllocation
from .receipt_totals import received_amount
from .sales_accounting import _cny_posting, set_receipt_status, shipment_matches_order
from .services import (
    MAX_SALES_AMOUNT, OrderServiceError, _record_order_event, _require_operator, _sales_event_metadata,
    sales_price_revision,
)


class PriceConflictError(OrderServiceError):
    """订单已有业务事实与本次改价冲突。"""


def _requested_prices(items):
    if not isinstance(items, list) or not items:
        raise OrderServiceError("请选择需要修改价格的商品")
    prices = {}
    price_field = DecimalField(min_value=0, max_digits=12, decimal_places=2)
    for row in items:
        if not isinstance(row, dict) or row.keys() != {"id", "unit_price"}:
            raise OrderServiceError("每项只能提供订单明细 ID 和新单价")
        item_id = row["id"]
        if type(item_id) is not int or item_id <= 0 or item_id in prices:
            raise OrderServiceError("订单明细 ID 无效或重复")
        try:
            prices[item_id] = price_field.clean(row["unit_price"]).quantize(Decimal("0.01"))
        except ValidationError as exc:
            raise OrderServiceError("单价须为非负人民币金额，最多两位小数，整数最多十位") from exc
    return prices


@transaction.atomic
def change_sales_prices(*, order_id, items, expected_revision, operator, context):
    operator = _require_operator(operator)
    prices = _requested_prices(items)
    if not isinstance(expected_revision, str) or not expected_revision:
        raise OrderServiceError("请提供改价前的订单版本")
    _acquire_sqlite_writer_gate()
    require_day1_completed()
    order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
    if not isinstance(context.idempotency_key, str) or not context.idempotency_key.strip():
        raise OrderServiceError("改价须提供幂等键")
    requested = {str(pk): str(price) for pk, price in prices.items()}
    replay = order.events.filter(command_name='change_sales_prices', metadata__idempotency_key=context.idempotency_key).first()
    if replay:
        if (replay.operator_id == operator.pk and replay.metadata.get('expected_revision') == expected_revision
                and replay.metadata.get('requested_prices') == requested):
            return order
        raise PriceConflictError("改价幂等键已用于不同请求")
    shipment = getattr(order, 'sales_shipment', None)
    allocations = StockAllocation.objects.filter(sales_order_item__sales_order=order)
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.SHIPPED:
        if (not shipment or shipment.ledger_transaction.reversed_by_id or hasattr(order, 'sales_return')
                or allocations.filter(status=StockAllocation.Status.RETURNED).exists()
                or not shipment_matches_order(order, shipment)):
            raise PriceConflictError("订单与原出库凭证不符，请核对后再改价")
    elif (order.fulfillment_status != SalesOrder.FulfillmentStatus.CONFIRMED or shipment
          or allocations.filter(status__in=[StockAllocation.Status.FULFILLED, StockAllocation.Status.RETURNED]).exists()):
        raise PriceConflictError("只有已确认或已出库的订单可以改价")
    if expected_revision != sales_price_revision(order):
        raise PriceConflictError("订单已更新，请刷新后重新核对价格及已收金额")

    rows = {row.pk: row for row in order.items.select_for_update().all()}
    if prices.keys() - rows.keys():
        raise OrderServiceError("商品明细不属于本订单")
    goods = sum(row.revenue for row in rows.values())
    transport_fee = order.customer_transport_fee_cny
    if goods != order.goods_amount_cny or goods + transport_fee != order.amount_due_cny:
        raise PriceConflictError("原订单金额与明细不符，请核对历史订单")
    changes = []
    changed_rows = []
    for pk, price in prices.items():
        row = rows[pk]
        if row.unit_price == price:
            continue
        changes.append({"id": pk, "old_unit_price": str(row.unit_price), "new_unit_price": str(price)})
        quantity = row.sale_quantity if row.sale_unit == SalesOrderItem.SaleUnit.BOX else row.quantity
        revenue = price * quantity
        goods += revenue - row.revenue
        row.unit_price, row.revenue = price, revenue
        changed_rows.append(row)
    if not changes:
        raise OrderServiceError("商品单价没有变化")
    due = goods + transport_fee
    if due > MAX_SALES_AMOUNT:
        raise OrderServiceError("订单金额超出可记录范围")
    paid = received_amount(order)
    if due < paid:
        raise PriceConflictError("改价后订单金额不能低于累计有效实收")
    if due != order.amount_due_cny and order.payment_submissions.filter(status=PaymentSubmission.Status.PENDING).exists():
        raise PriceConflictError("有待核实的付款凭证，请先核实或要求补充，再调整订单总额")
    previous_payment_status = order.payment_status
    set_receipt_status(order, paid)
    if order.payment_status != previous_payment_status or paid > order.amount_due_cny:
        raise PriceConflictError("订单收款状态与有效收款不符，请核对历史收款")

    previous_due = order.amount_due_cny
    delta = due - previous_due
    adjustment = None
    item_fields = ["unit_price", "revenue"]
    order_fields = ["goods_amount_cny", "total_revenue", "amount_due_cny", "payment_status", "status"]
    if shipment:
        if delta:
            key_digest = sha256(context.idempotency_key.encode()).hexdigest()
            adjustment = _post_transaction_once(
                transaction_type=LedgerTransaction.TransactionType.SALES_PRICE_ADJUSTMENT,
                business_date=shipment.business_date, operator=operator, idempotency_key=f'sales-price:{key_digest}',
                source_type='sales_order', source_id=str(order.pk), description=f'销售单 {order.order_number} 成交价更正',
                postings=[_cny_posting(LedgerPosting.Category.ACCOUNTS_RECEIVABLE, delta),
                          _cny_posting(LedgerPosting.Category.SALES_REVENUE, -delta)], _writer_gate=False,
            )
        for row in changed_rows:
            row.profit = row.revenue - row.cost
        item_fields.append("profit")
        order.total_profit = due - order.fifo_cost_cny
        order.contribution_profit_cny = order.total_profit - order.actual_transport_cost_cny
        order_fields.extend(["total_profit", "contribution_profit_cny"])
    SalesOrderItem.objects.bulk_update(changed_rows, item_fields)
    order.goods_amount_cny = order.total_revenue = goods
    order.amount_due_cny = due
    set_receipt_status(order, paid)
    order.save(update_fields=order_fields)
    _record_order_event(order, operator=operator, context=context, metadata={
        **_sales_event_metadata(order, moscow_business_date()),
        "expected_revision": expected_revision, "requested_prices": requested,
        "price_difference_cny": str(delta), "ledger_transaction_id": adjustment.pk if adjustment else None,
        "shipment_business_date": shipment.business_date.isoformat() if shipment else None,
        "idempotency_key": context.idempotency_key, "items": changes,
        "old_amount_due_cny": str(previous_due), "new_amount_due_cny": str(due),
        "received_amount_cny": str(paid),
    })
    return order
