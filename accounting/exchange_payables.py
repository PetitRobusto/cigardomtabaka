"""分次结算的换汇。约定总额决定成本，实际收付决定账户变动。"""
import hashlib
import json
import re
from decimal import Decimal, ROUND_HALF_UP, localcontext

from django.db import transaction

from .business_time import moscow_business_date
from .fund_receipts import _positive_id
from .guards import require_day1_completed
from .models import (
    AccountReconciliation, Day1Initialization, LedgerPosting, LedgerTransaction, LoanCommand, LoanEvent,
)
from .operating_loans import _account, _new_loan, _posting, _save, _text
from .services import (
    CNY_PLACES, MAX_ORIGINAL_ABS, LedgerError, PostingInput, _acquire_sqlite_writer_gate,
    _confirm_exchange_rate, _existing_operation, _lock_accounts, _positive_amount,
    _post_transaction_once, _retry_sqlite_locked, _strict_external_decimal,
)


def cumulative_cost(total_cny, total_rub, received):
    # 先算累计应分摊成本再取差额，分批补收不会产生累计尾差。
    with localcontext() as context:
        context.prec = 40
        return (total_cny * received / total_rub).quantize(CNY_PLACES, rounding=ROUND_HALF_UP)


def _terms(data, paid, received):
    if not isinstance(data, dict):
        raise LedgerError('请填写完整换汇信息', code='input_error')
    if set(data) == {'total_cny', 'total_rub', 'counterparty', 'handler_id'}:
        for field in ('total_cny', 'total_rub'):
            if not isinstance(data[field], str) or not re.fullmatch(r'[0-9]{1,20}(?:\.[0-9]{1,2})?', data[field]):
                raise LedgerError('两项总额最多两位小数', code='invalid_amount')
        cost = _positive_amount(data['total_cny'], 'CNY', '人民币总额')
        rub = _positive_amount(data['total_rub'], 'RUB', '卢布总额')
        if not ((paid < cost and received == rub) or (paid == cost and 0 <= received < rub)):
            raise LedgerError('请核对实际收付，只有一方可以少付，且不能超过约定总额', code='invalid_amount')
        rate = (rub / cost).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
        if not 0 < rate < Decimal('1e10'):
            raise LedgerError('请核对换汇总额与汇率', code='invalid_amount')
        return cost, rub, rate, _text(data, 'counterparty', 160, True)
    # 保留旧表单请求的汇率精度与重试指纹。
    if set(data) != {'exchange_rate', 'creditor', 'handler_id'}:
        raise LedgerError('请填写两项总额、换汇方和经手人', code='input_error')
    raw = data['exchange_rate']
    if not isinstance(raw, str) or not re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,6})?', raw) or Decimal(raw) <= 0:
        raise LedgerError('成交汇率须大于零，最多六位小数', code='invalid_amount')
    rate = Decimal(raw).quantize(Decimal('0.000001'))
    cost = (received / rate).quantize(CNY_PLACES, rounding=ROUND_HALF_UP)
    if cost >= MAX_ORIGINAL_ABS or cost <= paid or received >= MAX_ORIGINAL_ABS:
        raise LedgerError('部分付款的实付须小于应付总额且总额不能超限', code='invalid_amount')
    return cost, received, rate, _text(data, 'creditor', 160, True)


@_retry_sqlite_locked
@transaction.atomic
def exchange_with_payable(*, source_account, rub_account, source_amount, rub_amount,
                          business_date, operator, idempotency_key, partial_payment,
                          description='', rate_confirmation=None):
    paid = _positive_amount(source_amount, 'CNY', '人民币实付')
    rub = _strict_external_decimal(rub_amount, CNY_PLACES, '实际到账卢布')
    cost, total_rub, rate, creditor = _terms(partial_payment, paid, rub)
    pending = total_rub - rub
    received_cost = cumulative_cost(cost, total_rub, rub)
    due = cost - received_cost if pending else cost - paid
    event_kind = LoanEvent.Kind.RUB_DUE if pending else LoanEvent.Kind.EXCHANGE
    handler = _positive_id(partial_payment['handler_id'])
    _acquire_sqlite_writer_gate()
    kind = LedgerTransaction.TransactionType.EXCHANGE
    operator, existing = _existing_operation(kind, business_date, operator, idempotency_key)
    facts = [source_account.pk, rub_account.pk, paid, rub, cost, business_date, operator.pk,
             idempotency_key, description, rate, creditor, handler]
    if 'total_rub' in partial_payment:
        facts.append(total_rub)
    fingerprint = hashlib.sha256(json.dumps(facts, default=str).encode()).hexdigest()
    if existing:
        event = LoanEvent.objects.select_related('loan', 'command').filter(
            ledger=existing, kind=event_kind,
        ).first()
        if (not event or event.command.fingerprint != fingerprint or event.exchange_rate != rate
                or event.loan.handler_id != handler or event.loan.creditor != creditor or event.principal != due):
            raise LedgerError('操作编号已用于其他内容', code='idempotency_conflict')
        loan = event.loan
    else:
        require_day1_completed()
        cutover = Day1Initialization.objects.get(singleton_key='company').business_date
        if not cutover or not cutover <= business_date <= moscow_business_date():
            raise LedgerError('业务日期应在 Day 1 至今天之间')
        accounts = _lock_accounts(source_account, rub_account)
        source_account, rub_account = accounts[source_account.pk], accounts[rub_account.pk]
        if source_account.currency != 'CNY' or rub_account.currency != 'RUB':
            raise LedgerError('分次结算仅支持人民币换入卢布', code='currency_rule')
        if AccountReconciliation.objects.filter(account_id__in=accounts, business_date__gte=business_date,
                status=AccountReconciliation.Status.CONFIRMED).exists():
            raise LedgerError('账户在此日期或之后已有确认对账')
        _confirm_exchange_rate(total_rub, cost, facts, rate_confirmation)
        if LoanCommand.objects.filter(idempotency_key=idempotency_key).exists():
            raise LedgerError('操作编号已用于其他内容', code='idempotency_conflict')
        command = _save(LoanCommand, operator, kind=event_kind, idempotency_key=idempotency_key,
                        fingerprint=fingerprint, agent_source='accounting-workbench')
        loan = _new_loan(dict(creditor=creditor, handler_id=handler), command, business_date)

    postings = [_posting(source_account, -paid)]
    if rub:
        postings.append(PostingInput(account=rub_account, currency='RUB', amount=rub, cny_amount=received_cost))
    if pending:
        postings.append(_posting(LedgerPosting.Category.EXCHANGE_RECEIVABLE, due))
    else:
        postings.append(_posting(LedgerPosting.Category.LOAN_PAYABLE, -due))
    result = _post_transaction_once(
        transaction_type=kind, business_date=business_date, operator=operator, description=description,
        idempotency_key=idempotency_key, source_type='exchange_receivable' if pending else 'exchange_payable',
        source_id=str(loan.pk), postings=postings,
        return_result=True, _writer_gate=False,
    )
    if result.created:
        _save(LoanEvent, operator, loan=loan, command=command, kind=event_kind, ledger=result.transaction,
              principal=due, exchange_rate=rate, account=rub_account if pending else source_account,
              rub_amount=pending or None, total_rub=total_rub,
              note=f'约定 ¥{cost:.2f} 换 ₽{total_rub:.2f}，实付 ¥{paid:.2f}，实收 ₽{rub:.2f}')
    return result


