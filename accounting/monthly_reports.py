import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Min, Q, Sum

from accounting.business_time import moscow_business_date
from accounting.income_categories import classification
from accounting.models import Expense, ExpenseRefund, LedgerPosting, LedgerTransaction
from accounting.selectors import (
    OPERATING_EXPENSE_CATEGORIES, OTHER_INCOME_CATEGORIES, _operating_profit_facts, _sum_category,
)
from cigars.constants import BRAND_CN_MAP
from cigars.sales_reports import dispatch_refunds, posted_dispatch_events
from cigars.models import (
    PurchaseBatch,
    SalesOrder,
    SalesReceipt,
    SalesRefund,
    SalesReturn,
    SalesShipment,
    SalesTransportCost,
)


MONEY = Decimal('0.01')
RATE = Decimal('0.0001')
TRANSPORT_OPERATING_SUBCATEGORIES = (
    Expense.Subcategory.TRANSPORT_TAXI,
    Expense.Subcategory.TRANSPORT_PUBLIC,
    Expense.Subcategory.TRANSPORT_TRAVEL,
    Expense.Subcategory.TRANSPORT_DELIVERY,
    Expense.Subcategory.TRANSPORT_PARKING,
    Expense.Subcategory.TRANSPORT_FUEL,
)


def _money(value):
    return (value or Decimal('0.00')).quantize(MONEY)


def _month_bounds(month):
    if not hasattr(month, 'year') or not hasattr(month, 'month'):
        raise ValueError('month 必须是 date')
    start = month.replace(day=1)
    end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    return start, end


def _period(month):
    start, calendar_end = _month_bounds(month)
    today = moscow_business_date()
    current_month = today.replace(day=1)
    if start > current_month:
        raise ValueError('month 不能晚于当前业务月份')
    is_current = start == current_month
    end = today if is_current else calendar_end
    previous_calendar_end = start - timedelta(days=1)
    previous_start = previous_calendar_end.replace(day=1)
    if is_current:
        elapsed_days = (end - start).days
        previous_end = min(
            previous_calendar_end,
            previous_start + timedelta(days=elapsed_days),
        )
    else:
        previous_end = previous_calendar_end
    return {
        'start': start,
        'end': end,
        'is_current': is_current,
        'previous_start': previous_start,
        'previous_end': previous_end,
    }


def _ratio(profit, revenue):
    revenue = _money(revenue)
    if revenue <= 0:
        return None
    return (profit / revenue).quantize(RATE)


def _transport_operating_expense(*, start, end):
    """Separate ordinary transport from the legacy `other` ledger bucket."""
    source_transaction_ids = list(
        Expense.objects.filter(
            subcategory__in=TRANSPORT_OPERATING_SUBCATEGORIES,
            ledger_transaction__business_date__lte=end,
        ).values_list('ledger_transaction_id', flat=True)
    )
    if not source_transaction_ids:
        return Decimal('0.00')
    source_ids = [str(transaction_id) for transaction_id in source_transaction_ids]
    postings = LedgerPosting.objects.filter(
        transaction__status=LedgerTransaction.Status.POSTED,
        transaction__business_date__gte=start,
        transaction__business_date__lte=end,
        category=LedgerPosting.Category.OTHER_EXPENSE,
    ).filter(
        Q(transaction_id__in=source_transaction_ids)
        | Q(transaction__source_type='ledger_reversal', transaction__source_id__in=source_ids)
        | Q(transaction_id__in=ExpenseRefund.objects.filter(
            expense__ledger_transaction_id__in=source_transaction_ids,
        ).values('ledger_transaction_id'))
    )
    total = sum(postings.values_list('cny_amount', flat=True), Decimal('0.00'))
    return _money(total)


