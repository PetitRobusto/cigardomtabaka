import json
from datetime import timedelta

from accounting.business_time import moscow_business_date
from decimal import Decimal

from django.test import TestCase

from accounting.models import FundAccount, LedgerTransaction, LoanCommand, LoanEvent, OperatingLoan
from accounting.operating_loans import loan_register
from accounting.selectors import account_snapshot, accounting_dashboard, monthly_profit
from accounting.services import LedgerError
from accounting.tests.test_operating_loans import DAY, OperatingLoanFixture


class ExchangePayableTests(OperatingLoanFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.opening_cash('16000')
        self.client.force_login(self.operator)
        self.rub = FundAccount.objects.create(name='RUB', currency='RUB', creation_idempotency_key='fx-rub')
        self.partial = dict(creditor='卢布人', handler_id=self.handler.pk, exchange_rate='13.15')
        self.payload = dict(source_account_id=self.account.pk, rub_account_id=self.rub.pk,
                            source_amount='11800', rub_amount='184600', business_date=DAY.isoformat(),
                            partial_payment=self.partial)

    def exchange(self, key='trade', **changes):
        return self.client.post('/api/accounting/exchanges/partial/', json.dumps({**self.payload, **changes}),
                                content_type='application/json', HTTP_IDEMPOTENCY_KEY=key)

    def reverse(self):
        pk = LoanEvent.objects.get(kind__in=['exchange', 'rub_due']).ledger_id
        return self.client.post(f'/api/accounting/exchanges/{pk}/reverse/',
                                json.dumps(dict(business_date=DAY.isoformat(), note='更正')),
                                content_type='application/json', HTTP_IDEMPOTENCY_KEY='undo')

    def test_mismatched_exchange_endpoints_never_post(self):
        full = {k: v for k, v in self.payload.items() if k != 'partial_payment'}
        full['source_amount'] = '14038.02'
        for url, data in [('exchanges/', self.payload), ('exchanges/partial/', full)]:
            response = self.client.post('/api/accounting/' + url, json.dumps(data),
                                        content_type='application/json', HTTP_IDEMPOTENCY_KEY='wrong-route')
            self.assertEqual(response.status_code, 400)
        self.assertEqual(LedgerTransaction.objects.count(), 1)
        self.assertFalse(LoanEvent.objects.exists())

    def test_future_reversals_cannot_hide_payables_or_receivables(self):
        self.assertEqual(self.agreed('11800', '184600').status_code, 201)
        self.assertEqual(self.agreed('1000', '8400', key='receivable',
                                     total_cny='1000', total_rub='13000').status_code, 201)
        tomorrow = (moscow_business_date() + timedelta(days=1)).isoformat()
        for event in LoanEvent.objects.all():
            response = self.client.post(f'/api/accounting/exchanges/{event.ledger_id}/reverse/',
                                        json.dumps(dict(business_date=tomorrow, note='更正')),
                                        content_type='application/json', HTTP_IDEMPOTENCY_KEY=f'undo-{event.pk}')
            self.assertEqual(response.status_code, 400)
            self.assertIsNone(event.ledger.reversed_by_id)
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('2238.02'))
        self.assertEqual(loan_register()['receivables'][0]['outstanding_rub'], 4600)

    def test_one_exchange_three_postings_and_repayments(self):
        initial = accounting_dashboard(as_of=DAY)['stats']
        before = initial['net_assets_cny']
        created = self.exchange()
        self.assertEqual(accounting_dashboard(as_of=DAY)['stats']['operating_assets_cny'],
                         initial['operating_assets_cny'] + Decimal('2238.02'))
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(self.exchange().status_code, 200)
        self.assertEqual(self.exchange(partial_payment={**self.partial, 'creditor': '另一人'}).status_code, 409)
        self.assertEqual(self.exchange(source_amount='11801').status_code, 409)
        self.assertEqual(LedgerTransaction.objects.count(), 2)  # opening + exchange
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('4200'))
        self.assertEqual(account_snapshot(self.rub).original_balance, Decimal('184600'))
        self.assertEqual(account_snapshot(self.rub).cny_book_cost, Decimal('14038.02'))
        self.assertEqual(accounting_dashboard(as_of=DAY)['stats']['net_assets_cny'], before)
        row = self.client.get('/api/accounting/transactions/?transaction_type=exchange&page=1').json()['transactions'][0]
        self.assertEqual(row['partial_payment']['exchange_rate'], '13.15')
        self.assertEqual(len(row['postings']), 3)
        loan, = loan_register()['loans']
        self.assertEqual((loan['origin'], loan['outstanding']), ('exchange', Decimal('2238.02')))
        self.assertEqual(loan['events'][0]['ledger_id'], row['id'])
        self.settle('repay', loan_id=loan['id'], amount='500', key='repay', account_id=self.account.pk)
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('1738.02'))
        with self.assertRaises(LedgerError):
            self.settle('advance', loan_id=loan['id'], amount='1738.03', key='excess')
        self.settle('advance', loan_id=loan['id'], amount='1738.02', key='advance')
        self.assertEqual(self.reverse().json()['code'], 'exchange_has_settlements')
        self.assertEqual(loan_register()['loans'][0]['outstanding'], 0)
        self.assertEqual(loan_register()['loans'][0]['advanced'], Decimal('1738.02'))
        self.assertEqual(accounting_dashboard(as_of=DAY)['stats']['net_assets_cny'], before)
        self.assertEqual(monthly_profit(month=DAY)['net_profit_cny'], 0)
        self.assertEqual(account_snapshot(self.rub).cny_book_cost, Decimal('14038.02'))

    def test_reversal_cancels_payable_and_cannot_repay(self):
        self.assertEqual(self.exchange().status_code, 201)
        self.assertEqual(self.reverse().status_code, 200)
        self.assertEqual(self.reverse().status_code, 200)
        self.assertEqual(loan_register()['loans'], [])
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('16000'))
        self.assertEqual(account_snapshot(self.rub).original_balance, 0)
        with self.assertRaises(LedgerError):
            self.settle('advance', loan_id=OperatingLoan.objects.get().pk, amount='1', key='stale')

    def test_bad_data_and_failed_posting_leave_no_debt(self):
        for field in [{'handler_id': 99999}, {'creditor': ' '}]:
            response = self.exchange(partial_payment={**self.partial, **field})
            self.assertEqual(response.status_code, 409)
        for partial in [None, {},
                        *[{**self.partial, 'exchange_rate': r} for r in ('0', 'NaN', '13.1234567', 13.15)]]:
            self.assertEqual(self.exchange(partial_payment=partial).status_code, 400)
        for paid in ['0', '11800.001', '14038.02', '14039']:
            self.assertEqual(self.exchange(source_amount=paid).status_code, 400)
        self.assertEqual(self.exchange(source_account_id=self.rub.pk).status_code, 400)
        self.assertEqual(self.exchange(source_amount='17000', rub_amount='236700').json()['code'], 'insufficient_balance')
        self.client.force_login(self.handler)
        self.assertEqual(self.exchange().status_code, 403)
        self.assertFalse(LoanCommand.objects.exists())
        self.assertFalse(OperatingLoan.objects.exists())
        self.assertEqual(LedgerTransaction.objects.count(), 1)

    def test_rate_warning_bound_to_creditor_and_half_cent_rounds_up(self):
        partial = {**self.partial, 'exchange_rate': '16'}
        data = dict(partial_payment=partial, source_amount='100', rub_amount='1600.08')
        token = self.exchange(**data).json()['details']['rate_confirmation']
        data['rate_confirmation'] = token
        self.assertEqual(self.exchange(**{**data, 'partial_payment': {**partial, 'creditor': '乙'}}).status_code, 409)
        self.assertEqual(self.exchange(**data).status_code, 201)
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('0.01'))

    def agreed(self, paid='14038.02', received='180000', key='trade', **terms):
        data = dict(total_cny='14038.02', total_rub='184600', handler_id=self.handler.pk, counterparty='卢布人')
        return self.exchange(key, source_amount=paid, rub_amount=received, partial_payment={**data, **terms})

    def test_existing_exchange_debts_and_receivables_follow_handler_name(self):
        self.assertEqual(self.agreed('11800', '184600').status_code, 201)
        self.assertEqual(self.agreed('1000', '8400', key='due', total_cny='1000', total_rub='13000').status_code, 201)
        self.handler.first_name = '李小明'
        self.handler.save(update_fields=['first_name'])
        register = loan_register()
        for group in ('loans', 'receivables'):
            self.assertEqual(register[group][0]['handler'], '李小明')
        rows = self.client.get('/api/accounting/transactions/?transaction_type=exchange&page=1').json()['transactions']
        self.assertEqual(rows[0]['partial_receipt']['handler'], '李小明')
        self.assertEqual(rows[1]['partial_payment']['handler'], '李小明')

    def test_totals_define_payable_without_rounded_rate_recalculation(self):
        response = self.agreed('11800', '184600')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(loan_register()['loans'][0]['outstanding'], Decimal('2238.02'))
        self.assertEqual(account_snapshot(self.rub).cny_book_cost, Decimal('14038.02'))
        self.assertEqual(self.agreed('11800', '184600', total_cny='14038.03').status_code, 409)
        self.assertEqual(self.reverse().status_code, 200)

    def test_short_rub_then_collect_in_parts_preserves_assets_and_cost(self):
        before = accounting_dashboard(as_of=DAY)['stats']
        result = self.agreed()
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(self.agreed().status_code, 200)
        self.assertEqual(self.agreed(total_rub='184601').status_code, 409)
        row = self.client.get('/api/accounting/transactions/?transaction_type=exchange&page=1').json()['transactions'][0]
        self.assertEqual(row['partial_receipt']['due_rub'], '4600.00')
        self.assertEqual(loan_register()['loans'], [])
        item, = loan_register()['receivables']
        self.assertEqual(item['outstanding_rub'], Decimal('4600'))
        self.assertEqual(account_snapshot(self.rub).original_balance, 180000)
        self.assertEqual(account_snapshot(self.rub).cny_book_cost, Decimal('13688.21'))
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('1961.98'))
        for stat in ['net_assets_cny', 'operating_assets_cny', 'accounts_receivable_cny']:
            self.assertEqual(accounting_dashboard(as_of=DAY)['stats'][stat], before[stat])
        stats = self.client.get('/api/accounting/reports/dashboard-stats/?month=2026-11').json()['stats']
        self.assertEqual(Decimal(stats['operating_assets_cny']), before['operating_assets_cny'])
        payload = dict(action='collect', loan_id=item['id'], amount='1000', account_id=self.rub.pk,
                       business_date=DAY.isoformat(), agent_source='test')
        def collect(key, **patch):
            return self.client.post('/api/accounting/loans/', json.dumps({**payload, **patch}),
                                    content_type='application/json', HTTP_IDEMPOTENCY_KEY=key)
        for changes in [dict(amount='4600.01'), dict(account_id=self.account.pk), dict(amount='0'),
                        dict(business_date='2026-11-19'), dict(action='advance'), dict(interest='1')]:
            self.assertGreaterEqual(collect('invalid', **changes).status_code, 400)
        self.assertEqual(collect('first').status_code, 201)
        self.assertEqual(collect('first').status_code, 200)
        self.assertEqual(collect('first', amount='2000').status_code, 409)
        self.assertEqual(loan_register()['receivables'][0]['outstanding_rub'], 3600)
        self.assertEqual(self.reverse().json()['code'], 'exchange_has_settlements')
        self.assertEqual(collect('last', amount='3600').status_code, 201)
        self.assertEqual(loan_register()['receivables'][0]['outstanding_rub'], 0)
        self.assertEqual(account_snapshot(self.account).original_balance, Decimal('1961.98'))
        self.assertEqual(account_snapshot(self.rub).original_balance, 184600)
        self.assertEqual(account_snapshot(self.rub).cny_book_cost, Decimal('14038.02'))
        self.assertEqual(monthly_profit(month=DAY)['net_profit_cny'], 0)
        self.assertEqual(accounting_dashboard(as_of=DAY)['stats']['net_assets_cny'], before['net_assets_cny'])

    def test_zero_received_and_reversal(self):
        self.assertEqual(self.agreed(received='0').status_code, 201)
        item, = loan_register()['receivables']
        self.assertEqual(item['outstanding_rub'], 184600)
        self.assertFalse(LedgerTransaction.objects.filter(postings__account=self.rub).exists())
        self.assertEqual(self.reverse().status_code, 200)
        self.assertEqual(loan_register()['receivables'], [])
        self.assertEqual(account_snapshot(self.account).original_balance, 16000)
        with self.assertRaises(LedgerError):
            self.settle('collect', loan_id=item['id'], amount='1', key='stale', account_id=self.rub.pk)

    def test_repeated_collections_assign_the_rounding_cent_once(self):
        self.assertEqual(self.agreed(paid='1', received='0', total_cny='1', total_rub='12').status_code, 201)
        loan_id = loan_register()['receivables'][0]['id']
        for index, cost in enumerate(['0.33', '0.67', '1.00']):
            self.settle('collect', loan_id=loan_id, amount='4', key=f'part-{index}', account_id=self.rub.pk)
            self.assertEqual(account_snapshot(self.rub).cny_book_cost, Decimal(cost))
            self.assertEqual(account_snapshot(self.account).original_balance, Decimal('15999.00'))
        self.assertEqual(loan_register()['receivables'][0]['outstanding_rub'], 0)
        self.assertEqual(accounting_dashboard(as_of=DAY)['stats']['net_assets_cny'], 16000)

    def test_plain_loan_cannot_be_collected_as_rubles(self):
        self.new_loan()
        with self.assertRaises(LedgerError):
            self.settle('collect', loan_id=OperatingLoan.objects.get().pk, amount='100', key='wrong-origin',
                        account_id=self.rub.pk)
        self.assertEqual(loan_register()['loans'][0]['outstanding'], 1000)
        self.assertEqual(account_snapshot(self.rub).original_balance, 0)

    def test_no_overpayment_or_two_sided_shortfall(self):
        for paid, received in [('13000', '180000'), ('14039', '180000'), ('14038.02', '184601'),
                               ('14038.02', '184600'), ('14038.02', '-1')]:
            self.assertEqual(self.agreed(paid, received).status_code, 400)
        self.assertEqual(self.agreed(total_cny='14038.021').status_code, 400)
        self.assertEqual(self.agreed(total_rub='1e5').status_code, 400)
        self.assertFalse(LoanCommand.objects.exists())
        self.assertEqual(self.agreed().status_code, 201)
        self.assertEqual(self.reverse().status_code, 200)
        self.assertEqual(account_snapshot(self.rub).original_balance, 0)
