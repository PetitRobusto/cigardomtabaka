"""Customer quotes and staff-only stock lookup."""
from dataclasses import dataclass, replace

from django.conf import settings

from cigars.display_names import branded_name
from cigars.models import Cigar
from cigars.search import CigarSearchEngine
from privnote.helpers import get_brand_info_map, privnote_public_url
from privnote.services.stock_quote import DURATIONS, TIERS, create_stock_quote, inventory_rows, live_quote
from .ui import Screen, money, paginate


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
        return Screen('尚未配置 Privnote 网址。', separate=True)
    if not live_quote(options.tier, options.brand, images=False)['total_items']:
        return Screen('暂无可售现货，未生成链接。', separate=True)
    note = create_stock_quote(operator, request_id, options.tier, options.brand,
                              options.duration, options.burn, options.shipping)
    if not note.is_accessible:
        return Screen('此链接已失效。请重新打开 /quote 生成。', separate=True)
    return Screen(f'现货价格单 · {options.description()}\n{privnote_public_url(None, note.token)}', separate=True)


def _price(value):
    return money(value) if value and value > 0 else '询价'


def _quote_rows(data):
    for group in data['brand_groups']:
        for item in group['items']:
            if size := item['box_size']:
                label = f"{size}支装 · {_price(item['box_price'])}/盒 · 可售 {item['available_boxes']}盒"
            else:
                label = f"散支 · 询价 · 可售 {item['available_sticks']}支"
            yield f"{item['name']} · {label}", group['brand_cn']


def quote(tier, brand=None, page=0, cigar_id=None):
    single = cigar_id is not None
    data = live_quote(tier, brand, cigar_id=cigar_id, images=False)
    rows, page, count = paginate(_quote_rows(data), page)
    lines = [f'现货{TIERS[tier]}价 · 人民币 · 运费另计']
    last = None
    for text, name in rows:
        if last != name:
            lines.append(f'\n【{name}】')
            last = name
        lines.append(text)
    if not rows:
        lines.append('暂无可售现货')
    screen = Screen('\n'.join(lines))
    if single:
        return screen.pages(page, count, ('share', tier, cigar_id))
    route = ('quote', tier, brand)
    screen.pages(page, count, route)
    screen.row(('🔄 刷新', (*route, page)), ('生成完整链接', ('link', Options(tier, brand))))
    return screen.row(('自定义链接', ('custom', Options(tier, brand))), ('◀ 价格单', ('quotes', brand)))


def share(tier, pk, page=None):
    screen = quote(tier, page=page or 0, cigar_id=pk)
    screen.separate = page is None
    return screen


def _name(cigar):
    return branded_name(cigar.name or cigar.english_name, cigar.brand)


def _stock_row(size, physical, available):
    unit = '盒' if size else '支'
    spec = f'{size}支装' if size else '散支'
    return f'{spec} · 实物 {physical}{unit} · 预留 {physical-available}{unit} · 可售 {available}{unit}'


def _search(query):
    return CigarSearchEngine.search(Cigar.objects.filter(deleted_at__isnull=True), query, limit=30)


def stock(query='', page=0):
    inventory = inventory_rows()
    if query:
        by_pk = {c.pk: sizes for c, sizes in inventory}
        matches = CigarSearchEngine.search([c for c, _ in inventory], query, limit=len(inventory))
        inventory = [(c, by_pk[c.pk]) for c in matches]
    rows = ((f'{_name(c)}\n{_stock_row(size, *sizes[size])}', c.pk)
            for c, sizes in inventory
            for size in sorted(sizes, key=lambda s: s or 0, reverse=True))
    rows, page, count = paginate(rows, page)
    body = '\n\n'.join(text for text, _ in rows) or '暂无匹配库存'
    screen = Screen(f'【内部】库存 {query}\n\n{body}')
    route = ('stock', query)
    return screen.pages(page, count, route).row(('🔄 刷新', (*route, page)), ('◀ 主菜单', ('menu',)))


def search(query, page=0):
    matches = _search(query)
    if len(matches) == 1:
        return product(matches[0].pk)
    rows, page, count = paginate(((_name(c), c.pk) for c in matches), page)
    screen = Screen('【内部】请选择商品' if rows else '没有匹配商品，请用 /q 换个关键词。')
    for name, pk in rows:
        screen.row((name[:60], ('product', pk)))
    return screen.pages(page, count, ('search', query)).row(('◀ 主菜单', ('menu',)))


def product(pk, page=0):
    cigar = Cigar.objects.filter(pk=pk, deleted_at__isnull=True).first()
    if not cigar:
        return Screen('商品不存在或已删除。')
    inventory = inventory_rows(cigar_id=pk)
    sizes = inventory[0][1] if inventory else {}
    prices = {p.box_size: p for p in cigar.prices.filter(is_active=True)}
    entries = []
    for size in sorted(sizes.keys() | prices.keys(), key=lambda s: s or 0, reverse=True):
        text = _stock_row(size, *sizes.get(size, (0, 0)))
        if price := prices.get(size):
            text += f'\n批发 {_price(price.wholesale_price)} · 零售 {_price(price.retail_price)}'
        entries.append((text, None))
    rows, page, count = paginate(entries, page)
    body = '\n\n'.join(text for text, _ in rows) or '暂无库存或定价'
    screen = Screen(f'【内部】{_name(cigar)}\n{cigar.english_name}\n\n{body}')
    screen.pages(page, count, ('product', pk))
    if any(qty for _, qty in sizes.values()):
        screen.row(('发批发价', ('share', 'w', pk)), ('发零售价', ('share', 'r', pk)))
    return screen.row(('🔄 刷新', ('product', pk, page)), ('◀ 主菜单', ('menu',)))
