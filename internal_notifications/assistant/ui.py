"""Views are plain text. Only server-side navigation state contains query arguments."""
from dataclasses import dataclass, field
from decimal import Decimal
from unicodedata import east_asian_width

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

DIVIDER = '────────────────'


def _width(value):
    return sum(2 if east_asian_width(ch) in ('F', 'W') else 1 for ch in value)


def _wrap(value, width):
    while _width(value) > width:
        end = width
        while _width(value[:end]) > width:
            end -= 1
        # Prefer a word boundary between brand and model when possible.
        space = value.rfind(' ', 0, end + 1)
        if space > 0 and _width(value[:space]) >= width // 2:
            end = space
        yield value[:end]
        value = value[end:].lstrip()
    yield value


def money(value):
    amount = Decimal(value)
    return f'¥{amount:,.0f}' if amount == amount.to_integral_value() else f'¥{amount:,.2f}'


def sales_url(pk):
    root = (settings.INTERNAL_SITE_URL or settings.PRIVNOTE_BASE_URL).strip().rstrip('/')
    return f'{root}/sales?order={pk}' if root else ''


def order_token(pk, chat, action='order'):
    # Notification buttons survive worker restarts. Bind them to the original chat.
    tag = salted_hmac(f'telegram-{action}', f'{chat}:{pk}', secret=settings.TELEGRAM_BOT_TOKEN).hexdigest()[:24]
    return f'{action}:{pk}:{tag}'


def notification_action(data, chat):
    parts = data.split(':')
    if len(parts) == 3 and parts[0] in ('order', 'shipping') and parts[1].isascii() and parts[1].isdigit():
        if 0 < len(parts[1]) <= 18 and constant_time_compare(data, order_token(int(parts[1]), chat, parts[0])):
            pk = int(parts[1])
            return ('order', pk, None, 'shipping') if parts[0] == 'shipping' else ('order', pk)
    return None


GROUP_ENTRIES = {
    'menu': ('📋 打开工作菜单', ('menu',)),
    'quotes': ('💰 价格单', ('quotes',)),
    'stock': ('🔒 查看库存', ('stock',)),
    'order': ('📋 查看订单', ('recent',)),
    'pending': ('🚚 待发货', ('pending',)),
}


def _entry_button(name, chat, label=None):
    tag = salted_hmac('telegram-entry', f'{chat}:{name}', secret=settings.TELEGRAM_BOT_TOKEN)
    return {'text': label or GROUP_ENTRIES[name][0], 'callback_data': f'entry:{name}:{tag.hexdigest()[:24]}'}


def group_entry(data, chat):
    name = data.split(':', 2)[1] if data.startswith('entry:') else ''
    if name in GROUP_ENTRIES and constant_time_compare(data, _entry_button(name, chat)['callback_data']):
        return GROUP_ENTRIES[name][1]
    return None


def launcher_card(chat):
    rows = [('menu',), ('order', 'pending'), ('stock', 'quotes')]
    return {
        'text': 'CDM 助手 · 员工工作台\n菜单仅本人可见，闲置 2 分钟后自动收起。\n发送的报价和链接全群可见。',
        'reply_markup': {'inline_keyboard': [[_entry_button(name, chat) for name in row] for row in rows]},
        'disable_notification': True,
    }


def notification_buttons(pk, chat, *, waiting_shipment=False):
    row = []
    if settings.TELEGRAM_COMMANDS_ENABLED:
        row.append({'text': '📋 查看订单', 'callback_data': order_token(pk, chat)})
    if url := sales_url(pk):
        row.append({'text': '🌐 打开后台', 'url': url})
    if settings.TELEGRAM_COMMANDS_ENABLED:
        row.append(_entry_button('menu', chat, '工作菜单'))
    rows = [row] if row else []
    if waiting_shipment and settings.TELEGRAM_COMMANDS_ENABLED:
        rows.append([{'text': '📍 查看收货地址', 'callback_data': order_token(pk, chat, 'shipping')}])
    return {'inline_keyboard': rows} if rows else None


@dataclass(frozen=True)
class CopyText:
    text: str


@dataclass
class Screen:
    text: str
    rows: list = field(default_factory=list)
    private: bool = False
    separate: bool = False
    prompt: str = ''
    entities: list = field(default_factory=list)

    def formatted(self, text, kind='bold'):
        """Telegram entity offsets and lengths count UTF-16 code units."""
        self.entities.append({'type': kind, 'offset': len(self.text.encode('utf-16-le')) // 2,
                              'length': len(text.encode('utf-16-le')) // 2})
        self.text += text
        return self

    def table(self, headers, rows, *, wrap_first=None):
        cells = [headers]
        for row in rows:
            if wrap_first:
                parts = iter(_wrap(' '.join(row[0].split()), wrap_first))
                cells.append((next(parts), *row[1:]))
                cells.extend((part, *([''] * (len(row) - 1))) for part in parts)
            else:
                cells.append(row)
        widths = [max(map(_width, column)) for column in zip(*cells)]
        if wrap_first:
            widths[0] = wrap_first
        lines = []
        for index, row in enumerate(cells):
            line = []
            for i, value in enumerate(row):
                padding = ' ' * (widths[i] - _width(value))
                line.append(value + padding if i == 0 else padding + value)
            lines.append('  '.join(line).rstrip())
            if index == 0:
                lines.append('  '.join('-' * width for width in widths))
        self.text += '\n'
        return self.formatted('\n'.join(lines), 'pre')

    def row(self, *buttons):
        if buttons:
            self.rows.append(list(buttons))
        return self

    def pages(self, page, count, route):
        if count > 1:
            self.text += f'\n\n第 {page + 1}/{count} 页'
            buttons = []
            if page:
                buttons.append(('◀ 上一页', (*route, page - 1)))
            if page + 1 < count:
                buttons.append(('下一页 ▶', (*route, page + 1)))
            self.row(*buttons)
        return self


def paginate(rows, page, limit=10, *, heading_size=None):
    """Keep each block and its associated button together; leave space for headings."""
    pages = [[]]
    length = 0
    for text, target in rows:
        size = len(text) + 2 + (heading_size(target) if heading_size else 0)
        if pages[-1] and (len(pages[-1]) == limit or length + size > 3000):
            pages.append([])
            length = 0
        pages[-1].append((text, target))
        length += size
    page = min(page, len(pages) - 1)
    return pages[page], page, len(pages)


def blocks(heading, lines, width=1600):
    """Repeat the heading on overflow instead of dropping long lists of items."""
    current = heading
    for line in lines:
        if len(current) + len(line) + 1 > width:
            yield current
            current = heading + '（续）'
        current += '\n' + line
    yield current