def _profit_facts(*, start, end):
    facts = _operating_profit_facts(start=start, end=end)
    sales_revenue = _money(
        -facts['sales_revenue_cny'] - facts['customer_transport_revenue_cny']
    )
    product_cost = _money(facts['cost_of_goods_sold_cny'])
    human_cost = _money(
        facts['transport_expense_cny'] + facts['transport_settlement_expense_cny']
    )
    transport_operating = _transport_operating_expense(start=start, end=end)
    expenses = {
        'salary_cny': _money(facts['salary_expense_cny']),
        'rent_cny': _money(facts['rent_expense_cny']),
        'transport_cny': transport_operating,
        'professional_services_cny': _money(facts['professional_expense_cny']),
        'financial_cny': _money(facts['interest_expense_cny']),
        'other_cny': _money(
            facts['other_expense_cny'] - transport_operating
            + facts['utilities_expense_cny']
        ),
    }
    operating_expenses = _money(sum(expenses.values(), Decimal('0.00')))
    sales_profit = _money(sales_revenue - product_cost - human_cost)
    core_profit = _money(sales_profit - operating_expenses)
    inventory_adjustment = _money(
        facts['inventory_adjustment_gain_cny'] - facts['inventory_adjustment_loss_cny']
    )
    reconciliation_adjustment = _money(
        facts['reconciliation_gain_cny'] - facts['reconciliation_loss_cny']
    )
    net_profit = _money(facts['net_profit_cny'])
    return {
        'sales_revenue_cny': sales_revenue,
        'product_cost_cny': product_cost,
        'human_cost_cny': human_cost,
        'sales_profit_cny': sales_profit,
        'sales_profit_rate': _ratio(sales_profit, sales_revenue),
        'operating_expenses_cny': operating_expenses,
        'operating_expense_breakdown': expenses,
        'core_operating_profit_cny': core_profit,
        'inventory_adjustment_cny': inventory_adjustment,
        'reconciliation_adjustment_cny': reconciliation_adjustment,
        'net_operating_profit_cny': net_profit,
        'other_income_cny': facts['other_income_cny'],
        'other_income_breakdown': facts['other_income_breakdown'],
    }


def _report_posting_groups(*, start, end):
    """Group the same signed postings as the profit calculation; preserve zero-net activity."""
    income_categories = set(OTHER_INCOME_CATEGORIES.values())
    categories = income_categories.union(OPERATING_EXPENSE_CATEGORIES.values())
    rows = LedgerPosting.objects.filter(
        category__in=categories,
        transaction__status=LedgerTransaction.Status.POSTED,
        transaction__business_date__range=(start, end),
    ).select_related(
        'transaction__expense', 'transaction__expenserefund__expense',
        'transaction__reverses__expense', 'transaction__otherincome',
        'transaction__otherincomereversal__income', 'transaction__dividendpayout',
    ).order_by('transaction__business_date', 'transaction__effective_sequence', 'id')
    groups = {'expenses': {}, 'other_income': {}}
    for row in rows:
        tx = row.transaction
        label = row.get_category_display()
        note = tx.description
        if row.category in income_categories:
            bucket = groups['other_income']
            amount = -row.cny_amount
            reversal = getattr(tx, 'otherincomereversal', None)
            income = reversal.income if reversal else getattr(tx, 'otherincome', None)
            if income:
                label = classification(income)['subcategory_label']
                note = reversal.note if reversal else income.note
            elif tx.source_type == 'dividend_income_offset':
                label = '代收收入抵扣分红'
                payout = getattr(tx, 'dividendpayout', None)
                if payout:
                    note = payout.note or note
        else:
            bucket = groups['expenses']
            amount = row.cny_amount
            refund = getattr(tx, 'expenserefund', None)
            original = getattr(tx, 'reverses', None) or tx
            expense = refund.expense if refund else getattr(original, 'expense', None)
            if expense:
                label = expense.get_subcategory_display() or expense.get_category_display()
                if refund:
                    note = refund.note
                elif original == tx:
                    note = expense.note
        group = bucket.setdefault(label, {'label': label, 'total_cny': Decimal('0.00'), 'entries': []})
        group['total_cny'] += amount
        group['entries'].append({
            'posting_id': row.pk, 'transaction_id': tx.pk, 'business_date': tx.business_date,
            'note': note, 'amount_cny': amount,
        })
    return {
        key: sorted(bucket.values(), key=lambda group: (-group['total_cny'], group['label']))
        for key, bucket in groups.items()
    }


def _dividend_facts(*, start, end):
    category = LedgerPosting.Category
    allocated = _sum_category(category.DIVIDEND_DISTRIBUTION, start=start, end=end)
    payable_change = _sum_category(category.DIVIDEND_PAYABLE, start=start, end=end)
    offsets = LedgerPosting.objects.filter(
        category=category.DIVIDEND_PAYABLE, transaction__source_type='dividend_income_offset',
        transaction__status=LedgerTransaction.Status.POSTED, transaction__business_date__range=(start, end),
    ).aggregate(total=Sum('cny_amount'))['total']
    # Old A/B distributions paid immediately. New rounds create a payable,
    # which both cash payouts and partner income offsets subsequently settle.
    return {
        'allocated_cny': allocated,
        'settled_cny': allocated + payable_change,
        'income_offset_cny': _money(offsets),
        'outstanding_cny': -_sum_category(category.DIVIDEND_PAYABLE, end=end),
    }


def _order_items(order):
    return list(order.items.all())


