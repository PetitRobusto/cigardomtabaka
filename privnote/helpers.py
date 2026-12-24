"""privnote 通用工具函数 — 零业务逻辑，纯数据转换"""
import json
import re
from decimal import Decimal

from django.conf import settings
from django.db.models import Sum

from cigars.constants import BRAND_CN_MAP
from cigars.models import Brand, Cigar, PurchaseBatch


def privnote_public_url(request, token):
    base_url = getattr(settings, 'PRIVNOTE_BASE_URL', '').strip().rstrip('/')
    return f'{base_url}/p/{token}/' if base_url else request.build_absolute_uri(f'/p/{token}/')


# ── 缩略图 URL ──

def get_thumb_url(cigar):
    """获取雪茄缩略图 URL"""
    primary = cigar.primary_image
    if primary and primary.thumbnail:
        return primary.thumbnail.url
    return ''


def get_quote_thumb_url(cigar):
    """报价单优先沿用旧产品图；商城生成图仍作为缺图时的回退。"""
    for image in cigar.images.all():
        if (image.image_type == 'cigar'
                and image.image.name.startswith('cigars/')):
            return image.thumbnail.url if image.thumbnail else image.image.url
    return get_thumb_url(cigar)


# ── 报价单可售库存 ──

def get_quote_stock():
    """目录仍按有库存的型号筛选，整盒现货只统计对应盒规的可售盒数。"""
    rows = (
        PurchaseBatch.objects.filter(cigar_id__isnull=False, remaining__gt=0)
        .values('cigar_id', 'box_size')
        .annotate(boxes=Sum('available_box_quantity'))
    )
    stock = {}
    for row in rows:
        stock.setdefault(row['cigar_id'], {})[row['box_size']] = row['boxes']
    return stock


# ── 品牌信息批量映射 ──

def get_brand_info_map(en_names=None):
    """
    批量获取品牌信息映射。
    :param en_names: 若提供，只查询这些品牌英文名；否则查询全部
    :return: dict[en_name, {'name': str, 'logo_url': str|None}]
    """
    qs = Brand.objects.all()
    if en_names is not None:
        en_names = list(en_names)
        qs = qs.filter(english_name__in=en_names)

    # 短品牌名可能没有独立 Brand 行，也必须有中文显示名。
    names = BRAND_CN_MAP if en_names is None else en_names
    result = {
        name: {'name': BRAND_CN_MAP.get(name, name), 'logo_url': None}
        for name in names
    }
    for brand in qs:
        result[brand.english_name] = {
            'name': BRAND_CN_MAP.get(brand.english_name) or brand.name or brand.english_name,
            'logo_url': brand.logo.url if brand.logo else None,
        }
    return result


# ── 安全 JSON 解析 ──

def safe_json_loads(raw, default=None):
    """安全解析 JSON 字符串，失败时返回 default"""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def decimal_to_number(value):
    """将 Decimal 转为前端友好的 int/float。"""
    if value is None:
        return None
    if not isinstance(value, Decimal):
        return value
    if value == value.to_integral_value():
        return int(value)
    return float(value)


# ── 搜索词拆分 ──

def split_search_terms(q):
    """按 CJK/非 CJK 边界拆分查询词，支持 '帕特D4' → ['帕特', 'D4']"""
    terms = re.findall(r'[\u4e00-\u9fff]+|[^\u4e00-\u9fff\s]+', q)
    return [t.lower() for t in terms if len(t) >= 1]


# ── PaymentMethod 序列化 ──

def serialize_payment_method(pm, *, include_fund_account=False, include_management=False, include_label=True):
    """将 PaymentMethod 序列化；资金账户 ID 仅供 staff 配置接口使用。"""
    data = {
        'id': pm.id,
        'method_type': pm.method_type,
        'bank_name': pm.bank_name,
        'card_number': pm.card_number,
        'card_holder': pm.card_holder,
        'account': pm.account,
        'qr_url': pm.qr_image.url if pm.qr_image else None,
        'remark': pm.remark,
    }
    if include_label:
        data['label'] = pm.label
    if include_fund_account:
        data['fund_account_id'] = pm.fund_account_id
    if include_management:
        data.update({'is_active': pm.is_active, 'sort_order': pm.sort_order, 'created_at': pm.created_at.isoformat() if pm.created_at else None, 'fund_account_name': pm.fund_account.name if pm.fund_account_id and getattr(pm, 'fund_account', None) else None})
    return data


# ── 雪茄最小序列化 ──

def serialize_cigar_minimal(cigar, include_batches=False, stock_only=False):
    """
    将雪茄序列化为最小化字典，用于搜索结果和报价列表。
    :param include_batches: 是否包含批次详情（仅搜索用）
    :param stock_only: 若为 True 且 include_batches=True，则过滤有库存批次
    """
    from django.db import models

    from cigars.packaging import declared_box_sizes

    result = {
        'id': cigar.id,
        'name': cigar.name or cigar.english_name,
        'english_name': cigar.english_name,
        'brand': cigar.brand,
        'release_type': cigar.release_type or '',
        'release_type_cn': cigar.release_type_cn or '',
        'is_regular': not bool(cigar.release_type),
        'vitola': cigar.vitola or '',
        'length': cigar.length,
        'ring_gauge': cigar.ring_gauge,
        'thumb_url': get_thumb_url(cigar),
        'packaging_sizes': declared_box_sizes(cigar.packagings),
    }

    if include_batches:
        batches = []
        total_stock = 0
        box_totals = {}
        available_sticks = 0
        # 搜索端点会批量预取；其他调用者仍可独立使用序列化器。
        qs = getattr(cigar, '_search_batches', None)
        if qs is None:
            qs = cigar.purchasebatch_set.filter(remaining__gt=0).select_related(
                'purchase_order_item',
            )
        if stock_only:
            for b in qs:
                box_size = b.box_size or (
                    b.purchase_order_item.box_size if b.purchase_order_item_id else None
                ) or 25
                batches.append({
                    'batch_id': b.id,
                    'box_size': box_size,
                    'remaining': b.remaining,
                    'unit_cost_cny': decimal_to_number(b.unit_cost_cny),
                })
                total_stock += b.remaining
                if b.box_size and b.available_box_quantity:
                    box_totals[b.box_size] = (
                        box_totals.get(b.box_size, 0) + b.available_box_quantity
                    )
                available_sticks += b.available_stick_quantity
        else:
            if isinstance(qs, list):
                total_stock = sum(batch.remaining for batch in qs)
            else:
                total_stock = qs.aggregate(total=models.Sum('remaining'))['total'] or 0

        # 保留 batches 给旧页面，新销售单联想直接使用聚合后的包装选项。
        result['batches'] = batches
        result['stock_qty'] = total_stock
        result['box_options'] = [
            {'box_size': box_size, 'available_boxes': box_totals[box_size]}
            for box_size in sorted(box_totals)
        ]
        result['available_sticks'] = available_sticks

    return result
