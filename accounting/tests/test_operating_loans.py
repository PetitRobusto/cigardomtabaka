import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier

from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase

from accounting.fund_receipts import record_fund_receipt
from accounting.models import (
    Day1Initialization, FundAccount, LedgerPosting, LedgerTransaction,
    LoanCommand, LoanEvent, OperatingLoan,
)
from accounting.operating_loans import loan_register, record_loan
from accounting.selectors import account_snapshot, monthly_profit, retained_earnings
from accounting.services import LedgerError, PostingInput, post_transaction, record_opening_balance
from cigars.models import User


CUTOVER = date(2026, 8, 10)
DAY = date(2026, 11, 20)


class OperatingLoanFixture:
    def setUp(self):
        self.operator = User.objects.create_user('loan-operator', is_staff=True)
        self.handler = User.objects.create_user('loan-handler', first_name='经手人')
        self.other_handler = User.objects.create_user('loan-handler-2', first_name='另一经手人')
        self.day1 = Day1Initialization.objects.create(
            singleton_key='company', status='completed', business_date=CUTOVER,
            completed_by=self.operator,
        )
        self.account = FundAccount.objects.create(
            name='借款人民币账户', currency='CNY', custodian=self.operator,
            creation_idempotency_key='operating-loan-cny',
        )

    def opening_cash(self, amount='10000.00'):
        record_opening_balance(
            self.account, Decimal(amount), Decimal(amount),
            LedgerPosting.Category.OPENING_CAPITAL, CUTOVER, self.operator,
            f'loan-opening-cash-{amount}',
        )

    def receipt(self, *, amount, key, business_date=date(2026, 10, 19)):
        return record_fund_receipt(
            contributor_id=self.handler.pk, fund_account_id=self.account.pk,
            amount_cny=amount, business_date=business_date, operator=self.operator,
            idempotency_key=key, note='经营资金到账', agent_source='test:loan-receipt',
        )[0]

    def opening_payload(self, *, amount='100.00', handler=None, evidence='核对期初资金'):
        return {
            'action': 'opening',
            'agent_source': 'test:operating-loans',
            'rows': [{
                'handler_id': (handler or self.handler).pk,
                'creditor': '示例债权人', 'amount': amount,
                'registration_date': '2026-01-01', 'opening_evidence': evidence,
            }],
        }

    def submit(self, payload, key):
        return record_loan(payload, self.operator, key)

    def new_loan(self, *, amount='1000.00', key='loan-borrow'):
        return self.submit({
            'action': 'borrow', 'handler_id': self.handler.pk,
            'creditor': '借款债权人', 'amount': amount,
            'account_id': self.account.pk, 'business_date': DAY.isoformat(),
            'note': '实际到账', 'agent_source': 'test:operating-loans',
        }, key)[0]

    def settle(self, action, *, loan_id, amount, key, interest='0.00', **extra):
        return self.submit({
            'action': action, 'loan_id': loan_id, 'amount': amount,
            'interest': interest, 'business_date': DAY.isoformat(),
            'agent_source': 'test:operating-loans', **extra,
        }, key)[0]


