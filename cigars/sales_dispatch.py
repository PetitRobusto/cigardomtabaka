"""销售工作台的按项出库。每次调用由销售 API 的幂等事务包裹。"""
from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from accounting.guards import require_day1_completed
from accounting.models import FundAccount, LedgerPosting, LedgerTransaction
from accounting.services import PostingInput, _acquire_sqlite_writer_gate, _post_transaction_once
from . import inventory
from .constants import BRAND_CN_MAP
from .accessories import accessory_fields
from .models import SalesOrder
from .preorders import reserve_preorders_for_shipment
from .receipt_totals import received_amount
from .sales_accounting import _cny_posting, ship_sales_order, set_receipt_status, record_sales_transport_cost
from .services import (
    MAX_SALES_AMOUNT, OrderServiceError, _record_order_event, _require_operator,
    _to_money, _transport_payer, sales_item_spec, sales_order_revision, sales_price_revision,
)

CENT = Decimal("0.01")
Category = LedgerPosting.Category
Kind = LedgerTransaction.TransactionType


def _event(order, operator, context, day, **data):
    return _record_order_event(order, operator=operator, context=context, metadata={
        "business_date": day.isoformat(), "idempotency_key": context.idempotency_key,
        "operator_name": operator.get_username(), **data,
    })


def _lock(order_id, operator, revision, day):
    _acquire_sqlite_writer_gate()
    _require_operator(operator)
    require_day1_completed()
    order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
    if order.fulfillment_status != "confirmed" or order.payment_status not in ("unpaid", "partial", "paid", "refund_pending"):
        raise OrderServiceError("只有待履约订单可以操作")
    if sales_price_revision(order) != revision:
        raise OrderServiceError("订单已更新，请刷新后重新核对剩余数量")
    later_events = order.events.filter(
        command_name__in=["dispatch_sales_items", "change_sales_items", "prepare_sales_preorder",
                          "adjust_sales_remainder", "refund_sales_difference", "change_sales_charge"],
        metadata__business_date__gt=day.isoformat(),
    ).exclude(command_name="change_sales_charge", metadata__fulfillment_status="draft")
    if (later_events.exists()
            or order.sales_receipts.filter(reversed_at__isnull=True, business_date__gt=day).exists()):
        raise OrderServiceError("业务日期不能早于已登记的出库、变更或收款日期")
    return order


def _shipped(item):
    return sum(a.quantity for a in item.allocations.all() if a.status == "fulfilled")


def _line_product(item):
    if item.accessory_id:
        return dict(**accessory_fields(item.accessory), brand=item.accessory.get_category_display(),
                    unit=item.accessory.unit)
    return dict(brand=BRAND_CN_MAP.get(item.cigar.brand) or item.cigar.brand,
                name=item.cigar.name or item.cigar.english_name, unit="盒" if item.sale_unit == "box" else "支")


def _size(item):
    return item.box_size if item.sale_unit == "box" else 1


def _rows(order):
    items = list(order.items.select_for_update().select_related("cigar", "accessory").prefetch_related("allocations", "accessory__images"))
    if (not items or sum(i.revenue for i in items) != order.goods_amount_cny
            or order.goods_amount_cny + order.customer_transport_fee_cny != order.amount_due_cny):
        raise OrderServiceError("订单金额与明细不一致，请核对")
    return {i.pk: i for i in items}


def _selection(rows, items):
    selected = {}
    if not isinstance(rows, list) or not rows:
        raise OrderServiceError("请选择要出库的商品")
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"id", "quantity"}:
            raise OrderServiceError("出库明细格式错误")
        pk, units = row["id"], row["quantity"]
        if type(pk) is not int or pk not in items or pk in selected:
            raise OrderServiceError("商品不属于此订单或重复选择")
        item = items[pk]
        if type(units) is not int or not 0 < units <= (item.quantity - _shipped(item)) // _size(item):
            raise OrderServiceError("出库数量必须是正整数且不能超过剩余数量")
        selected[pk] = units * _size(item)
    return selected


def _require_new_ledger(context):
    # 完整的 API 重放在请求层返回。孤立或派生的凭证键不能再次关联另一批库存。
    if LedgerTransaction.objects.filter(idempotency_key=context.idempotency_key).exists():
        raise OrderServiceError("该幂等键已有账务交易，请核对原记录")