def _allocate(total, items, value_getter):
    """Allocate money deterministically; the final item receives rounding residue."""
    total = _money(total)
    if not items:
        return []
    weights = [Decimal(value_getter(item) or 0) for item in items]
    weight_total = sum(weights, Decimal('0.00'))
    if weight_total <= 0:
        weights = [Decimal('1') for _item in items]
        weight_total = Decimal(len(items))
    allocated = Decimal('0.00')
    result = []
    for index, weight in enumerate(weights):
        if index == len(items) - 1:
            amount = total - allocated
        else:
            amount = _money(total * weight / weight_total)
            allocated += amount
        result.append(_money(amount))
    return result


def _empty_rank_value(name):
    return {
        'name': name,
        'revenue': Decimal('0.00'),
        'quantity': 0,
        'piece_quantity': 0,
        'cost': Decimal('0.00'),
        'human_cost': Decimal('0.00'),
    }


def _add_rank_value(row, *, revenue=Decimal('0.00'), quantity=0, piece_quantity=0,
                    cost=Decimal('0.00'), human_cost=Decimal('0.00')):
    row['revenue'] += revenue
    row['quantity'] += quantity
    row['piece_quantity'] += piece_quantity
    row['cost'] += cost
    row['human_cost'] += human_cost


def _rank_rows(rows):
    result = []
    for key, values in rows.items():
        revenue = _money(values['revenue'])
        cost = _money(values['cost'])
        human_cost = _money(values['human_cost'])
        profit = _money(revenue - cost - human_cost)
        result.append({
            'key': key,
            'name': values['name'],
            'net_sales_revenue_cny': revenue,
            'quantity': values['quantity'],
            **({'piece_quantity': values['piece_quantity']} if values['piece_quantity'] or str(key).startswith('accessory:') else {}),
            'product_cost_cny': cost,
            'human_cost_cny': human_cost,
            'sales_profit_cny': profit,
            'sales_profit_rate': _ratio(profit, revenue),
        })
    return sorted(
        result,
        key=lambda row: (-row['sales_profit_cny'], -row['net_sales_revenue_cny'], str(row['key'])),
    )


def _apply_item_dimensions(brand_rows, product_rows, items, *, revenues, costs,
                           human_costs, quantity_sign):
    for item, revenue, cost, human_cost in zip(items, revenues, costs, human_costs):
        if item.accessory_id:
            brand_key = f'accessory:{item.accessory.category}'
            brand_name = f'配件 · {item.accessory.get_category_display()}'
            product_key = f'accessory:{item.accessory_id}'
            product_name = item.accessory.name
        else:
            brand_key = item.cigar.brand
            brand_name = BRAND_CN_MAP.get(brand_key, brand_key)
            product_key = item.cigar_id
            product_name = f'{brand_name} {item.cigar.name or item.cigar.english_name}'
        brand = brand_rows.setdefault(brand_key, _empty_rank_value(brand_name))
        product = product_rows.setdefault(product_key, _empty_rank_value(product_name))
        values = {
            'revenue': revenue,
            'piece_quantity' if item.accessory_id else 'quantity': item.quantity * quantity_sign,
            'cost': cost,
            'human_cost': human_cost,
        }
        _add_rank_value(brand, **values)
        _add_rank_value(product, **values)


@dataclass(frozen=True)
class _Fulfillment:
    order_id: int
    customer_id: int | None
    revenue: Decimal
    shipped: bool = True


@dataclass(frozen=True)
class _BatchLine:
    cigar_id: int | None
    cigar: object
    accessory_id: int | None
    accessory: object
    quantity: int
    revenue: Decimal
    cost: Decimal


def _split_shipments(start, end):
    return posted_dispatch_events(
        'dispatch_sales_items', LedgerTransaction.TransactionType.SALES_SHIPMENT, start=start, end=end,
    )


def _batch_lines(event):
    items = {item.pk: item for item in event.sales_order.items.all()}
    lines = []
    for row in event.metadata['lines']:
        item = items[row['id']]
        units = row['quantity']
        lines.append(_BatchLine(
            item.cigar_id, item.cigar, item.accessory_id, item.accessory,
            units * (item.box_size if row['unit'] == '盒' else 1),
            Decimal(row['unit_price']) * units, Decimal(row['cost']),
        ))
    return lines


