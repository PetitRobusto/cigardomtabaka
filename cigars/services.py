"""订单与库存写服务。

库存变动统一由本模块处理；PurchaseBatch.remaining 是库存流水支撑的读模型。
"""
from __future__ import annotations

from .receipt_totals import received_amount, remaining_amount

from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch, Q, Sum
from django.utils import timezone
from uuid import uuid4
from accounting.business_time import moscow_business_date

from accounting.mutation_scope import ledger_mutation_scope
from accounting.guards import require_day1_completed
from accounting.models import Day1Initialization, LedgerPosting, LedgerTransaction
from accounting.services import (
    LedgerError, PostingInput, _acquire_sqlite_writer_gate, _post_transaction_once,
    _retry_sqlite_locked, _reverse_ledger_transaction,
)

from .audit import AgentContext
from .accessories import order_product_fields, validate_sale
from django.core.exceptions import ValidationError
from . import inventory as inventory_module
from .constants import BRAND_CN_MAP
from .models import (
    Accessory, AdjustmentRecord,
    Cigar,
    Customer,
    InventoryAdjustmentAction,
    InventoryAdjustmentLine,
    OrderEvent,
    PurchaseBatch,
    SalesShipment,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesReceipt,
    SalesOrder,
    SalesOrderItem,
    StockAllocation,
    StockMovement,
    Supplier,
    User,
)


MONEY_PLACES = Decimal('0.01')
# 明细收入、商品收入合计和出库利润均为 DecimalField(12, 2)。
MAX_SALES_AMOUNT = Decimal('9999999999.99')
EXCHANGE_RATE_PLACES = Decimal('0.0001')


class OrderServiceError(ValueError):
    """Base validation error for order/inventory commands."""

    def __init__(self, message, *, details=None, code=None):
        super().__init__(message)
        self.details = details or {}
        self.code = code


class InsufficientStockError(OrderServiceError):
    """Raised when an in-stock sale or adjustment would make stock negative."""




