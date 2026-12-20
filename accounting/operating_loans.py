"""公司经营借款子账，每个事件和对应凭证在同一个事务中追加。"""
import hashlib
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Prefetch

from .business_time import moscow_business_date
from .fund_receipts import _positive_id
from .guards import require_day1_completed
from .models import (
    AccountReconciliation, Day1Initialization, FundAccount, FundReceipt,
    LedgerPosting, LedgerTransaction, LoanCommand, LoanEvent, OperatingLoan,
)
from .mutation_scope import ledger_mutation_scope
from .services import (
    CNY_PLACES, LedgerError, PostingInput, _acquire_sqlite_writer_gate,
    _positive_amount, _post_transaction_once, _require_operator, _retry_sqlite_locked,
    _strict_external_decimal,
)

K = LoanEvent.Kind
C = LedgerPosting.Category
FUNDING = (K.OPENING, K.LINK, K.BORROW, K.EXCHANGE)
ZERO = Decimal('0.00')


def _date(value):
    try:
        result = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise LedgerError('请选择有效日期')
    if result > moscow_business_date():
        raise LedgerError('业务日期不能晚于今天')
    return result


def _text(row, key, limit, required=False):
    value = row.get(key, '')
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise LedgerError('请填写有效的债权人、来源或核对说明')
    return value.strip()


def _save(model, operator, **fields):
    with ledger_mutation_scope(reason='operating_loan', model=model._meta.label, operator=operator):
        return model.objects.create(operator=operator, **fields)


def _posting(target, amount):
    kwargs = {'account': target} if isinstance(target, FundAccount) else {'category': target}
    return PostingInput(currency='CNY', amount=amount, cny_amount=amount, **kwargs)


def _event(loan, command, kind, day, principal, postings, note='', interest=ZERO, **links):
    receipt = links.get('receipt')
    ledger = _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.OPERATING_LOAN,
        business_date=day, postings=postings, operator=command.operator,
        idempotency_key=f'operating-loan:{command.pk}:{loan.pk}:{kind}:{receipt.pk if receipt else 0}',
        description=f'{kind.label} · {loan.handler_name} · {loan.creditor}',
        source_type='operating_loan', source_id=str(loan.pk), _writer_gate=False,
    )
    return _save(LoanEvent, command.operator, loan=loan, command=command, kind=kind,
                 ledger=ledger, principal=principal, interest=interest, note=note, **links)


def _account(row, day, currency='CNY'):
    account = FundAccount.objects.select_for_update().filter(
        pk=_positive_id(row.get('account_id')), currency=currency, is_active=True,
    ).first()
    if not account:
        raise LedgerError('请选择启用的卢布资金账户' if currency == 'RUB' else '请选择启用的人民币资金账户')
    if AccountReconciliation.objects.filter(account=account, business_date__gte=day,
            status=AccountReconciliation.Status.CONFIRMED).exists():
        raise LedgerError('该账户在此日期或之后已有确认对账')
    return account


def _new_loan(row, command, day):
    handler = get_user_model().objects.filter(pk=_positive_id(row.get('handler_id')), is_active=True).first()
    if not handler:
        raise LedgerError('请选择经手人')
    return _save(OperatingLoan, command.operator, handler=handler,
                 handler_name=handler.get_full_name() or handler.username,
                 creditor=_text(row, 'creditor', 160, True), registration_date=day, command=command)


def _register_sources(row, command, cutover):
    if not isinstance(row, dict):
        raise LedgerError('借款登记行无效')
    day = _date(row.get('registration_date'))
    amount = _positive_amount(row.get('amount'), 'CNY', '借款本金')
    loan = _new_loan(row, command, day)
    ids = row.get('receipt_ids', [])
    if not isinstance(ids, list) or len(ids) > 100:
        raise LedgerError('原到账记录无效')
    for receipt_id in ids:
        receipt = FundReceipt.objects.select_related('ledger_transaction').filter(
            pk=_positive_id(receipt_id), contributor_id=loan.handler_id, loanevent__isnull=True,
            business_date__gte=max(day, cutover),
            ledger_transaction__status='posted', ledger_transaction__reversed_by__isnull=True,
            ledger_transaction__transaction_type='fund_receipt',
        ).first()
        if not receipt or not receipt.ledger_transaction.postings.filter(
                category=C.CONTRIBUTED_CAPITAL, cny_amount=-receipt.amount_cny).exists():
            raise LedgerError('原到账必须属于同一经手人、尚未关联且已计入投入资本')
        amount -= receipt.amount_cny
        if amount < 0:
            raise LedgerError('原到账合计超过登记本金')
        _event(loan, command, K.LINK, receipt.business_date, receipt.amount_cny, [
            _posting(C.CONTRIBUTED_CAPITAL, receipt.amount_cny), _posting(C.LOAN_PAYABLE, -receipt.amount_cny),
        ], receipt=receipt)
    if amount:
        if day > cutover:
            raise LedgerError('Day 1 之后的历史借款须逐笔关联原到账')
        return loan, amount, _text(row, 'opening_evidence', 500, True)


