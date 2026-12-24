"""JSON serializers for accounting action endpoints."""

from decimal import Decimal, ROUND_HALF_UP

from cigars.accessories import accessory_fields
from cigars.constants import BRAND_CN_MAP
from cigars.packaging import declared_box_sizes


def _value(value):
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_value(item) for item in value]
    return value


def _purchase_items(order):
    """复用动作列表预取结果，避免采购单数量线性增加查询。"""
    cache = getattr(order, '_prefetched_objects_cache', {})
    if 'items' in cache:
        return sorted(cache['items'], key=lambda item: item.pk)
    return order.items.select_related('cigar', 'accessory').prefetch_related('accessory__images').order_by('id')


def included_vat_rub(items):
    # Supplier quotes are gross. Round the included tax per invoice line.
    total = Decimal('0.00')
    for item in items:
        if item.packaging_status == item.PackagingStatus.REVIEW_REQUIRED:
            return None
        quantity = item.box_quantity if item.purchase_unit == 'box' else item.quantity
        price = getattr(item, f'unit_price_rub_per_{item.purchase_unit}')
        if quantity is None or price is None:
            return None
        total += (price * quantity * 22 / 122).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return total


def serialize_purchase_order(order):
    items = list(_purchase_items(order))
    current_batches = [
        batch
        for item in items
        for batch in getattr(item, '_prefetched_objects_cache', {}).get('batches', [])
        if batch.reversed_at is None
    ]
    draft_complete = bool(
        order.supplier_id
        and items
        and order.rub_total > 0
        and all(
            item.packaging_status != item.PackagingStatus.REVIEW_REQUIRED
            and (
                (
                    item.purchase_unit == item.PurchaseUnit.STICK
                    and item.quantity > 0
                    and item.box_size is None
                    and item.box_quantity is None
                    and item.unit_price_rub_per_stick is not None
                )
                or (item.purchase_unit == 'piece' and item.quantity > 0 and item.unit_price_rub_per_piece is not None)
                or (
                    item.purchase_unit == item.PurchaseUnit.BOX
                    and item.box_size
                    and item.box_quantity
                    and item.unit_price_rub_per_box is not None
                )
            )
            for item in items
        )
    )
    return _value({
        'id': order.pk,
        'order_number': order.order_number,
        'supplier_id': order.supplier_id,
        'supplier_name': getattr(order.supplier, 'name', None),
        'supplier_phone': getattr(order.supplier, 'phone', None),
        'status': order.status,
        'version': order.version,
        'business_date': order.draft_business_date,
        'rub_total': order.rub_total,
        **({'included_vat_rub': included_vat_rub(items)} if any(i.accessory_id for i in items) else {}),
        'paid_cny_cost': order.paid_cny_cost,
        'paid_at': order.paid_at,
        'received_at': max(
            (batch.purchased_at for batch in current_batches), default=None,
        ),
        'note': order.note,
        'created_at': order.created_at,
        'operator_id': order.operator_id,
        'draft_complete': draft_complete,
        'items': [
            {
                'id': item.pk, 'cigar_id': item.cigar_id,
                **(accessory_fields(item.accessory) if item.accessory_id else {}),
                'cigar_name': item.accessory.name if item.accessory_id else getattr(item.cigar, 'name', None),
                'cigar_english_name': getattr(item.cigar, 'english_name', None),
                'brand': getattr(item.cigar, 'brand', None),
                'brand_cn': BRAND_CN_MAP.get(getattr(item.cigar, 'brand', ''), ''),
                'release_type_cn': getattr(item.cigar, 'release_type_cn', None),
                'is_regular': not bool(getattr(item.cigar, 'release_type', None)),
                'packaging_sizes': [] if item.accessory_id else declared_box_sizes(item.cigar.packagings),
                'purchase_unit': item.purchase_unit,
                'box_size': item.box_size, 'box_quantity': item.box_quantity,
                'quantity': item.quantity,
                'unit_price_rub_per_box': item.unit_price_rub_per_box,
                'unit_price_rub_per_stick': item.unit_price_rub_per_stick,
                **({'unit_price_rub_per_piece': item.unit_price_rub_per_piece} if item.accessory_id else {}),
                'packaging_status': item.packaging_status,
                'batches': [
                    {
                        'id': batch.pk,
                        'quantity': batch.quantity,
                        'original_cost_cny': batch.original_cost_cny,
                        'purchased_at': batch.purchased_at,
                    }
                    for batch in getattr(
                        item, '_prefetched_objects_cache', {},
                    ).get('batches', [])
                    if batch.reversed_at is None
                ],
            }
            for item in items
        ],
    })


