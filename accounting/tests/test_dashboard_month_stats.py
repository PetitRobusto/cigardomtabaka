from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from accounting.expense_actions import record_expense
from accounting.models import Day1Initialization, FundAccount, LedgerPosting
from accounting.services import exchange_to_rub, record_opening_balance
from cigars.models import OrderEvent, SalesOrder, User
from cigars.sales_accounting import receive_sales_order_payment, withdraw_sales_order_payment
from cigars.sales_reports import pending_collection_at


class DashboardMonthStatsTest(TestCase):
    url = '/api/accounting/reports/dashboard-stats/'
    today = date(2026, 12, 10)

    def setUp(self):
        self.staff = User.objects.create_user('period-operator', is_staff=True)
        Day1Initialization.objects.create(status='completed', completed_by=self.staff,
                                          business_date=date(2026, 8, 10))
        self.cny = FundAccount.objects.create(name='人民币', currency='CNY', creation_idempotency_key='cny')
        self.client.force_login(self.staff)

    def month(self, month):
        with patch('accounting.views.moscow_business_date', return_value=self.today):
            return self.client.get(self.url, {'month': month})

    def test_dates_permissions_and_missing_opening(self):
        self.assertEqual(self.month('2026-07').json(), {'as_of': '2026-07-31', 'stats': None})
        self.assertIsNone(self.month('2026-11').json()['stats']['rub_exchange_rate'])
        for month in ('2026-13', '2026-1', '2027-01', '2026-W01', ''):
            self.assertEqual(self.month(month).status_code, 400)
        self.assertEqual(self.client.post(self.url, {'month': '2026-11'}).status_code, 405)
        self.client.logout()
        self.assertEqual(self.month('2026-11').status_code, 403)

    def test_prior_close_and_current_month_through_today(self):
        record_opening_balance(self.cny, Decimal('1000'), Decimal('1000'), LedgerPosting.Category.OPENING_CAPITAL,
                               date(2026, 8, 10), self.staff, 'opening')
        rub = FundAccount.objects.create(name='卢布', currency='RUB', creation_idempotency_key='rub')
        exchange_to_rub(self.cny, rub, '100', '1300', date(2026, 11, 30), self.staff, 'nov-exchange')
        exchange_to_rub(self.cny, rub, '100', '1400', date(2026, 12, 1), self.staff, 'dec-exchange')
        for day, amount in [(date(2026, 11, 30), '11'), (self.today, '22'), (date(2026, 12, 11), '60')]:
            record_expense(category='other', amount=amount, fund_account_id=self.cny.pk,
                           business_date=day, operator=self.staff, idempotency_key=str(day))
        nov = self.month('2026-11').json()
        dec = self.month('2026-12').json()
        self.assertEqual(nov['as_of'], '2026-11-30')
        self.assertEqual(dec['as_of'], '2026-12-10')
        for key, before, now in [
            ('operating_assets_cny', '989.00', '967.00'), ('cny_funds_total', '889.00', '767.00'),
            ('rub_exchange_rate', '13.0000', '13.5000'), ('month_net_profit_cny', '-11.00', '-22.00'),
        ]:
            self.assertEqual((nov['stats'][key], dec['stats'][key]), (before, now))
        self.assertEqual(nov['stats']['inventory_book_cost_cny'], '0.00')

    def test_pending_uses_business_dates_for_cancellation_prices_and_receipt_reversal(self):
        order = SalesOrder.objects.create(fulfillment_status='confirmed', amount_due_cny='120.00')
        OrderEvent.objects.create(sales_order=order, operator=self.staff, command_name='confirm_sales_order',
                                  metadata={'business_date': '2026-11-27'})
        OrderEvent.objects.create(sales_order=order, operator=self.staff, command_name='change_sales_prices',
                                  metadata={'business_date': '2026-12-01', 'old_amount_due_cny': '100',
                                            'new_amount_due_cny': '120'})
        receive_sales_order_payment(order_id=order.pk, amount_cny='30', fund_account=self.cny,
                                    business_date=date(2026, 11, 30), operator=self.staff, idempotency_key='partial')
        withdraw_sales_order_payment(order_id=order.pk, reason='录错', operator=self.staff,
                                     business_date=date(2026, 12, 3), idempotency_key='withdraw')
        SalesOrder.objects.filter(pk=order.pk).update(fulfillment_status='cancelled')
        OrderEvent.objects.create(sales_order=order, operator=self.staff, command_name='cancel_confirmed_sales_order',
                                  metadata={'business_date': '2026-12-07'})
        for day, due in [(date(2026, 11, 26), 0), (date(2026, 11, 30), 70), (date(2026, 12, 1), 90),
                         (date(2026, 12, 3), 120), (date(2026, 12, 7), 0)]:
            self.assertEqual(pending_collection_at(day), {'order_count': int(due > 0), 'amount_cny': due})

    def test_web_confirmation_uses_moscow_day_and_missing_history_remains_unknown(self):
        confirmed = datetime(2026, 11, 30, 21, tzinfo=timezone.utc)
        SalesOrder.objects.create(fulfillment_status='confirmed', amount_due_cny=70, confirmed_at=confirmed)
        self.assertEqual(pending_collection_at(date(2026, 11, 30))['amount_cny'], 0)
        self.assertEqual(pending_collection_at(date(2026, 12, 1))['amount_cny'], 70)
        legacy = SalesOrder.objects.create(fulfillment_status='confirmed', amount_due_cny=20)
        SalesOrder.objects.filter(pk=legacy.pk).update(created_at=confirmed)
        self.assertIsNone(pending_collection_at(date(2026, 12, 1))['amount_cny'])

    def test_legacy_paid_order_with_no_dated_receipt_has_unknown_balance(self):
        SalesOrder.objects.create(fulfillment_status='confirmed', payment_status='paid', amount_due_cny=70,
                                  confirmed_at=datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.assertIsNone(pending_collection_at(date(2026, 11, 30))['amount_cny'])

    def test_early_receipt_only_dates_the_sale_when_confirmation_has_no_business_date(self):
        order = SalesOrder.objects.create(fulfillment_status='confirmed', amount_due_cny='100',
                                         confirmed_at=datetime(2026, 12, 3, tzinfo=timezone.utc))
        receive_sales_order_payment(order_id=order.pk, amount_cny='30', fund_account=self.cny,
                                    business_date=date(2026, 11, 30), operator=self.staff, idempotency_key='early')
        self.assertEqual(pending_collection_at(date(2026, 11, 30))['amount_cny'], 70)
        OrderEvent.objects.create(sales_order=order, operator=self.staff, command_name='confirm_sales_order',
                                  metadata={'business_date': '2026-12-03'})
        self.assertEqual(pending_collection_at(date(2026, 11, 30))['amount_cny'], 0)
        self.assertEqual(pending_collection_at(date(2026, 12, 3))['amount_cny'], 70)
