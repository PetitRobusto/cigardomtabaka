"""销售经营报表的共享只读口径。"""

from datetime import date
from decimal import Decimal

from django.db.models import Sum, Count, Exists, F, Q, OuterRef, Prefetch, Subquery, DecimalField, Value
from django.db.models.functions import Cast, Coalesce

from accounting.business_time import moscow_business_date
from accounting.models import LedgerTransaction
from cigars.models import OrderEvent, SalesOrder, SalesOrderItem, SalesReceipt, StockAllocation


def posted_dispatch_events(command, kind, *, start=None, end=None):
    """仅统计已有正式凭证的分批业务，整单发货由 SalesShipment 统计。"""
    ledgers = LedgerTransaction.objects.filter(
        status=LedgerTransaction.Status.POSTED, transaction_type=kind, source_type='sales_order',
    )
    if start:
        ledgers = ledgers.filter(business_date__gte=start)
    if end:
        ledgers = ledgers.filter(business_date__lte=end)
    events = OrderEvent.objects.filter(command_name=command, metadata__ledger_id__in=ledgers.values('pk'))
    if command == 'dispatch_sales_items':
        events = events.filter(metadata__single=False)
    return events


def dispatch_refunds(*, start=None, end=None):
    events = posted_dispatch_events(
        'refund_sales_difference', LedgerTransaction.TransactionType.SALES_REFUND, start=start, end=end,
    )
    return sum((Decimal(value) for value in events.values_list('metadata__amount', flat=True)), Decimal('0'))


def pending_collection_orders(orders):
    return orders.filter(
        deleted_at__isnull=True,
        amount_due_cny__gt=0,
        fulfillment_status__in=(
            SalesOrder.FulfillmentStatus.CONFIRMED,
            SalesOrder.FulfillmentStatus.SHIPPED,
        ),
        payment_status__in=(SalesOrder.PaymentStatus.UNPAID, SalesOrder.PaymentStatus.PARTIAL),
    )


def pending_collection_summary(orders=None):
    orders = pending_collection_orders(SalesOrder.objects.all() if orders is None else orders)
    receipts = SalesReceipt.objects.filter(sales_order_id=OuterRef('pk'), reversed_at__isnull=True).order_by().values('sales_order_id').annotate(total=Sum('amount_cny')).values('total')
    money = DecimalField(max_digits=14, decimal_places=2)
    refunds = OrderEvent.objects.filter(command_name='refund_sales_difference', sales_order_id=OuterRef('pk')
        ).order_by().values('sales_order_id').annotate(total=Sum(Cast('metadata__amount', money))).values('total')
    totals = orders.annotate(
        _received_cny=Subquery(receipts, output_field=money),
        _refunded_cny=Subquery(refunds, output_field=money),
    ).aggregate(count=Count('id'), due=Sum('amount_due_cny'), received=Sum('_received_cny'), refunded=Sum('_refunded_cny'))
    outstanding = (totals['due'] or Decimal('0.00')) - (totals['received'] or 0) + (totals['refunded'] or 0)
    return {'order_count': totals['count'], 'amount_cny': outstanding.quantize(Decimal('0.01'))}


def _event_day(event, timestamp=None):
    value = event.metadata.get('business_date')
    return date.fromisoformat(value) if value else moscow_business_date(timestamp or event.created_at)


