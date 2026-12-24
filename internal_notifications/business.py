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
from .assistant.ui import DIVIDER, notification_buttons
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


def _item_lines(items):
    for item in items:
        if getattr(item, 'accessory_id', None):
            yield item.accessory.name, item.accessory.article or item.accessory.sku, item.quantity, item.accessory.unit
            continue
        cigar = getattr(item, "cigar", None)
        name = getattr(cigar, "name", "") or getattr(cigar, "english_name", "") or f"商品#{item.cigar_id}"
        name = branded_name(name, getattr(cigar, "brand", ""))
        if item.sale_unit == "box" and item.sale_quantity and item.box_size:
            yield name, f"{item.box_size}支装", item.sale_quantity, "盒"
        else:
            yield name, "散支", item.quantity, "支"


def _shipment(title, customer_name, action, items, footer):
    totals = Counter()
    for _, _, quantity, unit in items:
        totals[unit] += quantity
    header = f"{title} · <b>{_value(customer_name, max_chars=100)}</b>"
    if items:
        header += f"\n<b>{action} {quantities(totals)}</b>"
    message = header
    footer = f"\n{DIVIDER}\n\n{footer}"
    for n, (name, spec, quantity, unit) in enumerate(items, 1):
        row = f"\n\n<b>{n}. {_value(name)} × {quantity}{_value(unit)}</b>\n{_value(spec)}"
        if n > 20 or len(message + row + footer) > 3900:
            message += f"\n\n另有 {len(items) - n + 1} 项，商品明细较长，请在网站查看"
            break
        message += row
    return message + footer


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
    reference = f"<code>{_value(snapshot['order_number'])}</code> · 下单 {snapshot['created']}（莫斯科）"
    footer = f"业务日 {snapshot['day']} · 经办 {_value(snapshot['operator'], max_chars=100)}"
    if kind in ('waiting_shipment', 'shipped'):
        action = '待发' if kind == 'waiting_shipment' else '本次发出'
        return _shipment(titles[kind], snapshot['customer_name'], action, snapshot['items'], '\n'.join([
            _value(snapshot['progress']),
            f"应收 {_money(snapshot['amount_due'])} · 累计实收 {_money(snapshot['paid'])}",
            '', reference, footer,
        ]))
    lines = [f"{titles[kind]} · {_value(snapshot['customer_name'], max_chars=100)}", ""]
    if kind == "received":
        lines.append(f"本次实收 <b>{_money(snapshot['amount'])}</b> · 入账账户 {_value(snapshot['account_name'], max_chars=100)}")
        lines.append(f"累计实收 {_money(snapshot['paid'])} / 应收 {_money(snapshot['amount_due'])}")
    elif kind == "cancelled":
        lines.append("已释放预留" + (f" · 取消原因 {_value(snapshot['reason'], max_chars=160)}" if snapshot['reason'] else ""))
    return '\n'.join([*lines, _value(snapshot['progress']), DIVIDER, '', reference, footer])


def _after_commit(job, chat_id: str) -> None:
    transaction.on_commit(lambda: dispatch(job, chat_id=chat_id), robust=True)


def _schedule_message(order, message, *, waiting_shipment=False):
    chat_id = str(getattr(settings, "TELEGRAM_BUSINESS_CHAT_ID", "") or "")
    buttons = notification_buttons(order.pk, chat_id, waiting_shipment=waiting_shipment)
    _after_commit(lambda: send_text(chat_id, message, reply_markup=buttons), chat_id)


def dispatch_message(batch):
    """Use the event for this shipment and fresh allocations for the remaining units."""
    order = batch.sales_order
    remaining = Counter()
    details = []
    for row in batch.metadata["lines"]:
        name = branded_name(row["name"], row["brand"])
        # sales_item_spec ends with packaging. Keep the full dimensions in shipment history.
        spec = row["specification"]
        package = spec.rsplit(" · ", 1)[-1]
        if package == "散支" or package.endswith(" 支/盒"):
            spec = package.replace(" 支/盒", "支装")
        details.append((name, spec, row["quantity"], row["unit"]))
    if order.fulfillment_status == "confirmed":
        for item in order.items.select_related("cigar", "source_purchase_order").prefetch_related("allocations"):
            line = item_line(order, item)
            if line.left > 0:
                remaining[line.unit] += line.left
    title = "部分发货" if remaining else "全部发完"
    footer = []
    if remaining:
        footer.append(f"<b>剩余待发 {quantities(remaining)}</b>")
    footer.extend([
        _value(payment(order)), "",
        f"<code>{_value(order.order_number)}</code> · 出库 {order_time(batch)}（莫斯科）",
        f'业务日 {_value(batch.metadata["business_date"])} · 经办 {_value(batch.operator.display_name, max_chars=100)}',
    ])
    return _shipment(f"🚚 <b>{title}</b>", customer(order), "本次发出", details, "\n".join(footer))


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
