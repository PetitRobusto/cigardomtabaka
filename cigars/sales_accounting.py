"""销售出库与销售成本记账服务。

本模块只处理已确认订单的出库事实；收款由独立的收款服务处理。
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from accounting.models import AccountReconciliation, FundAccount, LedgerPosting, LedgerTransaction
from accounting.guards import require_day1_completed
from accounting.mutation_scope import ledger_mutation_scope
from accounting.services import (
    LedgerError,
    PostingInput,
    _post_transaction_once,
    _retry_sqlite_locked,
    _acquire_sqlite_writer_gate,
    _reverse_ledger_transaction,
    reverse_ledger_transaction,
)
from .receipt_totals import received_amount
from .audit import AgentContext
from . import inventory as inventory_module
from .models import (
    SalesOrder,
    SalesShipment,
    SalesReceipt,
    SalesRefund,
    SalesReturn,
    SalesTransportCost,
)
from .services import (
    OrderServiceError,
    _require_operator,
    sales_price_revision,
)


MONEY_PLACES = Decimal("0.01")


def set_receipt_status(order, total):
    order.payment_status = (SalesOrder.PaymentStatus.PAID if total > 0 and total == order.amount_due_cny
                            else SalesOrder.PaymentStatus.PARTIAL if total > 0
                            else SalesOrder.PaymentStatus.UNPAID)
    if order.fulfillment_status == SalesOrder.FulfillmentStatus.CONFIRMED:
        order.status = 'paid' if order.payment_status == SalesOrder.PaymentStatus.PAID else 'pending_payment'
    else:
        order.status = 'completed' if order.no_payment_required or order.payment_status == SalesOrder.PaymentStatus.PAID else 'shipped'


def _shipment_settlement(order, before_sequence=None, price_delta=Decimal('0.00')):
    receipts = SalesReceipt.objects.filter(sales_order=order, reversed_at__isnull=True)
    if before_sequence is not None:
        receipts = receipts.filter(ledger_transaction__effective_sequence__lt=before_sequence)
    prepaid = sum((r.amount_cny for r in receipts), Decimal('0.00'))
    remaining = order.amount_due_cny - price_delta - prepaid
    if remaining < 0:
        raise OrderServiceError('有效收款超过订单应收')
    # 保留整单旧流水的形状；部分预收才产生两个结算科目。
    result = []
    if prepaid:
        result.append((LedgerPosting.Category.CUSTOMER_PREPAYMENTS, prepaid))
    if remaining or not prepaid:
        result.append((LedgerPosting.Category.ACCOUNTS_RECEIVABLE, remaining))
    return result


def _receipt_credit_category(receipt, amount):
    """返回原收款实际冲销的内部科目。"""
    categories = [
        posting.category
        for posting in receipt.ledger_transaction.postings.all()
        if posting.account_id is None
        and posting.category in {
            LedgerPosting.Category.ACCOUNTS_RECEIVABLE,
            LedgerPosting.Category.CUSTOMER_PREPAYMENTS,
        }
        and posting.amount == -amount
        and posting.cny_amount == -amount
    ]
    if len(categories) != 1:
        raise OrderServiceError("原销售收款流水不完整，不能退款")
    return categories[0]


def _active_sales_receipt(order, *, for_update=False):
    queryset = SalesReceipt.objects.select_related(
        'ledger_transaction', 'fund_account',
    ).filter(sales_order=order, reversed_at__isnull=True)
    if for_update:
        queryset = queryset.select_for_update()
    return queryset.order_by('-ledger_transaction__effective_sequence', '-id').first()


def _validate_sales_receipt(receipt):
    """核对当前收款事实和两条原始分录，返回整单金额。"""
    amount = receipt.amount_cny.quantize(MONEY_PLACES)
    transaction_obj = receipt.ledger_transaction
    postings = list(transaction_obj.postings.order_by('id'))
    account_postings = [
        posting for posting in postings
        if posting.account_id == receipt.fund_account_id
        and posting.category == LedgerPosting.Category.FUND_ACCOUNT
        and posting.currency == FundAccount.Currency.CNY
        and posting.amount == amount
        and posting.cny_amount == amount
    ]
    _receipt_credit_category(receipt, amount)
    if (
        transaction_obj.transaction_type != LedgerTransaction.TransactionType.SALES_RECEIPT
        or transaction_obj.status != LedgerTransaction.Status.POSTED
        or transaction_obj.source_type != 'sales_order'
        or transaction_obj.source_id != str(receipt.sales_order_id)
        or transaction_obj.business_date != receipt.business_date
        or transaction_obj.operator_id != receipt.operator_id
        or len(postings) != 2
        or len(account_postings) != 1
        or postings[0].currency != FundAccount.Currency.CNY
        or postings[1].currency != FundAccount.Currency.CNY
    ):
        raise OrderServiceError('原销售收款流水不完整，不能撤回')
    return amount


def _reverse_sales_receipt_ledger(receipt, *, business_date, operator, idempotency_key, reason):
    return _reverse_ledger_transaction(
        original_transaction=receipt.ledger_transaction,
        business_date=business_date, operator=operator,
        idempotency_key=idempotency_key, reason=reason,
        reversible_transaction_types=frozenset({LedgerTransaction.TransactionType.SALES_RECEIPT}),
    )


def _cny_posting(category, amount):
    amount = Decimal(amount).quantize(MONEY_PLACES)
    return PostingInput(
        category=category,
        currency="CNY",
        amount=amount,
        cny_amount=amount,
    )


def _postings_match(transaction_obj, expected):
    """按账户、科目、币种及双金额核对一整组不可变流水。"""
    actual = [
        (row.account_id, row.category, row.currency, row.amount, row.cny_amount)
        for row in transaction_obj.postings.all()
    ]
    return Counter(actual) == Counter(expected)


def _price_adjustments(order_id):
    return LedgerTransaction.objects.filter(
        transaction_type=LedgerTransaction.TransactionType.SALES_PRICE_ADJUSTMENT,
        status=LedgerTransaction.Status.POSTED, source_type='sales_order', source_id=str(order_id),
    ).order_by('effective_sequence')


def shipment_matches_order(order, shipment):
    original = shipment.ledger_transaction
    price_delta = sum(LedgerPosting.objects.filter(
        transaction__in=_price_adjustments(order.pk), category=LedgerPosting.Category.ACCOUNTS_RECEIVABLE,
    ).values_list('cny_amount', flat=True), Decimal('0.00'))
    settlement = _shipment_settlement(order, before_sequence=original.effective_sequence, price_delta=price_delta)
    goods = order.goods_amount_cny - price_delta
    transport = order.customer_transport_fee_cny
    cost = shipment.fifo_cost_cny
    expected = [
        *[(None, category, "CNY", amount, amount) for category, amount in settlement],
        (None, LedgerPosting.Category.SALES_REVENUE, "CNY", -goods, -goods),
        (None, LedgerPosting.Category.CUSTOMER_TRANSPORT_REVENUE, "CNY", -transport, -transport),
        (None, LedgerPosting.Category.COST_OF_GOODS_SOLD, "CNY", cost, cost),
        (None, LedgerPosting.Category.INVENTORY, "CNY", -cost, -cost),
    ]
    return (original.transaction_type == LedgerTransaction.TransactionType.SALES_SHIPMENT
            and original.status == LedgerTransaction.Status.POSTED
            and original.source_type == 'sales_order' and original.source_id == str(order.pk)
            and original.business_date == shipment.business_date and original.operator_id == shipment.operator_id
            and order.fifo_cost_cny == order.total_cost == cost and _postings_match(original, expected))


def _reverse_shipment_and_prices(shipment, business_date, operator, idempotency_key, reason):
    reversal = reverse_ledger_transaction(
        original_transaction=shipment.ledger_transaction, business_date=business_date, operator=operator,
        idempotency_key=idempotency_key, reason=reason,
    )
    for adjustment in _price_adjustments(shipment.sales_order_id):
        _reverse_ledger_transaction(
            original_transaction=adjustment, business_date=business_date, operator=operator,
            idempotency_key=f'sales-price-return:{adjustment.pk}', reason=reason,
            reversible_transaction_types={LedgerTransaction.TransactionType.SALES_PRICE_ADJUSTMENT},
        )
    return reversal


@_retry_sqlite_locked
@transaction.atomic
def ship_sales_order(*, order_id, business_date, operator, idempotency_key, note="",
                     agent_context=None, expected_revision=None):
    """出库一张已确认的销售单，并确认 FIFO 成本。

    出库只减少物理库存；确认阶段已经减少 ``remaining``/``available``，
    因此这里不重复修改可售库存。
    """
    # 必须在任何业务读取前取得账务 writer gate，保证 SQLite 下整个操作重试。
    _acquire_sqlite_writer_gate()
    operator_id = getattr(operator, "pk", None)
    if not operator_id:
        raise OrderServiceError("必须提供真实操作人 operator")
    if type(business_date) is not date:
        raise LedgerError("业务日期必须是 date")
    if not isinstance(idempotency_key, str) or not idempotency_key:
        raise LedgerError("幂等键不能为空")

    try:
        order = SalesOrder.objects.select_for_update().get(pk=order_id)
    except (SalesOrder.DoesNotExist, ValueError, TypeError):
        raise OrderServiceError("销售单不存在")
    existing_shipment = SalesShipment.objects.select_related("ledger_transaction").filter(sales_order=order).first()
    if existing_shipment is not None:
        transaction_obj = existing_shipment.ledger_transaction
        expected_description = note or f"销售单 {order.order_number} 出库"
        if transaction_obj.idempotency_key == idempotency_key:
            if (
                transaction_obj.business_date == business_date
                and transaction_obj.operator_id == operator_id
                and transaction_obj.description == expected_description
                and shipment_matches_order(order, existing_shipment)
            ):
                return order
            raise OrderServiceError("出库幂等键参数不匹配")
        raise OrderServiceError("销售单已经出库")
    if order.events.filter(command_name="dispatch_sales_items", metadata__single=False).exists():
        raise OrderServiceError("请通过分批出库处理余货")
    existing_transaction = LedgerTransaction.objects.filter(idempotency_key=idempotency_key).first()
    if existing_transaction is not None:
        raise OrderServiceError("出库幂等事实不完整")
    operator = _require_operator(operator)
    require_day1_completed()
    if order.fulfillment_status != SalesOrder.FulfillmentStatus.CONFIRMED:
        raise OrderServiceError("只有已确认订单才能出库")
    if expected_revision is not None and expected_revision != sales_price_revision(order):
        raise OrderServiceError('订单已更新，请刷新并重新核对商品后出库')
    if order.payment_status not in (
        SalesOrder.PaymentStatus.UNPAID,
        SalesOrder.PaymentStatus.PARTIAL,
        SalesOrder.PaymentStatus.PAID,
    ):
        raise OrderServiceError("销售单不是可出库状态")
    if SalesShipment.objects.filter(sales_order=order).exists():
        raise OrderServiceError("销售单已经出库")

    items = list(
        order.items.select_for_update().select_related("cigar").order_by("id")
    )
    if not items:
        raise OrderServiceError("销售单没有明细")

    if order.events.filter(command_name='prepare_sales_preorder', metadata__business_date__gt=business_date.isoformat()).exists():
        raise OrderServiceError('出库日期不能早于预售备货日期')
    if order.events.filter(command_name='change_sales_items', metadata__business_date__gt=business_date.isoformat()).exists():
        raise OrderServiceError('出库日期不能早于商品变更日期')

    # Agent 入口传完整上下文；网页入口沿用默认上下文。
    context = agent_context or AgentContext(
        command_name="ship_sales_order", idempotency_key=idempotency_key,
    )
    from .preorders import reserve_preorders_for_shipment
    reserve_preorders_for_shipment(order=order, items=items, business_date=business_date,
        operator=operator, context=context)
    try:
        shipment = inventory_module.ship_order(
            order=order, operator=operator, context=context, note=note,
        )
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error
    for item in items:
        item_cost = shipment.item_costs[item.pk]
        item.cost = item_cost
        item.unit_cost = (item_cost / item.quantity).quantize(MONEY_PLACES)
        item.profit = (item.revenue - item_cost).quantize(MONEY_PLACES)
        item.save(update_fields=['cost', 'unit_cost', 'profit'])
    total_cost = shipment.total_cost_cny
    goods = order.goods_amount_cny.quantize(MONEY_PLACES)
    transport = order.customer_transport_fee_cny.quantize(MONEY_PLACES)
    amount_due = order.amount_due_cny.quantize(MONEY_PLACES)
    if order.sales_receipts.filter(reversed_at__isnull=True, business_date__gt=business_date).exists():
        raise OrderServiceError('出库日期不能早于已登记的预收款日期')
    shipment_postings = [
        *[_cny_posting(category, amount) for category, amount in _shipment_settlement(order)],
        _cny_posting(LedgerPosting.Category.SALES_REVENUE, -goods),
        _cny_posting(LedgerPosting.Category.CUSTOMER_TRANSPORT_REVENUE, -transport),
        _cny_posting(LedgerPosting.Category.COST_OF_GOODS_SOLD, total_cost),
        _cny_posting(LedgerPosting.Category.INVENTORY, -total_cost),
    ]
    ledger = _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.SALES_SHIPMENT,
        business_date=business_date,
        postings=shipment_postings,
        operator=operator,
        idempotency_key=idempotency_key,
        description=note or f"销售单 {order.order_number} 出库",
        source_type="sales_order",
        source_id=str(order.pk),
        _writer_gate=False,
    )
    shipment = SalesShipment.objects.create(
        sales_order=order,
        business_date=business_date,
        fifo_cost_cny=total_cost,
        ledger_transaction=ledger,
        operator=operator,
    )
    order.total_cost = total_cost
    order.fifo_cost_cny = total_cost
    order.total_profit = (amount_due - total_cost).quantize(MONEY_PLACES)
    order.contribution_profit_cny = order.total_profit
    order.fulfillment_status = SalesOrder.FulfillmentStatus.SHIPPED
    order.status = "completed" if order.no_payment_required or order.payment_status == SalesOrder.PaymentStatus.PAID else "shipped"
    order.save(update_fields=[
        "total_cost", "fifo_cost_cny", "total_profit", "contribution_profit_cny",
        "fulfillment_status", "status",
    ])
    from internal_notifications.business import schedule_order_notification
    schedule_order_notification("shipped", order, operator, items=items, business_date=business_date)
    return order


@_retry_sqlite_locked
@transaction.atomic
def receive_sales_order_payment(*, order_id, amount_cny, fund_account,
                                business_date, operator, idempotency_key,
                                payment_submission_id=None, agent_context=None):
    """记录销售单的一次人民币收款，支持分次、跨账户和预收。"""
    _acquire_sqlite_writer_gate()
    if type(business_date) is not date:
        raise LedgerError("业务日期必须是 date")
    if not isinstance(idempotency_key, str) or not idempotency_key:
        raise LedgerError("幂等键不能为空")
    operator_id = getattr(operator, "pk", None)
    if not operator_id:
        raise LedgerError("必须提供真实操作人 operator")
    try:
        order = SalesOrder.objects.select_for_update().get(pk=order_id)
    except (SalesOrder.DoesNotExist, ValueError, TypeError):
        raise OrderServiceError("销售单不存在")
    try:
        raw_amount = Decimal(str(amount_cny))
        amount = raw_amount.quantize(MONEY_PLACES)
    except Exception as exc:
        raise LedgerError("收款金额必须是有效金额") from exc
    if not raw_amount.is_finite() or raw_amount != amount:
        raise LedgerError("收款金额小数位数超出允许精度")
    if not isinstance(fund_account, FundAccount) or not fund_account.pk:
        raise LedgerError("收款账户必须是已保存的资金账户")
    account_id = fund_account.pk
    existing_transaction = LedgerTransaction.objects.filter(
        idempotency_key=idempotency_key,
    ).first()
    if existing_transaction is not None:
        existing = SalesReceipt.objects.select_related("ledger_transaction").filter(
            sales_order=order, ledger_transaction=existing_transaction,
        ).first()
        if existing is None:
            raise OrderServiceError("销售收款幂等键已用于其他业务")
        transaction_obj = existing.ledger_transaction
        postings = list(transaction_obj.postings.order_by("id"))
        valid_replay = (
            transaction_obj == existing_transaction
            and transaction_obj.transaction_type == LedgerTransaction.TransactionType.SALES_RECEIPT
            and transaction_obj.status == LedgerTransaction.Status.POSTED
            and transaction_obj.business_date == business_date
            and transaction_obj.operator_id == operator_id
            and transaction_obj.source_type == "sales_order"
            and transaction_obj.source_id == str(order.pk)
            and existing.amount_cny == amount
            and existing.fund_account_id == account_id
            and existing.business_date == business_date
            and existing.operator_id == operator_id
            and len(postings) in (2, 3)
            and postings[0].account_id == account_id
            and postings[0].category == ""
            and postings[0].currency == FundAccount.Currency.CNY
            and postings[0].amount == amount
            and postings[0].cny_amount == amount
            and len({p.category for p in postings[1:]}) == len(postings) - 1
            and all(p.category in (LedgerPosting.Category.ACCOUNTS_RECEIVABLE,
                                    LedgerPosting.Category.CUSTOMER_PREPAYMENTS)
                    and p.currency == FundAccount.Currency.CNY and p.amount == p.cny_amount < 0
                    for p in postings[1:])
            and sum(p.amount for p in postings[1:]) == -amount
        )
        if not valid_replay:
            raise OrderServiceError("销售收款幂等键参数不匹配")
        return existing
    require_day1_completed()
    operator = _require_operator(operator)
    if order.fulfillment_status not in (
        SalesOrder.FulfillmentStatus.CONFIRMED,
        SalesOrder.FulfillmentStatus.SHIPPED,
    ):
        raise OrderServiceError("只有已确认或已出库订单才能收款")
    already_received = received_amount(order)
    if amount <= 0 or amount > order.amount_due_cny - already_received:
        raise OrderServiceError("收款金额必须大于零且不超过剩余待收金额")
    shipment = SalesShipment.objects.filter(sales_order=order).first()
    if shipment and business_date < shipment.business_date:
        raise OrderServiceError('出库后补录收款日期不能早于出库日期')
    try:
        account = FundAccount.objects.select_for_update().get(pk=account_id)
    except FundAccount.DoesNotExist:
        raise LedgerError("收款账户不存在")
    if not account.is_active:
        raise LedgerError("账户已停用")
    if account.currency != FundAccount.Currency.CNY:
        raise LedgerError("销售收款账户必须是人民币账户")
    if order.payment_status not in (SalesOrder.PaymentStatus.UNPAID, SalesOrder.PaymentStatus.PARTIAL):
        raise OrderServiceError("销售单不是待收款状态")
    batches = order.events.filter(command_name='dispatch_sales_items', metadata__single=False)
    if order.events.filter(
        command_name__in=['dispatch_sales_items', 'adjust_sales_remainder', 'refund_sales_difference'],
        metadata__business_date__gt=business_date.isoformat(),
    ).exists():
        raise OrderServiceError('收款日期不能早于出库、余货变更或差额退款日期')
    realized = (order.amount_due_cny if order.fulfillment_status == 'shipped' else
                sum(Decimal(e.metadata['goods']) + Decimal(e.metadata['fee']) for e in batches))
    receivable = min(amount, max(Decimal(0), realized - already_received))
    credits = []
    if receivable:
        credits.append(_cny_posting(LedgerPosting.Category.ACCOUNTS_RECEIVABLE, -receivable))
    if amount > receivable:
        credits.append(_cny_posting(LedgerPosting.Category.CUSTOMER_PREPAYMENTS, receivable - amount))
    ledger = _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.SALES_RECEIPT,
        business_date=business_date,
        postings=[
            PostingInput(account=account, currency=FundAccount.Currency.CNY,
                         amount=amount, cny_amount=amount),
            *credits,
        ],
        operator=operator, idempotency_key=idempotency_key,
        description=f"销售单 {order.order_number} 收款",
        source_type="sales_order", source_id=str(order.pk), _writer_gate=False,
    )
    receipt = SalesReceipt.objects.create(
        sales_order=order, amount_cny=amount, fund_account=account,
        business_date=business_date, ledger_transaction=ledger, operator=operator,
    )
    set_receipt_status(order, already_received + amount)
    order.save(update_fields=["payment_status", "status"])
    # Direct receipt and payment-evidence approval share this one accounting
    # command.  Close only other unresolved declarations; the reviewer marks
    # its own locked declaration accepted immediately after this returns.
    from privnote.services.payment_submissions import close_open_submissions
    close_reason = 'paid_elsewhere' if payment_submission_id is None else 'accepted_other_submission'
    closed_submission_ids = close_open_submissions(
        order=order,
        reason=close_reason,
        except_submission_id=payment_submission_id,
    )
    if closed_submission_ids:
        # The receipt remains the formal accounting fact. This event records
        # exactly which customer declarations it closed, under the same actor,
        # business date, Agent context and idempotency key.
        from .services import _record_order_event, _sales_event_metadata

        context = agent_context or AgentContext(
            command_name='receive_sales_order_payment', idempotency_key=idempotency_key,
        )
        metadata = _sales_event_metadata(order, business_date)
        metadata.update({
            'payment_submission_ids_closed': closed_submission_ids,
            'payment_submission_close_reason': close_reason,
            'idempotency_key': idempotency_key,
        })
        _record_order_event(order, operator=operator, context=context, metadata=metadata)
    from internal_notifications.business import schedule_order_notification
    schedule_order_notification(
        "received", order, operator,
        account_name=account.name, amount=receipt.amount_cny, business_date=business_date,
    )
    return receipt


@_retry_sqlite_locked
@transaction.atomic
def withdraw_sales_order_payment(*, order_id, business_date, operator,
                                 idempotency_key, reason, agent_context=None, sales_receipt_id=None):
    """在没有后续业务依赖时冲销当前收款，并恢复订单待收款状态。"""
    _acquire_sqlite_writer_gate()
    if type(business_date) is not date:
        raise LedgerError('业务日期必须是 date')
    if not isinstance(idempotency_key, str) or not idempotency_key:
        raise LedgerError('幂等键不能为空')
    if sales_receipt_id is not None and (type(sales_receipt_id) is not int or sales_receipt_id <= 0):
        raise OrderServiceError('收款记录 ID 必须是正整数')
    reason = str(reason or '').strip()
    if not reason:
        raise OrderServiceError('撤回原因不能为空')
    operator_id = getattr(operator, 'pk', None)
    if not operator_id:
        raise OrderServiceError('必须提供真实操作人 operator')
    try:
        order = SalesOrder.objects.select_for_update().get(pk=order_id)
    except (SalesOrder.DoesNotExist, ValueError, TypeError):
        raise OrderServiceError('销售单不存在')

    if order.events.filter(command_name='dispatch_sales_items', metadata__single=False).exists():
        raise OrderServiceError("分批出库后不能整单撤回收款")
    existing_reversal = LedgerTransaction.objects.filter(
        idempotency_key=idempotency_key,
    ).first()
    if existing_reversal is not None:
        receipt = SalesReceipt.objects.select_related('ledger_transaction').filter(
            sales_order=order, reversal_ledger_transaction=existing_reversal,
        ).first()
        if receipt is None:
            raise OrderServiceError('撤回收款幂等键已用于其他业务')
        if (
            receipt.reversed_at is None
            or (sales_receipt_id is not None and receipt.pk != sales_receipt_id)
            or receipt.reversal_operator_id != operator_id
            or receipt.reversal_reason != reason
        ):
            raise OrderServiceError('撤回收款幂等事实不完整')
        _reverse_sales_receipt_ledger(
            receipt,
            business_date=business_date, operator=operator,
            idempotency_key=idempotency_key, reason=reason,
        )
        return receipt

    operator = _require_operator(operator)
    require_day1_completed()
    receipt = _active_sales_receipt(order, for_update=True)
    if receipt is None:
        raise OrderServiceError('销售单没有可撤回的当前收款')
    if sales_receipt_id is not None and receipt.pk != sales_receipt_id:
        raise OrderServiceError('只能撤回最新一笔有效收款，请刷新后核对')
    if (
        order.fulfillment_status != SalesOrder.FulfillmentStatus.CONFIRMED
        or order.payment_status not in (SalesOrder.PaymentStatus.PAID, SalesOrder.PaymentStatus.PARTIAL)
    ):
        raise OrderServiceError('只有尚未出库的已收款订单才能撤回收款')
    if business_date < receipt.business_date:
        raise OrderServiceError('撤回日期不能早于原收款日期')
    if (
        SalesShipment.objects.filter(sales_order=order).exists()
        or SalesRefund.objects.filter(sales_order=order).exists()
        or SalesReturn.objects.filter(sales_order=order).exists()
        or SalesTransportCost.objects.filter(sales_order=order).exists()
    ):
        raise OrderServiceError('销售单已有后续业务，不能撤回收款')

    _validate_sales_receipt(receipt)
    if LedgerTransaction.objects.filter(
        status=LedgerTransaction.Status.POSTED,
        effective_sequence__gt=receipt.ledger_transaction.effective_sequence,
    ).exists():
        raise OrderServiceError('原收款之后已有其他正式后续流水，不能撤回收款')
    if AccountReconciliation.objects.filter(
        account_id=receipt.fund_account_id,
        status=AccountReconciliation.Status.CONFIRMED,
        business_date__gte=receipt.business_date,
    ).exists():
        raise OrderServiceError('原收款账户已有已确认对账，不能撤回收款')

    reversal = _reverse_sales_receipt_ledger(
        receipt,
        business_date=business_date, operator=operator,
        idempotency_key=idempotency_key, reason=reason,
    )
    with ledger_mutation_scope(
        reason='sales_receipt_withdrawal', model='cigars.SalesReceipt',
        operator=operator,
    ):
        receipt.reversed_at = timezone.now()
        receipt.reversal_ledger_transaction = reversal
        receipt.reversal_operator = operator
        receipt.reversal_reason = reason
        receipt.save(update_fields=[
            'reversed_at', 'reversal_ledger_transaction',
            'reversal_operator', 'reversal_reason',
        ])
    set_receipt_status(order, received_amount(order))
    order.save(update_fields=['payment_status', 'status'])
    from .services import _record_order_event, _sales_event_metadata
    context = agent_context or AgentContext(
        command_name='withdraw_sales_order_payment', idempotency_key=idempotency_key,
    )
    metadata = _sales_event_metadata(order, business_date)
    metadata.update({
        'sales_receipt_id': receipt.pk,
        'fund_account_id': receipt.fund_account_id,
        'amount_cny': str(receipt.amount_cny),
        'reversal_ledger_transaction_id': reversal.pk,
        'idempotency_key': idempotency_key,
    })
    _record_order_event(
        order, operator=operator, context=context, note=reason, metadata=metadata,
    )
    return receipt


@_retry_sqlite_locked
@transaction.atomic
def return_sales_order(*, order_id, business_date, operator, idempotency_key,
                       reason, agent_context=None):
    """整单退回已出库商品并冲正销售出库。"""
    _acquire_sqlite_writer_gate()
    operator = _require_operator(operator)
    require_day1_completed()
    reason = str(reason or '').strip()
    if not reason:
        raise OrderServiceError('退货原因不能为空')
    order = SalesOrder.objects.select_for_update().filter(pk=order_id).first()
    if order is None:
        raise OrderServiceError('销售单不存在')
    existing = SalesReturn.objects.select_related(
        'ledger_transaction', 'sales_shipment__ledger_transaction',
    ).filter(sales_order=order).first()
    if existing is not None:
        _reverse_shipment_and_prices(existing.sales_shipment, business_date, operator, idempotency_key, reason)
        return existing
    if order.fulfillment_status != SalesOrder.FulfillmentStatus.SHIPPED:
        raise OrderServiceError('只有已出库订单才能整单退货')
    shipment = SalesShipment.objects.select_related('ledger_transaction').filter(
        sales_order=order,
    ).first()
    if shipment is None:
        raise OrderServiceError('销售出库事实不存在')
    context = agent_context or AgentContext(
        command_name='return_sales_order', idempotency_key=idempotency_key,
    )
    try:
        returned_cost = inventory_module.return_order(
            order=order, operator=operator, context=context, note=reason,
            expected_cost_cny=shipment.fifo_cost_cny,
        )
    except inventory_module.InventoryError as error:
        raise OrderServiceError(str(error), details=error.details) from error
    if returned_cost != shipment.fifo_cost_cny:
        raise OrderServiceError('退回库存成本与原销售出库不一致')
    reversal = _reverse_shipment_and_prices(shipment, business_date, operator, idempotency_key, reason)
    with ledger_mutation_scope(
        reason='sales_return_fact', model='cigars.SalesReturn', operator=operator,
    ):
        sales_return = SalesReturn.objects.create(
            sales_order=order, sales_shipment=shipment,
            amount_cny=order.amount_due_cny, fifo_cost_cny=returned_cost,
            ledger_transaction=reversal, business_date=business_date,
            operator=operator, reason=reason,
        )
    order.fulfillment_status = SalesOrder.FulfillmentStatus.RETURNED
    order.status = 'returned'
    if order.payment_status in (SalesOrder.PaymentStatus.PAID, SalesOrder.PaymentStatus.PARTIAL):
        order.payment_status = SalesOrder.PaymentStatus.REFUND_PENDING
    order.save(update_fields=['fulfillment_status', 'payment_status', 'status'])
    return sales_return


@_retry_sqlite_locked
@transaction.atomic
def refund_sales_order_payment(*, order_id, business_date, operator, idempotency_key):
    """退回已取消或已退货销售单的整笔收款。"""
    _acquire_sqlite_writer_gate()
    operator_id = getattr(operator, "pk", None)
    if not operator_id:
        raise OrderServiceError("必须提供真实操作人 operator")
    if type(business_date) is not date:
        raise LedgerError("业务日期必须是 date")
    if not isinstance(idempotency_key, str) or not idempotency_key:
        raise LedgerError("幂等键不能为空")
    try:
        order = SalesOrder.objects.select_for_update().get(pk=order_id)
    except (SalesOrder.DoesNotExist, ValueError, TypeError):
        raise OrderServiceError("销售单不存在")

    existing_tx = LedgerTransaction.objects.filter(idempotency_key=idempotency_key).first()
    receipts = list(SalesReceipt.objects.select_for_update().select_related('ledger_transaction').filter(
        sales_order=order, reversed_at__isnull=True,
    ).order_by('id'))
    if not receipts:
        require_day1_completed()
        raise OrderServiceError("销售单没有可退款的收款")
    accounts = {}
    categories = Counter()
    for receipt in receipts:
        amount = _validate_sales_receipt(receipt)
        accounts[receipt.fund_account_id] = accounts.get(receipt.fund_account_id, Decimal('0.00')) + amount
        categories[_receipt_credit_category(receipt, amount)] += amount
    total = sum(accounts.values(), Decimal('0.00'))
    expected = [(account_id, '', 'CNY', -amount, -amount) for account_id, amount in sorted(accounts.items())]
    expected += [(None, category, 'CNY', amount, amount) for category, amount in sorted(categories.items())]
    single_account = next(iter(accounts)) if len(accounts) == 1 else None
    existing = SalesRefund.objects.select_related('ledger_transaction').filter(sales_order=order).first()
    if existing is not None:
        tx = existing.ledger_transaction
        if not (
            existing_tx == tx and tx.transaction_type == LedgerTransaction.TransactionType.SALES_REFUND
            and tx.status == LedgerTransaction.Status.POSTED and tx.business_date == business_date
            and tx.operator_id == operator_id and tx.source_type == 'sales_order'
            and tx.source_id == str(order.pk) and existing.business_date == business_date
            and existing.operator_id == operator_id and existing.amount_cny == total
            and existing.fund_account_id == single_account and _postings_match(tx, expected)
        ):
            raise OrderServiceError('销售退款幂等键参数不匹配')
        return existing
    if existing_tx is not None:
        raise OrderServiceError('销售退款幂等键已用于其他业务')
    operator = _require_operator(operator)
    require_day1_completed()
    if (order.fulfillment_status not in {SalesOrder.FulfillmentStatus.CANCELLED, SalesOrder.FulfillmentStatus.RETURNED}
            or order.payment_status != SalesOrder.PaymentStatus.REFUND_PENDING):
        raise OrderServiceError('销售单不是待退款状态')
    if any(receipt.business_date > business_date for receipt in receipts):
        raise OrderServiceError('退款日期不能早于收款日期')
    returned = SalesReturn.objects.filter(sales_order=order).first()
    if returned and returned.business_date > business_date:
        raise OrderServiceError('退款日期不能早于退货日期')
    postings = []
    for account_id, amount in sorted(accounts.items()):
        account = FundAccount.objects.select_for_update().get(pk=account_id)
        if not account.is_active or account.currency != FundAccount.Currency.CNY:
            raise LedgerError('原收款账户必须是启用的人民币账户')
        postings.append(PostingInput(account=account, currency='CNY', amount=-amount, cny_amount=-amount))
    postings.extend(_cny_posting(category, amount) for category, amount in sorted(categories.items()))
    ledger = _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.SALES_REFUND,
        business_date=business_date, postings=postings, operator=operator, idempotency_key=idempotency_key,
        description=f'销售单 {order.order_number} 退款', source_type='sales_order', source_id=str(order.pk),
        _writer_gate=False,
    )
    refund = SalesRefund.objects.create(
        sales_order=order, amount_cny=total, fund_account_id=single_account,
        business_date=business_date, ledger_transaction=ledger, operator=operator,
    )
    order.payment_status = SalesOrder.PaymentStatus.REFUNDED
    order.save(update_fields=['payment_status'])
    return refund


@_retry_sqlite_locked
@transaction.atomic
def record_sales_transport_cost(*, order_id, actual_cost_cny, fund_account,
                                business_date, operator, idempotency_key, note=""):
    """记录已出库销售单实际承担的人肉成本。"""
    _acquire_sqlite_writer_gate()
    if type(business_date) is not date:
        raise LedgerError("业务日期必须是 date")
    if not isinstance(idempotency_key, str) or not idempotency_key:
        raise LedgerError("幂等键不能为空")
    operator_id = getattr(operator, "pk", None)
    if not operator_id:
        raise LedgerError("必须提供真实操作人 operator")
    try:
        order = SalesOrder.objects.select_for_update().get(pk=order_id)
    except (SalesOrder.DoesNotExist, ValueError, TypeError):
        raise OrderServiceError("销售单不存在")
    try:
        raw_amount = Decimal(str(actual_cost_cny))
        amount = raw_amount.quantize(MONEY_PLACES)
    except Exception as exc:
        raise LedgerError("人肉成本必须是有效金额") from exc
    if not raw_amount.is_finite() or raw_amount != amount:
        raise LedgerError("人肉成本小数位数超出允许精度")
    if not isinstance(fund_account, FundAccount) or not fund_account.pk:
        raise LedgerError("付款账户必须是已保存的资金账户")
    account_id = fund_account.pk
    existing_tx = LedgerTransaction.objects.filter(idempotency_key=idempotency_key).first()
    if order.events.filter(command_name="dispatch_sales_items", metadata__single=False).exists():
        raise OrderServiceError("请选择对应出库批次登记成本")
    existing = SalesTransportCost.objects.select_related("ledger_transaction").filter(sales_order=order).first()
    if existing is not None:
        tx = existing.ledger_transaction
        expected_postings = [
            (None, LedgerPosting.Category.TRANSPORT_EXPENSE, "CNY", amount, amount),
            (account_id, LedgerPosting.Category.FUND_ACCOUNT, "CNY", -amount, -amount),
        ]
        replay_changed = (
            existing_tx != tx
            or tx.transaction_type != LedgerTransaction.TransactionType.SALES_TRANSPORT_COST
            or tx.status != LedgerTransaction.Status.POSTED
            or tx.business_date != business_date
            or tx.operator_id != operator_id
            or tx.source_type != "sales_order"
            or tx.source_id != str(order.pk)
            or existing.actual_cost_cny != amount
            or existing.fund_account_id != account_id
            or existing.business_date != business_date
            or existing.operator_id != operator_id
            or existing.note != (note or "")
            or not _postings_match(tx, expected_postings)
        )
        if replay_changed:
            raise OrderServiceError("人肉成本幂等键参数不匹配")
        return existing
    if existing_tx is not None:
        raise OrderServiceError("人肉成本幂等键已用于其他业务")
    require_day1_completed()
    operator = _require_operator(operator)
    if order.fulfillment_status not in {
        SalesOrder.FulfillmentStatus.SHIPPED,
        SalesOrder.FulfillmentStatus.RETURNED,
    }:
        raise OrderServiceError("只有已出库或已退货订单才能记录人肉成本")
    if amount <= 0:
        raise LedgerError("人肉成本必须是正的两位小数")
    account = FundAccount.objects.select_for_update().filter(pk=account_id).first()
    if account is None:
        raise LedgerError("付款账户不存在")
    if not account.is_active or account.currency != FundAccount.Currency.CNY:
        raise LedgerError("人肉成本账户必须是启用的人民币账户")
    ledger = _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.SALES_TRANSPORT_COST,
        business_date=business_date,
        postings=[
            _cny_posting(LedgerPosting.Category.TRANSPORT_EXPENSE, amount),
            PostingInput(account=account, currency=FundAccount.Currency.CNY, amount=-amount, cny_amount=-amount),
        ],
        operator=operator, idempotency_key=idempotency_key,
        description=f"销售单 {order.order_number} 人肉成本",
        source_type="sales_order", source_id=str(order.pk), _writer_gate=False,
    )
    cost = SalesTransportCost.objects.create(
        sales_order=order, actual_cost_cny=amount, fund_account=account,
        business_date=business_date, ledger_transaction=ledger, operator=operator, note=note or "",
    )
    order.actual_transport_cost_cny = amount
    order.contribution_profit_cny = (order.total_profit - amount).quantize(MONEY_PLACES)
    order.save(update_fields=["actual_transport_cost_cny", "contribution_profit_cny"])
    return cost
