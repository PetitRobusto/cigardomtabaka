from dataclasses import dataclass
import calendar
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Prefetch, Sum
from accounting.business_time import moscow_business_date
from accounting.models import (
    AccountReconciliation, Dividend, DividendRound, FundAccount, LedgerPosting, LedgerTransaction, PurchasePayment,
)
from cigars.models import PurchaseBatch, PurchaseOrder, PurchaseOrderItem, StockAllocation, StockMovement
from cigars.sales_reports import pending_collection_at, pending_collection_summary, posted_dispatch_events


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: int
    currency: str
    original_balance: Decimal
    cny_book_cost: Decimal

    @property
    def moving_average_cny(self):
        if self.original_balance == Decimal('0.00000000'):
            return None
        return self.cny_book_cost / self.original_balance


def account_snapshot(account, as_of_business_date=None):
    postings = LedgerPosting.objects.filter(
        account=account,
        transaction__status=LedgerTransaction.Status.POSTED,
    )
    if as_of_business_date is not None:
        postings = postings.filter(transaction__business_date__lte=as_of_business_date)

    original_balance = Decimal('0.00000000')
    cny_book_cost = Decimal('0.00')
    for amount, cny_amount in postings.values_list('amount', 'cny_amount'):
        original_balance += amount
        cny_book_cost += cny_amount

    return AccountSnapshot(
        account_id=account.pk,
        currency=account.currency,
        original_balance=original_balance.quantize(Decimal('0.00000000')),
        cny_book_cost=cny_book_cost.quantize(Decimal('0.00')),
    )


def _month_bounds(month):
    if not hasattr(month, 'year') or not hasattr(month, 'month'):
        raise ValueError('month 必须是 date')
    period_start = month.replace(day=1)
    period_end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    return period_start, period_end


def _sum_category(category, *, start=None, end=None, transaction_type=None):
    postings = LedgerPosting.objects.filter(
        transaction__status=LedgerTransaction.Status.POSTED,
        category=category,
    )
    if start is not None:
        postings = postings.filter(transaction__business_date__gte=start)
    if end is not None:
        postings = postings.filter(transaction__business_date__lte=end)
    if transaction_type is not None:
        if isinstance(transaction_type, (tuple, list)):
            postings = postings.filter(transaction__transaction_type__in=transaction_type)
        else:
            postings = postings.filter(transaction__transaction_type=transaction_type)
    total = sum((row for row in postings.values_list('cny_amount', flat=True)), Decimal('0.00'))
    return total.quantize(Decimal('0.01'))


OPERATING_EXPENSE_CATEGORIES = {
    'salary_expense_cny': LedgerPosting.Category.SALARY_EXPENSE,
    'rent_expense_cny': LedgerPosting.Category.RENT_EXPENSE,
    'utilities_expense_cny': LedgerPosting.Category.UTILITIES_EXPENSE,
    'professional_expense_cny': LedgerPosting.Category.PROFESSIONAL_EXPENSE,
    'interest_expense_cny': LedgerPosting.Category.INTEREST_EXPENSE,
    'other_expense_cny': LedgerPosting.Category.OTHER_EXPENSE,
}


OTHER_INCOME_CATEGORIES = {
    'interest_cny': LedgerPosting.Category.INTEREST_INCOME,
    'used_item_cny': LedgerPosting.Category.USED_ITEM_INCOME,
    'other_cny': LedgerPosting.Category.OTHER_INCOME,
}