def _to_money(raw, field_name):
    try:
        value = Decimal(str(raw)).quantize(MONEY_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise OrderServiceError(f'{field_name}必须是有效金额')
    if not value.is_finite():
        raise OrderServiceError(f'{field_name}必须是有效金额')
    if value < 0:
        raise OrderServiceError(f'{field_name}不能为负数')
    return value


def _to_signed_money(raw, field_name):
    try:
        return Decimal(str(raw)).quantize(MONEY_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise OrderServiceError(f'{field_name}必须是有效金额')


def _to_exchange_rate(raw, field_name):
    try:
        value = Decimal(str(raw)).quantize(EXCHANGE_RATE_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise OrderServiceError(f'{field_name}必须是有效汇率')
    if value <= 0:
        raise OrderServiceError(f'{field_name}必须大于 0')
    return value


def _to_positive_int(raw, field_name):
    try:
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        raise OrderServiceError(f'{field_name}必须是正整数')
    if value <= 0:
        raise OrderServiceError(f'{field_name}必须是正整数')
    return value


def _source_purchase_id(raw):
    if raw in (None, ""):
        return None
    value = _to_positive_int(raw, "预售来源采购单ID")
    if isinstance(raw, bool) or value > 9223372036854775807 or str(value) != str(raw).strip():
        raise OrderServiceError("预售来源采购单ID必须是正整数")
    return value


def _to_int(raw, field_name):
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise OrderServiceError(f'{field_name}必须是整数')


def _require_operator(operator):
    if not isinstance(operator, User) or not operator.pk or not operator.is_operator:
        raise OrderServiceError('必须提供真实操作人 operator')
    return operator




def _record_order_event(order, *, operator, context, note='', metadata=None):
    return OrderEvent.objects.create(
        sales_order=order,
        operator=operator,
        agent_name=context.agent_name,
        agent_run_id=context.agent_run_id,
        agent_request_id=context.agent_request_id,
        command_name=context.command_name,
        note=note or '',
        metadata=metadata or {},
    )


def _sales_event_metadata(order, business_date=None):
    # 双状态和业务日期共同构成销售命令的审计快照。
    if business_date is not None and type(business_date) is not date:
        raise OrderServiceError('业务日期必须是 date')
    metadata = {
        'fulfillment_status': order.fulfillment_status,
        'payment_status': order.payment_status,
    }
    if business_date is not None:
        metadata['business_date'] = business_date.isoformat()
    return metadata


def _serialize_payment_notes(order):
    # Privnote is kept as history; only one accessible payment note may be active
    # for an unpaid order.  Use the prefetched relation when the API provides it.
    from privnote.models import Privnote

    if hasattr(order, '_prefetched_objects_cache') and 'privnote_set' in order._prefetched_objects_cache:
        notes = order._prefetched_objects_cache['privnote_set']
    else:
        notes = Privnote.objects.filter(
            sales_order=order, note_type=Privnote.NoteType.PAYMENT,
        ).order_by('-created_at', '-id')
    base_url = getattr(settings, 'PRIVNOTE_BASE_URL', '').strip().rstrip('/')
    return [{
        'id': note.id,
        'token': note.token,
        'url': f'{base_url}/p/{note.token}/' if base_url else f'/p/{note.token}/',
        'created_at': note.created_at.isoformat(),
        'expires_at': note.expires_at.isoformat(),
        'view_count': note.view_count,
        'burn_after_read': note.burn_after_read,
        'is_expired': note.is_expired,
        'is_destroyed': note.is_destroyed,
        'is_active': order.can_collect_payment and note.is_accessible,
    } for note in notes]


def _serialize_payment_review(order):
    """Small staff-only summary; image locations stay behind the review API."""
    from privnote.models import PaymentSubmission

    if hasattr(order, '_prefetched_objects_cache') and 'payment_submissions' in order._prefetched_objects_cache:
        submissions = order._prefetched_objects_cache['payment_submissions']
        current = next((item for item in submissions if item.status in (
            PaymentSubmission.Status.PENDING, PaymentSubmission.Status.NEEDS_MORE,
        )), None)
    else:
        current = PaymentSubmission.objects.filter(
            sales_order=order,
            status__in=(PaymentSubmission.Status.PENDING, PaymentSubmission.Status.NEEDS_MORE),
        ).order_by('-submitted_at', '-id').first()
    if current is None:
        return None
    return {
        'id': current.id,
        'status': current.status,
        'submitted_at': current.submitted_at.isoformat(),
        'review_note': current.review_note if current.status == PaymentSubmission.Status.NEEDS_MORE else '',
    }


def sales_item_prefetches():
    return (
        Prefetch('items', queryset=SalesOrderItem.objects.select_related('cigar', 'accessory', 'source_purchase_order').prefetch_related('accessory__images').order_by('pk')),
        'items__allocations__purchase_batch',
        Prefetch('events', queryset=OrderEvent.objects.filter(
            command_name__in=['prepare_sales_preorder', 'reserve_sales_preorder', 'change_sales_items',
            'dispatch_sales_items', 'pay_dispatch_cost', 'adjust_sales_remainder', 'refund_sales_difference'],
        ).select_related('operator').order_by('id'), to_attr='item_events'),
    )


def sales_item_spec(item):
    if item.accessory_id:
        return f'{item.accessory.article or item.accessory.sku} · {item.accessory.unit}'
    cigar = item.cigar
    parts = [cigar.vitola]
    if cigar.length:
        parts.append(f"{cigar.length:g} mm")
    if cigar.ring_gauge:
        parts.append(f"{cigar.ring_gauge:g} 环径")
    parts.append(f"{item.box_size} 支/盒" if item.sale_unit == 'box' else '散支')
    return ' · '.join(filter(None, parts))


def serialize_sales_order(order):
    from .shipping import can_edit_shipping, snapshot

    items = []
    if hasattr(order, '_prefetched_objects_cache') and 'items' in order._prefetched_objects_cache:
        order_items = order._prefetched_objects_cache['items']
    else:
        order_items = order.items.select_related('cigar', 'accessory').prefetch_related(
            'accessory__images', 'allocations__purchase_batch',
        ).all()
    order_items = list(order_items)
    item_events = getattr(order, 'item_events', None)
    if item_events is None:
        item_events = list(order.events.filter(command_name__in=[
            'prepare_sales_preorder', 'reserve_sales_preorder', 'change_sales_items',
            'dispatch_sales_items', 'pay_dispatch_cost', 'adjust_sales_remainder', 'refund_sales_difference',
        ]).select_related('operator').order_by('id'))
    def fact(event):
        return {**{k: v for k, v in event.metadata.items() if k != 'idempotency_key'},
                'operator_name': event.operator.display_name,
                'id': event.pk, 'operator_id': event.operator_id, 'at': event.created_at.isoformat()}

    expenses = {e.metadata['batch_id']: fact(e) for e in item_events if e.command_name == 'pay_dispatch_cost'}
    batches = [{**fact(e), 'expense': expenses.get(e.pk)} for e in item_events
               if e.command_name == 'dispatch_sales_items']
    adjustments = [fact(e) for e in item_events if e.command_name in ('adjust_sales_remainder', 'refund_sales_difference')]
    preparations = [{
        'id': event.pk, 'business_date': event.metadata.get('business_date'),
        'item_ids': event.metadata.get('item_ids', []),
    } for event in item_events if event.command_name == 'prepare_sales_preorder']
    prepared_ids = {pk for preparation in preparations for pk in preparation['item_ids']}
    for item in order_items:
        if hasattr(item, '_prefetched_objects_cache') and 'allocations' in item._prefetched_objects_cache:
            item_allocations = item._prefetched_objects_cache['allocations']
        else:
            item_allocations = item.allocations.all()
        allocations = [
            {
                'id': alloc.id,
                'batch_id': alloc.purchase_batch_id,
                'quantity': alloc.quantity,
                'status': alloc.status,
                'unit_cost_cny': _decimal_to_json(alloc.purchase_batch.unit_cost_cny),
                'cost_cny': _decimal_to_json(
                    alloc.fulfilled_cost_cny
                    if alloc.fulfilled_cost_cny is not None
                    else alloc.purchase_batch.unit_cost_cny * alloc.quantity
                ),
            }
            for alloc in item_allocations
        ]
        items.append({
            'id': item.id,
            **order_product_fields(item),
            'specification': sales_item_spec(item),
            'quantity': item.quantity,
            'sale_unit': item.sale_unit,
            'sale_quantity': item.sale_quantity,
            'box_size': item.box_size,
            'unit_price': _decimal_to_json(item.unit_price),
            'unit_cost': _decimal_to_json(item.unit_cost),
            'revenue': _decimal_to_json(item.revenue),
            'cost': _decimal_to_json(item.cost),
            'profit': _decimal_to_json(item.profit),
            'fulfillment_type': item.fulfillment_type,
            'source_purchase_order_id': item.source_purchase_order_id,
            'source_purchase_order_number': f'PO-{item.source_purchase_order_id:06d}' if item.source_purchase_order_id else None,
            'dispatch_ready': item.fulfillment_type != 'preorder' or item.source_purchase_order_id is None
                or (item.source_purchase_order.status == PurchaseOrder.Status.RECEIVED
                    and item.source_purchase_order.deleted_at is None),
            'preorder_reserved': bool(allocations) and all(a['status'] in ('reserved', 'fulfilled') for a in allocations) and sum(a['quantity'] for a in allocations) == item.quantity,
            'preorder_prepared': item.pk in prepared_ids,
            'allocations': allocations,
        })
    receipt_history = _sales_receipt_history(order)
    active_receipt = next(
        (receipt for receipt in reversed(receipt_history) if receipt.reversed_at is None), None,
    )
    return {
        'id': order.id,
        'order_number': order.order_number,
        'status': order.status,
        'display_status': order.display_status,
        'fulfillment_status': order.fulfillment_status,
        'payment_status': order.payment_status,
        'customer_id': order.customer_id,
        'customer_name': order.customer_name,
        'shipping_address': snapshot(order),
        'can_edit_shipping_address': can_edit_shipping(order, batches or any(
            a['status'] == 'fulfilled' for item in items for a in item['allocations']
        )),
        'customer': ({
            'id': order.customer_id,
            'name': order.customer.name,
            'phone': order.customer.phone,
            'remark': order.customer.remark,
            'deleted_at': order.customer.deleted_at.isoformat() if order.customer.deleted_at else None,
        } if getattr(order, 'customer', None) is not None else None),
        'goods_amount_cny': _decimal_to_json(order.goods_amount_cny),
        'customer_transport_fee_cny': _decimal_to_json(order.customer_transport_fee_cny),
        'transport_payer': order.transport_payer,
        'amount_due_cny': _decimal_to_json(order.amount_due_cny),
        'received_amount_cny': _decimal_to_json(received_amount(order)),
        'remaining_amount_cny': _decimal_to_json(remaining_amount(order)),
        'total_revenue': _decimal_to_json(order.total_revenue),
        'total_cost': _decimal_to_json(order.total_cost),
        'total_profit': _decimal_to_json(order.total_profit),
        'fifo_cost': _decimal_to_json(order.fifo_cost_cny),
        'contribution_profit': _decimal_to_json(order.contribution_profit_cny),
        'actual_transport_cost_cny': _decimal_to_json(order.actual_transport_cost_cny),
        'locked': order.locked,
        'draft_revision': sales_order_revision(order) if order.fulfillment_status == 'draft' else None,
        'price_revision': sales_price_revision(order) if order.fulfillment_status in ('confirmed', 'shipped') else None,
        'created_at': order.created_at.isoformat() if order.created_at else None,
        'confirmed_at': order.confirmed_at.isoformat() if order.confirmed_at else None,
        'cancelled_at': order.cancelled_at.isoformat() if order.cancelled_at else None,
        'note': order.note,
        'items': items,
        'payment_notes': _serialize_payment_notes(order),
        'payment_review': None if order.no_payment_required else _serialize_payment_review(order),
        'preorder_preparation': preparations[-1] if preparations else None,
        'preorder_preparations': preparations,
        'preorder_reservations': [{'id': event.pk, 'business_date': event.metadata.get('business_date'),
            'item_ids': event.metadata.get('item_ids', [])} for event in item_events if event.command_name == 'reserve_sales_preorder'],
        'item_changes': [{
            'at': event.created_at.isoformat(), 'before': event.metadata['before'],
            'removed_ids': event.metadata['removed_ids'], 'removed': event.metadata['removed'], 'added': event.metadata['added'],
            'old_due': event.metadata['old_amount_due_cny'], 'new_due': event.metadata['new_amount_due_cny'],
        } for event in item_events if event.command_name == 'change_sales_items'],
        'sales_shipment': ({
            'id': order.sales_shipment.id,
            'business_date': order.sales_shipment.business_date.isoformat(),
            'fifo_cost_cny': _decimal_to_json(order.sales_shipment.fifo_cost_cny),
        } if hasattr(order, 'sales_shipment') else None),
        'sales_receipt': ({
            'id': active_receipt.id,
            'amount_cny': _decimal_to_json(active_receipt.amount_cny),
            'business_date': active_receipt.business_date.isoformat(),
            'fund_account_id': active_receipt.fund_account_id,
        } if active_receipt is not None else None),
        'sales_receipts': [{
            'id': receipt.id,
            'amount_cny': _decimal_to_json(receipt.amount_cny),
            'business_date': receipt.business_date.isoformat(),
            'fund_account_id': receipt.fund_account_id,
            'reversed_at': receipt.reversed_at.isoformat() if receipt.reversed_at else None,
            'reversal_business_date': (
                receipt.reversal_ledger_transaction.business_date.isoformat()
                if receipt.reversal_ledger_transaction_id else None
            ),
            'reversal_reason': receipt.reversal_reason,
        } for receipt in receipt_history],
        'sales_refund': ({
            'id': order.sales_refund.id,
            'amount_cny': _decimal_to_json(order.sales_refund.amount_cny),
            'business_date': order.sales_refund.business_date.isoformat(),
            'fund_account_id': order.sales_refund.fund_account_id,
            'accounts': [{
                'fund_account_id': posting.account_id,
                'amount_cny': _decimal_to_json(-posting.amount),
            } for posting in order.sales_refund.ledger_transaction.postings.all() if posting.account_id],
        } if hasattr(order, 'sales_refund') else None),
        'sales_return': ({
            'id': order.sales_return.id,
            'amount_cny': _decimal_to_json(order.sales_return.amount_cny),
            'fifo_cost_cny': _decimal_to_json(order.sales_return.fifo_cost_cny),
            'business_date': order.sales_return.business_date.isoformat(),
            'reason': order.sales_return.reason,
        } if hasattr(order, 'sales_return') else None),
        'sales_transport_cost': ({
            'id': order.sales_transport_cost.id,
            'actual_cost_cny': _decimal_to_json(order.sales_transport_cost.actual_cost_cny),
            'business_date': order.sales_transport_cost.business_date.isoformat(),
            'fund_account_id': order.sales_transport_cost.fund_account_id,
        } if hasattr(order, 'sales_transport_cost') else None),
        'refund_due': _decimal_to_json(max(Decimal(0), received_amount(order) - order.amount_due_cny)) if batches else 0,
        'dispatches': batches,
        'dispatch_adjustments': adjustments,
        'can_dispatch': order.fulfillment_status == 'confirmed' and any(
            i['dispatch_ready'] and sum(a['quantity'] for a in i['allocations']
                                        if a['status'] == 'fulfilled') < i['quantity'] for i in items),
        'available_actions': _sales_order_available_actions(order, batches),
    }


def _sales_order_available_actions(order, batches=()):
    actions = []
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.DRAFT:
        actions.extend(['confirm', 'cancel'])
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.CONFIRMED:
        preorders = [item for item in order.items.all() if item.fulfillment_type == SalesOrderItem.FulfillmentType.PREORDER]
        if all(item.source_purchase_order_id is None or (
            item.source_purchase_order.status == PurchaseOrder.Status.RECEIVED
            and item.source_purchase_order.deleted_at is None
        ) for item in preorders):
            actions.append('ship')
        if order.can_collect_payment:
            actions.append('receive')
        if (
            order.payment_status in (SalesOrder.PaymentStatus.PAID, SalesOrder.PaymentStatus.PARTIAL)
            and any(receipt.reversed_at is None for receipt in _sales_receipt_history(order))
        ):
            actions.append('withdraw_receipt')
        actions.append('cancel')
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.SHIPPED:
        actions.append('return')
        if order.can_collect_payment:
            actions.append('receive')
        if not hasattr(order, 'sales_transport_cost'):
            actions.append('transport_cost')
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.CANCELLED and order.payment_status == SalesOrder.PaymentStatus.REFUND_PENDING:
        actions.append('refund')
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.RETURNED:
        if order.payment_status == SalesOrder.PaymentStatus.REFUND_PENDING:
            actions.append('refund')
        if not hasattr(order, 'sales_transport_cost'):
            actions.append('transport_cost')
    if batches:
        excluded = {'transport_cost'}
        if not batches[0]['single']:
            excluded.update({'cancel', 'withdraw_receipt', 'return', 'ship'})
        actions = [a for a in actions if a not in excluded]
    return actions


def _sales_receipt_history(order):
    cache = getattr(order, '_prefetched_objects_cache', {})
    if 'sales_receipts' in cache:
        return list(cache['sales_receipts'])
    return list(SalesReceipt.objects.filter(sales_order=order).select_related(
        'fund_account', 'ledger_transaction', 'reversal_ledger_transaction',
    ).order_by('id'))

def _decimal_to_json(value):
    if value is None:
        return None
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def serialize_purchase_order(order):
    items = []
    for item in order.items.select_related('cigar', 'accessory').prefetch_related('batches', 'accessory__images').all():
        batches = [
            {
                'batch_id': batch.id,
                'quantity': batch.quantity,
                'remaining': batch.remaining,
                'unit_cost_cny': _decimal_to_json(batch.unit_cost_cny),
                'purchased_at': batch.purchased_at.isoformat(),
            }
            for batch in item.batches.all()
        ]
        items.append({
            'id': item.id,
            **order_product_fields(item),
            'quantity': item.quantity,
            'sticks': None if item.accessory_id else item.quantity,
            'purchase_unit': item.purchase_unit,
            'box_size': item.box_size,
            'box_quantity': item.box_quantity,
            'quantity_sticks': item.quantity if item.purchase_unit == 'stick' else None,
            'unit_price_rub_per_box': _decimal_to_json(item.unit_price_rub_per_box),
            'unit_price_rub_per_stick': _decimal_to_json(item.unit_price_rub_per_stick),
            **({'unit_price_rub_per_piece': _decimal_to_json(item.unit_price_rub_per_piece)} if item.accessory_id else {}),
            'rub_subtotal': _decimal_to_json(
                Decimal(item.quantity) * item.unit_price_rub_per_piece
                if item.accessory_id and item.unit_price_rub_per_piece is not None else
                (Decimal(item.quantity) * item.unit_price_rub_per_stick)
                if item.purchase_unit == 'stick' and item.unit_price_rub_per_stick is not None
                else (Decimal(item.box_quantity) * item.unit_price_rub_per_box)
                if item.box_quantity is not None and item.unit_price_rub_per_box is not None else None
            ),
            'packaging_status': item.packaging_status,
            'unit_price_rub': _decimal_to_json(item.unit_price_rub),
            'unit_price_cny': _decimal_to_json(item.unit_price_cny),
            'batches': batches,
        })
    return {
        'id': order.id,
        'order_number': order.order_number,
        'status': order.status,
        'supplier_id': order.supplier_id,
        'supplier_name': order.supplier.name,
        'rub_total': _decimal_to_json(order.rub_total),
        'exchange_rate': _decimal_to_json(order.exchange_rate),
        'cny_total': _decimal_to_json(order.cny_total),
        'operator_id': order.operator_id,
        'note': order.note,
        'version': order.version,
        'business_date': order.draft_business_date.isoformat() if order.draft_business_date else None,
        'items': items,
    }


def _get_customer(raw_customer_id):
    if not raw_customer_id:
        return None
    customer_id = _to_positive_int(raw_customer_id, '客户ID')
    try:
        return Customer.objects.get(id=customer_id, deleted_at__isnull=True)
    except Customer.DoesNotExist:
        raise OrderServiceError('客户不存在')


def _transport_payer(raw_payer, customer_fee):
    """Validate explicit payers and infer omitted values for legacy clients."""
    if raw_payer in (None, ""):
        # 旧客户端没有承担方字段，按原有收费数据无损推断。
        return (
            SalesOrder.TransportPayer.CUSTOMER
            if customer_fee > 0 else SalesOrder.TransportPayer.COMPANY
        )
    payer = str(raw_payer).strip()
    if payer not in SalesOrder.TransportPayer.values:
        raise OrderServiceError("人肉费承担方无效")
    if payer == SalesOrder.TransportPayer.COMPANY and customer_fee != 0:
        raise OrderServiceError("公司承担人肉费时客户收费必须为零")
    return payer


def _check_accessory_sale(product, preorder, source):
    try:
        validate_sale(product, preorder)
    except ValidationError as exc:
        raise OrderServiceError(exc.messages[0]) from exc
    if preorder and not source:
        raise OrderServiceError('配件预售必须指定采购单')


def _draft_items(items, transport_fee):
    """创建和编辑共用校验，先核对完整金额再写入订单和明细。"""
    snapshots = []
    goods_amount = Decimal("0.00")
    for idx, raw_item in enumerate(items, start=1):
        if not isinstance(raw_item, dict):
            raise OrderServiceError(f"第{idx}个商品格式错误")
        accessory = cigar = None
        if raw_item.get('accessory_id') is not None or raw_item.get('sale_unit') == 'piece':
            if raw_item.get('cigar_id') is not None or raw_item.get('box_size') is not None or raw_item.get('sale_unit') != 'piece':
                raise OrderServiceError('配件只能按件销售，不填写雪茄或盒规')
            raw_id = raw_item.get('accessory_id')
            if type(raw_id) is not int or not 0 < raw_id < 2**63:
                raise OrderServiceError('配件编号无效')
            accessory = Accessory.objects.filter(pk=raw_id).first()
            if not accessory:
                raise OrderServiceError('配件不存在')
            _check_accessory_sale(accessory, raw_item.get('fulfillment_type') == 'preorder',
                                  raw_item.get('source_purchase_order_id'))
        else:
            try:
                cigar = Cigar.objects.get(id=_to_positive_int(raw_item.get("cigar_id"), f"第{idx}个商品ID"))
            except Cigar.DoesNotExist:
                raise OrderServiceError(f"第{idx}个商品不存在")
        fulfillment_type = str(raw_item.get("fulfillment_type") or SalesOrderItem.FulfillmentType.IN_STOCK)
        if fulfillment_type not in SalesOrderItem.FulfillmentType.values:
            raise OrderServiceError(f"第{idx}个商品履约类型错误")
        sale_unit = str(raw_item.get("sale_unit") or SalesOrderItem.SaleUnit.STICK)
        if sale_unit not in SalesOrderItem.SaleUnit.values:
            raise OrderServiceError(f"第{idx}个商品销售单位错误")
        sale_unit_price = _to_money(raw_item.get("unit_price"), f"第{idx}个商品单价")
        if accessory:
            quantity = raw_item.get('quantity', raw_item.get('sale_quantity'))
            sale_quantity = raw_item.get('sale_quantity', quantity)
            if type(quantity) is not int or type(sale_quantity) is not int or quantity <= 0 or sale_quantity != quantity:
                raise OrderServiceError('配件数量必须为一致的正整数')
            box_size = None
        elif sale_unit == SalesOrderItem.SaleUnit.BOX:
            sale_quantity = _to_positive_int(raw_item.get("sale_quantity"), f"第{idx}个商品销售盒数")
            box_size = _to_positive_int(raw_item.get("box_size"), f"第{idx}个商品包装支数")
            quantity = sale_quantity * box_size
            if raw_item.get("quantity") not in (None, "") and _to_positive_int(raw_item.get("quantity"), f"第{idx}个商品数量") != quantity:
                raise OrderServiceError(f"第{idx}个商品盒装数量与包装快照不一致")
        else:
            quantity = _to_positive_int(raw_item.get("quantity"), f"第{idx}个商品数量")
            sale_quantity = quantity
            box_size = None
        if quantity > 2_147_483_647:
            raise OrderServiceError(f"第{idx}个商品数量超出可记录范围")
        revenue = sale_unit_price * sale_quantity
        if revenue > MAX_SALES_AMOUNT:
            raise OrderServiceError(f"第{idx}个商品金额超出可记录范围")
        snapshots.append(SalesOrderItem(
            cigar=cigar, accessory=accessory, quantity=quantity,
            unit_price=sale_unit_price,
            unit_cost=Decimal("0.00"), revenue=revenue, cost=Decimal("0.00"), profit=Decimal("0.00"),
            fulfillment_type=fulfillment_type, sale_unit=sale_unit,
            sale_quantity=sale_quantity, box_size=box_size,
            source_purchase_order_id=_source_purchase_id(raw_item.get("source_purchase_order_id")),
        ))
        goods_amount += revenue
        if goods_amount + transport_fee > MAX_SALES_AMOUNT:
            raise OrderServiceError("订单金额超出可记录范围")
    return snapshots, goods_amount


@transaction.atomic
def create_sales_order_draft(*, items, operator, customer=None, customer_id=None,
                             shipping_address=...,
                             customer_name="", payment_method_id=None,
                             payment_manual=None, customer_transport_fee_cny=0,
                             transport_payer=None, note="", agent_context=None, business_date=None):
    """创建可编辑的销售草稿，不预留库存。"""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name="create_sales_order_draft")
    _acquire_sqlite_writer_gate()
    if not isinstance(items, list) or not items:
        raise OrderServiceError("至少需要一个商品")

    customer_obj = customer or _get_customer(customer_id)
    if customer_obj and not customer_name:
        customer_name = customer_obj.name
    transport_fee = _to_money(customer_transport_fee_cny, "客户人肉费")
    selected_transport_payer = _transport_payer(transport_payer, transport_fee)
    selected_payment_method_id = (
        _to_positive_int(payment_method_id, "收款方式ID")
        if payment_method_id not in (None, "") else None
    )
    snapshots, goods_amount = _draft_items(items, transport_fee)
    from .shipping import apply_shipping
    order = SalesOrder(
        customer=customer_obj,
        customer_name=customer_name or "",
        operator=operator,
        fulfillment_status=SalesOrder.FulfillmentStatus.DRAFT,
        payment_status=SalesOrder.PaymentStatus.UNPAID,
        status="draft",
        locked=False,
        note=note or "",
        payment_method_id=selected_payment_method_id,
        payment_manual=payment_manual or {},
    )

    apply_shipping(order, shipping_address)
    order.save()
    for item in snapshots:
        item.sales_order = order
        item.save()
    from .preorders import validate_sources
    validate_sources(list(order.items.all()))
    goods_amount = goods_amount.quantize(MONEY_PLACES)
    order.goods_amount_cny = goods_amount
    order.customer_transport_fee_cny = transport_fee
    order.transport_payer = selected_transport_payer
    order.amount_due_cny = (goods_amount + transport_fee).quantize(MONEY_PLACES)
    order.total_revenue = goods_amount
    order.total_cost = Decimal("0.00")
    order.total_profit = Decimal("0.00")
    order.fifo_cost_cny = Decimal("0.00")
    order.contribution_profit_cny = Decimal("0.00")
    order.save(update_fields=[
        "goods_amount_cny", "customer_transport_fee_cny", "transport_payer",
        "amount_due_cny",
        "total_revenue", "total_cost", "total_profit", "fifo_cost_cny",
        "contribution_profit_cny",
    ])
    _record_order_event(
        order, operator=operator, context=context, note=note,
        metadata=_sales_event_metadata(order, business_date),
    )
    return order


def sales_order_revision(order):
    if hasattr(order, '_order_revision'):
        return order._order_revision or 0
    return order.events.order_by('-id').values_list('id', flat=True).first() or 0


def sales_price_revision(order):
    # 常规收款不一定追加订单事件，改价预览同时依赖有效实收。
    phase = 'shipped:' if order.fulfillment_status == SalesOrder.FulfillmentStatus.SHIPPED else ''
    return f'{phase}{sales_order_revision(order)}:{received_amount(order):.2f}'


@transaction.atomic
def update_sales_order_draft(*, sales_order_id, items, operator, customer=None, customer_id=None,
                             shipping_address=...,
                             customer_name="", payment_method_id=None, payment_manual=None,
                             customer_transport_fee_cny=0, transport_payer=None,
                             note="", agent_context=None, business_date=None,
                             items_only=False, expected_revision=None):
    """整体替换未锁定、未收款草稿的业务快照。"""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name="update_sales_order_draft")
    _acquire_sqlite_writer_gate()
    order = SalesOrder.objects.select_for_update().get(id=_to_positive_int(sales_order_id, "销售单ID"))
    if (order.fulfillment_status != SalesOrder.FulfillmentStatus.DRAFT or
            order.payment_status != SalesOrder.PaymentStatus.UNPAID or order.locked):
        raise OrderServiceError("当前订单不能编辑草稿")
    if StockAllocation.objects.filter(sales_order_item__sales_order=order).exists():
        raise OrderServiceError("存在库存分配的订单不能编辑草稿")
    if items_only and shipping_address is not ...:
        raise OrderServiceError("编辑商品时不能同时修改收货地址")
    if items_only or shipping_address is not ... or expected_revision is not None:
        if type(expected_revision) is not int or expected_revision < 0:
            raise OrderServiceError("请重新打开草稿后编辑商品或收货地址")
        if expected_revision != sales_order_revision(order):
            raise OrderServiceError("订单已被其他人修改，请保留当前输入并重新打开最新草稿")
    if items_only:
        # 商品编辑仅替换明细，保留锁内读取的客户、收款配置、运费和备注。
        customer, customer_id = order.customer, order.customer_id
        customer_name = order.customer_name
        payment_method_id, payment_manual = order.payment_method_id, order.payment_manual
        customer_transport_fee_cny, transport_payer = order.customer_transport_fee_cny, order.transport_payer
        note = order.note
    if not isinstance(items, list) or not items:
        raise OrderServiceError("至少需要一个商品")
    transport_fee = _to_money(customer_transport_fee_cny, "客户人肉费")
    selected_transport_payer = _transport_payer(transport_payer, transport_fee)

    snapshots, goods_amount = _draft_items(items, transport_fee)
    customer_obj = customer or _get_customer(customer_id)
    if customer_obj and not customer_name:
        customer_name = customer_obj.name
    order.items.all().delete()
    for item in snapshots:
        item.sales_order = order
        item.save()
    from .preorders import validate_sources
    validate_sources(list(order.items.all()), allow_received=True)
    customer_changed = (order.customer_id != getattr(customer_obj, 'pk', None) or
                        (not customer_obj and order.customer_name != (customer_name or "")))
    order.customer, order.customer_name = customer_obj, customer_name or ""
    if not items_only and (shipping_address is not ... or customer_changed):
        from .shipping import apply_shipping
        apply_shipping(order, shipping_address)
    order.payment_method_id = _to_positive_int(payment_method_id, "收款方式ID") if payment_method_id not in (None, "") else None
    order.payment_manual, order.note = payment_manual or {}, note or ""
    order.goods_amount_cny = goods_amount.quantize(MONEY_PLACES)
    order.customer_transport_fee_cny = transport_fee
    order.transport_payer = selected_transport_payer
    order.amount_due_cny = (order.goods_amount_cny + order.customer_transport_fee_cny).quantize(MONEY_PLACES)
    order.total_revenue, order.total_cost = order.goods_amount_cny, Decimal("0.00")
    order.total_profit, order.fifo_cost_cny, order.contribution_profit_cny = Decimal("0.00"), Decimal("0.00"), Decimal("0.00")
    order.save()
    _record_order_event(order, operator=operator, context=context, note=note, metadata=_sales_event_metadata(order, business_date))
    return order




def _reserve_box_stock_fifo(*, order, item, operator, context, note=''):
    try:
        return inventory_module.reserve_order_item(
            order=order, item=item, operator=operator, context=context, note=note,
        )
    except inventory_module.InventoryInsufficientError as error:
        raise InsufficientStockError(str(error), details=error.details) from error
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error


@_retry_sqlite_locked
@transaction.atomic
def confirm_sales_order(*, sales_order_id, operator, agent_context=None, note="",
                        business_date=None):
    """确认未收款草稿，并预留其中的现货库存。"""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name="confirm_sales_order")
    require_day1_completed()
    _acquire_sqlite_writer_gate()
    order = SalesOrder.objects.select_for_update().get(id=_to_positive_int(sales_order_id, "销售单ID"))
    if (order.fulfillment_status != SalesOrder.FulfillmentStatus.DRAFT or
            order.payment_status != SalesOrder.PaymentStatus.UNPAID):
        raise OrderServiceError("当前订单不能确认")
    total_cost = Decimal("0.00")
    items = list(order.items.select_for_update().select_related("cigar").order_by("id"))
    from .preorders import validate_sources
    validate_sources(items, confirming=True, allow_received=True, sales_order_id=order.pk)
    for item in items:
        if item.accessory_id:
            _check_accessory_sale(item.accessory, item.fulfillment_type == 'preorder', item.source_purchase_order_id)
        if item.fulfillment_type == SalesOrderItem.FulfillmentType.PREORDER:
            item_cost = Decimal("0.00")
        elif item.sale_unit == SalesOrderItem.SaleUnit.BOX:
            item_cost = _reserve_box_stock_fifo(order=order, item=item, operator=operator, context=context, note=note)
        else:
            item_cost = _reserve_stock_fifo(
                order=order, item=item, cigar=item.cigar, quantity=item.quantity,
                operator=operator, context=context, note=note,
            )
        item.cost = Decimal("0.00")
        item.unit_cost = Decimal("0.00")
        item.profit = Decimal("0.00")
        item.save(update_fields=["cost", "unit_cost", "profit"])
    now = timezone.now()
    order.total_cost = Decimal("0.00")
    order.total_profit = Decimal("0.00")
    order.fulfillment_status = SalesOrder.FulfillmentStatus.CONFIRMED
    order.status = "pending_payment"
    order.confirmed_at = now
    order.locked, order.locked_by, order.locked_at = True, operator, now
    if note:
        order.note = note
    order.save()
    _record_order_event(order, operator=operator, context=context, note=note, metadata=_sales_event_metadata(order, business_date))
    from .preorders import reserve_arrived_items
    reserve_arrived_items(order=order, items=items, business_date=business_date or moscow_business_date(),
        operator=operator, context=replace(context, command_name='reserve_sales_preorder'), note='确认预售时来源已到货，自动预留')
    if items and all(item.fulfillment_type == SalesOrderItem.FulfillmentType.IN_STOCK for item in items):
        from internal_notifications.business import schedule_order_notification
        schedule_order_notification("waiting_shipment", order, operator, items=items, business_date=business_date)
    return order