def _rank_split_sales(start, end, brand_rows, product_rows, customer_rows, fulfillments):
    kind = LedgerTransaction.TransactionType
    batches = _split_shipments(start, end)
    closing_fees = posted_dispatch_events('adjust_sales_remainder', kind.SALES_SHIPMENT, start=start, end=end)
    expenses = posted_dispatch_events('pay_dispatch_cost', kind.SALES_TRANSPORT_COST).filter(
        metadata__batch_id__in=batches.values('pk'),
    )
    costs_by_batch = {event.metadata['batch_id']: Decimal(event.metadata['amount']) for event in expenses}
    for event in (batches | closing_fees).select_related('sales_order__customer').prefetch_related(
        'sales_order__items__cigar', 'sales_order__items__accessory',
    ):
        order = event.sales_order
        shipped = event.command_name == 'dispatch_sales_items'
        # 取消最后余货只确认剩余费用，按已发商品额分配，不增加销量或订单数。
        items = _batch_lines(event) if shipped else _order_items(order)
        fee = Decimal(event.metadata['fee'])
        human = costs_by_batch.get(event.pk, Decimal('0'))
        fees = _allocate(fee, items, lambda item: item.revenue)
        revenues = [amount + (item.revenue if shipped else 0) for item, amount in zip(items, fees)]
        costs = [item.cost if shipped else Decimal('0') for item in items]
        _apply_item_dimensions(
            brand_rows, product_rows, items, revenues=revenues, costs=costs,
            human_costs=_allocate(human, items, lambda item: item.revenue), quantity_sign=int(shipped),
        )
        revenue = sum(revenues, Decimal('0'))
        fulfillments.append(_Fulfillment(order.pk, order.customer_id, revenue, shipped))
        if order.customer_id:
            customer = customer_rows.setdefault(order.customer_id, _empty_rank_value(order.customer.name))
            _add_rank_value(customer, revenue=revenue, cost=sum(costs), human_cost=human,
                            quantity=sum(item.quantity for item in items if item.cigar_id) if shipped else 0,
                            piece_quantity=sum(item.quantity for item in items if item.accessory_id) if shipped else 0)
    return sum(costs_by_batch.values(), Decimal('0'))


def _rankings(*, start, end, total_human_cost):
    shipments = list(
        SalesShipment.objects.filter(
            business_date__gte=start,
            business_date__lte=end,
            ledger_transaction__status=LedgerTransaction.Status.POSTED,
        ).select_related('sales_order', 'sales_order__customer').prefetch_related(
            'sales_order__items__cigar', 'sales_order__items__accessory',
        )
    )
    returns = list(
        SalesReturn.objects.filter(
            business_date__gte=start,
            business_date__lte=end,
            ledger_transaction__status=LedgerTransaction.Status.POSTED,
        ).select_related('sales_order', 'sales_order__customer').prefetch_related(
            'sales_order__items__cigar', 'sales_order__items__accessory',
        )
    )
    transport_costs = list(
        SalesTransportCost.objects.filter(
            sales_order__sales_shipment__business_date__gte=start,
            sales_order__sales_shipment__business_date__lte=end,
            sales_order__sales_shipment__ledger_transaction__status=(
                LedgerTransaction.Status.POSTED
            ),
            ledger_transaction__status=LedgerTransaction.Status.POSTED,
        ).select_related('sales_order', 'sales_order__customer').prefetch_related(
            'sales_order__items__cigar', 'sales_order__items__accessory',
        )
    )

    brand_rows = {}
    product_rows = {}
    customer_rows = {}

    for shipment in shipments:
        order = shipment.sales_order
        items = _order_items(order)
        item_revenue = [item.revenue for item in items]
        transport_revenue = (
            order.customer_transport_fee_cny
            if order.transport_payer == SalesOrder.TransportPayer.CUSTOMER
            else Decimal('0.00')
        )
        transport_allocations = _allocate(transport_revenue, items, lambda item: item.revenue)
        revenues = [
            _money(item.revenue + transport)
            for item, transport in zip(items, transport_allocations)
        ]
        costs = [_money(item.cost) for item in items]
        zeros = [Decimal('0.00') for _item in items]
        _apply_item_dimensions(
            brand_rows, product_rows, items,
            revenues=revenues, costs=costs, human_costs=zeros, quantity_sign=1,
        )
        if order.customer_id:
            customer = customer_rows.setdefault(
                order.customer_id, _empty_rank_value(order.customer.name),
            )
            _add_rank_value(
                customer,
                revenue=_money(sum(item_revenue, Decimal('0.00')) + transport_revenue),
                quantity=sum(item.quantity for item in items if item.cigar_id),
                piece_quantity=sum(item.quantity for item in items if item.accessory_id),
                cost=_money(shipment.fifo_cost_cny),
            )

    for returned in returns:
        order = returned.sales_order
        items = _order_items(order)
        revenues = [
            -amount for amount in _allocate(returned.amount_cny, items, lambda item: item.revenue)
        ]
        costs = [
            -amount for amount in _allocate(returned.fifo_cost_cny, items, lambda item: item.cost)
        ]
        zeros = [Decimal('0.00') for _item in items]
        _apply_item_dimensions(
            brand_rows, product_rows, items,
            revenues=revenues, costs=costs, human_costs=zeros, quantity_sign=-1,
        )
        if order.customer_id:
            customer = customer_rows.setdefault(
                order.customer_id, _empty_rank_value(order.customer.name),
            )
            _add_rank_value(
                customer,
                revenue=-_money(returned.amount_cny),
                quantity=-sum(item.quantity for item in items if item.cigar_id),
                piece_quantity=-sum(item.quantity for item in items if item.accessory_id),
                cost=-_money(returned.fifo_cost_cny),
            )

    fulfillments = [
        _Fulfillment(s.sales_order_id, s.sales_order.customer_id, s.sales_order.amount_due_cny)
        for s in shipments
    ]
    allocated_human_cost = _rank_split_sales(
        start, end, brand_rows, product_rows, customer_rows, fulfillments,
    )
    for cost_fact in transport_costs:
        order = cost_fact.sales_order
        items = _order_items(order)
        allocations = _allocate(cost_fact.actual_cost_cny, items, lambda item: item.revenue)
        zeros = [Decimal('0.00') for _item in items]
        _apply_item_dimensions(
            brand_rows, product_rows, items,
            revenues=zeros, costs=zeros, human_costs=allocations, quantity_sign=0,
        )
        allocated_human_cost += cost_fact.actual_cost_cny
        if order.customer_id:
            customer = customer_rows.setdefault(
                order.customer_id, _empty_rank_value(order.customer.name),
            )
            _add_rank_value(customer, human_cost=_money(cost_fact.actual_cost_cny))

    return {
        'default_sort': 'sales_profit_cny',
        'allocation_rule': (
            '客户承担的人肉费收入和订单实际人肉成本均归属履约月，并按商品收入'
            '占比分摊，最后一行承接分币尾差；运输结算费用不分摊到排行。'
        ),
        'unallocated_human_cost_cny': _money(total_human_cost - allocated_human_cost),
        'brands': _rank_rows(brand_rows),
        'products': _rank_rows(product_rows),
        'customers': _rank_rows(customer_rows),
        '_shipments': fulfillments,
        '_returns': returns,
    }