def collect_rub(row, command, day, due, events):
    """由 record_loan 持有写锁并负责命令重放，补收只转移应收成本。"""
    if due.ledger.reversed_by_id or day < events[-1].ledger.business_date:
        raise LedgerError('换汇已撤回或日期早于最近一次到账')
    if _strict_external_decimal(row.get('interest', '0'), CNY_PLACES, '利息'):
        raise LedgerError('换汇补收不能包含利息')
    amount = _positive_amount(row.get('amount'), 'RUB', '补收卢布')
    collected = [e for e in events if e.kind == LoanEvent.Kind.COLLECT]
    pending = due.rub_amount - sum(e.rub_amount for e in collected)
    if amount > pending:
        raise LedgerError('补收超过剩余待收卢布')
    account = _account(row, day, currency='RUB')
    cost = -due.ledger.postings.get(account_id__isnull=False, currency='CNY').cny_amount
    previous = cost - due.principal + sum(e.principal for e in collected)
    share = cumulative_cost(cost, due.total_rub, due.total_rub - pending + amount) - previous
    loan = due.loan
    ledger = _post_transaction_once(
        transaction_type=LedgerTransaction.TransactionType.EXCHANGE_COLLECTION,
        business_date=day, operator=command.operator, _writer_gate=False,
        idempotency_key=f'operating-loan:{command.pk}:{loan.pk}:collect',
        source_type='exchange_collection', source_id=str(loan.pk),
        description=f'{loan.creditor} · 原换汇 #{due.ledger_id}',
        postings=[PostingInput(account=account, currency='RUB', amount=amount, cny_amount=share),
                  _posting(LedgerPosting.Category.EXCHANGE_RECEIVABLE, -share)],
    )
    _save(LoanEvent, command.operator, loan=loan, command=command, kind=LoanEvent.Kind.COLLECT,
          ledger=ledger, principal=share, rub_amount=amount, account=account, note=_text(row, 'note', 500))


def validate_receivable_reversal(original, postings):
    event = LoanEvent.objects.filter(ledger=original, kind=LoanEvent.Kind.RUB_DUE).first()
    if not event or str(event.loan_id) != original.source_id:
        raise LedgerError('换汇应收与凭证不匹配', code='invalid_exchange_structure')
    if event.loan.events.exclude(pk=event.pk).exists():
        raise LedgerError('已有补收记录，不能撤回原换汇', code='exchange_has_settlements')
    received = event.total_rub - event.rub_amount
    source = [p for p in postings if p.account_id and p.currency == 'CNY' and p.amount < 0]
    if len(source) != 1:
        raise LedgerError('换汇实付异常', code='invalid_exchange_structure')
    cost = -source[0].amount
    expected = cumulative_cost(cost, event.total_rub, received)
    if (len(postings) != (3 if received else 2) or cost - expected != event.principal
            or not any(p.category == LedgerPosting.Category.EXCHANGE_RECEIVABLE
                       and p.cny_amount == event.principal for p in postings)
            or (received and not any(p.account_id == event.account_id and p.currency == 'RUB'
                                     and p.amount == received and p.cny_amount == expected for p in postings))):
        raise LedgerError('换汇应收分录异常', code='invalid_exchange_structure')


def validate_payable_reversal(original, postings):
    event = LoanEvent.objects.filter(ledger=original, kind=LoanEvent.Kind.EXCHANGE).first()
    liability = [p for p in postings if p.account_id is None]
    if (not event or str(event.loan_id) != original.source_id or len(liability) != 1
            or liability[0].category != LedgerPosting.Category.LOAN_PAYABLE
            or liability[0].amount != -event.principal or liability[0].cny_amount != -event.principal):
        raise LedgerError('换汇欠款与凭证不匹配，不能回撤', code='invalid_exchange_structure')
    if LoanEvent.objects.filter(loan_id=event.loan_id).exclude(pk=event.pk).exists():
        raise LedgerError('已有还款或垫还记录，不能撤回原换汇', code='exchange_has_settlements')
    return [p for p in postings if p.account_id is not None]