@_retry_sqlite_locked
@transaction.atomic
def cancel_confirmed_sales_order(*, sales_order_id, operator, agent_context=None, note="",
                                 business_date=None):
    """取消草稿或未出库的已确认订单；已确认订单同时释放预留。"""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name="cancel_confirmed_sales_order")
    _acquire_sqlite_writer_gate()
    order = SalesOrder.objects.select_for_update().get(id=_to_positive_int(sales_order_id, "销售单ID"))
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.DRAFT:
        if order.payment_status != SalesOrder.PaymentStatus.UNPAID or order.locked:
            raise OrderServiceError("当前订单不能取消")
        if StockAllocation.objects.filter(sales_order_item__sales_order=order).exists():
            raise OrderServiceError("存在库存分配的草稿不能取消")
        now = timezone.now()
        order.fulfillment_status = SalesOrder.FulfillmentStatus.CANCELLED
        order.status, order.cancelled_at = "cancelled", now
        order.locked, order.locked_by, order.locked_at = True, operator, now
        if note:
            order.note = note
        order.save()
        from privnote.services.payment_submissions import close_open_submissions
        closed_submission_ids = close_open_submissions(order=order, reason='order_cancelled')
        metadata = _sales_event_metadata(order, business_date)
        if closed_submission_ids:
            metadata.update({
                'payment_submission_ids_closed': closed_submission_ids,
                'payment_submission_close_reason': 'order_cancelled',
                'idempotency_key': context.idempotency_key,
            })
        _record_order_event(order, operator=operator, context=context, note=note, metadata=metadata)
        return order
    require_day1_completed()
    if order.fulfillment_status != SalesOrder.FulfillmentStatus.CONFIRMED:
        raise OrderServiceError("当前订单不能取消")
    if order.payment_status not in (SalesOrder.PaymentStatus.UNPAID, SalesOrder.PaymentStatus.PARTIAL, SalesOrder.PaymentStatus.PAID):
        raise OrderServiceError("当前付款状态不能取消")
    if StockAllocation.objects.filter(
        sales_order_item__sales_order=order,
        status=StockAllocation.Status.FULFILLED,
    ).exists():
        raise OrderServiceError("已出库订单不能取消")
    if SalesShipment.objects.filter(sales_order=order).exists():
        raise OrderServiceError("已出库订单不能取消")
    now = timezone.now()
    try:
        inventory_module.release_order(
            order=order, operator=operator, context=context, note=note,
        )
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error
    order.fulfillment_status = SalesOrder.FulfillmentStatus.CANCELLED
    order.payment_status = (SalesOrder.PaymentStatus.REFUND_PENDING if order.payment_status in (SalesOrder.PaymentStatus.PAID, SalesOrder.PaymentStatus.PARTIAL) else SalesOrder.PaymentStatus.UNPAID)
    order.status, order.cancelled_at = "cancelled", now
    if note:
        order.note = note
    order.save()
    from privnote.services.payment_submissions import close_open_submissions
    closed_submission_ids = close_open_submissions(order=order, reason='order_cancelled')
    metadata = _sales_event_metadata(order, business_date)
    if closed_submission_ids:
        metadata.update({
            'payment_submission_ids_closed': closed_submission_ids,
            'payment_submission_close_reason': 'order_cancelled',
            'idempotency_key': context.idempotency_key,
        })
    _record_order_event(order, operator=operator, context=context, note=note, metadata=metadata)
    from internal_notifications.business import schedule_order_notification
    schedule_order_notification("cancelled", order, operator, reason=note, business_date=business_date)
    return order