def _customer_summary(shipments, customer_rankings, *, start, end):
    counts = defaultdict(set)
    orders = {s.order_id for s in shipments if s.shipped}
    for shipment in shipments:
        if shipment.shipped and shipment.customer_id:
            counts[shipment.customer_id].add(shipment.order_id)
    first_dates = {
        row['sales_order__customer_id']: row['first_business_date']
        for row in SalesShipment.objects.filter(
            sales_order__customer__isnull=False,
            business_date__lte=end,
            ledger_transaction__status=LedgerTransaction.Status.POSTED,
        ).values('sales_order__customer_id').annotate(
            first_business_date=Min('business_date'),
        )
    }
    for customer_id, first in _split_shipments(None, end).filter(
        sales_order__customer_id__isnull=False,
    ).values('sales_order__customer_id').annotate(first=Min('metadata__business_date')).values_list(
        'sales_order__customer_id', 'first',
    ):
        day = date.fromisoformat(first)
        first_dates[customer_id] = min(day, first_dates.get(customer_id, day))
    new_count = sum(
        start <= first_dates[customer_id] <= end
        for customer_id in counts
    )
    repeat_count = sum(
        first_dates[customer_id] < start or len(customer_orders) >= 2
        for customer_id, customer_orders in counts.items()
    )
    fulfilled_revenue = sum(
        (shipment.revenue for shipment in shipments),
        Decimal('0.00'),
    )
    identified_customer_revenue = sum(
        (row['net_sales_revenue_cny'] for row in customer_rankings),
        Decimal('0.00'),
    )
    return {
        'fulfilled_customer_count': len(counts),
        'new_customer_count': new_count,
        'repeat_customer_count': repeat_count,
        'new_customer_rate': _ratio(Decimal(new_count), Decimal(len(counts))),
        'repeat_customer_rate': _ratio(Decimal(repeat_count), Decimal(len(counts))),
        'fulfilled_order_count': len(orders),
        'average_order_revenue_cny': (
            _money(fulfilled_revenue / len(orders)) if orders else None
        ),
        'identified_customer_revenue_cny': _money(identified_customer_revenue),
        'guest_orders_excluded': True,
    }