def _pending_at(order, cutoff):
    """Rebuild the confirmed contract and effective receipts on the business day."""
    status = SalesOrder.FulfillmentStatus
    if order.deleted_at and moscow_business_date(order.deleted_at) <= cutoff:
        return Decimal('0')
    returned = getattr(order, 'sales_return', None)
    if returned and returned.business_date <= cutoff:
        return Decimal('0')
    confirmed = moscow_business_date(order.confirmed_at) if order.confirmed_at else None
    cancelled = moscow_business_date(order.cancelled_at) if order.cancelled_at else None
    due = order.amount_due_cny
    for event in order.period_events:
        if event.command_name in ('confirm_sales_order', 'create_sales_order'):
            confirmed = _event_day(event, order.confirmed_at)
            # A deposit may precede an explicitly dated confirmation.
            if event.metadata.get('business_date') and confirmed > cutoff:
                return Decimal('0')
        elif event.command_name in ('cancel_confirmed_sales_order', 'cancel_sales_order'):
            cancelled = _event_day(event, order.cancelled_at)
        elif event.command_name == 'dispatch_sales_items' and _event_day(event) > cutoff:
            if 'charge_before' in event.metadata:
                due -= Decimal(event.metadata['order_fee']) - Decimal(event.metadata['charge_before']['fee'])
        elif event.command_name == 'adjust_sales_remainder' and _event_day(event) > cutoff:
            due -= Decimal(event.metadata['after']) - Decimal(event.metadata['before'])
        elif event.command_name in ('change_sales_prices', 'change_sales_items', 'change_sales_charge'):
            if event.metadata.get('fulfillment_status') == 'draft':
                continue
            change = event.metadata
            # A shipped price correction posts both revenue and receivables on the shipment day.
            shipment_day = change.get('shipment_business_date')
            effective = date.fromisoformat(shipment_day) if shipment_day else _event_day(event)
            if effective > cutoff:
                due -= Decimal(change['new_amount_due_cny']) - Decimal(change['old_amount_due_cny'])

    if cancelled and cancelled <= cutoff:
        return Decimal('0')
    received = -sum((Decimal(e.metadata['amount']) for e in order.period_events
                     if e.command_name == 'refund_sales_difference' and _event_day(e) <= cutoff), Decimal('0'))
    shipment = getattr(order, 'sales_shipment', None)
    dated_sale = bool(shipment and shipment.business_date <= cutoff) or any(
        e.command_name == 'dispatch_sales_items' and _event_day(e) <= cutoff for e in order.period_events)
    for receipt in order.period_receipts:
        if receipt.business_date > cutoff:
            continue
        dated_sale = True
        reversal = receipt.reversal_ledger_transaction
        if reversal is None or reversal.business_date > cutoff:
            received += receipt.amount_cny
    if not dated_sale:
        if confirmed and confirmed > cutoff:
            return Decimal('0')
        if confirmed is None:
            if order.fulfillment_status == status.CANCELLED or moscow_business_date(order.created_at) > cutoff:
                return Decimal('0')
            return None
    if not order.period_receipts and order.payment_status in (SalesOrder.PaymentStatus.PAID, SalesOrder.PaymentStatus.PARTIAL):
        return None
    if (order.fulfillment_status == status.RETURNED and not returned
            or order.fulfillment_status == status.CANCELLED and cancelled is None):
        return None
    return max(due - received, Decimal('0'))


def pending_collection_at(cutoff):
    commands = ('create_sales_order', 'confirm_sales_order', 'cancel_sales_order',
                'cancel_confirmed_sales_order', 'change_sales_prices', 'change_sales_items',
                'adjust_sales_remainder', 'refund_sales_difference', 'dispatch_sales_items', 'change_sales_charge')
    orders = SalesOrder.objects.exclude(fulfillment_status=SalesOrder.FulfillmentStatus.DRAFT).select_related(
        'sales_shipment', 'sales_return',
    ).prefetch_related(
        Prefetch('events', queryset=OrderEvent.objects.filter(command_name__in=commands), to_attr='period_events'),
        Prefetch('sales_receipts', queryset=SalesReceipt.objects.select_related('reversal_ledger_transaction'),
                 to_attr='period_receipts'),
    ).order_by('pk')
    amount, count = Decimal('0.00'), 0
    for order in orders.iterator(chunk_size=300):
        pending = _pending_at(order, cutoff)
        if pending is None:
            return {'amount_cny': None, 'order_count': None}
        if pending > 0:
            count += 1
            amount += pending
    return {'amount_cny': amount, 'order_count': count}


def sales_list_stats(orders):
    """先按订单范围汇总；仅完整预留的已确认订单参与利润估算。"""
    confirmed = SalesOrder.FulfillmentStatus.CONFIRMED
    shipped = SalesOrder.FulfillmentStatus.SHIPPED
    partial = Exists(OrderEvent.objects.filter(sales_order_id=OuterRef('pk'), command_name='dispatch_sales_items'))
    totals = orders.aggregate(
        order_count=Count('id'),
        amount_due=Sum('amount_due_cny', filter=Q(fulfillment_status__in=(confirmed, shipped))),
        shipped_profit=Sum('contribution_profit_cny', filter=Q(fulfillment_status=shipped) | (Q(fulfillment_status=confirmed) & partial)),
    )
    incomplete_items = SalesOrderItem.objects.filter(sales_order_id=OuterRef('pk')).annotate(
        reserved=Sum('allocations__quantity', filter=Q(allocations__status='reserved'), default=0),
    ).exclude(reserved=F('quantity'))
    estimated = orders.filter(fulfillment_status=confirmed).filter(~Exists(incomplete_items))
    margin = estimated.aggregate(total=Sum(F('amount_due_cny') - F('actual_transport_cost_cny')))['total']
    costs = StockAllocation.objects.filter(
        status='reserved', sales_order_item__sales_order_id__in=estimated.values('pk'),
    ).aggregate(total=Sum(Coalesce('fulfilled_cost_cny', F('purchase_batch__unit_cost_cny') * F('quantity'))))['total']
    profit = (totals['shipped_profit'] or Decimal('0.00')) + (margin or 0) - (costs or 0)
    return {
        'order_count': totals['order_count'],
        'amount_due_cny': totals['amount_due'] or Decimal('0.00'),
        'contribution_profit_cny': profit.quantize(Decimal('0.01')),
    }