@_retry_sqlite_locked
@transaction.atomic
def split_purchase_batch_box(*, batch_id, operator, agent_context=None, note=''):
    """把一个可用完整盒拆成同批次散支。"""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name='split_purchase_batch_box')
    require_day1_completed()
    _acquire_sqlite_writer_gate()
    try:
        return inventory_module.split_box(
            batch_id=_to_positive_int(batch_id, '批次ID'),
            operator=operator,
            context=context,
            note=note,
        )
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error


def create_purchase_order(*, supplier_id, items, business_date=None, operator,
                          idempotency_key=None, expected_version=None, note='',
                          exchange_rate=None, agent_context=None):
    from accounting.purchase_actions import (
        PurchaseActionError, create_purchase_order as create_draft,
        normalize_legacy_purchase_item,
    )
    if not idempotency_key:
        # 仅兼容旧内部调用；canonical/API 仍必须显式提供 key/date。
        idempotency_key = (
            getattr(agent_context, 'idempotency_key', None)
            or f'legacy-purchase-{uuid4().hex}'
        )
        if business_date is None:
            business_date = moscow_business_date()
    elif business_date is None:
        raise PurchaseActionError('invalid_business_date', {'business_date': '必须显式提供'})
    normalized_items = []
    legacy_input = False
    for index, raw in enumerate(items or []):
        if not isinstance(raw, dict):
            raise PurchaseActionError('invalid_items', {'item_index': index})
        if raw.get('purchase_unit') in ('stick', 'piece') or raw.get('accessory_id') is not None or raw.get('unit_price_rub_per_piece') is not None:
            normalized_items.append(dict(raw))
        elif 'box_quantity' in raw or 'unit_price_rub_per_box' in raw:
            normalized_items.append(raw)
        else:
            legacy_input = True
            legacy_cny = raw.get('unit_price_cny')
            if legacy_cny in (None, '') and exchange_rate not in (None, ''):
                try:
                    legacy_cny = Decimal(str(raw.get('unit_price_rub'))) * Decimal(str(exchange_rate))
                except (InvalidOperation, TypeError, ValueError):
                    raise PurchaseActionError('invalid_exchange_rate')
            normalized_items.append(
                normalize_legacy_purchase_item(
                    box_size=raw.get('box_size'),
                    quantity_sticks=raw.get('quantity'),
                    unit_price_rub_per_stick=raw.get('unit_price_rub'),
                    unit_price_cny_per_stick=legacy_cny,
                ) | {'cigar_id': raw.get('cigar_id')}
            )
    try:
        order = create_draft(
            supplier_id=supplier_id, items=normalized_items, business_date=business_date,
            operator=operator, idempotency_key=idempotency_key,
            expected_version=expected_version, note=note, exchange_rate=exchange_rate,
        )
    except PurchaseActionError as error:
        if legacy_input:
            if error.code == 'supplier_not_found':
                raise OrderServiceError('供应商不存在', details=error.details)
            if error.code == 'cigar_not_found':
                index = error.details.get('item_index', 0) + 1
                raise OrderServiceError(f'第{index}个采购明细雪茄不存在', details=error.details)
            raise OrderServiceError(error.code, details=error.details)
        raise
    return order