def _cash_facts(*, start, end):
    receipts = SalesReceipt.objects.filter(
        business_date__gte=start,
        business_date__lte=end,
        ledger_transaction__status=LedgerTransaction.Status.POSTED,
    ).aggregate(total=Sum('amount_cny'))['total'] or Decimal('0.00')
    receipt_reversals = SalesReceipt.objects.filter(
        reversal_ledger_transaction__business_date__gte=start,
        reversal_ledger_transaction__business_date__lte=end,
        reversal_ledger_transaction__status=LedgerTransaction.Status.POSTED,
    ).aggregate(total=Sum('amount_cny'))['total'] or Decimal('0.00')
    receipts -= receipt_reversals
    refunds = SalesRefund.objects.filter(
        business_date__gte=start,
        business_date__lte=end,
        ledger_transaction__status=LedgerTransaction.Status.POSTED,
    ).aggregate(total=Sum('amount_cny'))['total'] or Decimal('0.00')
    refunds += dispatch_refunds(start=start, end=end)
    return {
        'sales_receipts_cny': _money(receipts),
        'refunds_cny': _money(refunds),
        'net_receipts_cny': _money(receipts - refunds),
        'accounts_receivable_cny': _money(_sum_category(
            LedgerPosting.Category.ACCOUNTS_RECEIVABLE, end=end,
        )),
        'customer_prepayments_cny': _money(-_sum_category(
            LedgerPosting.Category.CUSTOMER_PREPAYMENTS, end=end,
        )),
    }


def _inventory_warnings(*, end, is_current):
    if not is_current:
        return {
            'status': 'unavailable',
            'reason': '历史商品级月末库存成本尚无独立业务日期快照',
            'items': [],
        }
    inventory = list(
        PurchaseBatch.objects.filter(physical_remaining__gt=0).values(
            'accessory_id', 'accessory__name', 'cigar_id', 'cigar__brand', 'cigar__name', 'cigar__english_name',
        ).annotate(
            cost_cny=Sum('remaining_cost_cny'),
            quantity=Sum('physical_remaining'),
        )
    )
    velocity_start = end - timedelta(days=89)
    sold = defaultdict(int)
    recent_shipments = SalesShipment.objects.filter(
        business_date__gte=velocity_start,
        business_date__lte=end,
        ledger_transaction__status=LedgerTransaction.Status.POSTED,
    ).prefetch_related('sales_order__items')
    for shipment in recent_shipments:
        for item in shipment.sales_order.items.all():
            sold[item.cigar_id, item.accessory_id] += item.quantity
    for event in _split_shipments(velocity_start, end).select_related('sales_order').prefetch_related(
        'sales_order__items__cigar', 'sales_order__items__accessory',
    ):
        for item in _batch_lines(event):
            sold[item.cigar_id, item.accessory_id] += item.quantity
    warnings = []
    for row in inventory:
        sold_quantity = sold[row['cigar_id'], row['accessory_id']]
        days_of_stock = None
        warning_type = None
        if sold_quantity == 0:
            warning_type = 'no_movement_90d'
        else:
            days_of_stock = (
                Decimal(row['quantity']) * Decimal('90') / Decimal(sold_quantity)
            ).quantize(MONEY)
            if days_of_stock > Decimal('180'):
                warning_type = 'overstock_180d'
        if warning_type:
            brand_name = BRAND_CN_MAP.get(row['cigar__brand'], row['cigar__brand'])
            warnings.append({
                'cigar_id': row['cigar_id'],
                **({'accessory_id': row['accessory_id']} if row['accessory_id'] else {}),
                'name': row['accessory__name'] or f"{brand_name} {row['cigar__name'] or row['cigar__english_name']}",
                'warning_type': warning_type,
                'inventory_cost_cny': _money(row['cost_cny']),
                'quantity': row['quantity'],
                'fulfilled_quantity_90d': sold_quantity,
                'estimated_days_of_stock': days_of_stock,
            })
    warnings.sort(key=lambda item: -item['inventory_cost_cny'])
    return {'status': 'available', 'reason': None, 'items': warnings[:5]}


def _inventory_facts(*, start, end, product_cost, is_current):
    day1_opening = _sum_category(
        LedgerPosting.Category.INVENTORY,
        start=start,
        end=end,
        transaction_type=LedgerTransaction.TransactionType.DAY1_OPENING,
    )
    opening = _money(
        _sum_category(LedgerPosting.Category.INVENTORY, end=start - timedelta(days=1))
        + day1_opening
    )
    closing = _money(_sum_category(LedgerPosting.Category.INVENTORY, end=end))
    received = _money(_sum_category(
        LedgerPosting.Category.INVENTORY,
        start=start,
        end=end,
        transaction_type=LedgerTransaction.TransactionType.PURCHASE_RECEIPT,
    ))
    adjustment = _money(_sum_category(
        LedgerPosting.Category.INVENTORY,
        start=start,
        end=end,
        transaction_type=LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT,
    ))
    average = _money((opening + closing) / Decimal('2'))
    turnover = (product_cost / average).quantize(RATE) if average > 0 else None
    return {
        'opening_cost_cny': opening,
        'received_cost_cny': received,
        'product_cost_consumed_cny': _money(product_cost),
        'adjustment_net_cny': adjustment,
        'closing_cost_cny': closing,
        'average_cost_cny': average,
        'monthly_turnover_rate': turnover,
        'warnings': _inventory_warnings(end=end, is_current=is_current),
    }


