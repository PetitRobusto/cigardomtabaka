"""Views are plain text. Only server-side navigation state contains query arguments."""
from dataclasses import dataclass, field
from decimal import Decimal

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac


def money(value):
    amount = Decimal(value)
    return f'¥{amount:,.0f}' if amount == amount.to_integral_value() else f'¥{amount:,.2f}'


def sales_url(pk):
    root = (settings.INTERNAL_SITE_URL or settings.PRIVNOTE_BASE_URL).strip().rstrip('/')
    return f'{root}/sales?order={pk}' if root else ''


def order_token(pk, chat):
    # Notification buttons survive worker restarts. Bind them to the original chat.
    tag = salted_hmac('telegram-order', f'{chat}:{pk}', secret=settings.TELEGRAM_BOT_TOKEN).hexdigest()[:24]
    return f'order:{pk}:{tag}'


def notification_order(data, chat):
    parts = data.split(':')
    if len(parts) == 3 and parts[0] == 'order' and parts[1].isascii() and parts[1].isdigit():
        if 0 < len(parts[1]) <= 18 and constant_time_compare(data, order_token(int(parts[1]), chat)):
            return int(parts[1])
    return None


def notification_buttons(pk, chat):
    row = []
    if settings.TELEGRAM_COMMANDS_ENABLED:
        row.append({'text': '📋 查看订单', 'callback_data': order_token(pk, chat)})
    if url := sales_url(pk):
        row.append({'text': '🌐 打开后台', 'url': url})
    return {'inline_keyboard': [row]} if row else None


@dataclass
class Screen:
    text: str
    rows: list = field(default_factory=list)
    private: bool = False
    separate: bool = False
    prompt: str = ''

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


def paginate(rows, page, limit=10):
    """Keep each block and its associated button together; leave space for headings."""
    pages = [[]]
    length = 0
    for text, target in rows:
        if len(pages[-1]) == limit or length + len(text) + 2 > 3000:
            pages.append([])
            length = 0
        pages[-1].append((text, target))
        length += len(text) + 2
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
