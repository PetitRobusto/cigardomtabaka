"""Format and schedule Telegram notifications for committed business facts."""
from __future__ import annotations

import html
import logging
from collections import Counter
from decimal import Decimal

from django.conf import settings
from django.db import transaction

from accounting.business_time import moscow_business_date
from cigars.display_names import branded_name
from cigars.receipt_totals import received_amount
from .assistant.orders import customer, fulfillment, item_line, order_time, payment, quantities
from .assistant.ui import notification_buttons
from .transport import dispatch, send_evidence_image, send_text


logger = logging.getLogger(__name__)


def _value(value, *, max_chars: int | None = None) -> str:
    raw = str(value or "")
    if max_chars is not None and len(raw) > max_chars:
        raw = raw[:max_chars - 1] + "…"
    return html.escape(raw, quote=True)


def _money(value) -> str:
    try:
        return f"¥{Decimal(value):,.2f}"
    except Exception:
        return "¥0.00"


def _operator_name(operator) -> str:
    try:
        return operator.get_full_name().strip() or str(operator)
    except Exception:
        return "未知"


def _item_lines(items) -> list[str]:
    lines = []
    values = list(items)
    for item in values[:20]:
        cigar = getattr(item, "cigar", None)
        name = getattr(cigar, "name", "") or getattr(cigar, "english_name", "") or f"商品#{item.cigar_id}"
        name = branded_name(name, getattr(cigar, "brand", ""))
        if item.sale_unit == "box" and item.sale_quantity and item.box_size:
            amount = f"{item.sale_quantity}盒（{item.box_size}支/盒）"
        else:
            amount = f"{item.quantity}支"
        lines.append(f"• <b>{_value(name)}</b> × {_value(amount)}")
    if len(values) > 20:
        lines.append(f"• 另有 {len(values) - 20} 项")
    return lines


def _order_snapshot(order, operator, *, items=None, account_name="", amount=None, reason="", business_date=None):
    paid = received_amount(order)
    return {
        "order_number": order.order_number,
        "created": order_time(order),
        "customer_name": customer(order),
        "items": tuple(_item_lines(items or ())),
        "amount_due": order.amount_due_cny,
        "progress": f"{fulfillment(order)} · {payment(order, paid)}",
        "paid": paid,
        "operator": _operator_name(operator),
        "account_name": account_name,
        "amount": amount,
        "reason": str(reason or "").strip(),
        "day": business_date or moscow_business_date(),
    }


def _render_order(kind: str, snapshot: dict) -> str:
    titles = {
        "waiting_shipment": "📦 <b>待出库提醒</b>",
        "shipped": "🚚 <b>出库成功</b>",
        "received": "💰 <b>收款成功</b>",
        "cancelled": "🛑 <b>订单已取消 · 停止发货</b>",
    }
    lines = [
        f"{titles[kind]} · <code>{_value(snapshot['order_number'])}</code>",
        f"下单 {snapshot['created']}（莫斯科）",
        f"{_value(snapshot['customer_name'], max_chars=100)} · {_value(snapshot['progress'])}",
    ]
    details = ""
    if kind == "received":
        lines.append(f"本次实收 <b>{_money(snapshot['amount'])}</b> · 入账账户 {_value(snapshot['account_name'], max_chars=100)}")
        lines.append(f"累计实收 {_money(snapshot['paid'])} / 应收 {_money(snapshot['amount_due'])}")
    elif kind == "cancelled":
        lines.append("已释放预留" + (f" · 取消原因 {_value(snapshot['reason'], max_chars=160)}" if snapshot['reason'] else ""))
    else:
        lines.append(f"应收 <b>{_money(snapshot['amount_due'])}</b> · 累计实收 {_money(snapshot['paid'])}")
        if snapshot["items"]:
            details = "\n".join(["<b>商品明细</b>", *snapshot["items"]])
    header = "\n".join(lines)
    footer = f"{snapshot['day']} · 经办 {_value(snapshot['operator'], max_chars=100)}"
    message = "\n\n".join(section for section in (header, details, footer) if section)
    if len(message) <= 4000:
        return message
    return "\n\n".join([header, "商品明细较长，请在网站查看", footer])