def _register_opening(payload, command, cutover):
    rows = payload.get('rows')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise LedgerError('请填写 1 至 100 笔期初借款')
    early = []
    for row in rows:
        entry = _register_sources(row, command, cutover)
        if entry:
            early.append(entry)
    capital_postings = LedgerPosting.objects.filter(
        category=C.OPENING_CAPITAL,
        transaction__business_date__lte=cutover, transaction__effective_sequence__isnull=False,
    )
    available = -sum(capital_postings.values_list('cny_amount', flat=True), ZERO)
    principal = sum((amount for _, amount, _ in early), ZERO)
    if early and available < 0:
        raise LedgerError('期初投入资本余额异常，请先核对')
    shortfall = max(principal - max(available, ZERO), ZERO)
    if 'opening_loss_cny' in payload:
        loss = _positive_amount(payload['opening_loss_cny'], 'CNY', '建账前经营亏损')
        evidence = _text(payload, 'opening_loss_note', 500, True)
        if loss != shortfall:
            raise LedgerError('确认的建账前亏损与本批期初差额不符')
        _post_transaction_once(
            transaction_type=LedgerTransaction.TransactionType.OPERATING_LOAN,
            business_date=cutover, operator=command.operator, _writer_gate=False,
            postings=[_posting(C.OPENING_RETAINED_EARNINGS, loss), _posting(C.OPENING_CAPITAL, -loss)],
            description=f'建账前经营亏损 · {loss:.2f} 元 · {evidence}',
            idempotency_key=f'operating-loan:{command.pk}:opening-loss',
            source_type='loan_opening_loss', source_id=str(command.pk),
        )
    elif shortfall or payload.get('opening_loss_note'):
        raise LedgerError('请核对期初投入资本与经确认的建账前亏损金额')
    for loan, amount, evidence in early:
        _event(loan, command, K.OPENING, cutover, amount, [
            _posting(C.OPENING_CAPITAL, amount), _posting(C.LOAN_PAYABLE, -amount),
        ], note=evidence)


def _principal_delta(event):
    if event.kind in FUNDING:
        return event.principal
    return -event.principal if event.kind in (K.REPAY, K.ADVANCE) else ZERO


def _settle(row, command, day, kind):
    loan = OperatingLoan.objects.select_for_update().filter(pk=_positive_id(row.get('loan_id'))).first()
    if not loan:
        raise LedgerError('借款不存在')
    events = list(loan.events.select_related('ledger').order_by('ledger__business_date', 'ledger__effective_sequence'))
    due = next((e for e in events if e.kind == K.RUB_DUE), None)
    if due or kind == K.COLLECT:
        if not due or kind != K.COLLECT:
            raise LedgerError('补收卢布仅适用于换汇待收记录，该记录不能用人民币还款')
        from .exchange_payables import collect_rub
        return collect_rub(row, command, day, due, events)
    if any(e.kind == K.EXCHANGE and e.ledger.reversed_by_id for e in events):
        raise LedgerError('原换汇已撤回，不能再还款')
    amount = _positive_amount(row.get('amount'), 'CNY', '金额')
    interest = _strict_external_decimal(row.get('interest', '0'), CNY_PLACES, '利息')
    if interest < 0 or (kind == K.REIMBURSE and interest):
        raise LedgerError('利息金额无效')
    note = _text(row, 'note', 500)
    if kind == K.REIMBURSE:
        advance = next((e for e in events if e.pk == _positive_id(row.get('advance_id')) and e.kind == K.ADVANCE), None)
        if not advance or day < advance.ledger.business_date:
            raise LedgerError('请选择已发生的该笔个人垫还')
        reimbursed = sum(e.principal for e in events if e.advance_id == advance.pk)
        if amount > advance.principal + advance.interest - reimbursed:
            raise LedgerError('金额超过剩余应付垫款')
        account = _account(row, day)
        _event(loan, command, kind, day, amount, [_posting(C.ADVANCE_PAYABLE, amount),
                _posting(account, -amount)], note, account=account, advance=advance)
        return
    balance = sum((_principal_delta(e) for e in events if e.ledger.business_date <= day), ZERO) - amount
    if balance < 0:
        raise LedgerError('还款超过当日未还本金')
    for e in events:
        if e.ledger.business_date > day:
            balance += _principal_delta(e)
            if balance < 0:
                raise LedgerError('还款将导致后续本金为负')
    account = _account(row, day) if kind == K.REPAY else None
    postings = [_posting(C.LOAN_PAYABLE, amount), _posting(account or C.ADVANCE_PAYABLE, -(amount + interest))]
    if interest:
        postings.append(_posting(C.INTEREST_EXPENSE, interest))
    _event(loan, command, kind, day, amount, postings, note, interest, account=account)


