"""Read-only order views. Aggregate open units from allocations, never from free stock."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Sum

from accounting.business_time import MOSCOW_TIME_ZONE
from cigars.display_names import branded_name
from cigars.models import PurchaseOrder, SalesOrder, SalesOrderItem
from cigars.receipt_totals import received_amount
from cigars.services import sales_item_prefetches
from .ui import CopyText, Screen, blocks, money, paginate, sales_url

ARRIVAL = '🟡 待到货'
RESERVE = '🟠 待预留'
REFUND = '🔴 待退差额'


def order_time(order, *, short=False, confirmed=False):
    value = order.confirmed_at if confirmed else getattr(order, 'created_at', None)
    if not value:
        return '—'
    return value.astimezone(MOSCOW_TIME_ZONE).strftime('%m/%d %H:%M' if short else '%Y-%m-%d %H:%M')


def customer(order):
    return order.customer_name or (order.customer.name if order.customer_id else '散客')


def _has_shipped(order):
    items = getattr(order, '_prefetched_objects_cache', {}).get('items')
    if items is None:
        return order.items.filter(allocations__status='fulfilled').exists()
    return any(a.status == 'fulfilled' for i in items for a in i.allocations.all())


def fulfillment(order):
    if order.fulfillment_status == 'confirmed':
        return '部分发货' if _has_shipped(order) else '待发货'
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
        state = ''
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


def recent(page=0):
    # Only prefetch fulfillment and payment data for the visible page.
    query = orders().order_by('-created_at', '-pk')
    count = max(1, (query.count() + 4) // 5)
    page = min(page, count - 1)
    screen = Screen('📋 查看订单 · 莫斯科时间', private=True)
    screen.row(('🔎 按单号查询', ('ask', 'order')))
    rows = []
    for order in query[page * 5:page * 5 + 5]:
        rows.append((str(order.pk), order_time(order, short=True), fulfillment(order)))
        label = f'{order.order_number} · {customer(order)[:15]} · {payment(order)}'
        screen.row((label, ('order', order.pk, ('recent', page))))
    if rows:
        screen.table(('单号', '下单时间', '状态'), rows)
    else:
        screen.text += '\n暂无订单'
    screen.pages(page, count, ('recent',))
    return screen.row(('🔄 刷新', ('recent', 0)), ('◀ 主菜单', ('menu',)))


def open_orders():
    for order in orders().filter(fulfillment_status='confirmed').order_by('-confirmed_at', '-id'):
        lines = [item_line(order, item) for item in order.items.all()]
        if remaining := _outstanding(order, lines):
            yield order, remaining


def _outstanding(order, lines):
    if order.fulfillment_status != 'confirmed':
        return []
    return [line for line in lines if line.left > 0]


def _pending_target(pk, back):
    return ('order', pk, back, 'remaining')


def pending_counts():
    open_items = SalesOrderItem.objects.filter(
        sales_order__deleted_at__isnull=True, sales_order__fulfillment_status='confirmed',
    ).annotate(sent=Sum('allocations__quantity', filter=Q(allocations__status__in=('fulfilled', 'returned')),
                       default=0)).filter(quantity__gt=F('sent'))
    # A completed line can be the only evidence of a partial shipment.
    shipped = SalesOrderItem.objects.filter(sales_order_id=OuterRef('pk'), allocations__status='fulfilled')
    counts = SalesOrder.objects.filter(pk__in=open_items.values('sales_order_id')).aggregate(
        total=Count('pk'), partial=Count('pk', filter=Exists(shipped)),
    )
    return counts['total'] - counts['partial'], counts['partial']


def quantities(counter):
    return ' + '.join(f'{counter[u]}{u}' for u in ('盒', '支') if counter[u]) or '0'


def _remaining(line):
    suffix = f' · {line.state}' if line.state else ''
    return f'{line.name} · 未发 {line.left}{line.unit} · 已预留 {line.reserved}{line.unit}{suffix}'


def _order_table(screen, entries, page, route):
    count = max(1, (len(entries) + 4) // 5)
    page = min(page, count - 1)
    rows = []
    exceptions = []
    for order, lines in entries[page * 5:page * 5 + 5]:
        left = Counter()
        for line in lines:
            left[line.unit] += line.left
        rows.append((str(order.pk), order_time(order, short=True, confirmed=True), quantities(left)))
        issues = list(dict.fromkeys(payment(order) if line.state == REFUND else line.state
                                    for line in lines if line.state))
        if issues:
            exceptions.append(f'#{order.pk}  ' + ' · '.join(issues))
        status = '部分发货' if _has_shipped(order) else '未发货'
        label = f'{order.order_number} · {status} · {customer(order)[:15]} · {payment(order)}'
        screen.row((label, _pending_target(order.pk, (*route, page))))
    if rows:
        screen.text += '\n最新确认在前 · 莫斯科时间'
        screen.table(('单号', '确认时间', '未发'), rows)
        if exceptions:
            screen.text += '\n' + '\n'.join(exceptions)
    else:
        screen.text += '\n当前暂无待发货明细' if route[1] == 'orders' else '\n当前没有符合筛选条件的订单'
    return page, count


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
                text = f'{order.order_number} · 下单 {order_time(order, short=True)}（莫斯科）\n{customer(order)} × {qty}{unit} · 已预留 {reserved[key][order.pk]}{unit}'
                yield text, (order.order_number, order.pk)
    else:
        for group in sorted(allocated, key=lambda g: (('', ARRIVAL, RESERVE, REFUND).index(g[0]), names[g])):
            name, unit = names[group]
            qty = sum(allocated[group].values())
            held = sum(reserved[group].values())
            yield f'{name}\n未发 {qty}{unit} · 已预留 {held}{unit}  {group[0]}'.rstrip(), (name, group)


@transaction.atomic
def pending(mode='orders', key=None, page=0):
    entries = list(open_orders())
    if mode in ('unshipped', 'partial'):
        entries = [(order, lines) for order, lines in entries if _has_shipped(order) == (mode == 'partial')]
    total = Counter()
    label = {'unshipped': '未发货', 'partial': '部分发货'}.get(mode, '待发货')
    title = f'🚚 {label} · {len(entries)} 单'
    for _, lines in entries:
        for line in lines:
            if not key or key == (line.state, *line.sku):
                total[line.unit] += line.left
                if key:
                    title = f'{line.name}  {line.state}'.rstrip()
    title += f' · 未发 {quantities(total)}'
    route = ('pending', mode, key)
    screen = Screen(title, private=True)
    screen.row(('📋 全部待发货', ('pending',)), ('📦 按商品汇总', ('pending', 'sku')))
    if mode != 'sku':
        screen.row(('未发货', ('pending', 'unshipped')), ('部分发货', ('pending', 'partial')))
        page, count = _order_table(screen, entries, page, route)
    else:
        rows, page, count = paginate(_group_rows(entries, key), page, 5 if key else 8)
        screen.text += '\n\n' + ('\n\n'.join(f'{n}. {row[0]}' for n, row in enumerate(rows, 1)) or '当前暂无待发货明细')
        for n, (_, (label, target)) in enumerate(rows, 1):
            action = _pending_target(target, (*route, page)) if key else ('pending', 'sku', target)
            screen.row((f'{n}. {label[:42]}', action))
    screen.pages(page, count, route)
    return screen.row(('🔄 刷新', (*route, page)), ('◀ 主菜单', ('menu',)), ('✕ 关闭', ('close',)))


def _history(order, lines):
    batches = [e for e in order.item_events if e.command_name == 'dispatch_sales_items']
    for idx, event in enumerate(batches, 1):
        data = event.metadata
        header = f'第 {idx} 批 · {data["business_date"]} · {event.operator.display_name}'
        yield from blocks(header, [
            f'{branded_name(row["name"], row["brand"])} · {row["specification"]} × {row["quantity"]}{row["unit"]}'
            for row in data['lines']
        ])
    if not batches and hasattr(order, 'sales_shipment'):
        shipment = order.sales_shipment
        yield from blocks(f'整单出库 · {shipment.business_date} · {shipment.operator.display_name}',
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


def _add_shipping(screen, order, base):
    # Never substitute today's address book default for the order snapshot.
    fields = (order.shipping_recipient_name, order.shipping_phone, order.shipping_address)
    if not all(fields):
        screen.text += '\n\n⚠️ 暂无收货地址'
        return
    text = '\n'.join(fields)
    # Keep the full address available on its own card if a large item list leaves no space.
    if len(screen.text) + len(text) > 4000:
        screen.row(('📍 查看收货地址', (*base, 'shipping')))
        return
    screen.text += f'\n\n📍 收货地址\n{text}'
    if len(text) <= 256:
        screen.row(('复制收货消息', CopyText(text)))
    else:
        screen.text += '\n地址较长，请手动复制以上收货信息。'


@transaction.atomic
def detail(pk, back=None, tab='summary', page=0):
    order = orders().filter(pk=pk).first()
    if not order:
        screen = Screen('订单不存在或已删除。', private=True)
        if back:
            screen.row(('◀ 返回列表', back))
        return screen.row(('✕ 关闭', ('close',)))
    items = list(order.items.all())
    lines = [item_line(order, item) for item in items]
    title = f'📋 {order.order_number} · {customer(order)}\n下单 {order_time(order)}（莫斯科）'
    if order.confirmed_at:
        title += f'\n确认 {order_time(order, confirmed=True)}'
    title += f'\n{fulfillment(order)} · {payment(order)}'
    base = ('order', pk, back)
    if tab == 'remaining':
        remaining = _outstanding(order, lines)
        total = Counter()
        for line in remaining:
            total[line.unit] += line.left
        rows, page, count = paginate(((_remaining(line), None) for line in remaining), page, 6)
        body = '\n\n'.join(text for text, _ in rows) or '该订单当前没有待发商品。'
        screen = Screen(f'{title}\n\n📦 待发商品 · 未发 {quantities(total)}\n\n{body}', private=True)
        screen.pages(page, count, (*base, tab))
        if remaining:
            _add_shipping(screen, order, base)
        screen.row(('📋 订单概览', base), ('🔄 刷新', (*base, tab, page)))
    elif tab == 'shipping':
        screen = Screen(title, private=True)
        if order.fulfillment_status not in ('cancelled', 'returned'):
            _add_shipping(screen, order, base)
        screen.row(('◀ 返回概览', base))
    elif tab == 'summary':
        total = Counter()
        sent = Counter()
        for line in lines:
            total[line.unit] += line.quantity
            sent[line.unit] += line.shipped
        screen = Screen(title, private=True)
        screen.table(('项目', '金额（元）'), [
            ('商品金额', money(order.goods_amount_cny)),
            ('客户运费', money(order.customer_transport_fee_cny)),
            ('订单总额', money(order.amount_due_cny)),
            ('累计实收', money(received_amount(order))),
        ])
        screen.text += '\n累计实收已扣差额退款。'
        if order.fulfillment_status == 'confirmed':
            screen.table(('订购', '已发', '未发'), [
                (f'{total[u]}{u}', f'{sent[u]}{u}', f'{total[u] - sent[u]}{u}')
                for u in ('盒', '支') if total[u]
            ])
        else:
            screen.text += f'\n订购 {quantities(total)} · 已出库 {quantities(sent)}'
        if order.fulfillment_status not in ('cancelled', 'returned'):
            screen.row(('📍 查看收货地址', (*base, 'shipping')))
    else:
        if tab == 'goods':
            rows = []
            for line, item in zip(lines, items):
                progress = f'已出 {line.shipped}{line.unit}'
                if order.fulfillment_status == 'confirmed' and line.left:
                    progress += f' · 未发 {line.left}{line.unit} · 已预留 {line.reserved}{line.unit}'
                    if line.state:
                        progress += f' · {line.state}'
                rows.append(f'{line.name} × {line.quantity}{line.unit}\n{money(item.unit_price)}/{line.unit} · 小计 {money(item.revenue)} · {progress}')
        elif tab == 'history':
            rows = _history(order, lines)
        else:
            rows = _receipts(order)
        rows, page, count = paginate(((row, None) for row in rows), page)
        body = '\n\n'.join(text for text, _ in rows) or '暂无记录'
        screen = Screen(title + '\n\n' + body, private=True).pages(page, count, (*base, tab))
        screen.row(('◀ 返回概览', base))
    if tab != 'remaining':
        if back and back[0] == 'pending':
            screen.row(('📦 待发商品', _pending_target(pk, back)))
        screen.row(('🛒 商品明细', (*base, 'goods')), ('🚚 出库记录', (*base, 'history')))
        screen.row(('💰 收款记录', (*base, 'payments')), ('🔄 刷新', (*base, tab, page)))
    if back:
        screen.row(('◀ 返回订单列表' if back[0] == 'recent' else '◀ 返回待发货', back))
    if url := sales_url(pk):
        screen.row(('🌐 打开后台', url))
    return screen.row(('✕ 关闭', ('close',)))