def _post_income(order, day, operator, context, previous, goods, fee, cost):
    _require_new_ledger(context)
    prepaid = min(goods + fee, max(received_amount(order) - previous, Decimal(0)))
    postings = []
    if prepaid:
        postings.append(_cny_posting(Category.CUSTOMER_PREPAYMENTS, prepaid))
    if goods + fee > prepaid or not prepaid:
        postings.append(_cny_posting(Category.ACCOUNTS_RECEIVABLE, goods + fee - prepaid))
    return _post_transaction_once(
        transaction_type=Kind.SALES_SHIPMENT, business_date=day, operator=operator,
        idempotency_key=context.idempotency_key, description=f"销售单 {order.order_number} 分批确认",
        source_type="sales_order", source_id=str(order.pk), _writer_gate=False,
        postings=[*postings, _cny_posting(Category.SALES_REVENUE, -goods),
                  _cny_posting(Category.CUSTOMER_TRANSPORT_REVENUE, -fee),
                  _cny_posting(Category.COST_OF_GOODS_SOLD, cost),
                  _cny_posting(Category.INVENTORY, -cost)])


def _save_totals(order, income, cost, complete):
    order.total_cost = order.fifo_cost_cny = cost
    order.total_profit = income - cost
    order.contribution_profit_cny = order.total_profit - order.actual_transport_cost_cny
    if complete:
        order.fulfillment_status = "shipped"
        order.status = "completed" if order.payment_status == "paid" or (
            order.no_payment_required and order.payment_status != "refund_pending") else "shipped"
    order.save(update_fields=["total_cost", "fifo_cost_cny", "total_profit", "contribution_profit_cny",
                              "fulfillment_status", "status"])


def _apply_charge(order, charge, *, already_dispatched):
    if already_dispatched:
        raise OrderServiceError("首次出库后，整单人肉费已锁定")
    if (not isinstance(charge, dict) or charge.keys() != {"payer", "fee"}
            or charge["payer"] not in SalesOrder.TransportPayer.values):
        raise OrderServiceError("请确认人肉费承担方和金额")
    fee = _to_money(charge["fee"], "客户人肉费")
    payer = _transport_payer(charge["payer"], fee)
    if Decimal(str(charge["fee"])) != fee or (payer == "customer" and fee <= 0):
        raise OrderServiceError("向客户收费时须填写正数，最多两位小数")
    due = order.goods_amount_cny + fee
    if due > MAX_SALES_AMOUNT:
        raise OrderServiceError("订单金额超出范围")
    paid = received_amount(order)
    if paid > due:
        raise OrderServiceError("调整后应收低于已收金额，请先核对收款")
    if due != order.amount_due_cny and order.payment_submissions.filter(status="pending").exists():
        raise OrderServiceError("请先核实已有的付款凭证，再调整人肉费")
    order.transport_payer = payer
    order.customer_transport_fee_cny = fee
    order.amount_due_cny = due
    fields = ["transport_payer", "customer_transport_fee_cny", "amount_due_cny"]
    if order.fulfillment_status == "confirmed":
        set_receipt_status(order, paid)
        fields.extend(["payment_status", "status"])
    order.save(update_fields=fields)


@transaction.atomic
def change_sales_charge(*, order_id, revision, charge, day, operator, context):
    """只改整单客户收费，不动商品、库存或公司付款。"""
    if type(revision) is int:
        _acquire_sqlite_writer_gate()
        _require_operator(operator)
        order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
        if (order.fulfillment_status != "draft" or order.locked or order.payment_status != "unpaid"
                or sales_order_revision(order) != revision):
            raise OrderServiceError("草稿已更新，请刷新后核对")
    else:
        order = _lock(order_id, operator, revision, day)
        if order.payment_status == "refund_pending":
            raise OrderServiceError("请先登记待退差额")
    items = _rows(order)
    if hasattr(order, "sales_shipment") or any(_shipped(item) for item in items.values()):
        raise OrderServiceError("首次出库后，整单人肉费已锁定")
    before = {"payer": order.transport_payer, "fee": str(order.customer_transport_fee_cny)}
    previous_due = order.amount_due_cny
    _apply_charge(order, charge, already_dispatched=order.events.filter(command_name="dispatch_sales_items").exists())
    if before["payer"] == order.transport_payer and previous_due == order.amount_due_cny:
        raise OrderServiceError("客户人肉费没有变化")
    _event(order, operator, context, day, charge_before=before, payer=order.transport_payer,
           order_fee=str(order.customer_transport_fee_cny), fulfillment_status=order.fulfillment_status,
           old_amount_due_cny=str(previous_due), new_amount_due_cny=str(order.amount_due_cny))
    return order