def _operating_profit_facts(*, start=None, end=None):
    """Return one canonical set of signed operating facts for reports and retained earnings."""
    revenue = _sum_category(LedgerPosting.Category.SALES_REVENUE, start=start, end=end)
    transport_revenue = _sum_category(LedgerPosting.Category.CUSTOMER_TRANSPORT_REVENUE, start=start, end=end)
    cost = _sum_category(LedgerPosting.Category.COST_OF_GOODS_SOLD, start=start, end=end)
    # 销售人肉费必须来自销售人肉费交易，而非普通经营费用动作。
    transport_expense = _sum_category(
        LedgerPosting.Category.TRANSPORT_EXPENSE,
        start=start, end=end,
        transaction_type=LedgerTransaction.TransactionType.SALES_TRANSPORT_COST,
    )
    transport_settlement_expense = _sum_category(
        LedgerPosting.Category.TRANSPORT_SETTLEMENT_EXPENSE,
        start=start, end=end,
        transaction_type=(LedgerTransaction.TransactionType.EXPENSE, LedgerTransaction.TransactionType.EXPENSE_REFUND),
    )
    expenses = {
        key: _sum_category(category, start=start, end=end)
        for key, category in OPERATING_EXPENSE_CATEGORIES.items()
    }
    inventory_gain = -_sum_category(LedgerPosting.Category.INVENTORY_ADJUSTMENT_GAIN, start=start, end=end)
    inventory_loss = _sum_category(LedgerPosting.Category.INVENTORY_ADJUSTMENT_LOSS, start=start, end=end)
    reconciliation_gain = -_sum_category(LedgerPosting.Category.RECONCILIATION_GAIN, start=start, end=end)
    reconciliation_loss = _sum_category(LedgerPosting.Category.RECONCILIATION_LOSS, start=start, end=end)
    income_breakdown = {
        key: -_sum_category(category, start=start, end=end)
        for key, category in OTHER_INCOME_CATEGORIES.items()
    }
    other_income = sum(income_breakdown.values(), Decimal('0.00'))
    net_profit = (
        -revenue - transport_revenue - cost - transport_expense
        - sum(expenses.values(), Decimal('0.00'))
        - transport_settlement_expense
        + inventory_gain - inventory_loss
        + reconciliation_gain - reconciliation_loss
        + other_income
    ).quantize(Decimal('0.01'))
    return {
        'sales_revenue_cny': revenue,
        'customer_transport_revenue_cny': transport_revenue,
        'cost_of_goods_sold_cny': cost,
        'transport_expense_cny': transport_expense,
        'transport_settlement_expense_cny': transport_settlement_expense,
        **expenses,
        'inventory_adjustment_gain_cny': inventory_gain,
        'inventory_adjustment_loss_cny': inventory_loss,
        'reconciliation_gain_cny': reconciliation_gain,
        'reconciliation_loss_cny': reconciliation_loss,
        'net_profit_cny': net_profit,
        'other_income_cny': other_income,
        'other_income_breakdown': income_breakdown,
    }


def monthly_profit(*, month):
    period_start, period_end = _month_bounds(month)
    facts = _operating_profit_facts(start=period_start, end=period_end)
    transaction_count = LedgerTransaction.objects.filter(
        status=LedgerTransaction.Status.POSTED,
        business_date__gte=period_start,
        business_date__lte=period_end,
    ).count()
    return {
        'period_start': period_start, 'period_end': period_end,
        **facts,
        'transaction_count': transaction_count,
    }


def retained_earnings(*, as_of):
    """Derive retained earnings from posted operating facts and confirmed dividends."""
    if not hasattr(as_of, 'year') or not hasattr(as_of, 'month'):
        raise ValueError('as_of 必须是 date')
    profit = _operating_profit_facts(end=as_of)['net_profit_cny']
    dividends = sum(
        Dividend.objects.filter(
            status=Dividend.Status.POSTED, business_date__lte=as_of,
        ).values_list('total_cny', flat=True), Decimal('0.00'),
    )
    dividends += sum(
        DividendRound.objects.filter(business_date__lte=as_of).values_list('total_cny', flat=True),
        Decimal('0.00'),
    )
    opening_loss = _sum_category(LedgerPosting.Category.OPENING_RETAINED_EARNINGS, end=as_of,
                                 transaction_type=LedgerTransaction.TransactionType.OPERATING_LOAN)
    return (profit - dividends - opening_loss).quantize(Decimal('0.01'))


