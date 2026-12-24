"""配件档案、选品与库存读模型。写库存始终走 inventory。"""
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.forms import modelform_factory
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods
from PIL import Image

from .models import Accessory, AccessoryImage, PurchaseBatch, StockAllocation, StockMovement
from .permissions import staff_required_json


AccessoryForm = modelform_factory(Accessory, fields=(
    'sku', 'article', 'name', 'name_ru', 'category', 'unit', 'wholesale_price',
    'retail_price', 'reference_price_rub', 'is_active', 'can_preorder', 'note',
))


def accessory_fields(product):
    photo = product.primary_image
    url = photo.image.url if photo else None
    return dict(accessory_id=product.pk, name=product.name, name_ru=product.name_ru,
                sku=product.sku, article=product.article, unit_label=product.unit,
                thumb_url=url, image_url=url)


def order_product_fields(item):
    if item.accessory_id:
        product = item.accessory
        return dict(**accessory_fields(product), cigar_id=None, cigar_name=product.name,
                    cigar_brand=product.get_category_display(), cigar_brand_cn='配件')
    from .constants import BRAND_CN_MAP
    return dict(cigar_id=item.cigar_id, cigar_name=item.cigar.name or item.cigar.english_name,
                cigar_brand=item.cigar.brand, cigar_brand_cn=BRAND_CN_MAP.get(item.cigar.brand, ''))


def validate_sale(product, preorder):
    if not product.is_active or product.wholesale_price is None:
        raise ValidationError(f'{product.name} 尚未定价或已下架')
    if preorder and not product.can_preorder:
        raise ValidationError(f'{product.name} 未开启预购')


def _photo_file(image):
    if image.size > 8 * 1024 * 1024:
        raise ValidationError('图片不能超过 8 MB')
    try:
        with Image.open(image) as photo:
            if photo.format not in ('PNG', 'JPEG', 'WEBP') or photo.width * photo.height > 25_000_000:
                raise ValidationError('请选择不超过 2500 万像素的 PNG、JPEG 或 WebP 图片')
            ext = photo.format.lower()
            photo.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValidationError('图片文件无效') from error
    image.seek(0)
    content = image.read()
    return ContentFile(content, name=f'{uuid4().hex}.{ext}'), sha256(content).hexdigest()


@transaction.atomic
def save_accessory(data, *, operator, image=None, source='', instance=None):
    if not operator.is_active or not operator.is_operator:
        raise ValidationError('仅允许在职员工维护商品')
    if instance:
        instance = Accessory.objects.select_for_update().get(pk=instance.pk)
    values = {key: data.get(key, getattr(instance, key, '')) for key in AccessoryForm.base_fields}
    values['sku'] = values['sku'] or (instance.sku if instance else 'ACC-' + uuid4().hex[:12].upper())
    values['unit'] = values['unit'] or '件'
    if instance and (values['sku'] != instance.sku or values['unit'] != instance.unit) and (
        instance.purchaseorderitem_set.exists() or instance.salesorderitem_set.exists()
    ):
        raise ValidationError('已用于订单的商品不能更改内部编码或计量单位')
    form = AccessoryForm(values, instance=instance)
    if not form.is_valid():
        raise ValidationError([str(msg) for errors in form.errors.values() for msg in errors])
    product = form.save(commit=False)
    product.updated_by = operator
    if product.is_active and product.wholesale_price is None:
        raise ValidationError('上架前请设置批发价')
    product.save()
    if image:
        file, digest = _photo_file(image)
        if not product.images.filter(is_primary=True, sha256=digest).exists():
            product.images.filter(is_primary=True).update(is_primary=False)
            AccessoryImage.objects.create(accessory=product, image=file, source=source, sha256=digest)
    return product


def _number(value):
    return None if value is None else float(value)


def product_rows(products):
    products = list(products)
    ids = [p.pk for p in products]
    balances = {row['accessory_id']: row for row in PurchaseBatch.objects.filter(
        accessory_id__in=ids, reversed_at__isnull=True,
    ).values('accessory_id').annotate(
        physical=Sum('physical_remaining'), available=Sum('remaining'), cost=Sum('remaining_cost_cny'),
        received=Sum('quantity'),
    )}
    # 每次实际出库读取分配成本，整单退货的分配不再计入。分批出库只认已交付件数。
    sales = StockAllocation.objects.filter(
        sales_order_item__accessory_id__in=ids, status=StockAllocation.Status.FULFILLED,
    ).values('sales_order_item__accessory_id', 'sales_order_item__unit_price').annotate(
        units=Sum('quantity'), cost=Sum('fulfilled_cost_cny'),
    )
    profits, shipped = {}, {}
    for sale in sales:
        key = sale['sales_order_item__accessory_id']
        shipped[key] = shipped.get(key, 0) + sale['units']
        profits[key] = profits.get(key, Decimal(0)) + (
            sale['units'] * sale['sales_order_item__unit_price'] - sale['cost']
        )
    for p in products:
        balance = balances.get(p.pk, {})
        physical, available = balance.get('physical', 0), balance.get('available', 0)
        yield dict(**accessory_fields(p), id=p.pk, category=p.category,
                   category_name=p.get_category_display(), unit=p.unit, note=p.note,
                   is_active=p.is_active, can_preorder=p.can_preorder,
                   wholesale_price=_number(p.wholesale_price), retail_price=_number(p.retail_price),
                   reference_price_rub=_number(p.reference_price_rub), total_stock=available,
                   on_hand_quantity=physical, reserved_quantity=physical - available,
                   received_quantity=balance.get('received', 0), shipped_quantity=shipped.get(p.pk, 0),
                   total_cost=float(balance.get('cost', 0)), profit=float(profits.get(p.pk, 0)))


@staff_required_json
@require_http_methods(['GET', 'POST'])
def catalog(request, pk=None):
    qs = Accessory.objects.prefetch_related('images').order_by('category', 'name', 'pk')
    item = get_object_or_404(qs, pk=pk) if pk else None
    if request.method == 'POST':
        try:
            item = save_accessory(request.POST, operator=request.user, instance=item,
                                  image=request.FILES.get('image'), source='staff')
        except ValidationError as exc:
            return JsonResponse({'error': '、'.join(exc.messages)}, status=400)
        except IntegrityError:
            return JsonResponse({'error': '货号或编码重复，或价格无效'}, status=409)
    if not item:
        return JsonResponse({'items': list(product_rows(qs))})
    movements = StockMovement.objects.filter(accessory=item)
    return JsonResponse({'item': next(product_rows([item])), 'movements': [
        dict(date=m.created_at.isoformat(), type=m.movement_type, quantity=m.quantity,
             batch_id=m.purchase_batch_id, order_id=m.sales_order_id) for m in movements
    ]})