@_retry_sqlite_locked
@transaction.atomic
def create_sales_order(*, items, operator, customer=None, customer_id=None,
                       customer_name='', payment_method_id=None, payment_manual=None,
                       customer_transport_fee_cny=0, transport_payer=None, note='', agent_context=None):
    """Create a pending sales order and reserve in-stock items FIFO."""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name='create_sales_order')
    require_day1_completed()
    _acquire_sqlite_writer_gate()
    if not isinstance(items, list) or not items:
        raise OrderServiceError('至少需要一个商品')

    customer_obj = customer or _get_customer(customer_id)
    if customer_obj and not customer_name:
        customer_name = customer_obj.name
    selected_payment_method_id = None
    if payment_method_id:
        selected_payment_method_id = _to_positive_int(payment_method_id, '收款方式ID')

    order = SalesOrder.objects.create(
        customer=customer_obj,
        customer_name=customer_name or '',
        operator=operator,
        status='pending_payment',
        note=note or '',
        payment_method_id=selected_payment_method_id,
        payment_manual=payment_manual or {},
    )

    total_revenue = Decimal('0.00')
    total_cost = Decimal('0.00')
    created_items = []
    transport_fee = _to_money(customer_transport_fee_cny, '客户人肉费')
    selected_transport_payer = _transport_payer(transport_payer, transport_fee)

    for idx, raw_item in enumerate(items, start=1):
        if not isinstance(raw_item, dict):
            raise OrderServiceError(f'第{idx}个商品格式错误')
        if raw_item.get('accessory_id') is not None or raw_item.get('sale_unit') == 'piece':
            raise OrderServiceError('配件请使用销售草稿和确认流程')
        cigar_id = _to_positive_int(raw_item.get('cigar_id'), f'第{idx}个商品ID')
        quantity = _to_positive_int(raw_item.get('quantity', 1), f'第{idx}个商品数量')
        unit_price = _to_money(raw_item.get('unit_price', 0), f'第{idx}个商品单价')
        fulfillment_type = str(raw_item.get('fulfillment_type') or SalesOrderItem.FulfillmentType.IN_STOCK)
        if fulfillment_type not in SalesOrderItem.FulfillmentType.values:
            raise OrderServiceError(f'第{idx}个商品履约类型错误')
        sale_unit = str(raw_item.get('sale_unit') or SalesOrderItem.SaleUnit.STICK)
        if sale_unit not in SalesOrderItem.SaleUnit.values:
            raise OrderServiceError(f'第{idx}个商品销售单位错误')
        if sale_unit == SalesOrderItem.SaleUnit.BOX:
            sale_quantity = _to_positive_int(raw_item.get('sale_quantity'), f'第{idx}个商品销售盒数')
            box_size = _to_positive_int(raw_item.get('box_size'), f'第{idx}个商品包装支数')
            if quantity != sale_quantity * box_size:
                raise OrderServiceError(f'第{idx}个商品盒装数量与包装快照不一致')
        else:
            sale_quantity = quantity
            box_size = None

        try:
            cigar = Cigar.objects.get(id=cigar_id)
        except Cigar.DoesNotExist:
            raise OrderServiceError(f'第{idx}个商品不存在')

        revenue = (unit_price * sale_quantity).quantize(MONEY_PLACES)
        item = SalesOrderItem.objects.create(
            sales_order=order,
            cigar=cigar,
            quantity=quantity,
            unit_price=unit_price,
            unit_cost=Decimal('0.00'),
            revenue=revenue,
            cost=Decimal('0.00'),
            profit=Decimal('0.00'),
            fulfillment_type=fulfillment_type,
            sale_unit=sale_unit,
            sale_quantity=sale_quantity,
            box_size=box_size,
        )
        created_items.append(item)

        if fulfillment_type == SalesOrderItem.FulfillmentType.IN_STOCK:
            if sale_unit == SalesOrderItem.SaleUnit.BOX:
                _reserve_box_stock_fifo(
                    order=order, item=item, operator=operator, context=context, note=note,
                )
            else:
                _reserve_stock_fifo(
                    order=order, item=item, cigar=cigar, quantity=quantity,
                    operator=operator, context=context, note=note,
                )

        item.unit_cost = Decimal('0.00')
        item.cost = Decimal('0.00')
        item.profit = Decimal('0.00')
        item.save(update_fields=['unit_cost', 'cost', 'profit'])

        total_revenue += revenue
        total_cost += item.cost

    order.total_revenue = total_revenue.quantize(MONEY_PLACES)
    order.fulfillment_status = SalesOrder.FulfillmentStatus.CONFIRMED
    order.payment_status = SalesOrder.PaymentStatus.UNPAID
    order.locked = True
    order.locked_by = operator
    order.confirmed_at = timezone.now()
    order.total_cost = total_cost.quantize(MONEY_PLACES)
    order.total_profit = Decimal('0.00')
    order.goods_amount_cny = order.total_revenue
    order.customer_transport_fee_cny = transport_fee
    order.transport_payer = selected_transport_payer
    order.amount_due_cny = (order.total_revenue + transport_fee).quantize(MONEY_PLACES)
    order.save(update_fields=['total_revenue', 'total_cost', 'total_profit', 'goods_amount_cny', 'customer_transport_fee_cny', 'transport_payer', 'amount_due_cny', 'fulfillment_status', 'payment_status', 'locked', 'locked_by', 'confirmed_at'])

    _record_order_event(
        order,
        operator=operator,
        context=context,
        note=note,
        metadata={'status': order.status},
    )
    if created_items and all(item.fulfillment_type == SalesOrderItem.FulfillmentType.IN_STOCK for item in created_items):
        from internal_notifications.business import schedule_order_notification
        schedule_order_notification("waiting_shipment", order, operator, items=created_items)
    return order


