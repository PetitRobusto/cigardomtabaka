"""Quote 业务逻辑 — 从 CigarPrice 构建报价单结构化数据"""
from django.db import models

from cigars.display_names import branded_name
from cigars.models import Accessory, CigarPrice
from privnote.helpers import decimal_to_number, get_quote_stock, get_quote_thumb_url, get_brand_info_map
from privnote.services.products import public_accessory_fields


def quotable_accessories():
    return Accessory.objects.filter(is_active=True, wholesale_price__gt=0).order_by('category', 'name', 'pk')


def build_quote_data(quote_mode='full', selected_ids=None, shipping_included=False,
                      customer_name=None, custom_prices=None, shipping_fee_per_stick=None,
                      accessory_mode='off', accessory_ids=None):
    """从 CigarPrice 构建报价单结构化数据"""
    stock = get_quote_stock()

    qs = CigarPrice.objects.filter(is_active=True).select_related('cigar').prefetch_related('cigar__images')

    if quote_mode == 'custom' and (selected_ids or accessory_mode != 'off'):
        qs = qs.filter(cigar_id__in=selected_ids or [])
    else:
        qs = qs.filter(
            models.Q(can_preorder=True) | models.Q(cigar_id__in=stock.keys())
        )

    prices = list(qs)
    brand_info = get_brand_info_map({cp.cigar.brand for cp in prices})
    brand_groups = {}
    total_items = 0
    custom_prices = custom_prices or {}
    shipping_fee_per_stick = shipping_fee_per_stick or (20 if shipping_included else 0)

    for cp in prices:
        cigar = cp.cigar
        brand = cigar.brand
        info = brand_info[brand]
        total_items += 1

        available_boxes = stock.get(cigar.id, {}).get(cp.box_size, 0)

        # 应用自定义价格覆盖
        wholesale_price = cp.wholesale_price
        per_stick_price = cp.per_stick_price
        price_key = f"{cigar.id}:{cp.box_size}"
        if price_key in custom_prices:
            try:
                custom_price = int(custom_prices[price_key])
                if custom_price > 0:
                    wholesale_price = custom_price
                    per_stick_price = round(custom_price / cp.box_size) if cp.box_size else cp.per_stick_price
            except (ValueError, TypeError):
                pass

        # 应用运费（含运费模式下，每支加运费，整盒再加整盒运费）
        if shipping_included and shipping_fee_per_stick > 0:
            box_size = cp.box_size or 1
            wholesale_price = round(wholesale_price + shipping_fee_per_stick * box_size)
            per_stick_price = round(per_stick_price + shipping_fee_per_stick)

        item = {
            'cigar_id': cigar.id,
            'brand': brand,
            'brand_cn': info['name'],
            'name': branded_name(cigar.name or cigar.english_name, brand, info['name']),
            'english_name': branded_name(cigar.english_name, brand, brand),
            'vitola': cigar.vitola or '—',
            'box_size': cp.box_size,
            'wholesale_price': wholesale_price,
            'per_stick_price': per_stick_price,
            'thumb_url': get_quote_thumb_url(cigar),
            'in_stock': available_boxes > 0,
            'available_boxes': available_boxes,
            'can_preorder': cp.can_preorder,
        }

        if brand not in brand_groups:
            brand_groups[brand] = {
                'brand': brand,
                'brand_cn': info['name'],
                'logo_url': info['logo_url'],
                'items': [],
            }
        brand_groups[brand]['items'].append(item)

    data = {
        'mode': 'quote',
        'brand_groups': [brand_groups[brand] for brand in sorted(brand_groups)],
        'total_items': total_items,
        'shipping_included': shipping_included,
        'shipping_fee_per_stick': shipping_fee_per_stick,
        'customer_name': customer_name,
    }

    if accessory_mode in ('all', 'custom'):
        accessories = quotable_accessories().prefetch_related('images')
        if accessory_mode == 'custom':
            accessories = accessories.filter(pk__in=accessory_ids or [])
        data['accessories'] = [
            {
                **public_accessory_fields(accessory),
                'wholesale_price': decimal_to_number(accessory.wholesale_price),
            }
            for accessory in accessories
        ]
    return data