def _after_commit(job, chat_id: str) -> None:
    transaction.on_commit(lambda: dispatch(job, chat_id=chat_id), robust=True)


def _schedule_message(order, message, *, waiting_shipment=False):
    chat_id = str(getattr(settings, "TELEGRAM_BUSINESS_CHAT_ID", "") or "")
    buttons = notification_buttons(order.pk, chat_id, waiting_shipment=waiting_shipment)
    _after_commit(lambda: send_text(chat_id, message, reply_markup=buttons), chat_id)


def dispatch_message(batch):
    """Use the event for this shipment and fresh allocations for the remaining units."""
    order = batch.sales_order
    sent, remaining = Counter(), Counter()
    details = []
    for row in batch.metadata["lines"]:
        sent[row["unit"]] += row["quantity"]
        name = branded_name(row["name"], row["brand"])
        details.append(f'• <b>{_value(name)}</b> · {_value(row["specification"])} × {row["quantity"]}{_value(row["unit"])}')
    if order.fulfillment_status == "confirmed":
        for item in order.items.select_related("cigar", "source_purchase_order").prefetch_related("allocations"):
            line = item_line(order, item)
            if line.left > 0:
                remaining[line.unit] += line.left
    title = "部分发货" if remaining else "全部发完"
    progress = f"<b>本次发出 {quantities(sent)}</b>"
    if remaining:
        progress += f" · 剩余待发 {quantities(remaining)}"
    header = "\n".join([
        f"🚚 <b>{title}</b> · <code>{_value(order.order_number)}</code>",
        f"出库 {order_time(batch)}（莫斯科）",
        f"{_value(customer(order), max_chars=100)} · {_value(payment(order))}",
        progress,
    ])
    footer = f'业务日 {_value(batch.metadata["business_date"])} · 经办 {_value(batch.operator.display_name, max_chars=100)}'
    message = "\n".join([header, *details, footer])
    if len(message) > 4000:
        return "\n".join([header, "商品明细较长，请点「查看订单」查看出库记录", footer])
    return message


def schedule_dispatch_notification(batch):
    try:
        _schedule_message(batch.sales_order, dispatch_message(batch))
    except Exception as exc:
        logger.error("Could not schedule dispatch notification (%s)", type(exc).__name__)


def schedule_order_notification(kind: str, order, operator, *, items=None, account_name="", amount=None, reason="", business_date=None) -> None:
    """Capture ORM data now and send only after the surrounding commit."""
    try:
        if items is None and kind in ("waiting_shipment", "shipped"):
            items = list(order.items.select_related("cigar").order_by("id"))
        snapshot = _order_snapshot(
            order, operator, items=items, account_name=account_name,
            amount=amount, reason=reason, business_date=business_date,
        )
        message = _render_order(kind, snapshot)
        _schedule_message(order, message, waiting_shipment=kind == "waiting_shipment")
    except Exception as exc:
        logger.error("Could not schedule %s notification (%s)", kind, type(exc).__name__)


def schedule_payment_submission_notification(submission, order, attachment_paths) -> None:
    try:
        chat_id = str(getattr(settings, "TELEGRAM_BUSINESS_CHAT_ID", "") or "")
        paid = received_amount(order)
        paths = tuple(str(path) for path in attachment_paths)
        buttons = notification_buttons(order.pk, chat_id)
        message = "\n".join([
            f"🧾 <b>付款凭证待核实</b> · <code>{_value(order.order_number)}</code>",
            f"下单 {order_time(order)}（莫斯科）",
            f"{_value(customer(order), max_chars=100)} · {_value(fulfillment(order))} · {_value(payment(order, paid))}",
            f"累计实收 {_money(paid)} / 应收 {_money(order.amount_due_cny)}",
            f"本次凭证 {len(paths)} 张 · 尚未计入收款",
        ])

        def send() -> None:
            send_text(chat_id, message, reply_markup=buttons)
            for path in paths:
                send_evidence_image(chat_id, path)

        _after_commit(send, chat_id)
    except Exception as exc:
        logger.error("Could not schedule payment submission notification (%s)", type(exc).__name__)