def _reserve_stock_fifo(*, order, item, cigar, quantity, operator, context, note=''):
    # 保留旧内部签名，库存事实统一由库存 Module 写入。
    try:
        return inventory_module.reserve_order_item(
            order=order, item=item, operator=operator, context=context, note=note,
        )
    except inventory_module.InventoryInsufficientError as error:
        raise InsufficientStockError(str(error), details=error.details) from error
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error

@transaction.atomic
def confirm_payment(*, sales_order_id, operator, agent_context=None, note=''):
    """Disabled legacy shortcut; receipt and shipment are independent facts."""
    _require_operator(operator)
    SalesOrder.objects.get(id=_to_positive_int(sales_order_id, '销售单ID'))
    raise OrderServiceError('confirm_payment 已停用；请使用独立的收款与出库服务')


@_retry_sqlite_locked
@transaction.atomic
def cancel_sales_order(*, sales_order_id, operator, agent_context=None, note=''):
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name='cancel_sales_order')
    require_day1_completed()
    _acquire_sqlite_writer_gate()
    order = SalesOrder.objects.select_for_update().get(id=_to_positive_int(sales_order_id, '销售单ID'))
    if order.status == 'cancelled':
        return order
    if order.status == 'paid':
        raise OrderServiceError('已付款订单不能用第一版取消命令自动回滚库存')
    if order.fulfillment_status != SalesOrder.FulfillmentStatus.CONFIRMED:
        raise OrderServiceError('当前订单不能取消')
    if order.payment_status != SalesOrder.PaymentStatus.UNPAID:
        raise OrderServiceError('当前付款状态不能取消')
    if StockAllocation.objects.filter(
        sales_order_item__sales_order=order,
        status=StockAllocation.Status.FULFILLED,
    ).exists():
        raise OrderServiceError('已出库订单不能取消')
    if SalesShipment.objects.filter(sales_order=order).exists():
        raise OrderServiceError('已出库订单不能取消')

    try:
        inventory_module.release_order(
            order=order, operator=operator, context=context, note=note,
        )
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error

    order.status = 'cancelled'
    order.fulfillment_status = SalesOrder.FulfillmentStatus.CANCELLED
    if note:
        order.note = note
    order.save(update_fields=['status', 'fulfillment_status', 'note'] if note else ['status', 'fulfillment_status'])
    _record_order_event(order, operator=operator, context=context, note=note, metadata={'status': order.status})
    return order