class OperatingLoanTests(OperatingLoanFixture, TestCase):
    def test_existing_loan_displays_current_handler_without_rewriting_facts(self):
        from accounting.expense_reads import expense_period

        self.handler.first_name = ''
        self.handler.save(update_fields=['first_name'])
        self.new_loan()
        loan = OperatingLoan.objects.get()
        self.settle('advance', loan_id=loan.pk, amount='100.00', interest='2.00', key='advance',
                    note='个人垫还')
        self.assertEqual(loan_register()['loans'][0]['handler'], self.handler.username)
        self.handler.first_name = '李小明'
        self.handler.save(update_fields=['first_name'])
        self.assertEqual(loan_register()['loans'][0]['handler'], '李小明')
        self.assertEqual(expense_period()['loan_interest'][0]['payer'], '李小明垫还')
        self.client.force_login(self.operator)
        rows = self.client.get('/api/accounting/transactions/?activity=1').json()['transactions']
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertIn(' · 李小明 · 借款债权人', row['description'])
            self.assertIn(' · loan-handler · ', LedgerTransaction.objects.get(pk=row['id']).description)
        loan.refresh_from_db()
        self.assertEqual(loan.handler_name, self.handler.username)

    def test_fully_offset_opening_capital_accepts_exact_loss(self):
        self.opening_cash('0.30')
        for amount in (Decimal('0.10'), Decimal('0.20')):
            post_transaction(
                transaction_type=LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT,
                business_date=CUTOVER, operator=self.operator,
                idempotency_key=f'opening-stock-correction-{amount}',
                postings=[
                    PostingInput(category=LedgerPosting.Category.OPENING_CAPITAL,
                                 currency='CNY', amount=amount, cny_amount=amount),
                    PostingInput(category=LedgerPosting.Category.INVENTORY,
                                 currency='CNY', amount=-amount, cny_amount=-amount),
                ],
            )
        payload = self.opening_payload(amount='1.00')
        payload.update(opening_loss_cny='1.00', opening_loss_note='核对建账前经营亏损')
        self.submit(payload, 'opening-fully-offset')
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('1.00'))
        self.assertEqual(retained_earnings(as_of=CUTOVER), Decimal('-1.00'))

    def test_company_opening_loss_matches_batch_gap_and_only_reduces_retained_earnings(self):
        self.opening_cash('90.10')
        receipt = self.receipt(amount='15.00', key='original-receipt')
        payload = self.opening_payload(amount='60.00')
        payload['rows'][0]['receipt_ids'] = [receipt.pk]
        payload['rows'] += self.opening_payload(amount='50.00', handler=self.other_handler)['rows']
        payload.update(opening_loss_cny='4.90', opening_loss_note='经营者确认开账前已经亏损')
        before = LedgerTransaction.objects.count()
        for changes in ({'opening_loss_cny': '4.91'}, {'opening_loss_cny': '4.89'},
                        {'opening_loss_note': ''}, {'opening_loss_cny': '-4.90'}):
            with self.subTest(changes=changes), self.assertRaises(LedgerError):
                self.submit({**payload, **changes}, 'initial')
            self.assertEqual(LedgerTransaction.objects.count(), before)
            self.assertFalse(LoanCommand.objects.exists())
        self.submit(payload, 'initial')
        self.assertFalse(self.submit(payload, 'initial')[1])
        adjustment = LedgerTransaction.objects.get(source_type='loan_opening_loss')
        self.assertEqual(adjustment.business_date, CUTOVER)
        self.assertIn(payload['opening_loss_note'], adjustment.description)
        self.client.force_login(self.operator)
        activity = self.client.get('/api/accounting/transactions/', {'activity': '1'}).json()['transactions']
        self.assertEqual(next(row['label'] for row in activity if row['id'] == adjustment.pk), '期初亏损调整')
        self.assertEqual(dict(adjustment.postings.values_list('category', 'cny_amount')),
                         {'opening_retained_earnings': Decimal('4.90'), 'opening_capital': Decimal('-4.90')})
        self.assertEqual(sum(LedgerPosting.objects.filter(category='opening_capital')
                             .values_list('cny_amount', flat=True)), 0)
        self.assertEqual(sum(row['outstanding'] for row in loan_register()['loans']), 110)
        self.assertEqual(retained_earnings(as_of=CUTOVER), Decimal('-4.90'))
        self.assertEqual(retained_earnings(as_of=date(2026, 8, 9)), 0)
        self.assertEqual(monthly_profit(month=CUTOVER)['net_profit_cny'], 0)
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('105.10'))

    def test_opening_registration_links_original_receipt_and_reclassifies_only_equity(self):
        self.opening_cash('100000.00')
        receipt = self.receipt(amount='230.00', key='loan-source-receipt')
        before_cash = account_snapshot(self.account).original_balance
        before_profit = monthly_profit(month=date(2026, 10, 1))['net_profit_cny']

        payload = self.opening_payload(amount='550.00')
        payload['rows'][0]['receipt_ids'] = [receipt.pk]
        command, created = self.submit(payload, 'opening-batch')

        self.assertTrue(created)
        loan = OperatingLoan.objects.get(command=command)
        events = list(loan.events.select_related('ledger', 'receipt').order_by('ledger__business_date'))
        self.assertEqual([event.kind for event in events], [LoanEvent.Kind.OPENING, LoanEvent.Kind.LINK])
        self.assertEqual(events[0].ledger.business_date, CUTOVER)
        self.assertEqual(events[0].note, '核对期初资金')
        self.assertEqual(events[1].receipt_id, receipt.pk)
        self.assertEqual(events[1].ledger.business_date, receipt.business_date)
        self.assertEqual(receipt.ledger_transaction.status, LedgerTransaction.Status.POSTED)
        self.assertEqual(
            set(events[0].ledger.postings.values_list('category', 'cny_amount')),
            {(LedgerPosting.Category.OPENING_CAPITAL, Decimal('320.00')),
             (LedgerPosting.Category.LOAN_PAYABLE, Decimal('-320.00'))},
        )
        self.assertEqual(
            set(events[1].ledger.postings.values_list('category', 'cny_amount')),
            {(LedgerPosting.Category.CONTRIBUTED_CAPITAL, Decimal('230.00')),
             (LedgerPosting.Category.LOAN_PAYABLE, Decimal('-230.00'))},
        )
        self.assertEqual(account_snapshot(self.account).original_balance, before_cash)
        self.assertEqual(monthly_profit(month=date(2026, 10, 1))['net_profit_cny'], before_profit)
        self.assertEqual(loan_register()['loans'][0]['borrowed'], Decimal('550.00'))

        replay, created = self.submit(payload, 'opening-batch')
        self.assertFalse(created)
        self.assertEqual(replay.pk, command.pk)
        self.assertEqual(LoanEvent.objects.count(), 2)

    def test_opening_batch_rolls_back_prior_rows_and_postings_on_later_invalid_row(self):
        self.opening_cash('1000.00')
        before_transactions = LedgerTransaction.objects.count()
        payload = self.opening_payload(amount='400.00')
        payload['rows'].append({
            'handler_id': self.other_handler.pk, 'creditor': '未核实债权人',
            'amount': '900.00', 'registration_date': '2026-01-01',
            'opening_evidence': '超出可重分类期初资本',
        })

        with self.assertRaises(LedgerError):
            self.submit(payload, 'opening-atomic-failure')

        self.assertEqual(LedgerTransaction.objects.count(), before_transactions)
        self.assertFalse(LoanCommand.objects.filter(idempotency_key='opening-atomic-failure').exists())
        self.assertEqual(OperatingLoan.objects.count(), 0)
        self.assertEqual(LoanEvent.objects.count(), 0)
        self.assertEqual(
            LedgerPosting.objects.filter(category=LedgerPosting.Category.LOAN_PAYABLE).count(), 0,
        )

    def test_company_repayment_and_personal_advance_keep_principal_out_of_profit(self):
        self.opening_cash()
        before_profit = monthly_profit(month=date(2026, 11, 1))['net_profit_cny']
        self.new_loan()
        loan = OperatingLoan.objects.get(creditor='借款债权人')
        self.settle('repay', loan_id=loan.pk, amount='300.00', interest='50.00', key='repay-1',
                    account_id=self.account.pk, note='公司偿还本金与利息')
        self.settle('advance', loan_id=loan.pk, amount='200.00', interest='20.00', key='advance-1',
                    note='经手人个人垫还')

        repay = LoanEvent.objects.get(kind=LoanEvent.Kind.REPAY)
        self.assertEqual(
            set(repay.ledger.postings.values_list('category', 'cny_amount')),
            {(LedgerPosting.Category.LOAN_PAYABLE, Decimal('300.00')),
             (LedgerPosting.Category.INTEREST_EXPENSE, Decimal('50.00')),
             ('', Decimal('-350.00'))},
        )
        advance = LoanEvent.objects.get(kind=LoanEvent.Kind.ADVANCE)
        self.assertEqual(
            set(advance.ledger.postings.values_list('category', 'cny_amount')),
            {(LedgerPosting.Category.LOAN_PAYABLE, Decimal('200.00')),
             (LedgerPosting.Category.ADVANCE_PAYABLE, Decimal('-220.00')),
             (LedgerPosting.Category.INTEREST_EXPENSE, Decimal('20.00'))},
        )
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('10650.00'))
        monthly = monthly_profit(month=date(2026, 11, 1))
        self.assertEqual(monthly['interest_expense_cny'], Decimal('70.00'))
        self.assertEqual(monthly['net_profit_cny'], before_profit - Decimal('70.00'))
        register_row = loan_register()['loans'][0]
        self.assertEqual(register_row['outstanding'], Decimal('500.00'))
        self.assertEqual(register_row['advanced'], Decimal('220.00'))

        self.settle('reimburse', loan_id=loan.pk, amount='220.00', key='reimburse-1',
                    account_id=self.account.pk, advance_id=advance.pk, note='报销垫付款')
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('10430.00'))
        self.assertEqual(monthly_profit(month=date(2026, 11, 1))['interest_expense_cny'], Decimal('70.00'))
        self.assertEqual(loan_register()['loans'][0]['advanced'], Decimal('0.00'))
        reimbursement = LoanEvent.objects.get(kind=LoanEvent.Kind.REIMBURSE)
        self.assertEqual(
            set(reimbursement.ledger.postings.values_list('category', 'cny_amount')),
            {(LedgerPosting.Category.ADVANCE_PAYABLE, Decimal('220.00')), ('', Decimal('-220.00'))},
        )

    def test_repayment_rejects_overpayment_and_idempotency_parameter_reuse(self):
        self.opening_cash()
        self.new_loan(amount='100.00')
        loan = OperatingLoan.objects.get(creditor='借款债权人')
        payload = {
            'action': 'repay', 'loan_id': loan.pk, 'amount': '101.00', 'interest': '0.00',
            'account_id': self.account.pk, 'business_date': DAY.isoformat(),
            'agent_source': 'test:operating-loans',
        }
        before = LedgerTransaction.objects.count()
        with self.assertRaises(LedgerError):
            self.submit(payload, 'overpay')
        self.assertEqual(LedgerTransaction.objects.count(), before)
        self.assertFalse(LoanCommand.objects.filter(idempotency_key='overpay').exists())
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('100.00'))

        valid = {**payload, 'amount': '10.00'}
        empty_account = FundAccount.objects.create(
            name='余额不足账户', currency='CNY', custodian=self.operator,
            creation_idempotency_key='operating-loan-empty-cny',
        )
        before = LedgerTransaction.objects.count()
        with self.assertRaises(LedgerError):
            self.submit({**valid, 'account_id': empty_account.pk}, 'insufficient-loan-cash')
        self.assertEqual(LedgerTransaction.objects.count(), before)
        self.assertFalse(LoanCommand.objects.filter(idempotency_key='insufficient-loan-cash').exists())
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('100.00'))

        command, created = self.submit(valid, 'repay-idempotent')
        self.assertTrue(created)
        replay, created = self.submit(valid, 'repay-idempotent')
        self.assertFalse(created)
        self.assertEqual(replay.pk, command.pk)
        with self.assertRaises(LedgerError) as caught:
            self.submit({**valid, 'amount': '11.00'}, 'repay-idempotent')
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_service_and_api_reject_non_staff(self):
        self.opening_cash()
        payload = {
            'action': 'borrow', 'handler_id': self.handler.pk, 'creditor': '债权人',
            'amount': '100.00', 'account_id': self.account.pk,
            'business_date': DAY.isoformat(), 'agent_source': 'test:permission',
        }
        with self.assertRaises(LedgerError):
            record_loan(payload, self.handler, 'nonstaff-direct')
        self.assertEqual(LoanCommand.objects.count(), 0)

        self.client.force_login(self.handler)
        response = self.client.post(
            '/api/accounting/loans/', json.dumps(payload), content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='nonstaff-api',
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(LoanCommand.objects.count(), 0)


class OperatingLoanConcurrencyTests(OperatingLoanFixture, TransactionTestCase):
    def test_two_concurrent_repayments_cannot_overpay_last_principal(self):
        self.opening_cash()
        self.new_loan(amount='1000.00')
        loan = OperatingLoan.objects.get(creditor='借款债权人')
        barrier = Barrier(2)

        def repay(key):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                payload = {
                    'action': 'repay', 'loan_id': loan.pk, 'amount': '700.00',
                    'interest': '0.00', 'account_id': self.account.pk,
                    'business_date': DAY.isoformat(), 'agent_source': 'test:concurrency',
                }
                record_loan(payload, self.operator, key)
                return 'ok'
            except LedgerError as error:
                return error.code or str(error)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(repay, ['parallel-repay-a', 'parallel-repay-b']))

        self.assertEqual(results.count('ok'), 1, results)
        self.assertEqual(LoanEvent.objects.filter(kind=LoanEvent.Kind.REPAY).count(), 1)
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('300.00'))
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('10300.00'))
