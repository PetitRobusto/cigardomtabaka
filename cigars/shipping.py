"""客户地址簿和销售单独立收货快照。写操作在销售命令事务内运行。"""
from django.db import transaction
from django.utils import timezone

from accounting.services import _acquire_sqlite_writer_gate
from .models import Customer, CustomerAddress, SalesOrder
from .services import (
    OrderServiceError, _record_order_event, _require_operator, sales_order_revision,
    sales_price_revision,
)


class AddressConflict(OrderServiceError):
    pass


FIELDS = ('recipient_name', 'phone', 'address')


def address_values(data):
    if not isinstance(data, dict) or set(data) != set(FIELDS):
        raise OrderServiceError('请完整填写收件人、电话和详细地址')
    values = {}
    for name in FIELDS:
        value = data[name]
        field = CustomerAddress._meta.get_field(name)
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > field.max_length:
            raise OrderServiceError(f'{field.verbose_name}不能为空且不能超过 {field.max_length} 个字符')
        values[name] = value.strip()
    return values


def address_payload(row):
    return dict(id=row.pk, is_default=row.is_default, updated_at=row.updated_at.isoformat(),
                **{name: getattr(row, name) for name in FIELDS})


def active_addresses(customer_id, *, lock=False):
    customers = Customer.objects.filter(pk=customer_id, deleted_at__isnull=True)
    if lock:
        customers = customers.select_for_update()
    if not customer_id or not customers.first():
        raise OrderServiceError('请关联有效客户后使用地址簿')
    return CustomerAddress.objects.filter(customer_id=customer_id, deleted_at__isnull=True)


def selected_address(rows, pk, version=None):
    if type(pk) is not int or not 0 < pk < 2**63:
        raise OrderServiceError('地址编号无效')
    row = rows.filter(pk=pk).first()
    if not row or (version is not None and version != row.updated_at.isoformat()):
        raise AddressConflict('地址不存在或已更改，请刷新地址簿后重试')
    return row


def save_address(customer_id, data, *, pk=None, delete=False):
    rows = active_addresses(customer_id, lock=True)
    data = data.copy()
    if pk is None:
        row = CustomerAddress(customer_id=customer_id)
    else:
        row = selected_address(rows, pk, data.pop('updated_at', None))
    if delete:
        row.deleted_at = timezone.now()
        row.is_default = False
    else:
        make_default = data.pop('is_default', False)
        if type(make_default) is not bool:
            raise OrderServiceError('默认地址选项无效')
        if data or not make_default or pk is None:
            for name, value in address_values(data).items():
                setattr(row, name, value)
        if make_default or (pk is None and not rows.exists()):
            rows.filter(is_default=True).exclude(pk=pk).update(is_default=False, updated_at=timezone.now())
            row.is_default = True
    row.save()
    return row


def snapshot(order):
    if not order.shipping_address:
        return None
    return {name: getattr(order, 'shipping_' + name) for name in FIELDS}


def apply_shipping(order, selection):
    """省略时仅在新建或更换客户时调用。显式 null 始终清空。"""
    values = {}
    if selection is ...:
        if order.customer_id:
            row = active_addresses(order.customer_id, lock=True).filter(is_default=True).first()
            if row:
                values = {name: getattr(row, name) for name in FIELDS}
    elif selection is not None:
        if not isinstance(selection, dict):
            raise OrderServiceError('收货地址格式无效')
        if 'address_id' in selection:
            if selection.keys() - {'address_id', 'updated_at'}:
                raise OrderServiceError('请选择地址簿地址或手工填写地址')
            rows = active_addresses(order.customer_id, lock=True)
            row = selected_address(rows, selection['address_id'], selection.get('updated_at'))
            values = {name: getattr(row, name) for name in FIELDS}
        else:
            data = selection.copy()
            save = data.pop('save_to_book', False)
            default = data.pop('is_default', False)
            if type(save) is not bool or type(default) is not bool or (default and not save):
                raise OrderServiceError('保存地址选项无效')
            values = address_values(data)
            if save:
                save_address(order.customer_id, dict(values, is_default=default))
    for name in FIELDS:
        setattr(order, 'shipping_' + name, values.get(name))


def can_edit_shipping(order, dispatched):
    if order.deleted_at or dispatched or hasattr(order, 'sales_shipment'):
        return False
    return (order.fulfillment_status == 'confirmed' or
            (order.fulfillment_status == 'draft' and not order.locked))


@transaction.atomic
def change_shipping(*, order_id, selection, revision, day, operator, context):
    _require_operator(operator)
    _acquire_sqlite_writer_gate()
    order = SalesOrder.objects.select_for_update().get(pk=order_id, deleted_at__isnull=True)
    dispatched = (order.events.filter(command_name='dispatch_sales_items').exists() or
                  order.items.filter(allocations__status='fulfilled').exists())
    if not can_edit_shipping(order, dispatched):
        raise AddressConflict('当前订单不能修改收货地址，首次出库后地址已锁定')
    current = sales_order_revision(order) if order.fulfillment_status == 'draft' else sales_price_revision(order)
    if type(revision) is not type(current) or revision != current:
        raise AddressConflict('订单已更新，请刷新后重新核对收货地址')
    apply_shipping(order, selection)
    order.save(update_fields=['shipping_' + name for name in FIELDS])
    _record_order_event(order, operator=operator, context=context, metadata={
        'business_date': day.isoformat(), 'idempotency_key': context.idempotency_key,
        'has_shipping_address': bool(order.shipping_address),
    })
    return order