def _post_stock_adjustment(*, cost_cny, gain, business_date, operator, context, reason, source_id, opening_correction=False):
    """库存调整统一写资产与当期调整损益，和库存事实处于同一事务。"""
    if not context.idempotency_key:
        raise OrderServiceError('库存调整必须提供幂等键')
    amount = Decimal(cost_cny).quantize(MONEY_PLACES)
    category = (LedgerPosting.Category.INVENTORY_ADJUSTMENT_GAIN
                if gain else LedgerPosting.Category.INVENTORY_ADJUSTMENT_LOSS)
    if opening_correction:
        category = LedgerPosting.Category.OPENING_CAPITAL
    postings = [
        PostingInput(category=LedgerPosting.Category.INVENTORY, currency='CNY',
                     amount=amount if gain else -amount,
                     cny_amount=amount if gain else -amount),
        PostingInput(category=category, currency='CNY', amount=-amount if gain else amount,
                     cny_amount=-amount if gain else amount),
    ]
    return _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT,
        business_date=business_date, postings=postings, operator=operator,
        idempotency_key=context.idempotency_key, description=reason,
        source_type='opening_stock_correction' if opening_correction else 'stock_adjustment', source_id=source_id,
    )


@_retry_sqlite_locked
@transaction.atomic
def adjust_stock(*, cigar_id, quantity_delta, operator, reason='', batch_id=None,
                 unit_cost_cny=None, adjustment_type=AdjustmentRecord.AdjustType.LOSS, inventory_form='stick',
                 business_date=None, agent_context=None):
    """调整可用库存；负向调整不得形成负库存。"""
    operator = _require_operator(operator)
    context = agent_context or AgentContext(command_name='adjust_stock')
    reason = str(reason or '').strip()
    if not reason:
        raise OrderServiceError('库存调整原因不能为空')
    require_day1_completed()
    business_date = business_date or moscow_business_date()
    delta = _to_int(quantity_delta, '库存修正数量')
    cigar_id_for_source = _to_positive_int(cigar_id, '雪茄ID')
    batch_id_for_source = (
        None if batch_id in (None, '') else _to_positive_int(batch_id, '批次ID')
    )
    # 幂等指纹使用排序 JSON 和两位小数规范化，避免请求格式差异产生不同来源。
    if unit_cost_cny is None:
        fingerprint_cost = None
    else:
        try:
            normalized_cost = Decimal(str(unit_cost_cny)).quantize(
                MONEY_PLACES, rounding=ROUND_HALF_UP,
            )
            fingerprint_cost = normalized_cost.to_eng_string()
        except (InvalidOperation, TypeError, ValueError):
            fingerprint_cost = str(unit_cost_cny)
    fingerprint_payload = {
        'cigar_id': cigar_id_for_source,
        'batch_id': batch_id_for_source,
        'delta': delta,
        'inventory_form': str(inventory_form),
        'adjustment_type': str(adjustment_type),
        'unit_cost_cny': fingerprint_cost,
    }
    request_fingerprint = hashlib.sha256(json.dumps(
        fingerprint_payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
    ).encode('utf-8')).hexdigest()
    opening_correction = adjustment_type == AdjustmentRecord.AdjustType.OPENING_CORRECTION
    source_type = 'opening_stock_correction' if opening_correction else 'stock_adjustment'
    # 先升级统一 writer gate，再查询幂等事实，避免并发请求同时通过空检查。
    _acquire_sqlite_writer_gate()
    if context.idempotency_key:
        existing = LedgerTransaction.objects.filter(
            idempotency_key=context.idempotency_key,
            transaction_type=LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT,
        ).first()
        if existing is not None:
            source_prefix = f'stock_adjustment:{request_fingerprint}:'
            if (existing.business_date != business_date or existing.operator_id != operator.pk
                    or existing.description != reason or existing.source_type != source_type
                    or not existing.source_id.startswith(source_prefix)):
                raise LedgerError('idempotency_conflict', code='idempotency_conflict')
            result_batch_raw = existing.source_id[len(source_prefix):]
            if not result_batch_raw.isdigit() or int(result_batch_raw) <= 0:
                raise LedgerError('idempotency_conflict', code='idempotency_conflict')
            result_batch = PurchaseBatch.objects.filter(pk=int(result_batch_raw)).first()
            if (result_batch is None or result_batch.cigar_id != cigar_id_for_source
                    or (batch_id_for_source is not None and result_batch.pk != batch_id_for_source)):
                raise LedgerError('idempotency_conflict', code='idempotency_conflict')
            return result_batch
    if delta == 0:
        raise OrderServiceError('库存修正数量不能为 0')
    if opening_correction:
        day1 = Day1Initialization.objects.get(singleton_key='company')
        original = next((row for row in day1.completion_summary.get('inventory', [])
                         if row.get('batch_id') == batch_id_for_source and row.get('cigar_id') == cigar_id_for_source), None)
        if not original or business_date != day1.business_date or delta >= 0 or unit_cost_cny is not None:
            raise OrderServiceError('期初更正须按 Day 1 日期核减原始批次，沿用原始成本')
        batch = PurchaseBatch.objects.select_for_update().get(pk=batch_id_for_source)
        if (batch.source != PurchaseBatch.Source.OPENING or batch.quantity != original['quantity']
                or batch.original_cost_cny != Decimal(original['total_cost_cny'])
                or batch.unit_cost_cny != Decimal(original['unit_cost_cny'])):
            raise OrderServiceError('期初批次与 Day 1 快照不一致')
        if batch.stock_movements.exclude(movement_type__in=['receive', 'reserve', 'ship']).exists():
            raise OrderServiceError('该批次另有调整、退回或形态变动，需逐笔核对')
        if abs(delta) > batch.remaining or abs(delta) > batch.physical_remaining:
            raise OrderServiceError('期初更正超过当前可用库存')
    if inventory_form not in ('stick', 'box'):
        raise OrderServiceError('库存修正形态必须是 stick 或 box')
    if inventory_form == 'box' and not batch_id:
        raise OrderServiceError('box 修正必须指定批次')
    try:
        cigar = Cigar.objects.get(id=_to_positive_int(cigar_id, '雪茄ID'))
    except Cigar.DoesNotExist:
        raise OrderServiceError('雪茄不存在')

    normalized_unit_cost = (
        None if unit_cost_cny is None
        else _to_signed_money(unit_cost_cny, '成本单价')
    )
    try:
        result = inventory_module.adjust_stock(
            cigar=cigar,
            quantity_delta=delta,
            inventory_form=inventory_form,
            operator=operator,
            context=context,
            reason=reason,
            batch_id=batch_id_for_source,
            unit_cost_cny=normalized_unit_cost,
            adjustment_type=adjustment_type,
        )
    except inventory_module.InventoryInsufficientError as error:
        raise InsufficientStockError(str(error), details=error.details) from error
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error
    source_id = f'stock_adjustment:{request_fingerprint}:{result.batch.pk}'
    ledger = _post_stock_adjustment(
        cost_cny=result.cost_cny,
        gain=delta > 0,
        business_date=business_date,
        operator=operator,
        context=context,
        reason=reason,
        source_id=source_id,
        opening_correction=opening_correction,
    )
    if opening_correction and result.cost_cny != batch.unit_cost_cny * abs(delta):
        raise OrderServiceError('实际扣减成本与期初成本不一致')
    with ledger_mutation_scope(
        reason='inventory_adjustment_fact',
        model='cigars.InventoryAdjustmentAction', operator=operator,
    ):
        action = InventoryAdjustmentAction.objects.create(
            cigar=cigar,
            quantity_delta=delta,
            inventory_form=inventory_form,
            ledger_transaction=ledger,
            business_date=business_date,
            operator=operator,
            reason=reason,
            idempotency_key=context.idempotency_key,
        )
    # 每条明细单独经过模型门禁，避免 bulk_create 绕过事实校验。
    with ledger_mutation_scope(
        reason='inventory_adjustment_fact',
        model='cigars.InventoryAdjustmentLine', operator=operator,
    ):
        for line in result.lines:
            InventoryAdjustmentLine.objects.create(
                action=action,
                purchase_batch=line.batch,
                stock_movement=line.movement,
                quantity_delta=line.quantity_delta,
                box_delta=line.box_delta,
                stick_delta=line.stick_delta,
                cost_delta_cny=line.cost_delta_cny,
                batch_state_after=line.batch_state_after,
            )
    return result.batch


