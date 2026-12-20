"""Read-only order views. Aggregate open units from allocations, never from free stock."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import F, Q, Sum

from accounting.business_time import moscow_business_date
from cigars.display_names import branded_name
from cigars.models import PurchaseOrder, SalesOrder, SalesOrderItem
from cigars.receipt_totals import received_amount
from cigars.services import sales_item_prefetches
from .ui import Screen, blocks, money, paginate, sales_url

READY = '🟢 可备货'
ARRIVAL = '🟡 待到货'
RESERVE = '🟠 待预留'
REFUND = '🔴 待退差额'


def customer(order):
    return order.customer_name or (order.customer.name if order.customer_id else '散客')


def fulfillment(order):
    if order.fulfillment_status == 'confirmed':
        items = getattr(order, '_prefetched_objects_cache', {}).get('items')
        if items is None:
            partial = order.items.filter(allocations__status='fulfilled').exists()
        else:
            partial = any(a.status == 'fulfilled' for i in items for a in i.allocations.all())
        return '部分出库' if partial else '待出库'
    return order.get_fulfillment_status_display()


def payment(order, paid=None):
    if paid is None:
        paid = received_amount(order)
    if order.payment_status == 'refunded':
        return f'已退款 {money(order.sales_refund.amount_cny)}' if hasattr(order, 'sales_refund') else '已退款'
    if order.payment_status == 'refund_pending':
        if order.fulfillment_status in ('cancelled', 'returned'):
            return f'待退款 {money(paid)}'
        return f'待退差额 {money(paid - order.amount_due_cny)}'
    if order.fulfillment_status in ('cancelled', 'returned') or order.no_payment_required:
        return '无需收款'
    due = order.amount_due_cny - paid
    return f'待收 {money(due)}' if due > 0 else '已收清'


@dataclass(frozen=True)
class Line:
    sku: tuple
    name: str
    unit: str
    quantity: int
    shipped: int
    reserved: int
    state: str

    @property
    def left(self):
        return self.quantity - self.shipped


def item_line(order, item):
    allocations = list(item.allocations.all())
    shipped = sum(a.quantity for a in allocations if a.status in ('fulfilled', 'returned'))
    reserved = sum(a.quantity for a in allocations if a.status == 'reserved')
    size = item.box_size if item.sale_unit == 'box' else None
    unit = '盒' if size else '支'
    cigar = item.cigar
    name = branded_name(cigar.name or cigar.english_name, cigar.brand)
    name += f' · {size}支装' if size else ' · 散支'
    source = item.source_purchase_order
    if item.fulfillment_type == 'preorder' and source and (
        source.status != PurchaseOrder.Status.RECEIVED or source.deleted_at
    ):
        state = ARRIVAL
    elif reserved == item.quantity - shipped:
        state = READY
    else:
        state = RESERVE
    if order.payment_status == 'refund_pending':
        state = REFUND
    factor = size or 1
    return Line((item.cigar_id, size), name, unit, item.quantity // factor, shipped // factor, reserved // factor, state)


def orders():
    return SalesOrder.objects.filter(deleted_at__isnull=True).select_related('customer').prefetch_related(
        *sales_item_prefetches(), 'sales_receipts__fund_account',
    )


def open_orders():
    for order in orders().filter(fulfillment_status='confirmed').order_by('confirmed_at', 'id'):
        lines = [item_line(order, item) for item in order.items.all()]
        if remaining := [line for line in lines if line.left > 0]:
            yield order, remaining


def pending_count():
    return SalesOrderItem.objects.filter(
        sales_order__deleted_at__isnull=True, sales_order__fulfillment_status='confirmed',
    ).annotate(sent=Sum('allocations__quantity', filter=Q(allocations__status__in=('fulfilled', 'returned')),
                       default=0)).filter(quantity__gt=F('sent')).values('sales_order_id').distinct().count()


def _quantities(counter):
    return ' + '.join(f'{counter[u]}{u}' for u in ('盒', '支') if counter[u]) or '0'


def _remaining(line):
    return f'{line.state}  {line.name} × {line.left}{line.unit} · 已预留 {line.reserved}{line.unit}'


def _order_rows(entries):
    today = moscow_business_date()
    for order, lines in entries:
        day = moscow_business_date(order.confirmed_at) if order.confirmed_at else None
        age = f'{day:%m/%d} 确认 · 已等{max(0, (today-day).days)}天' if day else '确认日期待核对'
        header = f'{order.order_number} · {customer(order)}\n{age} · {fulfillment(order)} · {payment(order)}'
        for block in blocks(header, [_remaining(i) for i in lines]):
            yield block, (order.order_number, order.pk)


def _group_rows(entries, key):
    allocated = defaultdict(Counter)
    reserved = defaultdict(Counter)
    names = {}
    for order, lines in entries:
        for line in lines:
            group = (line.state, *line.sku)
            allocated[group][order.pk] += line.left
            reserved[group][order.pk] += line.reserved
            names[group] = (line.name, line.unit)
    if key:
        for order, _ in entries:
            if qty := allocated[key][order.pk]:
                unit = names[key][1]
                text = f'{order.order_number} · {customer(order)} × {qty}{unit} · 已预留 {reserved[key][order.pk]}{unit}'
                yield text, (order.order_number, order.pk)
    else:
        for group in sorted(allocated, key=lambda g: ((READY, ARRIVAL, RESERVE, REFUND).index(g[0]), names[g])):
            name, unit = names[group]
            qty = sum(allocated[group].values())
            held = sum(reserved[group].values())
            yield f'{group[0]}  {name} × {qty}{unit} · 已预留 {held}{unit}', (name, group)


@transaction.atomic
def pending(mode='orders', key=None, page=0):
    entries = list(open_orders())
    totals = defaultdict(Counter)
    title = f'🚚 待发货 · {len(entries)} 单'
    for _, lines in entries:
        for line in lines:
            totals[line.state][line.unit] += line.left
            if key == (line.state, *line.sku):
                title = f'{line.state} · {line.name}'
    if not key:
        title += ''.join(f'\n{s}  {_quantities(totals[s])}' for s in (READY, ARRIVAL, RESERVE, REFUND) if totals[s])
    route = ('pending', mode, key)
    by_order = mode == 'orders'
    rows = _order_rows(entries) if by_order else _group_rows(entries, key)
    rows, page, count = paginate(rows, page, 5 if by_order or key else 8)
    body = '\n\n'.join(f'{n}. {row[0]}' for n, row in enumerate(rows, 1)) or '当前暂无待发货明细'
    screen = Screen(title + '\n\n' + body, private=True)
    screen.row(('📋 按订单', ('pending',)), ('📦 按商品汇总', ('pending', 'sku')))
    for n, (_, (label, target)) in enumerate(rows, 1):
        action = ('order', target, (*route, page)) if by_order or key else ('pending', 'sku', target)
        screen.row((f'{n}. {label[:42]}', action))
    screen.pages(page, count, route)
    return screen.row(('🔄 刷新', (*route, page)), ('✕ 关闭', ('close',)))


def _history(order, lines):
    batches = [e for e in order.item_events if e.command_name == 'dispatch_sales_items']
    for idx, event in enumerate(batches, 1):
        data = event.metadata
        header = f'第 {idx} 批 · {data["business_date"]} · {data.get("operator_name", "")}'
        yield from blocks(header, [
            f'{branded_name(row["name"], row["brand"])} · {row["specification"]} × {row["quantity"]}{row["unit"]}'
            for row in data['lines']
        ])
    if not batches and hasattr(order, 'sales_shipment'):
        shipment = order.sales_shipment
        yield from blocks(f'整单出库 · {shipment.business_date} · {shipment.operator.get_username()}',
                          [f'{line.name} × {line.quantity}{line.unit}' for line in lines])
    if order.fulfillment_status == 'confirmed':
        for line in lines:
            if line.left:
                yield _remaining(line)


def _receipts(order):
    for r in sorted(order.sales_receipts.all(), key=lambda x: (x.business_date, x.pk)):
        status = '（已撤回）' if r.reversed_at else ''
        yield f'{r.business_date}  +{money(r.amount_cny)} · {r.fund_account.name}{status}'
    for event in order.item_events:
        if event.command_name == 'refund_sales_difference':
            yield f'{event.metadata["business_date"]}  已退差额 {money(event.metadata["amount"])}'
    if hasattr(order, 'sales_refund'):
        yield f'{order.sales_refund.business_date}  已退款 {money(order.sales_refund.amount_cny)}'


@transaction.atomic
def detail(pk, back=None, tab='summary', page=0):
    order = orders().filter(pk=pk).first()
    if not order:
        return Screen('订单不存在或已删除。', private=True).row(('✕ 关闭', ('close',)))
    items = list(order.items.all())
    lines = [item_line(order, item) for item in items]
    title = f'📋 {order.order_number} · {customer(order)}\n{fulfillment(order)} · {payment(order)}'
    base = ('order', pk, back)
    if tab == 'summary':
        total = Counter()
        sent = Counter()
        for line in lines:
            total[line.unit] += line.quantity
            sent[line.unit] += line.shipped
        body = (f'商品金额  {money(order.goods_amount_cny)}\n客户运费  {money(order.customer_transport_fee_cny)}'
                f'\n订单总额  {money(order.amount_due_cny)}\n累计实收（扣差额退款）  {money(received_amount(order))}'
                f'\n商品  {_quantities(total)} · 已出 {_quantities(sent)}')
        if order.fulfillment_status == 'confirmed':
            body += f' · 待出 {_quantities(total - sent)}'
        screen = Screen(title + '\n\n' + body, private=True)
    else:
        if tab == 'goods':
            rows = []
            for line, item in zip(lines, items):
                progress = f'已出 {line.shipped}{line.unit}'
                if order.fulfillment_status == 'confirmed' and line.left:
                    progress += f' · {line.state} {line.left}{line.unit} · 已预留 {line.reserved}{line.unit}'
                rows.append(f'{line.name} × {line.quantity}{line.unit}\n{money(item.unit_price)}/{line.unit} · 小计 {money(item.revenue)} · {progress}')
        elif tab == 'history':
            rows = _history(order, lines)
        else:
            rows = _receipts(order)
        rows, page, count = paginate(((row, None) for row in rows), page)
        body = '\n\n'.join(text for text, _ in rows) or '暂无记录'
        screen = Screen(title + '\n\n' + body, private=True).pages(page, count, (*base, tab))
        screen.row(('◀ 返回概览', base))
    screen.row(('🛒 商品明细', (*base, 'goods')), ('🚚 出库记录', (*base, 'history')))
    screen.row(('💰 收款记录', (*base, 'payments')), ('🔄 刷新', (*base, tab, page)))
    if back:
        screen.row(('◀ 返回待发货', back))
    if url := sales_url(pk):
        screen.row(('🌐 打开后台', url))
    return screen.row(('✕ 关闭', ('close',)))
