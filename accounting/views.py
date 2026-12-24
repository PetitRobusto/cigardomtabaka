import json
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Max, Prefetch, Q
from django.http import JsonResponse

from accounting.business_time import moscow_business_date
from accounting.dividend_reads import dividend_summary
from accounting.decorators import staff_json_required
from accounting.guards import Day1IncompleteError, require_day1_completed
from accounting.day1 import (
    Day1Conflict, Day1ValidationError, Day1VersionConflict,
    confirm_day1, get_day1_state, save_day1_draft,
)
from accounting.day1_serializers import serialize_day1_state
from accounting.action_serializers import (
    serialize_dividend, serialize_expense, serialize_purchase_order,
    serialize_dividend_round, serialize_dividend_payout, serialize_expense_refund,
)
from accounting.dividend_round_actions import (
    preview_dividend_round, confirm_dividend_round, record_dividend_payout, record_paid_dividend,
)
from accounting.dividend_actions import (
    DividendActionError, confirm_dividend, create_dividend_draft,
    preview_dividend, update_dividend_draft,
)
from accounting.expense_actions import ExpenseActionError, record_expense, reverse_expense, refund_expense
from accounting.expense_reads import expense_queryset, expense_period
from accounting.fund_receipts import record_fund_receipt, serialize_fund_receipt
from accounting.other_income import record_other_income, reverse_other_income
from accounting.other_income_reads import income_period, income_queryset, serialize_income
from accounting.purchase_actions import (
    PurchaseActionError, cancel_purchase_order, create_purchase_order,
    pay_purchase_order, receive_paid_purchase_order,
    reverse_received_purchase_order, update_purchase_order_draft,
)
from accounting.models import (
    AccountReconciliation, Day1Initialization, Dividend, FundAccount, LedgerPosting,
    LedgerTransaction, Expense, DividendRound, DividendPayout, FundReceipt,
)
from accounting.selectors import (
    account_snapshot, accounting_dashboard, accounting_summary, dashboard_month_stats, monthly_profit,
)
from accounting.monthly_reports import monthly_business_report
from accounting.serializers import serialize_account, serialize_snapshot, serialize_transaction
from accounting.services import (
    LedgerError,
    ReconciliationConflictError,
    _exchange_to_rub_with_result,
    _record_opening_balance_with_result,
    _transfer_same_currency_with_result,
    confirm_reconciliation,
    validate_reconciliation_date,
    create_reconciliation,
    reverse_exchange,
)
from cigars.models import PurchaseOrder, User