def _sales_facts(shipments, returns, net_revenue):
    fulfilled_revenue = sum(
        (shipment.revenue for shipment in shipments),
        Decimal('0.00'),
    )
    return_reduction = sum(
        (returned.amount_cny for returned in returns), Decimal('0.00'),
    )
    return {
        'fulfilled_sales_revenue_cny': _money(fulfilled_revenue),
        'return_reduction_cny': _money(return_reduction),
        'net_sales_revenue_cny': _money(net_revenue),
        'fulfillment_order_count': len({s.order_id for s in shipments if s.shipped}),
        'return_order_count': len(returns),
    }


def _period_facts(*, start, end, is_current, include_details):
    profit = _profit_facts(start=start, end=end)
    result = {
        'profit': profit,
        'metrics': {
            key: profit[key]
            for key in (
                'sales_revenue_cny', 'sales_profit_cny',
                'core_operating_profit_cny', 'net_operating_profit_cny',
            )
        },
    }
    if not include_details:
        return result
    rankings = _rankings(
        start=start, end=end, total_human_cost=profit['human_cost_cny'],
    )
    shipments = rankings.pop('_shipments')
    returns = rankings.pop('_returns')
    result.update({
        'posting_groups': _report_posting_groups(start=start, end=end),
        'dividends': _dividend_facts(start=start, end=end),
        'sales': _sales_facts(shipments, returns, profit['sales_revenue_cny']),
        'cash': _cash_facts(start=start, end=end),
        'inventory': _inventory_facts(
            start=start,
            end=end,
            product_cost=profit['product_cost_cny'],
            is_current=is_current,
        ),
        'customers': _customer_summary(
            shipments, rankings['customers'], start=start, end=end,
        ),
        'rankings': rankings,
    })
    return result


def _comparison(current, previous, *, previous_start, previous_end, is_current):
    changes = {}
    for key, current_value in current['metrics'].items():
        previous_value = previous['metrics'][key]
        delta = _money(current_value - previous_value)
        if previous_value == 0:
            status = 'new' if current_value != 0 else 'not_available'
            change_rate = None
        else:
            status = 'available'
            change_rate = (delta / abs(previous_value)).quantize(RATE)
        changes[key] = {
            'current_cny': current_value,
            'previous_cny': previous_value,
            'delta_cny': delta,
            'change_rate': change_rate,
            'status': status,
        }
    return {
        'mode': 'same_days_previous_month' if is_current else 'full_previous_month',
        'previous_period_start': previous_start,
        'previous_period_end': previous_end,
        'metrics': changes,
    }


def _conclusion_cny(value):
    amount = _money(value)
    sign = '-' if amount < 0 else ''
    return f'{sign}¥{abs(amount):,.2f}'


def _conclusion_rate(value):
    return f'{Decimal(value) * 100:.1f}%'