def _account_rows(*, as_of):
    """用固定两次查询聚合全部账户余额，避免按账户逐笔读取流水。"""
    accounts = list(
        FundAccount.objects.filter(is_active=True).order_by('currency', 'id')
    )
    totals = {
        row['account_id']: row
        for row in LedgerPosting.objects.filter(
            account__is_active=True,
            transaction__status=LedgerTransaction.Status.POSTED,
            transaction__business_date__lte=as_of,
        ).values('account_id').annotate(
            original_balance=Sum('amount'),
            cny_book_cost=Sum('cny_amount'),
        )
    }
    rows = []
    for account in accounts:
        total = totals.get(account.pk, {})
        snapshot = AccountSnapshot(
            account_id=account.pk,
            currency=account.currency,
            original_balance=(total.get('original_balance') or Decimal('0.00')).quantize(Decimal('0.00000000')),
            cny_book_cost=(total.get('cny_book_cost') or Decimal('0.00')).quantize(Decimal('0.00')),
        )
        rows.append({
            'id': account.pk,
            'account_id': account.pk,
            'name': account.name,
            'currency': account.currency,
            'custodian_id': account.custodian_id,
            'original_balance': snapshot.original_balance,
            'cny_book_cost': snapshot.cny_book_cost,
            'moving_average_cny': snapshot.moving_average_cny,
        })
    return rows


def accounting_summary(*, as_of, require_current=True, account_rows=None):
    if not hasattr(as_of, 'year') or not hasattr(as_of, 'month'):
        raise ValueError('as_of 必须是 date')
    if require_current and as_of != moscow_business_date():
        raise ValueError('as_of 仅支持当前日期')
    account_rows = account_rows if account_rows is not None else _account_rows(as_of=as_of)
    fund_accounts = [
        {
            'account_id': row['account_id'],
            'name': row['name'],
            'currency': row['currency'],
            'original_balance': row['original_balance'],
            'cny_book_cost': row['cny_book_cost'],
        }
        for row in account_rows
    ]
    inventory = sum(
        (
            value
            for value in PurchaseBatch.objects.filter(
                physical_remaining__gt=0,
            ).values_list('remaining_cost_cny', flat=True)
        ),
        Decimal('0.00'),
    ).quantize(Decimal('0.01'))
    # 在途归属以已入账付款的显式业务日为准，不能用服务器 paid_at 推导。
    from accounting.models import PurchasePayment
    in_transit_orders = PurchaseOrder.objects.filter(
        status=PurchaseOrder.Status.IN_TRANSIT,
        purchasepayment__status=PurchasePayment.Status.POSTED,
        purchasepayment__business_date__lte=as_of,
    )
    in_transit = sum(((v or Decimal('0.00')) for v in in_transit_orders.values_list('paid_cny_cost', flat=True)), Decimal('0.00')).quantize(Decimal('0.01'))
    return {
        'as_of': as_of, 'fund_accounts': fund_accounts,
        'accounts_receivable_cny': _sum_category(LedgerPosting.Category.ACCOUNTS_RECEIVABLE, end=as_of),
        'customer_prepayments_cny': -_sum_category(LedgerPosting.Category.CUSTOMER_PREPAYMENTS, end=as_of),
        'inventory_remaining_cost_cny': inventory, 'purchase_in_transit_cny': in_transit,
    }


def _rub_rate(totals):
    balance = totals.get('balance') or Decimal('0')
    cost = totals.get('cost') or Decimal('0')
    if balance > 0 and cost > 0:
        return (balance / cost).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
    return None


