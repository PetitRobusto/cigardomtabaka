from datetime import date
from decimal import Decimal

from django.db import transaction
from django.test import TestCase
from unittest.mock import patch

from accounting.models import (
    Day1Initialization,
    Expense,
    FundAccount,
    LedgerPosting,
    LedgerTransaction,
)
from accounting.mutation_scope import ledger_mutation_scope
from accounting.services import (
    PostingInput,
    post_transaction,
    record_opening_balance,
    reverse_ledger_transaction,
)
from accounting.expense_actions import record_expense, reverse_expense
from cigars.models import (
    Cigar,
    Customer,
    SalesOrder,
    SalesOrderItem,
    SalesReceipt,
    SalesReturn,
    SalesShipment,
    SalesTransportCost,
    User,
)


class MonthlyBusinessReportTest(TestCase):
    def setUp(self):
        self.operator = User.objects.create_user(
            'monthly-report-operator', password='pass', is_staff=True,
        )
        Day1Initialization.objects.create(
            status=Day1Initialization.Status.COMPLETED,
            business_date=date(2026, 8, 10),
            completed_by=self.operator,
        )
        self.account = FundAccount.objects.create(
            name='月报人民币账户',
            currency=FundAccount.Currency.CNY,
            creation_idempotency_key='monthly-report-account',
        )
        record_opening_balance(
            self.account,
            Decimal('1000.00'),
            Decimal('1000.00'),
            LedgerPosting.Category.OPENING_CAPITAL,
            date(2026, 8, 10),
            self.operator,
            'monthly-report-account-opening',
        )
        self.cigar = Cigar.objects.create(
            brand='Cohiba', english_name='Robustos', name='罗布图',
        )

    def post(self, transaction_type, business_date, postings, key):
        return post_transaction(
            transaction_type=transaction_type,
            business_date=business_date,
            postings=postings,
            operator=self.operator,
            idempotency_key=key,
            source_type='monthly_report_test',
            source_id=key,
        )

    def shipment(self, *, business_date, goods, cost, key, customer=None,
                 transport_fee=Decimal('0.00'), company_pays=False):
        amount_due = goods + transport_fee
        order = SalesOrder.objects.create(
            customer=customer,
            customer_name='' if customer else f'散客-{key}',
            goods_amount_cny=goods,
            customer_transport_fee_cny=transport_fee,
            transport_payer=(
                SalesOrder.TransportPayer.COMPANY
                if company_pays else SalesOrder.TransportPayer.CUSTOMER
            ),
            amount_due_cny=amount_due,
            fifo_cost_cny=cost,
            actual_transport_cost_cny=Decimal('0.00'),
            contribution_profit_cny=amount_due - cost,
            total_revenue=amount_due,
            total_cost=cost,
            total_profit=amount_due - cost,
            fulfillment_status=SalesOrder.FulfillmentStatus.SHIPPED,
            payment_status=SalesOrder.PaymentStatus.UNPAID,
            status='shipped',
            operator=self.operator,
        )
        item = SalesOrderItem.objects.create(
            sales_order=order,
            cigar=self.cigar,
            quantity=1,
            unit_price=goods,
            unit_cost=cost,
            revenue=goods,
            cost=cost,
            profit=goods - cost,
        )
        ledger = self.post(
            LedgerTransaction.TransactionType.SALES_SHIPMENT,
            business_date,
            [
                PostingInput(
                    category=LedgerPosting.Category.ACCOUNTS_RECEIVABLE,
                    currency='CNY', amount=amount_due, cny_amount=amount_due,
                ),
                PostingInput(
                    category=LedgerPosting.Category.SALES_REVENUE,
                    currency='CNY', amount=-goods, cny_amount=-goods,
                ),
                PostingInput(
                    category=LedgerPosting.Category.CUSTOMER_TRANSPORT_REVENUE,
                    currency='CNY', amount=-transport_fee, cny_amount=-transport_fee,
                ),
                PostingInput(
                    category=LedgerPosting.Category.COST_OF_GOODS_SOLD,
                    currency='CNY', amount=cost, cny_amount=cost,
                ),
                PostingInput(
                    category=LedgerPosting.Category.INVENTORY,
                    currency='CNY', amount=-cost, cny_amount=-cost,
                ),
            ],
            f'{key}-shipment-ledger',
        )
        shipment = SalesShipment.objects.create(
            sales_order=order,
            business_date=business_date,
            fifo_cost_cny=cost,
            ledger_transaction=ledger,
            operator=self.operator,
        )
        return order, item, shipment

    def transport_cost(self, order, *, business_date, amount, key):
        ledger = self.post(
            LedgerTransaction.TransactionType.SALES_TRANSPORT_COST,
            business_date,
            [
                PostingInput(
                    category=LedgerPosting.Category.TRANSPORT_EXPENSE,
                    currency='CNY', amount=amount, cny_amount=amount,
                ),
                PostingInput(
                    account=self.account,
                    currency='CNY', amount=-amount, cny_amount=-amount,
                ),
            ],
            f'{key}-transport-ledger',
        )
        return SalesTransportCost.objects.create(
            sales_order=order,
            actual_cost_cny=amount,
            fund_account=self.account,
            business_date=business_date,
            ledger_transaction=ledger,
            operator=self.operator,
        )

    def test_dashboard_carries_posted_stock_transit_and_corrected_shipment_at_month_end(self):
        from accounting.selectors import dashboard_month_stats
        from cigars.models import OrderEvent

        category = LedgerPosting.Category
        def line(category, amount):
            return PostingInput(category=category, currency='CNY', amount=Decimal(amount), cny_amount=Decimal(amount))

        self.post(LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT, date(2026, 8, 10),
                  [line(category.INVENTORY, '150'), line(category.OPENING_CAPITAL, '-150')], 'stock')
        self.post(LedgerTransaction.TransactionType.PURCHASE_PAYMENT, date(2026, 8, 23),
                  [line(category.PURCHASE_IN_TRANSIT, '250'), PostingInput(account=self.account,
                   currency='CNY', amount=Decimal('-250'), cny_amount=Decimal('-250'))], 'transit')
        self.post(LedgerTransaction.TransactionType.PURCHASE_RECEIPT, date(2026, 9, 3),
                  [line(category.INVENTORY, '250'), line(category.PURCHASE_IN_TRANSIT, '-250')], 'arrival')
        order, _, _ = self.shipment(business_date=date(2026, 8, 31), goods=Decimal('100'),
                                    cost=Decimal('40'), key='corrected')
        OrderEvent.objects.create(sales_order=order, operator=self.operator, command_name='change_sales_prices',
                                  metadata={'business_date': '2026-09-05', 'shipment_business_date': '2026-08-31',
                                            'old_amount_due_cny': '120', 'new_amount_due_cny': '100'})
        balances = []
        for month in (8, 9):
            stats = dashboard_month_stats(month=date(2026, month, 1), today=date(2026, 9, 15),
                                         opening_date=date(2026, 8, 10))['stats']
            balances.append(stats['inventory_book_cost_cny'])
            self.assertEqual(stats['operating_assets_cny'], 1210)
            self.assertEqual(stats['pending_collection_cny'], 100)
        self.assertEqual(balances, [110, 360])

    def test_sales_income_cost_structure_and_zero_base_comparison(self):
        customer = Customer.objects.create(name='月报客户')
        company_order, _item, _shipment = self.shipment(
            business_date=date(2026, 8, 15),
            goods=Decimal('100.00'), cost=Decimal('40.00'),
            key='company-paid', customer=customer, company_pays=True,
        )
        self.transport_cost(
            company_order,
            business_date=date(2026, 8, 15),
            amount=Decimal('20.00'), key='company-paid',
        )
        self.shipment(
            business_date=date(2026, 8, 18),
            goods=Decimal('80.00'), cost=Decimal('30.00'),
            transport_fee=Decimal('10.00'),
            key='customer-paid', customer=customer,
        )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            report = monthly_business_report(month=date(2026, 8, 1))

        self.assertEqual(report['profit']['sales_revenue_cny'], Decimal('190.00'))
        self.assertEqual(report['profit']['product_cost_cny'], Decimal('70.00'))
        self.assertEqual(report['profit']['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(report['profit']['sales_profit_cny'], Decimal('100.00'))
        self.assertEqual(report['profit']['core_operating_profit_cny'], Decimal('100.00'))
        self.assertEqual(report['profit']['net_operating_profit_cny'], Decimal('100.00'))
        self.assertEqual(report['sales']['fulfillment_order_count'], 2)
        self.assertEqual(report['sales']['net_sales_revenue_cny'], Decimal('190.00'))
        self.assertEqual(
            report['comparison']['metrics']['sales_revenue_cny']['status'], 'new',
        )
        self.assertIsNone(
            report['comparison']['metrics']['sales_revenue_cny']['change_rate'],
        )
        brand = report['rankings']['brands'][0]
        self.assertEqual(brand['name'], '高希霸')
        self.assertEqual(brand['net_sales_revenue_cny'], Decimal('190.00'))
        self.assertEqual(brand['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(report['customers']['new_customer_count'], 1)
        self.assertEqual(report['customers']['repeat_customer_count'], 1)
        self.assertEqual(report['customers']['new_customer_rate'], Decimal('1.0000'))
        self.assertEqual(report['customers']['repeat_customer_rate'], Decimal('1.0000'))
        self.assertEqual(report['customers']['fulfilled_order_count'], 2)
        self.assertEqual(report['customers']['average_order_revenue_cny'], Decimal('95.00'))
        self.assertEqual(report['customers']['identified_customer_revenue_cny'], Decimal('190.00'))
        conclusion_text = ' '.join(item['text'] for item in report['conclusions'])
        self.assertIn('本月净销售收入 ¥190.00，销售利润 ¥100.00，销售利润率 52.6%。', conclusion_text)
        self.assertIn('上月可比期间没有净销售收入，本月为 ¥190.00。', conclusion_text)
        self.assertNotIn('已按', conclusion_text)
        self.assertNotIn('用于观察', conclusion_text)
        self.assertTrue(report['conclusions'][0]['metric_keys'])

    def test_cost_breakdown_separates_transport_and_groups_utilities_under_other(self):
        for index, (category, subcategory, amount) in enumerate((
            (Expense.Category.OTHER, Expense.Subcategory.TRANSPORT_TAXI, '30.00'),
            (Expense.Category.UTILITIES, Expense.Subcategory.ELECTRICITY, '20.00'),
            (Expense.Category.OTHER, Expense.Subcategory.OTHER, '10.00'),
        )):
            record_expense(
                category=category,
                subcategory=subcategory,
                amount=amount,
                fund_account_id=self.account.pk,
                business_date=date(2026, 8, 20),
                operator=self.operator,
                idempotency_key=f'monthly-report-expense-{index}',
            )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            report = monthly_business_report(month=date(2026, 8, 1))

        breakdown = report['profit']['operating_expense_breakdown']
        self.assertEqual(report['profit']['operating_expenses_cny'], Decimal('60.00'))
        self.assertEqual(breakdown['transport_cny'], Decimal('30.00'))
        self.assertEqual(breakdown['other_cny'], Decimal('30.00'))
        self.assertNotIn('utilities_cny', breakdown)

    def test_gift_details_reconcile_and_keep_zero_net_activity(self):
        from accounting.monthly_reports import monthly_business_report

        gifts = []
        for index, day in enumerate((11, 13)):
            gifts.append(record_expense(
                category='other', subcategory='marketing_gift', amount='25.00',
                fund_account_id=self.account.pk, business_date=date(2026, 8, day),
                operator=self.operator, idempotency_key=f'gift-{index}', note=f'客户礼品 {index}',
            ))
        reverse_expense(expense_id=gifts[0].pk, business_date=date(2026, 8, 14),
                        operator=self.operator, idempotency_key='gift-reversal', reason='撤销重复')
        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 8, 12)):
            partial = monthly_business_report(month=date(2026, 8, 1))
        self.assertEqual(partial['profit']['operating_expenses_cny'], 25)
        self.assertEqual(len(partial['posting_groups']['expenses'][0]['entries']), 1)
        reverse_expense(expense_id=gifts[1].pk, business_date=date(2026, 8, 15),
                        operator=self.operator, idempotency_key='gift-reversal-2', reason='重复')
        report = monthly_business_report(month=date(2026, 8, 1))
        group, = report['posting_groups']['expenses']
        self.assertEqual(group['label'], Expense.Subcategory.MARKETING_GIFT.label)
        self.assertEqual(group['total_cny'], report['profit']['operating_expenses_cny'])
        self.assertEqual(group['total_cny'], 0)
        self.assertEqual([row['amount_cny'] for row in group['entries']], [25, 25, -25, -25])
        self.assertEqual(group['entries'][1]['note'], '客户礼品 1')

    def test_transport_cost_reversal_follows_its_business_month(self):
        expense = record_expense(
            category=Expense.Category.OTHER,
            subcategory=Expense.Subcategory.TRANSPORT_TAXI,
            amount='30.00',
            fund_account_id=self.account.pk,
            business_date=date(2026, 8, 20),
            operator=self.operator,
            idempotency_key='monthly-report-transport-cross-month',
        )
        reverse_expense(
            expense_id=expense.pk,
            business_date=date(2026, 9, 2),
            operator=self.operator,
            idempotency_key='monthly-report-transport-cross-month-reversal',
            reason='次月冲正测试',
        )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 10, 16)):
            august = monthly_business_report(month=date(2026, 8, 1))
            september = monthly_business_report(month=date(2026, 9, 1))

        self.assertEqual(
            august['profit']['operating_expense_breakdown']['transport_cny'],
            Decimal('30.00'),
        )
        self.assertEqual(
            september['profit']['operating_expense_breakdown']['transport_cny'],
            Decimal('-30.00'),
        )
        self.assertEqual(
            august['profit']['operating_expenses_cny']
            + september['profit']['operating_expenses_cny'],
            Decimal('0.00'),
        )

    def test_transport_cost_and_same_month_reversal_net_to_zero(self):
        expense = record_expense(
            category=Expense.Category.OTHER,
            subcategory=Expense.Subcategory.TRANSPORT_TAXI,
            amount='30.00',
            fund_account_id=self.account.pk,
            business_date=date(2026, 8, 20),
            operator=self.operator,
            idempotency_key='monthly-report-transport-same-month',
        )
        reverse_expense(
            expense_id=expense.pk,
            business_date=date(2026, 8, 21),
            operator=self.operator,
            idempotency_key='monthly-report-transport-same-month-reversal',
            reason='同月冲正测试',
        )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            report = monthly_business_report(month=date(2026, 8, 1))

        self.assertEqual(
            report['profit']['operating_expense_breakdown']['transport_cny'],
            Decimal('0.00'),
        )
        self.assertEqual(report['profit']['operating_expenses_cny'], Decimal('0.00'))

    def test_fulfillment_receipt_and_return_follow_their_own_business_months(self):
        customer = Customer.objects.create(name='跨月客户')
        order, _item, shipment = self.shipment(
            business_date=date(2026, 8, 31),
            goods=Decimal('100.00'), cost=Decimal('40.00'),
            transport_fee=Decimal('10.00'), key='cross-month', customer=customer,
        )
        self.transport_cost(
            order,
            business_date=date(2026, 9, 1),
            amount=Decimal('20.00'), key='cross-month',
        )
        receipt_ledger = self.post(
            LedgerTransaction.TransactionType.SALES_RECEIPT,
            date(2026, 9, 1),
            [
                PostingInput(
                    account=self.account,
                    currency='CNY', amount=Decimal('110.00'), cny_amount=Decimal('110.00'),
                ),
                PostingInput(
                    category=LedgerPosting.Category.ACCOUNTS_RECEIVABLE,
                    currency='CNY', amount=Decimal('-110.00'), cny_amount=Decimal('-110.00'),
                ),
            ],
            'cross-month-receipt-ledger',
        )
        SalesReceipt.objects.create(
            sales_order=order,
            amount_cny=Decimal('110.00'),
            fund_account=self.account,
            business_date=date(2026, 9, 1),
            ledger_transaction=receipt_ledger,
            operator=self.operator,
        )
        reversal = reverse_ledger_transaction(
            original_transaction=shipment.ledger_transaction,
            business_date=date(2026, 9, 2),
            operator=self.operator,
            idempotency_key='cross-month-return-ledger',
            reason='次月退货',
        )
        with transaction.atomic(), ledger_mutation_scope(
            reason='sales_return_fact',
            model='cigars.SalesReturn',
            operator=self.operator,
        ):
            SalesReturn.objects.create(
                sales_order=order,
                sales_shipment=shipment,
                amount_cny=Decimal('110.00'),
                fifo_cost_cny=Decimal('40.00'),
                ledger_transaction=reversal,
                business_date=date(2026, 9, 2),
                operator=self.operator,
                reason='次月退货',
            )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            august = monthly_business_report(month=date(2026, 8, 1))
            september = monthly_business_report(month=date(2026, 9, 1))

        self.assertIn('negative_sales', [c['code'] for c in september['conclusions']])
        from cigars.sales_reports import pending_collection_at
        self.assertEqual(pending_collection_at(date(2026, 8, 31))['amount_cny'], 110)
        self.assertEqual(pending_collection_at(date(2026, 9, 2))['order_count'], 0)
        self.assertEqual(august['profit']['sales_revenue_cny'], Decimal('110.00'))
        self.assertEqual(august['profit']['human_cost_cny'], Decimal('0.00'))
        self.assertEqual(august['rankings']['brands'][0]['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(august['rankings']['products'][0]['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(august['rankings']['customers'][0]['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(
            august['rankings']['unallocated_human_cost_cny'], Decimal('-20.00'),
        )
        self.assertEqual(august['cash']['sales_receipts_cny'], Decimal('0.00'))
        self.assertEqual(september['cash']['sales_receipts_cny'], Decimal('110.00'))
        self.assertEqual(september['sales']['fulfillment_order_count'], 0)
        self.assertEqual(september['sales']['return_order_count'], 1)
        self.assertEqual(september['profit']['sales_revenue_cny'], Decimal('-110.00'))
        self.assertEqual(september['profit']['product_cost_cny'], Decimal('-40.00'))
        self.assertEqual(september['profit']['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(september['profit']['sales_profit_cny'], Decimal('-90.00'))
        self.assertEqual(september['rankings']['brands'][0]['human_cost_cny'], Decimal('0.00'))
        self.assertEqual(september['rankings']['products'][0]['human_cost_cny'], Decimal('0.00'))
        self.assertEqual(september['rankings']['customers'][0]['human_cost_cny'], Decimal('0.00'))
        self.assertEqual(
            september['rankings']['unallocated_human_cost_cny'], Decimal('20.00'),
        )

    def test_current_month_compares_the_same_elapsed_days(self):
        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            report = monthly_business_report(month=date(2026, 9, 1))

        self.assertTrue(report['period']['is_current_month'])
        self.assertEqual(report['period']['period_end'], date(2026, 9, 16))
        self.assertEqual(report['comparison']['mode'], 'same_days_previous_month')
        self.assertEqual(report['comparison']['previous_period_start'], date(2026, 8, 1))
        self.assertEqual(report['comparison']['previous_period_end'], date(2026, 8, 16))

    def test_transport_settlement_stays_unallocated_from_rankings(self):
        order, _item, _shipment = self.shipment(
            business_date=date(2026, 8, 18),
            goods=Decimal('100.00'), cost=Decimal('40.00'),
            key='settlement-unallocated', company_pays=True,
        )
        self.transport_cost(
            order,
            business_date=date(2026, 8, 18),
            amount=Decimal('20.00'), key='settlement-unallocated',
        )
        self.post(
            LedgerTransaction.TransactionType.EXPENSE,
            date(2026, 8, 19),
            [
                PostingInput(
                    category=LedgerPosting.Category.TRANSPORT_SETTLEMENT_EXPENSE,
                    currency='CNY', amount=Decimal('15.00'), cny_amount=Decimal('15.00'),
                ),
                PostingInput(
                    account=self.account,
                    currency='CNY', amount=Decimal('-15.00'), cny_amount=Decimal('-15.00'),
                ),
            ],
            'settlement-unallocated-ledger',
        )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            report = monthly_business_report(month=date(2026, 8, 1))

        self.assertEqual(report['profit']['human_cost_cny'], Decimal('35.00'))
        self.assertEqual(report['rankings']['brands'][0]['human_cost_cny'], Decimal('20.00'))
        self.assertEqual(
            report['rankings']['unallocated_human_cost_cny'], Decimal('15.00'),
        )

    def test_historical_inventory_uses_ledger_and_customer_identity_excludes_guests(self):
        self.post(
            LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT,
            date(2026, 8, 10),
            [
                PostingInput(
                    category=LedgerPosting.Category.INVENTORY,
                    currency='CNY', amount=Decimal('100.00'), cny_amount=Decimal('100.00'),
                ),
                PostingInput(
                    category=LedgerPosting.Category.INVENTORY_ADJUSTMENT_GAIN,
                    currency='CNY', amount=Decimal('-100.00'), cny_amount=Decimal('-100.00'),
                ),
            ],
            'inventory-opening',
        )
        self.post(
            LedgerTransaction.TransactionType.PURCHASE_RECEIPT,
            date(2026, 9, 2),
            [
                PostingInput(
                    category=LedgerPosting.Category.INVENTORY,
                    currency='CNY', amount=Decimal('50.00'), cny_amount=Decimal('50.00'),
                ),
                PostingInput(
                    category=LedgerPosting.Category.PURCHASE_IN_TRANSIT,
                    currency='CNY', amount=Decimal('-50.00'), cny_amount=Decimal('-50.00'),
                ),
            ],
            'inventory-receipt',
        )
        self.post(
            LedgerTransaction.TransactionType.INVENTORY_ADJUSTMENT,
            date(2026, 9, 20),
            [
                PostingInput(
                    category=LedgerPosting.Category.INVENTORY,
                    currency='CNY', amount=Decimal('-10.00'), cny_amount=Decimal('-10.00'),
                ),
                PostingInput(
                    category=LedgerPosting.Category.INVENTORY_ADJUSTMENT_LOSS,
                    currency='CNY', amount=Decimal('10.00'), cny_amount=Decimal('10.00'),
                ),
            ],
            'inventory-adjustment',
        )
        new_customer = Customer.objects.create(name='八月新客')
        existing_customer = Customer.objects.create(name='历史客户')
        self.shipment(
            business_date=date(2026, 8, 20), goods=Decimal('10.00'),
            cost=Decimal('0.00'), key='existing-august', customer=existing_customer,
            company_pays=True,
        )
        self.shipment(
            business_date=date(2026, 9, 10), goods=Decimal('30.00'),
            cost=Decimal('20.00'), key='new-first', customer=new_customer,
            company_pays=True,
        )
        self.shipment(
            business_date=date(2026, 9, 12), goods=Decimal('20.00'),
            cost=Decimal('0.00'), key='new-repeat', customer=new_customer,
            company_pays=True,
        )
        self.shipment(
            business_date=date(2026, 9, 14), goods=Decimal('20.00'),
            cost=Decimal('0.00'), key='existing-september', customer=existing_customer,
            company_pays=True,
        )
        self.shipment(
            business_date=date(2026, 9, 16), goods=Decimal('20.00'),
            cost=Decimal('0.00'), key='guest', company_pays=True,
        )

        from accounting.monthly_reports import monthly_business_report

        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 10, 16)):
            report = monthly_business_report(month=date(2026, 9, 1))

        self.assertEqual(report['inventory']['opening_cost_cny'], Decimal('100.00'))
        self.assertEqual(report['inventory']['received_cost_cny'], Decimal('50.00'))
        self.assertEqual(report['inventory']['product_cost_consumed_cny'], Decimal('20.00'))
        self.assertEqual(report['inventory']['adjustment_net_cny'], Decimal('-10.00'))
        self.assertEqual(report['inventory']['closing_cost_cny'], Decimal('120.00'))
        self.assertEqual(report['inventory']['average_cost_cny'], Decimal('110.00'))
        self.assertEqual(report['customers']['fulfilled_customer_count'], 2)
        self.assertEqual(report['customers']['new_customer_count'], 1)
        self.assertEqual(report['customers']['repeat_customer_count'], 2)
        self.assertEqual(report['customers']['fulfilled_order_count'], 4)
        self.assertEqual(report['customers']['average_order_revenue_cny'], Decimal('22.50'))
        self.assertEqual(report['customers']['identified_customer_revenue_cny'], Decimal('70.00'))
        self.assertTrue(report['customers']['guest_orders_excluded'])
        self.assertEqual(report['inventory']['warnings']['status'], 'unavailable')

    def test_api_validation_and_legacy_monthly_profit_compatibility(self):
        url = '/api/accounting/reports/monthly-business/?month=2026-08'
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(User.objects.create_user('nonstaff-report'))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.operator)

        invalid = self.client.get('/api/accounting/reports/monthly-business/?month=bad')
        legacy = self.client.get('/api/accounting/reports/monthly-profit/?month=2026-08')
        with patch('accounting.monthly_reports.moscow_business_date', return_value=date(2026, 9, 16)):
            valid = self.client.get('/api/accounting/reports/monthly-business/?month=2026-08')

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json()['error'], 'month 必须是 YYYY-MM')
        self.assertEqual(legacy.status_code, 200)
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.json()['period']['month'], '2026-08')
        self.assertIn('profit', valid.json())