def serialize_expense(expense):
    category_labels = dict(expense.Category.choices)
    subcategory_labels = dict(expense.Subcategory.choices)
    account = getattr(expense, 'fund_account', None)
    subcategory_label = subcategory_labels.get(expense.subcategory, expense.subcategory)
    category_label = subcategory_label.split(' · ', 1)[0] if ' · ' in subcategory_label else category_labels.get(expense.category, expense.category)
    ledger = getattr(expense, 'ledger_transaction', None)
    reversal = getattr(ledger, 'reversed_by', None) if ledger is not None else None
    refunds = list(expense.refunds.all())
    refunded = sum((item.original_amount for item in refunds), Decimal('0.00'))
    refunded_cny = sum((item.amount_cny for item in refunds), Decimal('0.00'))
    return _value({
        'refunded_amount': refunded, 'refunded_cny': refunded_cny,
        'remaining_refundable_amount': Decimal('0.00') if reversal else expense.original_amount - refunded,
        'net_amount_cny': Decimal('0.00') if reversal else expense.amount_cny - refunded_cny,
        'refunds': [serialize_expense_refund(item) for item in refunds],
        'id': expense.pk, 'category': expense.category,
        'category_label': category_label,
        'subcategory': expense.subcategory,
        'subcategory_label': subcategory_label,
        'fund_account_id': expense.fund_account_id,
        'fund_account_name': getattr(account, 'name', ''),
        'currency': getattr(account, 'currency', ''),
        'original_amount': expense.original_amount,
        'amount_cny': expense.amount_cny,
        'business_date': expense.business_date,
        'operator_id': expense.operator_id, 'status': expense.status,
        'idempotency_key': expense.idempotency_key, 'note': expense.note,
        'reversed': reversal is not None,
        'reversal_transaction_id': reversal.pk if reversal is not None else None,
        'reversal_business_date': reversal.business_date if reversal is not None else None,
    })


def serialize_dividend(dividend):
    return _value({
        'id': dividend.pk, 'status': dividend.status, 'version': dividend.version,
        'total_cny': dividend.total_cny,
        'partner_a_amount_cny': dividend.partner_a_amount_cny,
        'partner_b_amount_cny': dividend.partner_b_amount_cny,
        'partner_a_account_id': dividend.partner_a_account_id,
        'partner_b_account_id': dividend.partner_b_account_id,
        'business_date': dividend.business_date,
        'warning_code': dividend.warning_code,
        'warning_ack': dividend.warning_ack,
    })


def serialize_dividend_payout(payout):
    return _value({
        'id': payout.pk, 'recipient_id': payout.recipient_id,
        'recipient_name': payout.recipient_name,
        'fund_account_id': payout.fund_account_id,
        'fund_account_name': payout.fund_account.name if payout.fund_account_id else '代收公司收入抵扣',
        'income_reference': payout.income_reference,
        'amount_cny': payout.amount_cny, 'business_date': payout.business_date,
        'note': payout.note, 'operator_id': payout.operator_id,
        'agent_source': payout.agent_source,
        'ledger_transaction_id': payout.ledger_transaction_id,
    })


def serialize_dividend_round(round):
    payouts = list(round.payouts.all())
    allocated = round.total_cny / 2
    partners = []
    for recipient_id, name in ((round.partner_a_id, round.partner_a_name),
                               (round.partner_b_id, round.partner_b_name)):
        paid = sum((p.amount_cny for p in payouts if p.recipient_id == recipient_id), Decimal('0.00'))
        partners.append({'id': recipient_id, 'name': name,
                         'allocated_cny': allocated, 'paid_cny': paid,
                         'pending_cny': allocated - paid})
    return _value({
        'id': round.pk, 'status': round.status, 'total_cny': round.total_cny,
        'business_date': round.business_date, 'note': round.note,
        'operator_id': round.operator_id, 'agent_source': round.agent_source,
        'ledger_transaction_id': round.ledger_transaction_id,
        'partners': partners,
        'pending_cny': sum((p['pending_cny'] for p in partners), Decimal('0.00')),
        'payouts': [serialize_dividend_payout(p) for p in payouts],
    })


def serialize_action(action):
    """Serialize a small actionable item without exposing mutable model state."""
    return _value(action)


def serialize_expense_refund(refund):
    return _value({
        'id': refund.pk, 'expense_id': refund.expense_id,
        'fund_account_id': refund.fund_account_id, 'fund_account_name': refund.fund_account.name,
        'currency': refund.fund_account.currency, 'original_amount': refund.original_amount,
        'amount_cny': refund.amount_cny, 'business_date': refund.business_date,
        'note': refund.note, 'operator_id': refund.operator_id,
        'agent_source': refund.agent_source, 'ledger_transaction_id': refund.ledger_transaction_id,
        'created_at': refund.created_at,
    })