def _accessory_valuation(cutoff, operating_assets):
    """只对配件在库和已付在途合计估值。到货及其撤销只在两者之间转移。"""
    from .purchase_actions import PurchaseActionError, allocate_purchase_cost, canonical_purchase_rows

    posted = LedgerTransaction.Status.POSTED
    orders = PurchaseOrderItem.objects.filter(accessory_id__isnull=False).values('purchase_order_id')
    payments = PurchasePayment.objects.filter(
        purchase_order_id__in=orders, ledger_transaction__status=posted,
        ledger_transaction__business_date__lte=cutoff,
    ).select_related('purchase_order').prefetch_related(Prefetch(
        'purchase_order__items', queryset=PurchaseOrderItem.objects.order_by('id'),
    ))
    cost = Decimal('0.00')
    for payment in payments:
        # 付款后采购行锁定。混合单必须让所有行参与分摊，才能和实际入库的尾差相同。
        try:
            rows = canonical_purchase_rows(payment.purchase_order.items.all())
        except PurchaseActionError:
            return None
        if payment.rub_amount <= 0 or sum(row[2] for row in rows) != payment.rub_amount:
            return None
        amounts = allocate_purchase_cost(rows, payment.cny_cost, payment.rub_amount)
        cost += sum(amount for item, _, amount in amounts if item.accessory_id)

    # 整单退货冲正原凭证。不能按当前的分配状态回算历史月份。
    shipments = LedgerTransaction.objects.filter(
        status=posted, transaction_type=LedgerTransaction.TransactionType.SALES_SHIPMENT,
        source_type='sales_order', business_date__lte=cutoff,
    ).exclude(reversed_by__business_date__lte=cutoff)
    # 补录可能使出库早于对应采购付款。不能拿其他批次的余额抵减这笔成本。
    movements = StockMovement.objects.filter(
        movement_type=StockMovement.MovementType.SHIP, accessory_id__isnull=False,
        idempotency_key__in=shipments.values('idempotency_key'),
    )
    if movements.exclude(
        purchase_batch__purchase_order_item__purchase_order_id__in=payments.values('purchase_order_id'),
    ).exists():
        return None
    shipped = StockAllocation.objects.filter(
        sales_order_item__accessory_id__isnull=False,
        sales_order_item__sales_order__sales_shipment__ledger_transaction__in=shipments,
    )
    cost -= shipped.aggregate(total=Sum('fulfilled_cost_cny'))['total'] or Decimal('0.00')
    batches = posted_dispatch_events(
        'dispatch_sales_items', LedgerTransaction.TransactionType.SALES_SHIPMENT, end=cutoff,
    ).filter(sales_order_id__in=movements.values('sales_order_id'), metadata__ledger_id__in=shipments.values('pk'))
    for lines in batches.values_list('metadata__lines', flat=True):
        cost -= sum(Decimal(line['cost']) for line in lines if line.get('accessory_id'))
    cost = cost.quantize(Decimal('0.01'))
    if cost < 0:
        return None
    excluded = operating_assets - cost
    return {
        'cost_cny': cost,
        'excluded_cny': excluded,
        'at_30_percent_cny': excluded + (cost * Decimal('0.30')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
    }


def dashboard_month_stats(*, month, today, opening_date):
    start, last = _month_bounds(month)
    if start > today:
        raise ValueError('month 不能晚于当前业务月份')
    cutoff = min(last, today)
    if opening_date is None or opening_date > cutoff:
        return {'as_of': cutoff, 'stats': None}

    postings = LedgerPosting.objects.filter(
        transaction__status=LedgerTransaction.Status.POSTED, transaction__business_date__lte=cutoff,
    )
    funds = {row['account__currency']: row for row in postings.filter(account__isnull=False)
             .values('account__currency').annotate(balance=Sum('amount'), cost=Sum('cny_amount'))}
    category = LedgerPosting.Category
    asset_categories = (category.INVENTORY, category.PURCHASE_IN_TRANSIT,
                       category.ACCOUNTS_RECEIVABLE, category.EXCHANGE_RECEIVABLE, category.CUSTOMER_PREPAYMENTS)
    other_assets = {row['category']: row['cost'] for row in postings.filter(category__in=asset_categories)
                    .values('category').annotate(cost=Sum('cny_amount'))}
    cents = Decimal('0.01')
    book_cost = sum((row['cost'] for row in funds.values()), Decimal('0.00'))
    pending = pending_collection_at(cutoff)
    profit = _operating_profit_facts(start=start, end=cutoff)
    operating_assets = (book_cost + sum(other_assets.values())).quantize(cents)
    return {'as_of': cutoff, 'stats': {
        'operating_assets_cny': operating_assets,
        'accessory_valuation': _accessory_valuation(cutoff, operating_assets),
        'inventory_book_cost_cny': other_assets.get(category.INVENTORY, Decimal('0')).quantize(cents),
        'cny_funds_total': funds.get(FundAccount.Currency.CNY, {}).get('balance', Decimal('0')).quantize(cents),
        'rub_exchange_rate': _rub_rate(funds.get(FundAccount.Currency.RUB, {})),
        'pending_collection_cny': pending['amount_cny'],
        'pending_collection_order_count': pending['order_count'],
        'month_net_profit_cny': profit['net_profit_cny'],
    }}


def accounting_dashboard(*, as_of):
    """Build trusted dashboard totals after Day 1 has established opening facts."""
    # The HTTP boundary computes today's Moscow date once for a consistent snapshot.
    accounts = _account_rows(as_of=as_of)
    summary = accounting_summary(
        as_of=as_of, require_current=False, account_rows=accounts,
    )
    profit = monthly_profit(month=as_of.replace(day=1))
    pending_collection = pending_collection_summary()
    cny_funds_total = sum(
        (row['original_balance'] for row in accounts if row['currency'] == FundAccount.Currency.CNY),
        Decimal('0.00'),
    )
    # Include balances in inactive accounts, as for total assets. This is the
    # cost-weighted rate of RUB still held, not an average of exchange quotes.
    rub_totals = LedgerPosting.objects.filter(
        account__currency=FundAccount.Currency.RUB,
        transaction__status=LedgerTransaction.Status.POSTED,
        transaction__business_date__lte=as_of,
    ).aggregate(balance=Sum('amount'), cost=Sum('cny_amount'))
    rub_exchange_rate = _rub_rate(rub_totals)
    fund_accounts_book_cost = (
        LedgerPosting.objects.filter(
            account_id__isnull=False,
            transaction__status=LedgerTransaction.Status.POSTED,
            transaction__business_date__lte=as_of,
        ).aggregate(total=Sum('cny_amount'))['total'] or Decimal('0.00')
    )
    total_funds_cny = (
        fund_accounts_book_cost
        + summary['inventory_remaining_cost_cny']
        + summary['purchase_in_transit_cny']
        + summary['accounts_receivable_cny']
        + _sum_category(LedgerPosting.Category.EXCHANGE_RECEIVABLE, end=as_of)
    ).quantize(Decimal('0.01'))
    customer_prepayments = summary['customer_prepayments_cny']
    # Management view: unpaid dividends remain available to the business until paid.
    operating_assets = (total_funds_cny - customer_prepayments).quantize(Decimal('0.01'))
    dividend_payable = -_sum_category(LedgerPosting.Category.DIVIDEND_PAYABLE, end=as_of)
    # Returned sales can carry refund obligations as negative receivables, already
    # included above. Do not subtract pending refunds a second time.
    loan_payable = -_sum_category(LedgerPosting.Category.LOAN_PAYABLE, end=as_of)
    advance_payable = -_sum_category(LedgerPosting.Category.ADVANCE_PAYABLE, end=as_of)
    net_assets = (operating_assets - dividend_payable - loan_payable - advance_payable).quantize(Decimal('0.01'))

    # Pending reconciliation records are actionable; latest records provide context.
    reconciliation_rows = AccountReconciliation.objects.select_related(
        'account',
    ).filter(business_date__lte=as_of).order_by('-business_date', '-id')
    latest = [
        {
            'id': row.pk,
            'account_id': row.account_id,
            'account_name': row.account.name,
            'business_date': row.business_date,
            'system_amount': row.system_amount,
            'actual_amount': row.actual_amount,
            'difference': row.difference,
            'confirmed_balance': row.confirmed_balance,
            'status': row.status,
        }
        for row in reconciliation_rows[:5]
    ]
    return {
        'stats': {
            'total_funds_cny': total_funds_cny,
            'customer_prepayments_cny': customer_prepayments,
            'dividend_payable_cny': dividend_payable,
            'net_assets_cny': net_assets,
            'operating_assets_cny': operating_assets,
            'cny_funds_total': cny_funds_total.quantize(Decimal('0.01')),
            'rub_exchange_rate': rub_exchange_rate,
            'inventory_book_cost_cny': summary['inventory_remaining_cost_cny'],
            'purchase_in_transit_cny': summary['purchase_in_transit_cny'],
            'accounts_receivable_cny': summary['accounts_receivable_cny'],
            'pending_collection_cny': pending_collection['amount_cny'],
            'pending_collection_order_count': pending_collection['order_count'],
            'month_net_profit_cny': profit['net_profit_cny'],
        },
        'accounts': accounts,
        'monthly_profit': profit,
        'reconciliation': {
            'pending_count': reconciliation_rows.filter(
                status=AccountReconciliation.Status.PENDING,
            ).count(),
            'latest': latest,
        },
    }