@_retry_sqlite_locked
@transaction.atomic
def reverse_stock_adjustment(*, adjustment_id, business_date, operator,
                             idempotency_key, reason):
    """整次撤销一笔有结构化逐批事实的库存调整。"""
    operator = _require_operator(operator)
    _acquire_sqlite_writer_gate()
    reason = str(reason or '').strip()
    if not reason:
        raise OrderServiceError('撤销原因不能为空')
    require_day1_completed()
    action = InventoryAdjustmentAction.objects.select_for_update().filter(
        pk=_to_positive_int(adjustment_id, '库存调整ID'),
    ).first()
    if action is None:
        raise OrderServiceError('库存调整不存在')
    context = AgentContext(
        command_name='reverse_stock_adjustment', idempotency_key=idempotency_key,
    )
    if action.reversal_transaction_id is not None:
        _reverse_ledger_transaction(
            reversible_transaction_types={LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT},
            original_transaction=action.ledger_transaction,
            business_date=business_date, operator=operator,
            idempotency_key=idempotency_key, reason=reason,
        )
        return action
    try:
        inventory_module.reverse_adjustment(
            action=action, operator=operator, context=context, note=reason,
        )
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error
    reversal = _reverse_ledger_transaction(
        reversible_transaction_types={LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT},
        original_transaction=action.ledger_transaction,
        business_date=business_date, operator=operator,
        idempotency_key=idempotency_key, reason=reason,
    )
    action.reversal_transaction = reversal
    action.reversed_at = timezone.now()
    action.reversal_operator = operator
    action.reversal_reason = reason
    with ledger_mutation_scope(
        reason='inventory_adjustment_reversal',
        model='cigars.InventoryAdjustmentAction', operator=operator,
    ):
        action.save(update_fields=[
            'reversal_transaction', 'reversed_at',
            'reversal_operator', 'reversal_reason',
        ])
    return action


def receive_purchase_order(*, purchase_order_id, operator, agent_context=None, note='',
                           business_date=None, idempotency_key=None):
    """旧入口委托 Task 4 到货动作，保留 Agent 调用兼容性。"""
    from accounting.purchase_actions import (
        PurchaseActionError, receive_paid_purchase_order,
    )
    context = agent_context or AgentContext(command_name='receive_purchase_order')
    key = idempotency_key or context.idempotency_key
    if not key:
        key = f'legacy-purchase-receipt-{uuid4().hex}'
    if context.idempotency_key != key:
        # 旧入口的库存移动与正式到货事实必须使用同一个审计键。
        context = replace(context, idempotency_key=key)
    if business_date is None:
        order = PurchaseOrder.objects.filter(pk=_to_positive_int(purchase_order_id, '进货单ID')).first()
        business_date = (order.draft_business_date if order and order.draft_business_date
                         else moscow_business_date())
    try:
        return receive_paid_purchase_order(
            purchase_order_id=purchase_order_id, business_date=business_date,
            operator=operator, idempotency_key=key, note=note,
            agent_context=context,
        )
    except PurchaseActionError as error:
        raise OrderServiceError(
            error.code, code=error.code, details=error.details,
        ) from error

def get_stock_summary(*, query='', limit=50):
    qs = Cigar.objects.all().order_by('brand', 'english_name')
    if query:
        qs = qs.filter(
            Q(brand__icontains=query)
            | Q(english_name__icontains=query)
            | Q(name__icontains=query)
        )
    results = []
    for cigar in qs[:limit]:
        total = PurchaseBatch.objects.filter(cigar=cigar, remaining__gt=0).aggregate(
            total=Sum('remaining')
        )['total'] or 0
        results.append({
            'cigar_id': cigar.id,
            'brand': cigar.brand,
            'name': cigar.name or cigar.english_name,
            'english_name': cigar.english_name,
            'available_stock': total,
        })
    return results


def update_purchase_order_draft(*, purchase_order_id, items, expected_version,
                               idempotency_key, operator, note=''):
    from accounting.purchase_actions import update_purchase_order_draft as update_draft
    return update_draft(
        purchase_order_id=purchase_order_id, items=items,
        expected_version=expected_version, idempotency_key=idempotency_key,
        operator=operator, note=note,
    )


def cancel_purchase_order(*, purchase_order_id, operator, idempotency_key,
                          expected_version, note=''):
    from accounting.purchase_actions import cancel_purchase_order as cancel_draft
    return cancel_draft(
        purchase_order_id=purchase_order_id, operator=operator,
        idempotency_key=idempotency_key, expected_version=expected_version,
        note=note,
    )