class ApiInputError(Exception):
    def __init__(self, message, code='input_error', details=None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


_ERROR_STATUS = {
    'income_not_found': 404,
    'income_has_later_activity': 409,
    'income_reconciled_period': 409,
    'day1_incomplete': 409,
    'insufficient_balance': 409,
    'packaging_review_required': 409,
    'idempotency_conflict': 409,
    'warning_stale': 409,
    'version_conflict': 409,
    'busy': 503,
    'currency_rule': 400,
    'invalid_amount': 400,
    'invalid_money_precision': 400,
    'invalid_category': 400,
    'invalid_business_date': 400,
    'invalid_idempotency_key': 400,
    'invalid_operator': 400,
    'account_not_found': 404,
    'purchase_order_not_found': 404,
    'dividend_not_found': 404,
    'invalid_state': 409,
    'warning_required': 409,
    'payout_exceeded': 409,
    'account_inactive': 409,
    'historical_replay_required': 409,
    'reason_required': 400,
    'already_reversed': 409,
    'expense_not_found': 404,
    'expense_has_refunds': 409,
    'refund_exceeded': 409,
    'refund_currency_mismatch': 400,
    'exchange_not_found': 404,
    'exchange_rate_confirmation_required': 409,
    'exchange_has_later_activity': 409,
    'exchange_has_settlements': 409,
    'exchange_reconciled_period': 409,
    'invalid_exchange_structure': 409,
    'missing_payment': 409,
    'already_received': 409,
    'receipt_already_used': 409,
    'preorder_commitment_conflict': 409,
    'ledger_error': 409,
    'supplier_not_found': 404,
    'cigar_not_found': 404,
    'supplier_required': 409,
    'purchase_total_mismatch': 409,
}


def error_response(error, *, default_status=400):
    """Serialize domain failures with stable code/details and Decimal strings."""
    code = getattr(error, 'code', None)
    if not isinstance(code, str) or not code:
        message = str(error)
        if '请求正在处理中' in message:
            code = 'busy'
        elif '余额不足' in message:
            code = 'insufficient_balance'
        elif '换汇转出账户不能为卢布' in message or '换汇转入账户必须为卢布' in message:
            code = 'currency_rule'
        elif '币种' in message:
            code = 'currency_rule'
        elif '小数位数超出允许精度' in message or '超出范围' in message:
            code = 'invalid_money_precision'
        elif '必须大于零' in message or '必须是有效金额' in message:
            code = 'invalid_amount'
        else:
            code = 'input_error' if isinstance(error, (ApiInputError, ValueError)) else 'ledger_error'
    details = getattr(error, 'details', None)
    if details is None:
        details = {}
    status = _ERROR_STATUS.get(code, default_status)
    message = details.get('message', str(error)) if code == 'preorder_commitment_conflict' else str(error)
    if code == 'insufficient_balance':
        message = '账户余额不足，请先补充余额或选择其他付款账户'
    return JsonResponse(
        {'error': message, 'code': code, 'details': _json_value(details)},
        status=status,
    )

def _json_error(message, *, status=400, code='input_error', details=None):
    """所有内部账失败响应都保留稳定的 error/code/details 外壳。"""
    return JsonResponse({
        'error': str(message), 'code': code, 'details': details or {},
    }, status=status)



def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _serialize_reconciliation(record):
    return {
        'id': record.id,
        'account_id': record.account_id,
        'business_date': record.business_date.isoformat(),
        'system_amount': format(record.system_amount, '.8f'),
        'actual_amount': format(record.actual_amount, '.8f'),
        'difference': format(record.difference, '.8f'),
        'confirmed_balance': format(record.confirmed_balance, '.8f') if record.confirmed_balance is not None else None,
        'status': record.status,
        'operator_id': record.operator_id,
        'confirmer_id': record.confirmer_id,
        'note': record.note,
        'created_at': record.created_at.isoformat(),
        'updated_at': record.updated_at.isoformat(),
    }


def _json_object(request):
    if request.content_type != 'application/json':
        raise ApiInputError('请求体必须是 JSON 对象')
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiInputError('请求体必须是 JSON 对象')
    if not isinstance(payload, dict):
        raise ApiInputError('请求体必须是 JSON 对象')
    return payload


@staff_json_required
def fund_receipts(request):
    try:
        if request.method == 'GET':
            raw_page = request.GET.get('page', '1')
            if not raw_page.isdecimal() or len(raw_page) > 6 or int(raw_page) < 1:
                raise ApiInputError('页码无效')
            page, limit = int(raw_page), 20
            rows = list(FundReceipt.objects.select_related('fund_account', 'ledger_transaction')[(page - 1) * limit:page * limit + 1])
            return JsonResponse({
                'receipts': [serialize_fund_receipt(row) for row in rows[:limit]],
                'page': page, 'next_page': page + 1 if len(rows) > limit else None,
                'contributors': [{'id': user.pk, 'name': user.get_full_name() or user.username}
                                 for user in User.objects.filter(is_active=True).order_by('id')],
            })
        if request.method != 'POST':
            return _json_error('请求方法不支持', status=405, code='method_not_allowed')
        payload = _json_object(request)
        receipt, created = record_fund_receipt(
            contributor_id=_required_id(payload, 'contributor_id'),
            fund_account_id=_required_id(payload, 'fund_account_id'),
            amount_cny=_required_decimal_string(payload, 'amount_cny'),
            business_date=_required_business_date(payload), operator=request.user,
            idempotency_key=_idempotency_key(request), note=_optional_note(payload),
            agent_source=payload.get('agent_source', ''),
        )
        return JsonResponse({'receipt': serialize_fund_receipt(receipt)}, status=201 if created else 200)
    except (ApiInputError, LedgerError, Day1IncompleteError, InvalidOperation, ValueError) as error:
        return error_response(error)


@staff_json_required
def other_incomes(request, income_id=None, action=None):
    try:
        if request.method == 'GET' and action is None:
            if income_id is not None:
                income = income_queryset().filter(pk=income_id).first()
                if income is None:
                    raise LedgerError('其他收入不存在', code='income_not_found')
                return JsonResponse({'income': serialize_income(income)})
            raw_page = request.GET.get('page', '1')
            if not raw_page.isascii() or not raw_page.isdecimal() or len(raw_page) > 6 or int(raw_page) < 1:
                raise ApiInputError('页码无效')
            start = end = None
            month = request.GET.get('month')
            if month:
                if len(month) != 7:
                    raise ApiInputError('month 必须是 YYYY-MM')
                start = date.fromisoformat(f'{month}-01')
                end = date(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
            return JsonResponse(income_period(start=start, end=end, page=int(raw_page)))
        if request.method != 'POST' or (income_id is not None and action != 'reverse'):
            return _json_error('请求方法不支持', status=405, code='method_not_allowed')
        payload = _json_object(request)
        common = dict(business_date=_required_business_date(payload), operator=request.user,
                      idempotency_key=_idempotency_key(request), note=_optional_note(payload),
                      agent_source=payload.get('agent_source', ''))
        if action == 'reverse':
            reversal, created = reverse_other_income(income_id=income_id, **common)
            income = income_queryset().get(pk=reversal.income_id)
        else:
            income, created = record_other_income(
                category=payload.get('category'), fund_account_id=_required_id(payload, 'fund_account_id'),
                amount=_required_decimal_string(payload, 'amount'),
                exchange_rate=_required_decimal_string(payload, 'exchange_rate') if 'exchange_rate' in payload else None,
                rate_source=payload.get('rate_source', ''), reference=payload.get('reference', ''),
                zero_book_value_confirmed=payload.get('zero_book_value_confirmed', False), **common,
                subcategory=payload.get('subcategory', ''), recognition_confirmed=payload.get('recognition_confirmed', False),
            )
            income = income_queryset().get(pk=income.pk)
        return JsonResponse({'income': serialize_income(income)}, status=201 if created else 200)
    except OperationalError:
        return _busy_response()
    except (ApiInputError, LedgerError, Day1IncompleteError, InvalidOperation, ValueError) as error:
        return error_response(error)


@staff_json_required
def operating_loans(request):
    from .operating_loans import loan_register, record_loan
    try:
        if request.method == 'GET':
            return JsonResponse(loan_register())
        if request.method == 'POST':
            command, created = record_loan(_json_object(request), request.user, _idempotency_key(request))
            return JsonResponse({'command_id': command.pk}, status=201 if created else 200)
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    except OperationalError:
        return _busy_response()
    except (ApiInputError, LedgerError, Day1IncompleteError, ValueError) as error:
        return error_response(error)


def _idempotency_key(request):
    key = request.headers.get('Idempotency-Key', '').strip()
    if not key:
        raise ApiInputError('幂等键不能为空')
    if len(key) > 128:
        raise ApiInputError('幂等键长度不能超过128个字符')
    return key


def _if_match_version(request):
    """Use the shared draft version to prevent silent operator overwrites."""
    raw = request.headers.get('If-Match', '').strip()
    if not raw:
        raise ApiInputError('If-Match 版本不能为空')
    # Bound the input before int() to avoid Python's huge-integer conversion limit.
    if len(raw) > 19 or not raw.isdecimal():
        raise ApiInputError('If-Match 版本无效')
    value = int(raw)
    if value < 0:
        raise ApiInputError('If-Match 版本无效')
    return value


def _required_id(payload, field_name):
    value = payload.get(field_name)
    if type(value) is int:
        parsed = value
    elif isinstance(value, str) and value.isdecimal():
        if len(value) > 19:
            raise ApiInputError(f'{field_name}无效')
        try:
            parsed = int(value)
        except ValueError:
            raise ApiInputError(f'{field_name}无效')
    else:
        raise ApiInputError(f'{field_name}无效')
    if not 1 <= parsed <= 9223372036854775807:
        raise ApiInputError(f'{field_name}无效')
    return parsed


def _optional_note(payload):
    """动作备注只接受文本，避免容器值被数据库隐式字符串化。"""
    value = payload.get('note', '')
    if not isinstance(value, str):
        raise ApiInputError(
            'note 必须是字符串', details={'note': '必须是字符串'},
        )
    return value


def _required_decimal_string(payload, field_name):
    value = payload.get(field_name)
    if not isinstance(value, str):
        raise ApiInputError(f'{field_name}必须是金额字符串')
    try:
        decimal_value = Decimal(value)
    except InvalidOperation:
        raise ApiInputError(f'{field_name}必须是有效金额')
    if not decimal_value.is_finite():
        raise ApiInputError(f'{field_name}必须是有效金额')
    return decimal_value


def _required_business_date(payload):
    value = payload.get('business_date')
    return _parse_iso_date(value, 'business_date')


def _parse_iso_date(value, field_name):
    if not isinstance(value, str):
        raise ApiInputError(f'{field_name}无效')
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiInputError(f'{field_name}无效')


def _parse_optional_iso_date(value, field_name):
    if value in (None, ''):
        return None
    return _parse_iso_date(value, field_name)


def _transaction_response(ledger_transaction, status=200):
    accounts = {
        posting.account_id: posting.account
        for posting in ledger_transaction.postings.select_related('account').all()
        if posting.account_id is not None
    }
    return JsonResponse({
        'transaction': serialize_transaction(ledger_transaction),
        'snapshots': [serialize_snapshot(account) for _, account in sorted(accounts.items())],
    }, status=status)


def _description(payload):
    value = payload.get('description', '')
    if not isinstance(value, str):
        raise ApiInputError('description无效')
    return value


def _day1_error_response(error):
    """Map domain failures to a stable API shape for the setup wizard."""
    if isinstance(error, Day1VersionConflict):
        return JsonResponse({
            'error': str(error), 'code': 'version_conflict',
            'details': {},
        }, status=409)
    if isinstance(error, Day1Conflict):
        conflicts = list(error.conflicts)
        return JsonResponse({
            'error': str(error), 'code': 'day1_conflict',
            'conflicts': conflicts, 'details': {'conflicts': conflicts},
        }, status=409)
    if isinstance(error, Day1ValidationError):
        return JsonResponse({
            'error': str(error),
            'code': 'validation_error',
            'details': error.details or {},
        }, status=400)
    return _json_error(error)


@staff_json_required
def day1_status(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    return JsonResponse(serialize_day1_state(get_day1_state()))


@staff_json_required
def day1_draft(request):
    if request.method != 'PUT':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        saved = save_day1_draft(
            payload=_json_object(request),
            expected_version=_if_match_version(request),
            operator=request.accounting_operator,
        )
        # Re-read with prefetched children so the response exactly matches GET.
        return JsonResponse(serialize_day1_state(get_day1_state() or saved))
    except (ApiInputError, Day1ValidationError, Day1VersionConflict, Day1Conflict) as error:
        return _day1_error_response(error)
    except OperationalError:
        return _json_error('账务系统繁忙，请重试', status=503, code='busy')


@staff_json_required
def day1_confirm(request):
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        version = payload.get('version')
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            raise ApiInputError('version 无效')
        confirm_day1(
            expected_version=version,
            operator=request.accounting_operator,
            idempotency_key=_idempotency_key(request),
        )
        return JsonResponse(serialize_day1_state(get_day1_state()))
    except (ApiInputError, Day1ValidationError, Day1VersionConflict, Day1Conflict) as error:
        return _day1_error_response(error)
    except OperationalError:
        return _json_error('账务系统繁忙，请重试', status=503, code='busy')


@staff_json_required
def dashboard(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    initialization = get_day1_state()
    status = initialization.status if initialization else 'not_started'
    if status != 'completed':
        # Unknown opening values must remain null instead of looking like real zeros.
        return JsonResponse({
            'requires_day1': True,
            'day1_status': status,
            'stats': {
                'total_funds_cny': None,
                'customer_prepayments_cny': None,
                'dividend_payable_cny': None,
                'net_assets_cny': None,
                'operating_assets_cny': None,
                'cny_funds_total': None,
                'rub_exchange_rate': None,
                'inventory_book_cost_cny': None,
                'purchase_in_transit_cny': None,
                'accounts_receivable_cny': None,
                'pending_collection_cny': None,
                'pending_collection_order_count': None,
                'month_net_profit_cny': None,
            },
            'accounts': [],
            'monthly_profit': None,
            'reconciliation': {'pending_count': 0, 'latest': []},
        })
    # Accounting periods follow the Moscow operation, not Django's site timezone.
    data = accounting_dashboard(as_of=moscow_business_date())
    return JsonResponse(_json_value({
        'requires_day1': False,
        'day1_status': status,
        **data,
    }))


@staff_json_required
def accounts(request):
    if request.method == 'GET':
        accounts = FundAccount.objects.select_related('custodian').annotate(
            last_reconciled_on=Max('reconciliations__business_date', filter=Q(
                reconciliations__status=AccountReconciliation.Status.CONFIRMED,
            )),
        )
        return JsonResponse({'accounts': [
            {**serialize_account(account), 'last_reconciled_on': account.last_reconciled_on}
            for account in accounts
        ]})
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')

    try:
        payload = _json_object(request)
        key = _idempotency_key(request)
        name = payload.get('name')
        currency = payload.get('currency')
        if not isinstance(name, str) or not name.strip():
            raise ApiInputError('账户名称不能为空')
        if currency not in FundAccount.Currency.values:
            raise ApiInputError('账户币种无效')

        custodian_id = payload.get('custodian_id')
        if custodian_id is not None:
            try:
                custodian_id = _required_id(payload, 'custodian_id')
                custodian = User.objects.get(pk=custodian_id)
            except User.DoesNotExist:
                raise ApiInputError('保管人不存在')
        else:
            custodian = None

        existing = FundAccount.objects.filter(creation_idempotency_key=key).first()
        if existing is not None:
            if (existing.name, existing.currency, existing.custodian_id) != (name, currency, custodian_id):
                raise ApiInputError('幂等键已用于不同账户请求')
            return JsonResponse({'account': serialize_account(existing)})

        try:
            with transaction.atomic():
                account = FundAccount.objects.create(
                    name=name,
                    currency=currency,
                    custodian=custodian,
                    creation_idempotency_key=key,
                )
        except IntegrityError:
            existing = FundAccount.objects.filter(creation_idempotency_key=key).first()
            if existing is not None:
                if (existing.name, existing.currency, existing.custodian_id) != (name, currency, custodian_id):
                    raise ApiInputError('幂等键已用于不同账户请求')
                return JsonResponse({'account': serialize_account(existing)})
            raise ApiInputError('账户名称已存在')
        return JsonResponse({'account': serialize_account(account)}, status=201)
    except ApiInputError as error:
        return error_response(error)


@staff_json_required
def account_detail(request, account_id):
    """账户只允许改名或停用，币种一旦产生流水就必须保持不变。"""
    if request.method != 'PATCH':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        account = FundAccount.objects.get(pk=account_id)
        if 'currency' in payload:
            raise ApiInputError('账户币种不能修改')
        update_fields = []
        if 'name' in payload:
            name = payload.get('name')
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
                raise ApiInputError('账户名称不能为空且不能超过120个字符')
            account.name = name.strip()
            update_fields.append('name')
        if 'is_active' in payload:
            if not isinstance(payload['is_active'], bool):
                raise ApiInputError('账户启用状态无效')
            account.is_active = payload['is_active']
            update_fields.append('is_active')
        if not update_fields:
            raise ApiInputError('没有可修改的账户字段')
        try:
            with transaction.atomic():
                account.save(update_fields=update_fields)
        except IntegrityError:
            raise ApiInputError('账户名称已存在')
        return JsonResponse({'account': serialize_account(account)})
    except FundAccount.DoesNotExist:
        return error_response(ApiInputError('资金账户不存在', code='account_not_found'))
    except ApiInputError as error:
        return error_response(error)

@staff_json_required


def opening_balances(request):
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        key = _idempotency_key(request)
        account = FundAccount.objects.get(pk=_required_id(payload, 'account_id'))
        result = _record_opening_balance_with_result(
            account=account,
            original_amount=_required_decimal_string(payload, 'original_amount'),
            cny_book_cost=_required_decimal_string(payload, 'cny_book_cost'),
            equity_category=payload.get('equity_category'),
            business_date=_required_business_date(payload),
            operator=request.accounting_operator,
            idempotency_key=key,
        )
        return _transaction_response(result.transaction, status=201 if result.created else 200)
    except (ApiInputError, LedgerError, FundAccount.DoesNotExist, InvalidOperation, ValueError) as error:
        return error_response(error)


@staff_json_required
def exchanges(request, exchange_id=None, action=None):
    if action == 'reverse':
        if request.method != 'POST':
            return _json_error('请求方法不支持', status=405, code='method_not_allowed')
        try:
            payload = _json_object(request)
            reason = _optional_note(payload).strip()
            if not reason:
                raise ApiInputError('回撤原因不能为空', code='reason_required')
            reversal = reverse_exchange(
                exchange_id=exchange_id,
                business_date=_required_business_date(payload),
                operator=request.accounting_operator,
                idempotency_key=_idempotency_key(request),
                reason=reason,
            )
            return _transaction_response(reversal)
        except OperationalError:
            return _busy_response()
        except (ApiInputError, LedgerError, InvalidOperation, ValueError, Day1IncompleteError) as error:
            return error_response(error)
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        key = _idempotency_key(request)
        exchange = _exchange_to_rub_with_result
        extra = {}
        if (action == 'partial') != ('partial_payment' in payload):
            raise ApiInputError('换汇结算方式与请求不符', code='input_error')
        if action == 'partial':
            from .exchange_payables import exchange_with_payable
            exchange = exchange_with_payable
            extra['partial_payment'] = payload['partial_payment']
        result = exchange(
            **extra,
            rate_confirmation=payload.get('rate_confirmation'),
            source_account=FundAccount.objects.get(pk=_required_id(payload, 'source_account_id')),
            rub_account=FundAccount.objects.get(pk=_required_id(payload, 'rub_account_id')),
            source_amount=_required_decimal_string(payload, 'source_amount'),
            rub_amount=_required_decimal_string(payload, 'rub_amount'),
            business_date=_required_business_date(payload),
            operator=request.accounting_operator,
            idempotency_key=key,
            description=_description(payload),
        )
        return _transaction_response(result.transaction, status=201 if result.created else 200)
    except OperationalError:
        return _busy_response()
    except FundAccount.DoesNotExist:
        return error_response(
            ApiInputError('资金账户不存在', code='account_not_found'),
        )
    except (ApiInputError, LedgerError, InvalidOperation, ValueError, Day1IncompleteError) as error:
        return error_response(error)


@staff_json_required
def transfers(request):
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        key = _idempotency_key(request)
        result = _transfer_same_currency_with_result(
            source_account=FundAccount.objects.get(pk=_required_id(payload, 'source_account_id')),
            target_account=FundAccount.objects.get(pk=_required_id(payload, 'target_account_id')),
            amount=_required_decimal_string(payload, 'amount'),
            business_date=_required_business_date(payload),
            operator=request.accounting_operator,
            idempotency_key=key,
            description=_description(payload),
        )
        return _transaction_response(result.transaction, status=201 if result.created else 200)
    except FundAccount.DoesNotExist:
        return error_response(
            ApiInputError('资金账户不存在', code='account_not_found'),
        )
    except (ApiInputError, LedgerError, InvalidOperation, ValueError) as error:
        return error_response(error)


@staff_json_required
def overview(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    accounts = FundAccount.objects.filter(is_active=True).select_related('custodian')
    return JsonResponse({
        'accounts': [serialize_snapshot(account) for account in accounts],
    })


def _read_page(request):
    value = request.GET.get('page', '1')
    if not value.isascii() or not value.isdecimal() or len(value) > 6 or int(value) < 1:
        raise ApiInputError('页码无效')
    return int(value)


def _page_response(records, page, limit, key, serialize):
    start = (page - 1) * limit
    rows = list(records[start:start + limit + 1])
    return JsonResponse({
        key: [serialize(row) for row in rows[:limit]],
        'page': page, 'next_page': page + 1 if len(rows) > limit else None,
    })


@staff_json_required
def transactions(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        raw_limit = request.GET.get('limit', '100')
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            raise ApiInputError('limit 必须是整数')
        if not 1 <= limit <= 500:
            raise ApiInputError('limit 必须在1到500之间')
        records = LedgerTransaction.objects.select_related('operator', 'reversed_by', 'loanevent__loan__handler').prefetch_related(
            Prefetch('postings', queryset=LedgerPosting.objects.select_related('account').order_by('id')),
        )
        account_id = request.GET.get('account_id')
        if account_id is not None:
            records = records.filter(postings__account_id=_required_id({'account_id': account_id}, 'account_id'))
        transaction_type = request.GET.get('transaction_type')
        if transaction_type is not None:
            if transaction_type not in LedgerTransaction.TransactionType.values:
                raise ApiInputError('transaction_type无效')
            records = records.filter(transaction_type=transaction_type)
        date_from = request.GET.get('business_date_from')
        date_to = request.GET.get('business_date_to')
        if date_from is not None:
            date_from = _parse_iso_date(date_from, 'business_date_from')
            records = records.filter(business_date__gte=date_from)
        if date_to is not None:
            date_to = _parse_iso_date(date_to, 'business_date_to')
            records = records.filter(business_date__lte=date_to)
        if date_from is not None and date_to is not None and date_from > date_to:
            raise ApiInputError('business_date范围无效')
        if request.GET.get('activity') == '1':
            records = records.exclude(effective_sequence=None).distinct().order_by(
                '-business_date', '-effective_sequence', '-id',
            )
            return _page_response(records, _read_page(request), limit, 'transactions', lambda row: {
                **serialize_transaction(row, activity=True),
                'label': '期初亏损调整' if row.source_type == 'loan_opening_loss' else row.get_transaction_type_display(),
            })
        # 旧流水接口保持时间正序。工作台按最新业务日分页，冲正状态已附在原换汇记录上。
        if 'page' in request.GET:
            if transaction_type == LedgerTransaction.TransactionType.EXCHANGE:
                records = records.exclude(source_type='ledger_reversal')
            records = records.distinct().order_by('-business_date', '-effective_sequence', '-id')
            return _page_response(records, _read_page(request), limit, 'transactions', serialize_transaction)
        records = records.distinct().order_by(
            'business_date', 'effective_sequence', 'id',
        )[:limit]
        return JsonResponse({'transactions': [serialize_transaction(record) for record in records]})
    except (ApiInputError, InvalidOperation, ValueError) as error:
        return error_response(error)


@staff_json_required
def monthly_profit_report(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    value = request.GET.get('month')
    try:
        if not isinstance(value, str) or len(value) != 7:
            raise ValueError
        month = date.fromisoformat(f'{value}-01')
        return JsonResponse(_json_value(monthly_profit(month=month)))
    except (TypeError, ValueError):
        return _json_error('month 必须是 YYYY-MM')


def _report_month(request):
    value = request.GET.get('month', '')
    try:
        month = date.fromisoformat(f'{value}-01')
        if month.isoformat()[:7] == value:
            return month
    except ValueError:
        pass
    raise ValueError('month 必须是 YYYY-MM')


@staff_json_required
@transaction.atomic
def dashboard_month_stats_view(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        month = _report_month(request)
        opening_date = Day1Initialization.objects.filter(
            singleton_key='company', status=Day1Initialization.Status.COMPLETED,
        ).values_list('business_date', flat=True).first()
        result = dashboard_month_stats(month=month, today=moscow_business_date(), opening_date=opening_date)
        return JsonResponse(_json_value(result))
    except ValueError as error:
        return _json_error(str(error))


@staff_json_required
@transaction.atomic
def monthly_business_report_view(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        month = _report_month(request)
        return JsonResponse(_json_value(monthly_business_report(month=month)))
    except (TypeError, ValueError) as error:
        return _json_error(str(error) or 'month 必须是 YYYY-MM')


@staff_json_required
def summary_report(request):
    if request.method != 'GET':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        as_of = _parse_iso_date(request.GET.get('as_of'), 'as_of')
        return JsonResponse(_json_value(accounting_summary(as_of=as_of)))
    except (ApiInputError, TypeError, ValueError) as error:
        return error_response(error)


@staff_json_required
def reconciliations(request):
    if request.method == 'GET':
        if 'account_id' in request.GET or 'business_date' in request.GET:
            try:
                require_day1_completed()
                day = _required_business_date(request.GET)
                validate_reconciliation_date(day)
                account = FundAccount.objects.get(pk=_required_id(request.GET, 'account_id'))
                existing = AccountReconciliation.objects.filter(account=account, business_date=day).first()
                snapshot = account_snapshot(account, as_of_business_date=day)
                return JsonResponse({
                    'system_amount': format(snapshot.original_balance, '.8f'),
                    'reconciliation': _serialize_reconciliation(existing) if existing else None,
                })
            except FundAccount.DoesNotExist:
                return _json_error('资金账户不存在', status=404, code='account_not_found')
            except (ApiInputError, LedgerError, Day1IncompleteError, ValueError) as error:
                return error_response(error)
        raw_limit = request.GET.get('limit', '50')
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return _json_error('limit 必须是整数')
        if not 1 <= limit <= 500:
            return _json_error('limit 必须在1到500之间')
        records = AccountReconciliation.objects.select_related('account', 'operator')
        status = request.GET.get('status')
        if status is not None:
            if status not in AccountReconciliation.Status.values:
                return _json_error('对账状态无效')
            records = records.filter(status=status)
        month = request.GET.get('month')
        if month is not None:
            try:
                start = date.fromisoformat(f'{month}-01')
                if start.strftime('%Y-%m') != month:
                    raise ValueError
            except ValueError:
                return _json_error('月份无效')
            records = records.filter(business_date__year=start.year, business_date__month=start.month)
        try:
            page = _read_page(request)
        except ApiInputError as error:
            return _json_error(str(error))
        return _page_response(records.order_by('-business_date', '-id'), page, limit,
                              'reconciliations', _serialize_reconciliation)
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        key = _idempotency_key(request)
        note = payload.get('note', '')
        if not isinstance(note, str):
            raise ApiInputError('note无效')
        quick = payload.get('confirm_if_matched', False)
        if type(quick) is not bool:
            raise ApiInputError('confirm_if_matched 必须是布尔值')
        result = create_reconciliation(
            confirm_if_matched=quick,
            account=FundAccount.objects.get(pk=_required_id(payload, 'account_id')),
            business_date=_required_business_date(payload),
            actual_amount=_required_decimal_string(payload, 'actual_amount'),
            operator=request.accounting_operator,
            idempotency_key=key,
            note=note,
            return_result=True,
        )
        return JsonResponse({'reconciliation': _serialize_reconciliation(result.reconciliation)}, status=201 if result.created else 200)
    except ReconciliationConflictError as error:
        return _json_error(error, status=409, code='reconciliation_conflict')
    except OperationalError:
        return _json_error('账务系统繁忙，请重试', status=503, code='busy')
    except FundAccount.DoesNotExist:
        return error_response(
            ApiInputError('资金账户不存在', code='account_not_found'),
        )
    except (ApiInputError, LedgerError, Day1IncompleteError, InvalidOperation, ValueError) as error:
        return error_response(error)


@staff_json_required
def reconciliation_confirm(request, reconciliation_id):
    if request.method != 'POST':
        return _json_error('请求方法不支持', status=405, code='method_not_allowed')
    try:
        payload = _json_object(request)
        result = confirm_reconciliation(
            actual_amount=_required_decimal_string(payload, 'actual_amount'),
            reconciliation_id=reconciliation_id,
            operator=request.accounting_operator,
            idempotency_key=_idempotency_key(request),
            return_result=True,
        )
        return JsonResponse({'reconciliation': _serialize_reconciliation(result.reconciliation)})
    except ReconciliationConflictError as error:
        return _json_error(error, status=409, code='reconciliation_conflict')
    except OperationalError:
        return _json_error('账务系统繁忙，请重试', status=503, code='busy')
    except (ApiInputError, LedgerError, Day1IncompleteError, InvalidOperation, ValueError) as error:
        return error_response(error)


def _action_failure(error):
    """Map action-domain errors without allowing HTML responses to escape."""
    return error_response(error, default_status=400)


_DIVIDEND_ROUND_MESSAGES = {
    'income_reference_required': '请填写代收凭据编号或原记录的唯一标识',
    'income_reference_used': '该凭据已登记为收入或已用于分红抵扣',
    'uneven_split': '总额必须能精确到分各分 50%（例如 100.02 元）',
    'recipient_same': '请选择两位不同的领取人',
    'invalid_recipient': '领取人必须是启用用户，并属于该分红轮次',
    'payout_exceeded': '领取金额超过该人的剩余待领金额',
    'warning_stale': '利润或预览请求已变化，请重新预览后确认',
    'warning_required': '请核实并明确确认未分配利润不足的提示',
    'invalid_business_date': '业务日期无效；领取不能早于分配日期',
    'invalid_amount': '请输入大于零的有效人民币金额',
    'invalid_paid_amounts': '请同时填写两人的实领金额，可为零且不能超过各自应分，至少一人已领取',
    'invalid_money_precision': '人民币金额最多保留两位小数，且不能超出范围',
    'insufficient_balance': '公司付款账户余额不足',
    'currency_rule': '分红领取只能使用人民币公司账户',
    'account_inactive': '公司付款账户已停用',
    'invalid_operator': '操作人必须是启用的真实工作人员',
    'idempotency_conflict': '同一操作编号的请求或原记录不一致，请核实后重试',
    'dividend_not_found': '分红轮次不存在',
    'account_not_found': '公司付款账户不存在',
    'invalid_agent_source': 'Agent 来源必须是不超过 128 字符的文本',
}


def _rounds_queryset():
    return DividendRound.objects.prefetch_related(Prefetch(
        'payouts', queryset=DividendPayout.objects.select_related('fund_account'),
    ))


@staff_json_required
def dividend_round_action(request, round_id=None, action=None):
    if request.method != ('GET' if action is None else 'POST'):
        return _json_error('不支持此请求方法', status=405, code='method_not_allowed')
    try:
        if action is None:
            raw_page = request.GET.get('page', '1')
            if not raw_page.isascii() or not raw_page.isdigit() or len(raw_page) > 9 or int(raw_page) < 1:
                raise ApiInputError('页码无效')
            page = int(raw_page)
            rows = _rounds_queryset()
            legacy = Dividend.objects.order_by('-id')
            month = request.GET.get('month')
            if month is not None:
                try:
                    if len(month) != 7:
                        raise ValueError
                    start = date.fromisoformat(f'{month}-01')
                    end = date(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
                except ValueError as error:
                    raise ApiInputError('月份无效') from error
                paid_in_month = DividendPayout.objects.filter(business_date__gte=start, business_date__lt=end)
                rows = rows.filter(Q(business_date__gte=start, business_date__lt=end)
                                   | Q(pk__in=paid_in_month.values('round_id')))
                legacy = legacy.filter(business_date__gte=start, business_date__lt=end)
            latest = _rounds_queryset().order_by('-id').first()
            latest_payouts = list(latest.payouts.all()) if latest else []
            account_ids = {p.fund_account_id for p in latest_payouts if p.fund_account_id}
            count = rows.count()
            return JsonResponse({
                'summary': dividend_summary(),
                'rounds': [serialize_dividend_round(row) for row in rows[(page - 1) * 20:page * 20]],
                'count': count, 'next_page': page + 1 if page * 20 < count else None,
                'recipients': [{'id': user.pk, 'name': user.get_full_name() or user.username}
                               for user in User.objects.filter(is_active=True).order_by('id')],
                'legacy_dividends': [serialize_dividend(row) for row in legacy[:50]],
                'defaults': {
                    'partner_a_id': latest.partner_a_id if latest else None,
                    'partner_b_id': latest.partner_b_id if latest else None,
                    'fund_account_id': next(iter(account_ids)) if len(account_ids) == 1 else None,
                },
            })
        payload = _json_object(request)
        common = {
            'total_cny': payload.get('total_cny'),
            'partner_a_id': payload.get('partner_a_id'),
            'partner_b_id': payload.get('partner_b_id'),
            'business_date': payload.get('business_date'),
            'note': _optional_note(payload), 'agent_source': payload.get('agent_source', ''),
        }
        if action == 'preview':
            return JsonResponse({'preview': preview_dividend_round(operator=request.accounting_operator, **common)})
        if action == 'record':
            paid_amounts = {name: payload[name] for name in ('partner_a_paid_cny', 'partner_b_paid_cny') if name in payload}
            round = record_paid_dividend(
                operator=request.accounting_operator, idempotency_key=_idempotency_key(request),
                fund_account_id=payload.get('fund_account_id'),
                warning_fingerprint=payload.get('warning_fingerprint', ''),
                warning_ack=payload.get('warning_ack', False), **common, **paid_amounts,
            )
            return JsonResponse({'round': serialize_dividend_round(_rounds_queryset().get(pk=round.pk))}, status=201)
        if action == 'confirm':
            round = confirm_dividend_round(
                operator=request.accounting_operator, idempotency_key=_idempotency_key(request),
                warning_fingerprint=payload.get('warning_fingerprint'),
                warning_ack=payload.get('warning_ack'), **common,
            )
            return JsonResponse({'round': serialize_dividend_round(_rounds_queryset().get(pk=round.pk))}, status=201)
        if action == 'income-offset' and payload.get('confirmed_unrecognized_income') is not True:
            raise ApiInputError('请核实该笔公司收入尚未确认')
        payout = record_dividend_payout(
            income_offset=action == 'income-offset',
            income_reference=payload.get('income_reference'),
            round_id=round_id, recipient_id=payload.get('recipient_id'),
            fund_account_id=payload.get('fund_account_id'), amount_cny=payload.get('amount_cny'),
            business_date=payload.get('business_date'), note=_optional_note(payload),
            agent_source=payload.get('agent_source', ''), operator=request.accounting_operator,
            idempotency_key=_idempotency_key(request),
        )
        return JsonResponse({
            'round': serialize_dividend_round(_rounds_queryset().get(pk=payout.round_id)),
            'payout': serialize_dividend_payout(payout),
        }, status=201)
    except OperationalError:
        return _busy_response()
    except (ApiInputError, DividendActionError, LedgerError, ValueError, TypeError) as error:
        code = getattr(error, 'code', None)
        if code in _DIVIDEND_ROUND_MESSAGES:
            return _json_error(_DIVIDEND_ROUND_MESSAGES[code], status=_ERROR_STATUS.get(code, 400),
                               code=code, details=_json_value(getattr(error, 'details', {})))
        return _action_failure(error)


def _busy_response():
    return JsonResponse(
        {'error': '账务系统繁忙，请重试', 'code': 'busy', 'details': {}}, status=503,
    )


def _action_version(request, payload):
    value = payload.get('expected_version')
    if value is None and request.headers.get('If-Match'):
        value = _if_match_version(request)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ApiInputError('expected_version 无效', code='version_conflict')
    if request.headers.get('If-Match') and value != _if_match_version(request):
        raise ApiInputError('expected_version 与 If-Match 不一致', code='version_conflict')
    return value


@staff_json_required
def actions(request):
    """List pending actions; writes use their dedicated service endpoints."""
    if request.method != 'GET':
        return JsonResponse(
            {'error': '请求方法不支持', 'code': 'method_not_allowed', 'details': {}},
            status=405,
        )
    return JsonResponse({
        # 已到货采购单保留在动作中心，便于发现录错后执行受控撤销。
        'purchases': [serialize_purchase_order(row) for row in PurchaseOrder.objects.filter(
            status__in=(
                PurchaseOrder.Status.DRAFT,
                PurchaseOrder.Status.IN_TRANSIT,
                PurchaseOrder.Status.RECEIVED,
            ),
        ).select_related('supplier').prefetch_related('items__cigar', 'items__accessory__images')[:50]],
        'dividends': [serialize_dividend(row) for row in Dividend.objects.filter(status=Dividend.Status.DRAFT)[:50]],
    })


@staff_json_required
def purchase_action(request, purchase_id=None, action=None):
    allowed = {'POST'} if purchase_id is None or action else {'PATCH'}
    if request.method not in allowed:
        return JsonResponse({'error': '请求方法不支持', 'code': 'method_not_allowed', 'details': {}}, status=405)
    try:
        payload = _json_object(request)
        key = _idempotency_key(request)
        if purchase_id is None:
            if request.method != 'POST':
                raise ApiInputError('请求方法不支持')
            order = create_purchase_order(
                supplier_id=payload.get('supplier_id'), items=payload.get('items'),
                business_date=_parse_optional_iso_date(payload.get('business_date'), 'business_date'),
                operator=request.accounting_operator, idempotency_key=key,
                expected_version=payload.get('expected_version'), note=_optional_note(payload),
                exchange_rate=payload.get('exchange_rate'),
            )
            return JsonResponse({'purchase_order': serialize_purchase_order(order)}, status=201)
        if action == 'pay':
            result = pay_purchase_order(
                purchase_order_id=purchase_id, rub_account_id=payload.get('rub_account_id'),
                business_date=_parse_iso_date(payload.get('business_date'), 'business_date'),
                operator=request.accounting_operator, idempotency_key=key,
            )
            return JsonResponse({'purchase_order': serialize_purchase_order(result.purchase_order)})
        if action == 'receive':
            batches = receive_paid_purchase_order(
                purchase_order_id=purchase_id, business_date=_parse_iso_date(payload.get('business_date'), 'business_date'),
                operator=request.accounting_operator, idempotency_key=key, note=_optional_note(payload),
            )
            return JsonResponse({'purchase_batches': [batch.pk for batch in batches]})
        if action == 'reverse-receive':
            reverse_received_purchase_order(
                purchase_order_id=purchase_id,
                business_date=_parse_iso_date(payload.get('business_date'), 'business_date'),
                operator=request.accounting_operator,
                idempotency_key=key,
                reason=_optional_note(payload),
            )
            order = PurchaseOrder.objects.prefetch_related('items__cigar', 'items__accessory__images').get(pk=purchase_id)
            return JsonResponse({'purchase_order': serialize_purchase_order(order)})
        if action == 'cancel':
            order = cancel_purchase_order(
                purchase_order_id=purchase_id, operator=request.accounting_operator,
                idempotency_key=key, expected_version=_action_version(request, payload), note=_optional_note(payload),
            )
            return JsonResponse({'purchase_order': serialize_purchase_order(order)})
        if request.method == 'PATCH':
            update_kwargs = {
                'purchase_order_id': purchase_id,
                'items': payload.get('items'),
                'expected_version': _action_version(request, payload),
                'idempotency_key': key,
                'operator': request.accounting_operator,
                'note': _optional_note(payload),
            }
            if 'supplier_id' in payload:
                update_kwargs['supplier_id'] = payload.get('supplier_id')
            if 'business_date' in payload:
                update_kwargs['business_date'] = _parse_optional_iso_date(
                    payload.get('business_date'), 'business_date',
                )
            order = update_purchase_order_draft(
                **update_kwargs,
            )
            return JsonResponse({'purchase_order': serialize_purchase_order(order)})
        raise ApiInputError('采购动作无效')
    except OperationalError:
        return _busy_response()
    except (ApiInputError, PurchaseActionError, LedgerError, ValueError, TypeError) as error:
        return _action_failure(error)


@staff_json_required
def expense_action(request, expense_id=None, action=None):
    if request.method == 'GET' and expense_id is None:
        try:
            raw_limit = request.GET.get('limit', '100')
            try:
                limit = int(raw_limit)
            except (TypeError, ValueError):
                raise ApiInputError('limit 必须是整数')
            if not 1 <= limit <= 500:
                raise ApiInputError('limit 必须在1到500之间')
            raw_page = request.GET.get('page', '1')
            if not raw_page.isascii() or not raw_page.isdigit() or len(raw_page) > 9 or int(raw_page) < 1:
                raise ApiInputError('页码无效')
            page = int(raw_page)
            month_start = next_month = None
            month = request.GET.get('month')
            if month:
                try:
                    month_start = date.fromisoformat(f'{month}-01')
                except ValueError as error:
                    raise ApiInputError('month 必须是 YYYY-MM') from error
                next_month = date(month_start.year + (month_start.month == 12), 1 if month_start.month == 12 else month_start.month + 1, 1)
            return JsonResponse(expense_period(start=month_start, end=next_month, limit=limit, page=page))
        except (ApiInputError, ValueError) as error:
            return error_response(error)
    if expense_id is not None:
        if action is None and request.method == 'GET':
            expense = expense_queryset().filter(pk=expense_id).first()
            if expense is None:
                return _action_failure(ExpenseActionError('expense_not_found'))
            return JsonResponse({'expense': serialize_expense(expense)})
        if action not in ('reverse', 'refund') or request.method != 'POST':
            return JsonResponse({'error': '请求方法不支持', 'code': 'method_not_allowed', 'details': {}}, status=405)
        try:
            payload = _json_object(request)
            if action == 'refund':
                refund = refund_expense(
                    expense_id=expense_id, amount=payload.get('amount'),
                    fund_account_id=payload.get('fund_account_id'),
                    business_date=_parse_iso_date(payload.get('business_date'), 'business_date'),
                    operator=request.accounting_operator, idempotency_key=_idempotency_key(request),
                    note=_optional_note(payload), agent_source=payload.get('agent_source', ''),
                )
                return JsonResponse({
                    'refund': serialize_expense_refund(refund),
                    'expense': serialize_expense(expense_queryset().get(pk=expense_id)),
                }, status=201)
            expense = reverse_expense(
                expense_id=expense_id,
                business_date=_parse_iso_date(payload.get('business_date'), 'business_date'),
                operator=request.accounting_operator,
                idempotency_key=_idempotency_key(request),
                reason=_optional_note(payload),
            )
            expense = Expense.objects.select_related('fund_account', 'ledger_transaction', 'ledger_transaction__reversed_by').get(pk=expense.pk)
            return JsonResponse({'expense': serialize_expense(expense)})
        except OperationalError:
            return _busy_response()
        except (ApiInputError, ExpenseActionError, LedgerError, ValueError, TypeError) as error:
            return _action_failure(error)
    if request.method != 'POST':
        return JsonResponse({'error': '请求方法不支持', 'code': 'method_not_allowed', 'details': {}}, status=405)
    try:
        payload = _json_object(request)
        expense = record_expense(
            category=payload.get('category'), subcategory=payload.get('subcategory', ''), amount=payload.get('amount'), fund_account_id=payload.get('fund_account_id'),
            business_date=_parse_iso_date(payload.get('business_date'), 'business_date'), operator=request.accounting_operator,
            idempotency_key=_idempotency_key(request), note=_optional_note(payload),
        )
        return JsonResponse({'expense': serialize_expense(expense)}, status=201)
    except OperationalError:
        return _busy_response()
    except (ApiInputError, ExpenseActionError, LedgerError, ValueError, TypeError) as error:
        return _action_failure(error)


@staff_json_required
def dividend_action(request, dividend_id=None, action=None):
    if dividend_id is None:
        allowed = {'GET', 'POST'}
    elif action in {'preview', 'confirm'}:
        allowed = {'POST'}
    else:
        allowed = {'PATCH'}
    if request.method not in allowed:
        return JsonResponse({'error': '请求方法不支持', 'code': 'method_not_allowed', 'details': {}}, status=405)
    try:
        if request.method == 'GET':
            return JsonResponse({'dividends': [serialize_dividend(row) for row in Dividend.objects.order_by('-id')[:50]]})
        payload = _json_object(request)
        if dividend_id is None:
            dividend = create_dividend_draft(
                total_cny=payload.get('total_cny'), business_date=_parse_iso_date(payload.get('business_date'), 'business_date'),
                operator=request.accounting_operator, idempotency_key=_idempotency_key(request), note=_optional_note(payload),
            )
            return JsonResponse({'dividend': serialize_dividend(dividend)}, status=201)
        if action == 'preview':
            _idempotency_key(request)
            return JsonResponse({'preview': preview_dividend(dividend_id=dividend_id, operator=request.accounting_operator).to_dict()})
        if action == 'confirm':
            dividend = confirm_dividend(
                dividend_id=dividend_id, operator=request.accounting_operator, idempotency_key=_idempotency_key(request),
                expected_version=_action_version(request, payload), warning_fingerprint=payload.get('warning_fingerprint', ''),
                warning_ack=payload.get('warning_ack'),
            )
            return JsonResponse({'dividend': serialize_dividend(dividend)})
        if request.method == 'PATCH':
            dividend = update_dividend_draft(
                dividend_id=dividend_id, total_cny=payload.get('total_cny'), partner_a_amount_cny=payload.get('partner_a_amount_cny'),
                partner_b_amount_cny=payload.get('partner_b_amount_cny'), partner_a_account_id=payload.get('partner_a_account_id'),
                partner_b_account_id=payload.get('partner_b_account_id'), expected_version=_action_version(request, payload),
                idempotency_key=_idempotency_key(request), operator=request.accounting_operator, note=_optional_note(payload),
            )
            return JsonResponse({'dividend': serialize_dividend(dividend)})
        raise ApiInputError('分红动作无效')
    except OperationalError:
        return _busy_response()
    except (ApiInputError, DividendActionError, LedgerError, ValueError, TypeError) as error:
        return _action_failure(error)