def _conclusions(report):
    profit = report['profit']
    comparison = report['comparison']['metrics']['sales_revenue_cny']
    cash = report['cash']
    inventory = report['inventory']
    conclusions = []
    if profit['sales_revenue_cny'] > 0:
        if profit['sales_profit_cny'] >= 0:
            sales_text = (
                f"本月净销售收入 {_conclusion_cny(profit['sales_revenue_cny'])}，"
                f"销售利润 {_conclusion_cny(profit['sales_profit_cny'])}，"
                f"销售利润率 {_conclusion_rate(profit['sales_profit_rate'])}。"
            )
        else:
            sales_text = (
                f"本月净销售收入 {_conclusion_cny(profit['sales_revenue_cny'])}，"
                f"销售利润 {_conclusion_cny(profit['sales_profit_cny'])}，本月销售出现亏损。"
            )
        conclusions.append({
            'code': 'sales_margin',
            'status': 'available',
            'metric_keys': ['profit.sales_revenue_cny', 'profit.sales_profit_cny', 'profit.sales_profit_rate'],
            'text': sales_text,
        })
    elif profit['sales_revenue_cny'] < 0:
        conclusions.append({
            'code': 'negative_sales', 'status': 'attention',
            'metric_keys': ['profit.sales_revenue_cny', 'profit.sales_profit_cny'],
            'text': f"本月净销售收入 {_conclusion_cny(profit['sales_revenue_cny'])}，"
                    f"销售利润 {_conclusion_cny(profit['sales_profit_cny'])}。",
        })
    else:
        conclusions.append({
            'code': 'sales_data_insufficient',
            'status': 'insufficient_data',
            'metric_keys': ['profit.sales_revenue_cny'],
            'text': '本月没有净销售收入，暂不形成销售利润结论。',
        })
    if comparison['status'] == 'available':
        delta = comparison['delta_cny']
        if delta == 0:
            comparison_text = (
                f"本月净销售收入与上月持平，为 {_conclusion_cny(comparison['current_cny'])}。"
            )
        else:
            direction = '增长' if delta > 0 else '下降'
            rate_label = '增幅' if delta > 0 else '降幅'
            comparison_text = (
                f"本月净销售收入比上月{direction} {_conclusion_cny(abs(delta))}，"
                f"{rate_label} {_conclusion_rate(abs(comparison['change_rate']))}。"
            )
    elif comparison['status'] == 'new':
        comparison_text = (
            f"上月可比期间没有净销售收入，本月为 {_conclusion_cny(comparison['current_cny'])}。"
        )
    else:
        comparison_text = '本月和上月可比期间都没有净销售收入。'
    conclusions.append({
        'code': 'sales_comparison',
        'status': comparison['status'],
        'metric_keys': ['comparison.metrics.sales_revenue_cny'],
        'text': comparison_text,
    })
    if cash['accounts_receivable_cny'] > 0:
        working_capital_text = (
            f"期末还有 {_conclusion_cny(cash['accounts_receivable_cny'])} 应收款未收回；"
            f"另有客户预收 {_conclusion_cny(cash['customer_prepayments_cny'])}。"
        )
    elif cash['accounts_receivable_cny'] == 0:
        working_capital_text = (
            f"期末没有应收款；客户预收 {_conclusion_cny(cash['customer_prepayments_cny'])}。"
        )
    else:
        working_capital_text = (
            f"期末应收款无待收余额，账面余额为 {_conclusion_cny(cash['accounts_receivable_cny'])}；"
            f"客户预收 {_conclusion_cny(cash['customer_prepayments_cny'])}。"
        )
    conclusions.append({
        'code': 'working_capital',
        'status': 'attention' if cash['accounts_receivable_cny'] > 0 else 'available',
        'metric_keys': ['cash.accounts_receivable_cny', 'cash.customer_prepayments_cny'],
        'text': working_capital_text,
    })
    if inventory['monthly_turnover_rate'] is not None:
        conclusions.append({
            'code': 'inventory_turnover',
            'status': 'available',
            'metric_keys': ['inventory.product_cost_consumed_cny', 'inventory.average_cost_cny', 'inventory.monthly_turnover_rate'],
            'text': (
                f"本月库存周转 {Decimal(inventory['monthly_turnover_rate']):.2f} 次："
                f"商品成本消耗 {_conclusion_cny(inventory['product_cost_consumed_cny'])}，"
                f"平均库存成本 {_conclusion_cny(inventory['average_cost_cny'])}。"
            ),
        })
    cost_rows = {
        'profit.product_cost_cny': max(profit['product_cost_cny'], Decimal('0.00')),
        'profit.human_cost_cny': max(profit['human_cost_cny'], Decimal('0.00')),
        'profit.operating_expenses_cny': max(profit['operating_expenses_cny'], Decimal('0.00')),
    }
    if any(cost_rows.values()):
        largest_key = max(cost_rows, key=cost_rows.get)
        cost_labels = {
            'profit.product_cost_cny': '商品成本',
            'profit.human_cost_cny': '人肉成本',
            'profit.operating_expenses_cny': '经营费用',
        }
        conclusions.append({
            'code': 'largest_cost',
            'status': 'available',
            'metric_keys': [largest_key],
            'text': (
                f"本月金额最高的成本项是 {cost_labels[largest_key]}，"
                f"共 {_conclusion_cny(cost_rows[largest_key])}。"
            ),
        })
    return conclusions[:5]


def monthly_business_report(*, month):
    period = _period(month)
    current = _period_facts(
        start=period['start'],
        end=period['end'],
        is_current=period['is_current'],
        include_details=True,
    )
    previous = _period_facts(
        start=period['previous_start'],
        end=period['previous_end'],
        is_current=False,
        include_details=False,
    )
    report = {
        'period': {
            'month': period['start'].strftime('%Y-%m'),
            'period_start': period['start'],
            'period_end': period['end'],
            'is_current_month': period['is_current'],
            'business_date_cutoff': period['end'],
        },
        **current,
        'comparison': _comparison(
            current,
            previous,
            previous_start=period['previous_start'],
            previous_end=period['previous_end'],
            is_current=period['is_current'],
        ),
    }
    report['conclusions'] = _conclusions(report)
    return report
