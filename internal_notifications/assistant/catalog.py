"""Customer quotes for available stock."""
from dataclasses import dataclass, replace

from django.conf import settings

from privnote.helpers import get_brand_info_map, privnote_public_url
from privnote.services.stock_quote import DURATIONS, TIERS, create_stock_quote, inventory_rows, live_quote
from .ui import DIVIDER, Screen, money, paginate


@dataclass(frozen=True)
class Options:
    tier: str
    brand: str | None = None
    duration: int = 24
    burn: bool = False
    shipping: bool = False

    def description(self):
        return ' · '.join([
            TIERS[self.tier], self.brand or '全部品牌', DURATIONS[self.duration],
            '阅后即焚' if self.burn else '不限次数', '含运费（每支加 ¥20）' if self.shipping else '运费另计',
        ])


def quote_menu(brand=None):
    screen = Screen(f'现货价格单 · {brand or "全部品牌"}\n文字默认显示第一页。链接默认 24 小时，不限次数，运费另计。')
    for tier, label in TIERS.items():
        screen.row((label + ' · 文字', ('quote', tier, brand)),
                   (label + ' · 链接', ('link', Options(tier, brand))))
    screen.row(('选择品牌', ('brands',)), ('自定义链接', ('custom', Options('w', brand))))
    return screen.row(('◀ 主菜单', ('menu',)))


def brands(page=0):
    names = {c.brand for c, sizes in inventory_rows() if any(qty for _, qty in sizes.values())}
    labels = get_brand_info_map(names)
    choices, page, count = paginate(((labels[b]['name'], b) for b in sorted(names)), page)
    screen = Screen('选择有现货的品牌').row(('全部品牌', ('quotes',)))
    for label, brand in choices:
        screen.row((label, ('quotes', brand)))
    return screen.pages(page, count, ('brands',)).row(('◀ 返回', ('quotes',)))


def custom(options):
    def change(**kwargs):
        return ('custom', replace(options, **kwargs))

    screen = Screen(f'自定义现货链接 · 简约版\n{options.description()}')
    screen.row(*[(label, change(tier=tier)) for tier, label in TIERS.items()])
    durations = [(label, change(duration=hours)) for hours, label in DURATIONS.items()]
    screen.row(*durations[:3]).row(*durations[3:])
    screen.row(('改为不限次数' if options.burn else '改为阅后即焚', change(burn=not options.burn)),
               ('改为运费另计' if options.shipping else '改为含运费', change(shipping=not options.shipping)))
    screen.row(('生成链接', ('link', options)), ('恢复默认', ('custom', Options(options.tier, options.brand))))
    return screen.row(('◀ 返回', ('quotes', options.brand)))


def link(operator, request_id, options):
    if not settings.PRIVNOTE_BASE_URL:
        return Screen('尚未配置 Privnote 网址。', private=True, separate=True)
    if not live_quote(options.tier, options.brand, images=False)['total_items']:
        return Screen('暂无可售现货，未生成链接。', private=True, separate=True)
    note = create_stock_quote(operator, request_id, options.tier, options.brand,
                              options.duration, options.burn, options.shipping)
    if not note.is_accessible:
        return Screen('此链接已失效。请重新打开 /quote 生成。', private=True, separate=True)
    return Screen(f'现货价格单 · {options.description()}\n{privnote_public_url(None, note.token)}', separate=True)


def _price(value):
    return money(value) if value and value > 0 else '询价'


def _quote_rows(data):
    n = 0
    for group in data['brand_groups']:
        for item in group['items']:
            n += 1
            if size := item['box_size']:
                label = f"{size}支装 · {_price(item['box_price'])}/盒 · 可售 {item['available_boxes']}盒"
            else:
                label = f"散支 · 询价 · 可售 {item['available_sticks']}支"
            yield f"{n}. {item['name']}\n{label}", group['brand_cn']


def quote(tier, brand=None, page=0):
    data = live_quote(tier, brand, images=False)
    # Each item can start a new brand section, including after a page break.
    rows, page, count = paginate(_quote_rows(data), page, heading_size=lambda name: len(name) + len(DIVIDER) + 4)
    screen = Screen('').formatted(f'现货{TIERS[tier]}价 · 人民币 · 运费另计')
    last = None
    for text, name in rows:
        if last != name:
            screen.text += f'\n{DIVIDER}\n'
            screen.formatted(f'【{name}】')
            last = name
        screen.text += f'\n\n{text}'
    if not rows:
        screen.text += '\n暂无可售现货'
    route = ('quote', tier, brand)
    screen.pages(page, count, route)
    screen.row(('🔄 刷新', (*route, page)), ('生成完整链接', ('link', Options(tier, brand))))
    return screen.row(('自定义链接', ('custom', Options(tier, brand))), ('◀ 价格单', ('quotes', brand)))