@_retry_sqlite_locked
@transaction.atomic
def record_loan(payload, operator, key):
    if not isinstance(key, str) or not key.strip() or len(key) > 128 or not isinstance(payload, dict):
        raise LedgerError('请求或操作编号无效')
    _acquire_sqlite_writer_gate()
    _require_operator(operator)
    require_day1_completed()
    cutover = Day1Initialization.objects.get(singleton_key='company').business_date
    if not cutover:
        raise LedgerError('缺少 Day 1 业务日期')
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    existing = LoanCommand.objects.filter(idempotency_key=key).first()
    if existing:
        if existing.operator_id != operator.pk or existing.fingerprint != fingerprint:
            raise LedgerError('操作编号已用于其他内容', code='idempotency_conflict')
        return existing, False
    kind = payload.get('action')
    if kind not in ('opening', 'borrow', 'repay', 'advance', 'reimburse', 'collect'):
        raise LedgerError('未知借款动作')
    if kind != 'opening' and ('opening_loss_cny' in payload or 'opening_loss_note' in payload):
        raise LedgerError('建账前亏损只能在期初登记时确认')
    if kind == 'opening' and LoanCommand.objects.filter(kind=kind).exists():
        raise LedgerError('期初借款已登记')
    command = _save(LoanCommand, operator, kind=kind, idempotency_key=key,
                    fingerprint=fingerprint, agent_source=_text(payload, 'agent_source', 128))
    if kind == 'opening':
        _register_opening(payload, command, cutover)
    else:
        day = _date(payload.get('business_date'))
        if day < cutover:
            raise LedgerError('业务日期早于 Day 1')
        if kind == K.BORROW:
            amount = _positive_amount(payload.get('amount'), 'CNY', '到账金额')
            loan = _new_loan(payload, command, day)
            account = _account(payload, day)
            _event(loan, command, K.BORROW, day, amount, [_posting(account, amount),
                   _posting(C.LOAN_PAYABLE, -amount)], _text(payload, 'note', 500), account=account)
        else:
            _settle(payload, command, day, K(kind))
    return command, True


def loan_register():
    records = []
    receivables = []
    events = LoanEvent.objects.select_related('ledger', 'receipt').order_by('ledger__business_date', 'id')
    loans = OperatingLoan.objects.select_related('handler').prefetch_related(Prefetch('events', queryset=events))
    for loan in loans.order_by('handler_id', 'id'):
        history = list(loan.events.all())
        due = next((e for e in history if e.kind == K.RUB_DUE), None)
        if due:
            if not due.ledger.reversed_by_id:
                collected = sum((e.rub_amount for e in history if e.kind == K.COLLECT), ZERO)
                receivables.append(dict(id=loan.pk, handler_id=loan.handler_id, handler=loan.handler.display_name,
                    counterparty=loan.creditor, registration_date=loan.registration_date, total_rub=due.total_rub,
                    outstanding_rub=due.rub_amount - collected, account_id=due.account_id,
                    events=[dict(id=e.id, date=e.ledger.business_date, label=e.get_kind_display(),
                                 rub_amount=e.rub_amount, ledger_id=e.ledger_id, note=e.note) for e in history]))
            continue
        exchange = next((e for e in history if e.kind == K.EXCHANGE), None)
        if exchange and exchange.ledger.reversed_by_id:
            continue  # 原凭证及反向流水仍在换汇明细中可查。
        borrowed = sum((e.principal for e in history if e.kind in FUNDING), ZERO)
        balance = sum((_principal_delta(e) for e in history), ZERO)
        advances = {e.id: e.principal + e.interest for e in history if e.kind == K.ADVANCE}
        for e in history:
            if e.advance_id:
                advances[e.advance_id] -= e.principal
        records.append(dict(id=loan.pk, handler_id=loan.handler_id, handler=loan.handler.display_name,
            origin='exchange' if exchange else 'loan',
            creditor=loan.creditor, registration_date=loan.registration_date, borrowed=borrowed,
            outstanding=balance, advanced=sum(advances.values(), ZERO), events=[
                dict(id=e.id, label=e.get_kind_display(), date=e.ledger.business_date, principal=e.principal,
                     interest=e.interest, ledger_id=e.ledger_id, note=e.note,
                     original_ledger_id=e.receipt.ledger_transaction_id if e.receipt_id else None,
                     refundable=advances.get(e.id, ZERO)) for e in history]))
    return dict(loans=records, receivables=receivables, initialized=LoanCommand.objects.filter(kind='opening').exists(),
        handlers=[dict(id=u.pk, name=u.display_name)
                  for u in get_user_model().objects.filter(is_active=True).order_by('id')],
        receipts=list(FundReceipt.objects.filter(loanevent__isnull=True, ledger_transaction__status='posted',
            ledger_transaction__reversed_by__isnull=True).values('id', 'contributor_id', 'business_date',
            'amount_cny', 'ledger_transaction_id')))
