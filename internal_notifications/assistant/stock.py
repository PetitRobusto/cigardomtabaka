"""Staff-only, read-only inventory. Include stock fully reserved for orders."""
from cigars.display_names import branded_name
from cigars.search import CigarSearchEngine
from privnote.helpers import get_brand_info_map
from privnote.services.stock_quote import inventory_rows
from .ui import DIVIDER, Screen, paginate


def brands(page=0):
    names = {c.brand for c, _ in inventory_rows()}
    labels = get_brand_info_map(names)
    rows, page, count = paginate(((labels[b]['name'], b) for b in sorted(names)), page)
    screen = Screen('内部库存 · 选择品牌' if rows else '当前暂无在手库存', private=True)
    for label, brand in rows:
        screen.row((label, ('stock', '', brand)))
    return screen.pages(page, count, ('stock_brands',)).row(('◀ 全部库存', ('stock',)))


def _rows(inventory, labels):
    n = 0
    for cigar, sizes in inventory:
        name = branded_name(cigar.name or cigar.english_name, cigar.brand, labels[cigar.brand]['name'])
        edition = ' · '.join(filter(None, (cigar.release_type_cn or cigar.release_type, cigar.release_name)))
        if edition:
            name += f' · {edition}'
        for size in sorted(sizes, key=lambda s: s or 0, reverse=True):
            n += 1
            physical, available = sizes[size]
            unit = '盒' if size else '支'
            spec = f'{size}支装' if size else '散支'
            yield f'{n}. {name} · {spec}', (physical, available, unit)


def listing(query='', brand=None, page=0):
    inventory = inventory_rows(brand)
    if query:
        sizes = {c.pk: buckets for c, buckets in inventory}
        matches = CigarSearchEngine.search([c for c, _ in inventory], query, limit=len(inventory),
                                           distinct_editions=True)
        inventory = [(c, sizes[c.pk]) for c in matches]
    labels = get_brand_info_map({c.brand for c, _ in inventory})
    rows, page, count = paginate(_rows(inventory, labels), page, 6)
    scope = query or (labels[brand]['name'] if brand in labels else brand) or '全部品牌'
    screen = Screen('', private=True).formatted(f'🔒 内部库存 · {scope} · {len(inventory)} 款')
    screen.text += '\n按名称或简称查库存，例如 /stock D4'
    if not rows:
        screen.text += '\n\n暂无匹配库存'
    for index, (name, (physical, available, unit)) in enumerate(rows):
        screen.text += f'\n{DIVIDER}\n\n' if index else '\n\n'
        screen.formatted(name)
        screen.text += f'\n在手 {physical}{unit} · 已预留 {physical - available}{unit} · '
        screen.formatted(f'可售 {available}{unit}')
    route = ('stock', query, brand)
    screen.pages(page, count, route)
    screen.row(('选择品牌', ('stock_brands',)), ('全部库存', ('stock',)))
    return screen.row(('🔄 刷新', (*route, page)), ('◀ 主菜单', ('menu',)), ('✕ 关闭', ('close',)))
