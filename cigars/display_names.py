"""商品明细使用的品牌与款式显示名。"""
import unicodedata

from cigars.constants import BRAND_CN_MAP


def _prefix_key(value):
    return ''.join(
        ch for ch in unicodedata.normalize('NFKD', value.casefold())
        if ch.isalnum()
    )


def branded_name(name, brand, display_brand=None):
    name = (name or '').strip()
    brand = (brand or '').strip()
    label = display_brand or BRAND_CN_MAP.get(brand) or brand
    if not name:
        return label
    key = _prefix_key(name)
    for prefix in (label, brand):
        prefix_key = _prefix_key(prefix)
        if prefix_key and key.startswith(prefix_key):
            return name
    return f'{label} {name}' if label else name