@transaction.atomic
def dispatch(*, order_id, revision, rows, day, operator, context, expense=None, charge=None):
    order = _lock(order_id, operator, revision, day)
    if order.payment_status == 'refund_pending':
        raise OrderServiceError("请先登记待退差额")
    items = _rows(order)
    selected = _selection(rows, items)
    complete = all(_shipped(i) + selected.get(i.pk, 0) == i.quantity for i in items.values())
    history = list(order.events.filter(command_name="dispatch_sales_items").order_by("id"))
    before = {"payer": order.transport_payer, "fee": str(order.customer_transport_fee_cny)}
    if charge is not None:
        _apply_charge(order, charge, already_dispatched=bool(history))
    single = complete and not history
    if single:
        order = ship_sales_order(order_id=order_id, business_date=day, operator=operator,
            expected_revision=revision, idempotency_key=context.idempotency_key, agent_context=context)
        goods, fee = order.goods_amount_cny, order.customer_transport_fee_cny
        ledger_id = order.sales_shipment.ledger_transaction_id
        costs = dict(order.items.values_list("pk", "cost"))
    else:
        if hasattr(order, "sales_shipment") or (not history and any(_shipped(i) for i in items.values())):
            raise OrderServiceError("订单出库记录不完整")
        previous_goods = sum((Decimal(e.metadata["goods"]) for e in history), Decimal(0))
        previous_fee = sum((Decimal(e.metadata["fee"]) for e in history), Decimal(0))
        goods = sum(items[pk].unit_price * (qty // _size(items[pk])) for pk, qty in selected.items())
        remaining = order.goods_amount_cny - previous_goods
        fee = order.customer_transport_fee_cny - previous_fee
        if goods > remaining or fee < 0 or (complete and goods != remaining):
            raise OrderServiceError("分批金额与订单不符")
        if not complete:
            # 同一合同按总商品额分摊。余货变更后，仅重新分摊未确认部分。
            adjustment = order.events.filter(command_name="adjust_sales_remainder").order_by("-pk").first()
            base_fee, base_goods = order.customer_transport_fee_cny, order.goods_amount_cny
            if adjustment:
                prior = [e for e in history if e.pk < adjustment.pk]
                base_goods -= sum(Decimal(e.metadata["goods"]) for e in prior)
                base_fee -= sum(Decimal(e.metadata["fee"]) for e in prior)
            share = (base_fee * goods / base_goods).quantize(CENT, rounding=ROUND_HALF_UP) if base_goods else Decimal(0)
            fee = min(fee, share)
        reserve_preorders_for_shipment(order=order, items=[items[pk] for pk in selected],
            business_date=day, operator=operator, context=context)
        try:
            result = inventory.ship_order(order=order, operator=operator, context=context, quantities=selected)
        except inventory.InventoryError as error:
            raise OrderServiceError(str(error), details=error.details) from error
        costs = result.item_costs
        for pk, cost in costs.items():
            item = items[pk]
            count = _shipped(item) + selected[pk]
            item.cost = cost + sum(a.fulfilled_cost_cny for a in item.allocations.all() if a.status == "fulfilled")
            item.unit_cost = (item.cost / count).quantize(CENT)
            item.profit = item.unit_price * (count // _size(item)) - item.cost
            item.save(update_fields=["cost", "unit_cost", "profit"])
        previous = previous_goods + previous_fee
        ledger_id = _post_income(order, day, operator, context, previous, goods, fee, result.total_cost_cny).pk
        _save_totals(order, previous + goods + fee, order.fifo_cost_cny + result.total_cost_cny, complete)
    batch = _event(order, operator, context, day, goods=str(goods), fee=str(fee), ledger_id=ledger_id,
        charge_before=before, payer=order.transport_payer, order_fee=str(order.customer_transport_fee_cny),
        single=single, lines=[{**_line_product(items[pk]),
            "specification": sales_item_spec(items[pk]), "id": pk,
            "quantity": qty // _size(items[pk]),
            "unit_price": str(items[pk].unit_price), "cost": str(costs[pk])} for pk, qty in selected.items()])
    if not single:
        # 整单一次出库已由 ship_sales_order 通知。分批出库含末批都在这里登记。
        from internal_notifications.business import schedule_dispatch_notification
        schedule_dispatch_notification(batch)
    if expense:
        return pay_cost(order_id=order_id, batch_id=batch.pk, day=day, operator=operator,
            context=replace(context, command_name="pay_dispatch_cost",
                            idempotency_key=context.idempotency_key + ":cost"), **expense)
    return order


@transaction.atomic
def pay_cost(*, order_id, batch_id, day, operator, context, amount, account):
    _acquire_sqlite_writer_gate()
    _require_operator(operator)
    require_day1_completed()
    order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
    if type(batch_id) is not int or not 0 < batch_id <= 2**63 - 1:
        raise OrderServiceError("请选择出库批次")
    batch = order.events.filter(command_name="dispatch_sales_items", pk=batch_id).first()
    if not batch or order.events.filter(command_name="pay_dispatch_cost", metadata__batch_id=batch_id).exists():
        raise OrderServiceError("批次不存在或已登记人肉成本")
    if day.isoformat() < batch.metadata["business_date"]:
        raise OrderServiceError("成本日期不能早于出库日期")
    if batch.metadata["single"]:
        fact = record_sales_transport_cost(order_id=order_id, actual_cost_cny=amount, fund_account=account,
            business_date=day, operator=operator, idempotency_key=context.idempotency_key)
        ledger_id = fact.ledger_transaction_id
        order.refresh_from_db()
    else:
        ledger_id = _post_payment(order, day, operator, context, account, amount, refund=False)
        order.actual_transport_cost_cny += amount
        order.contribution_profit_cny = order.total_profit - order.actual_transport_cost_cny
        order.save(update_fields=["actual_transport_cost_cny", "contribution_profit_cny"])
    _event(order, operator, context, day, batch_id=batch_id, ledger_id=ledger_id,
           amount=str(amount), account_id=account.pk)
    return order


def _post_payment(order, day, operator, context, account, amount, *, refund):
    _require_new_ledger(context)
    account = FundAccount.objects.select_for_update().get(pk=account.pk)
    if not account.is_active or account.currency != "CNY" or amount <= 0:
        raise OrderServiceError("请填写正金额并选择有效人民币账户")
    category = Category.CUSTOMER_PREPAYMENTS if refund else Category.TRANSPORT_EXPENSE
    return _post_transaction_once(
        transaction_type=Kind.SALES_REFUND if refund else Kind.SALES_TRANSPORT_COST,
        business_date=day, operator=operator, idempotency_key=context.idempotency_key,
        source_type="sales_order", source_id=str(order.pk), _writer_gate=False,
        description=f"销售单 {order.order_number}" + (" 退差额" if refund else " 分批人肉成本"),
        postings=[_cny_posting(category, amount),
                  PostingInput(account=account, currency="CNY", amount=-amount, cny_amount=-amount)]).pk


@transaction.atomic
def adjust_remainder(*, order_id, revision, rows, day, operator, context):
    from django.utils import timezone
    from .preorders import validate_sources, reserve_arrived_items
    from .sales_items import _new_quantity
    order = _lock(order_id, operator, revision, day)
    history = list(order.events.filter(command_name="dispatch_sales_items", metadata__single=False))
    if not history or order.payment_status == "refund_pending":
        raise OrderServiceError("请核对出库批次和待退款项")
    items = _rows(order)
    pending = {pk: (i.quantity - _shipped(i)) // _size(i) for pk, i in items.items() if _shipped(i) < i.quantity}
    if not isinstance(rows, list) or len(rows) != len(pending):
        raise OrderServiceError("请核对全部余货")
    requested = {}
    for row in rows:
        if (not isinstance(row, dict) or row.keys() != {"id", "quantity"}
                or type(row["id"]) is not int or row["id"] not in pending or row["id"] in requested
                or type(row["quantity"]) is not int or not 0 <= row["quantity"] <= 99999):
            raise OrderServiceError("只能调整尚未出库的数量")
        requested[row["id"]] = row["quantity"]
    changed = [pk for pk in requested if requested[pk] != pending[pk]]
    if not changed:
        raise OrderServiceError("余货没有变化")
    if order.payment_submissions.filter(status="pending").exists():
        raise OrderServiceError("请先处理待核实的付款凭证")
    added = [_new_quantity(items[pk], requested[pk], previous_units=pending[pk])
             for pk in changed if requested[pk]]
    previous_due = order.amount_due_cny
    try:
        inventory.release_order(order=order, item_ids=changed, operator=operator, context=context, note="调整余货")
        for pk in changed:
            item = items[pk]
            shipped = _shipped(item)
            if shipped:
                # 已发部分保留原行和分配。新的余货另建一行，避免改变历史出库的关联。
                item.quantity = shipped
                item.sale_quantity = shipped // _size(item)
                item.revenue = item.sale_quantity * item.unit_price
                item.save(update_fields=["quantity", "sale_quantity", "revenue"])
            else:
                item.archived_at = timezone.now()
                item.save(update_fields=["archived_at"])
        final = list(order.items.all()) + added
        validate_sources(final, confirming=True, allow_received=True, sales_order_id=order.pk)
        for item in added:
            item.sales_order = order
            item.save()
            if item.fulfillment_type == "in_stock":
                inventory.reserve_order_item(order=order, item=item, operator=operator, context=context)
        reserve_arrived_items(order=order, items=added, business_date=day, operator=operator,
            context=replace(context, command_name="reserve_sales_preorder"))
    except inventory.InventoryError as exc:
        raise OrderServiceError(str(exc), details=exc.details) from exc
    order.goods_amount_cny = order.total_revenue = sum(i.revenue for i in final)
    order.amount_due_cny = order.goods_amount_cny + order.customer_transport_fee_cny
    if order.amount_due_cny > MAX_SALES_AMOUNT:
        raise OrderServiceError("订单金额超出范围")
    paid = received_amount(order)
    set_receipt_status(order, paid)
    if paid > order.amount_due_cny:
        order.payment_status = "refund_pending"
        order.status = "paid"
    order.save(update_fields=["goods_amount_cny", "total_revenue", "amount_due_cny", "payment_status", "status"])
    fee = Decimal("0.00")
    ledger_id = None
    complete = not any(requested.values())
    if complete:
        fee = order.customer_transport_fee_cny - sum(Decimal(e.metadata["fee"]) for e in history)
        if fee > 0:
            ledger_id = _post_income(order, day, operator, context, order.amount_due_cny - fee, 0, fee, 0).pk
        _save_totals(order, order.amount_due_cny, order.fifo_cost_cny, True)
    summary = "、".join(f"{_line_product(items[pk])['name']} 余量 {pending[pk]} → {requested[pk]}"
                       for pk in changed)
    if complete:
        summary += f"，余货已取消，确认剩余人肉费 ¥{fee:.2f}"
    _event(order, operator, context, day, summary=summary, fee=str(fee), ledger_id=ledger_id,
           before=str(previous_due), after=str(order.amount_due_cny), items=rows)
    return order


@transaction.atomic
def refund_difference(*, order_id, revision, account, day, operator, context):
    _acquire_sqlite_writer_gate()
    _require_operator(operator)
    require_day1_completed()
    order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
    last = order.events.filter(command_name="adjust_sales_remainder").order_by("-id").first()
    if (not last or day.isoformat() < last.metadata["business_date"] or order.payment_status != "refund_pending"
            or order.fulfillment_status not in ("confirmed", "shipped") or sales_price_revision(order) != revision):
        raise OrderServiceError("请核对待退金额和退款日期")
    amount = received_amount(order) - order.amount_due_cny
    ledger_id = _post_payment(order, day, operator, context, account, amount, refund=True)
    set_receipt_status(order, order.amount_due_cny)
    order.save(update_fields=["payment_status", "status"])
    _event(order, operator, context, day, summary=f"已退差额 ¥{amount:.2f} · {account.name}",
           amount=str(amount), account_id=account.pk, ledger_id=ledger_id)
    return order
