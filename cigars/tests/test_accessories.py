from datetime import date
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, tag
from PIL import Image

from accounting.action_serializers import serialize_purchase_order
from accounting.models import Day1Initialization, FundAccount, LedgerPosting
from accounting.monthly_reports import monthly_business_report
from accounting.purchase_actions import (
    PurchaseActionError, create_purchase_order, pay_purchase_order,
    receive_paid_purchase_order, reverse_received_purchase_order,
)
from accounting.services import record_opening_balance
from accounting.selectors import dashboard_month_stats
from cigars.accessories import product_rows
from cigars.inventory_audit import audit_inventory
from cigars.models import Accessory, Cigar, PurchaseBatch, StockMovement, Supplier, User
from cigars.preorders import source_options
from cigars.sales_accounting import return_sales_order, ship_sales_order
from cigars.services import (
    OrderServiceError, cancel_confirmed_sales_order, confirm_sales_order,
    create_sales_order_draft, serialize_sales_order,
)


class AccessoryLifecycleTest(TestCase):
    day = date(2026, 8, 10)

    def setUp(self):
        self.operator = User.objects.create_user('preorder', password='x', is_staff=True)
        Day1Initialization.objects.create(singleton_key='company', status='completed', business_date=self.day, completed_by=self.operator)
        self.supplier = Supplier.objects.create(name='预售供货商')
        self.cigar = Cigar.objects.create(english_name='Preorder Cigar', name='预售雪茄')
        self.rub = FundAccount.objects.create(name='卢布', currency='RUB', creation_idempotency_key='rub')
        self.cny = FundAccount.objects.create(name='人民币', currency='CNY', creation_idempotency_key='cny')
        record_opening_balance(self.rub, Decimal('12000'), Decimal('1000'), LedgerPosting.Category.OPENING_CAPITAL, self.day, self.operator, 'opening')
        self.sequence = 0
        mock = patch('internal_notifications.business.schedule_order_notification')
        mock.start()
        self.addCleanup(mock.stop)
        self.product = Accessory.objects.create(sku='X', name='橡木剪', unit='把', category='cutter',
            wholesale_price='30', is_active=True, can_preorder=True)
        self.piece = dict(accessory_id=self.product.pk, purchase_unit='piece', quantity=3, unit_price_rub_per_piece='120')
        self.stick = dict(cigar_id=self.cigar.pk, purchase_unit='stick', quantity_sticks=4, unit_price_rub_per_stick='120')
        self.sale = dict(accessory_id=self.product.pk, sale_unit='piece', quantity=2, unit_price='30')
        self.product.refresh_from_db()

    def key(self):
        self.sequence += 1
        return f'accessories-{self.sequence}'

    def buy(self, *rows, key=None):
        return create_purchase_order(supplier_id=self.supplier.pk, items=list(rows), business_date=self.day,
            operator=self.operator, idempotency_key=key or self.key())

    def draft(self, *items):
        return create_sales_order_draft(items=list(items), operator=self.operator, customer_name='测试客户')

    def confirm(self, order):
        return confirm_sales_order(sales_order_id=order.pk, operator=self.operator, business_date=self.day)

    def arrive(self, source):
        pay_purchase_order(purchase_order_id=source.pk, rub_account_id=self.rub.pk, business_date=self.day, operator=self.operator, idempotency_key=self.key())
        return receive_paid_purchase_order(purchase_order_id=source.pk, business_date=self.day, operator=self.operator, idempotency_key=self.key())

    def assertBalance(self, physical, available, cost, profit=0):
        facts = next(product_rows([self.product]))
        self.assertEqual(facts['received_quantity'] - facts['shipped_quantity'], physical)
        self.assertEqual((facts['on_hand_quantity'], facts['total_stock'], facts['total_cost'], facts['profit']),
                         (physical, available, cost, profit))
        audit = audit_inventory()
        self.assertTrue(audit.ok, audit.issues)

    def stats(self, day=None):
        return dashboard_month_stats(month=day or self.day, today=day or self.day, opening_date=self.day)['stats']

    def test_asset_display_uses_paid_cost_then_restores_returns_on_business_date(self):
        source = self.buy(self.stick, self.piece)
        self.assertEqual(self.stats()['accessory_valuation']['cost_cny'], 0)
        pay_purchase_order(purchase_order_id=source.pk, rub_account_id=self.rub.pk, business_date=self.day,
                           operator=self.operator, idempotency_key=self.key())
        expected = {'cost_cny': Decimal('30.00'), 'excluded_cny': Decimal('970.00'),
                    'at_30_percent_cny': Decimal('979.00')}
        self.assertEqual(self.stats()['accessory_valuation'], expected)
        receive_paid_purchase_order(purchase_order_id=source.pk, business_date=self.day,
                                    operator=self.operator, idempotency_key=self.key())
        order = self.confirm(self.draft(self.sale, dict(cigar_id=self.cigar.pk, quantity=3, unit_price='25')))
        self.assertEqual(self.stats()['accessory_valuation'], expected)
        sold, returned = date(2026, 9, 1), date(2026, 10, 1)
        ship_sales_order(order_id=order.pk, business_date=sold, operator=self.operator, idempotency_key=self.key())
        return_sales_order(order_id=order.pk, business_date=returned, operator=self.operator,
                           idempotency_key=self.key(), reason='整单退货')
        self.assertEqual(self.stats()['accessory_valuation'], expected)
        september = self.stats(sold)
        self.assertEqual(september['operating_assets_cny'], Decimal('1085.00'))
        self.assertEqual(september['inventory_book_cost_cny'], Decimal('20.00'))
        self.assertEqual(september['accessory_valuation'], {
            'cost_cny': Decimal('10.00'), 'excluded_cny': Decimal('1075.00'),
            'at_30_percent_cny': Decimal('1078.00'),
        })
        self.assertEqual(self.stats(returned)['accessory_valuation'], expected)

    def test_asset_display_does_not_offset_backdated_shipment_against_other_purchases(self):
        other = Accessory.objects.create(sku='Y', name='其他配件', unit='把', category='cutter')
        self.arrive(self.buy(dict(self.piece, accessory_id=other.pk)))
        source = self.buy(self.piece)
        payment_day = date(2026, 9, 1)
        pay_purchase_order(purchase_order_id=source.pk, rub_account_id=self.rub.pk, business_date=payment_day,
                           operator=self.operator, idempotency_key=self.key())
        receive_paid_purchase_order(purchase_order_id=source.pk, business_date=payment_day,
                                    operator=self.operator, idempotency_key=self.key())
        order = self.confirm(self.draft(self.sale))
        ship_sales_order(order_id=order.pk, business_date=self.day, operator=self.operator, idempotency_key=self.key())
        self.assertIsNone(self.stats()['accessory_valuation'])
        self.assertEqual(self.stats(payment_day)['accessory_valuation']['cost_cny'], 40)

    def test_asset_display_rounds_the_included_share_once(self):
        source = self.buy(dict(self.piece, quantity=1, unit_price_rub_per_piece='0.60'))
        self.arrive(source)
        self.client.force_login(self.operator)
        response = self.client.get('/api/accounting/reports/dashboard-stats/', {'month': '2026-08'})
        stats = response.json()['stats']
        self.assertEqual(stats['operating_assets_cny'], '1000.00')
        self.assertEqual(stats['accessory_valuation'], {
            'cost_cny': '0.05', 'excluded_cny': '999.95', 'at_30_percent_cny': '999.97',
        })

    def test_mixed_order_cost_profit_report_and_return(self):
        source = self.buy(self.piece, self.stick, key='mixed')
        self.assertEqual(self.buy(self.piece, self.stick, key='mixed').pk, source.pk)
        self.assertEqual(source.rub_total, Decimal('840'))
        self.assertEqual(serialize_purchase_order(source)['included_vat_rub'], '151.48')
        self.assertFalse(StockMovement.objects.exists())
        self.arrive(source)
        self.assertBalance(3, 3, 30)
        order = self.confirm(self.draft(self.sale, dict(cigar_id=self.cigar.pk, quantity=3, unit_price='25')))
        self.assertBalance(3, 1, 30)
        self.assertEqual(order.amount_due_cny, Decimal('135'))
        self.assertEqual(serialize_sales_order(order)['items'][0]['unit_label'], '把')
        shipment = dict(order_id=order.pk, business_date=self.day, operator=self.operator, idempotency_key=self.key())
        ship_sales_order(**shipment)
        ship_sales_order(**shipment)
        self.assertBalance(1, 1, 10, 40)
        report = monthly_business_report(month=self.day)
        ranking = {r['name']: r for r in report['rankings']['products']}
        self.assertEqual(ranking['橡木剪']['piece_quantity'], 2)
        self.assertEqual(sum(r['quantity'] for r in ranking.values()), 3)
        return_sales_order(order_id=order.pk, business_date=self.day, operator=self.operator, idempotency_key=self.key(), reason='整单退货')
        self.assertBalance(3, 3, 30)

    def test_preorder_arrival_cancellation_and_overcommit(self):
        source = self.buy(self.piece, self.stick)
        preorder = dict(self.sale, fulfillment_type='preorder', source_purchase_order_id=source.pk)
        order = self.confirm(self.draft(preorder))
        rows = {x['sale_unit']: x for x in source_options(source)['items']}
        self.assertEqual(rows['piece']['remaining_quantity'], 1)
        self.assertEqual(rows['stick']['remaining_quantity'], 4)
        with self.assertRaises(OrderServiceError):
            self.confirm(self.draft(preorder))
        self.arrive(source)
        self.assertBalance(3, 1, 30)
        cancel_confirmed_sales_order(sales_order_id=order.pk, operator=self.operator, business_date=self.day)
        self.assertBalance(3, 3, 30)

    def test_fifo_and_insufficient_stock_rollback(self):
        self.arrive(self.buy(dict(self.piece, quantity=1)))
        self.arrive(self.buy(dict(self.piece, unit_price_rub_per_piece='240')))
        self.assertBalance(4, 4, 70)
        with self.assertRaises(OrderServiceError):
            self.confirm(self.draft(self.sale, dict(self.sale, quantity=3)))
        self.assertBalance(4, 4, 70)
        order = self.confirm(self.draft(self.sale))
        self.assertBalance(4, 2, 70)
        ship_sales_order(order_id=order.pk, business_date=self.day, operator=self.operator, idempotency_key=self.key())
        self.assertBalance(2, 2, 40, 30)

    def test_reverse_mixed_unused_receipt(self):
        source = self.buy(self.piece, self.stick)
        self.arrive(source)
        reverse_received_purchase_order(purchase_order_id=source.pk, business_date=self.day,
            operator=self.operator, idempotency_key=self.key(), reason='测试')
        self.assertBalance(0, 0, 0)
        self.assertEqual(self.stats()['accessory_valuation']['cost_cny'], 30)
        self.assertFalse(PurchaseBatch.objects.filter(reversed_at__isnull=True).exists())

    def test_shape_and_availability(self):
        for patch in [dict(quantity=1.1), dict(cigar_id=self.cigar.pk), dict(box_size=1), dict(sale_unit='stick')]:
            with self.assertRaises(OrderServiceError):
                self.draft(self.sale | patch)
        for patch in [dict(quantity=1.1), dict(cigar_id=self.cigar.pk), dict(box_size=1), dict(purchase_unit='stick')]:
            with self.assertRaises(PurchaseActionError):
                self.buy(self.piece | patch)
        Accessory.objects.update(can_preorder=False)
        with self.assertRaises(OrderServiceError):
            self.draft(dict(self.sale, fulfillment_type='preorder', source_purchase_order_id=self.buy(self.piece).pk))
        Accessory.objects.update(is_active=False)
        with self.assertRaises(OrderServiceError):
            self.draft(self.sale)

    def test_staff_upload_and_pricing(self):
        url = '/api/accessories/'
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.operator)
        with TemporaryDirectory() as directory, self.settings(MEDIA_ROOT=directory):
            image = BytesIO()
            Image.new('RGB', (8, 8)).save(image, 'PNG')
            form = dict(article='009', name='礼盒', name_ru='Коробка', category='set', unit='套')
            self.assertEqual(self.client.post(url, dict(form, is_active='true')).status_code, 400)
            response = self.client.post(url, dict(form, image=SimpleUploadedFile('a.png', image.getvalue())))
            self.assertEqual(response.status_code, 200, response.content)
            item = response.json()['item']
            self.assertTrue(item['thumb_url'])
            self.assertFalse(item['is_active'])
            detail = url + str(item['id']) + '/'
            result = self.client.post(detail, dict(is_active='true', wholesale_price='12.50', retail_price='15'))
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.json()['item']['wholesale_price'], 12.5)
            self.assertEqual(result.json()['item']['thumb_url'], item['thumb_url'])
            self.assertEqual(self.client.post(detail, dict(image=SimpleUploadedFile('a.png', b'bad'))).status_code, 400)

    def test_partial_dispatch_counts_only_shipped_units(self):
        self.arrive(self.buy(self.piece))
        order = self.confirm(self.draft(self.sale))
        self.client.force_login(self.operator)
        data = serialize_sales_order(order)
        response = self.client.post(f'/api/sales/orders/{order.pk}/dispatch/', {
            'business_date': self.day.isoformat(), 'expected_revision': data['price_revision'],
            'items': [{'id': data['items'][0]['id'], 'quantity': 1}],
        }, content_type='application/json', HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertBalance(2, 1, 20, 20)
        self.assertEqual(self.stats()['accessory_valuation']['cost_cny'], 20)
        row = monthly_business_report(month=self.day)['rankings']['products'][0]
        self.assertEqual(row['piece_quantity'], 1)
        self.assertEqual(row['quantity'], 0)
        Accessory.objects.update(is_active=False)
        partial = response.json()['sales_order']
        result = self.client.post(f'/api/sales/orders/{order.pk}/adjust-remainder/', {
            'business_date': self.day.isoformat(), 'expected_revision': partial['price_revision'],
            'items': [{'id': data['items'][0]['id'], 'quantity': 2}],
        }, content_type='application/json', HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(result.status_code, 409, result.content)
        self.assertIn('已下架', str(result.json()))
        self.assertBalance(2, 1, 20, 20)

    def test_delisted_item_may_reduce_but_cannot_increase(self):
        self.arrive(self.buy(self.piece))
        order = self.confirm(self.draft(self.sale))
        self.client.force_login(self.operator)
        Accessory.objects.update(is_active=False)
        snapshot = serialize_sales_order(order)

        def change(units):
            return self.client.post(f'/api/sales/orders/{order.pk}/items/', {
                'expected_revision': snapshot['price_revision'],
                'items': [{'id': snapshot['items'][0]['id'], 'sale_quantity': units}],
            }, content_type='application/json', HTTP_IDEMPOTENCY_KEY=self.key())

        self.assertEqual(change(3).status_code, 400)
        self.assertBalance(3, 1, 30)
        response = change(1)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertBalance(3, 2, 30)


@tag('migration', 'migration-inventory')
class AccessoryMigrationTest(TransactionTestCase):
    def test_existing_single_sticks_keep_identity_cost_and_movement(self):
        before = [('cigars', '0050_customer_addresses_and_order_shipping')]
        after = [('cigars', '0051_unified_accessories')]
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(leaves))
        executor.migrate(before)
        apps = MigrationExecutor(connection).loader.project_state(before).apps
        user = apps.get_model('cigars', 'User').objects.create(username='stock-owner')
        cigar = apps.get_model('cigars', 'Cigar').objects.create(english_name='Cigar before 0051')
        order = apps.get_model('cigars', 'PurchaseOrder').objects.create(operator_id=user.pk, rub_total=240)
        line = apps.get_model('cigars', 'PurchaseOrderItem').objects.create(
            purchase_order_id=order.pk, cigar_id=cigar.pk, quantity=2, purchase_unit='stick',
            unit_price_rub_per_stick=120, packaging_status='normalized', actual_cost_cny=20,
        )
        batch = apps.get_model('cigars', 'PurchaseBatch').objects.create(
            purchase_order_item_id=line.pk, cigar_id=cigar.pk, quantity=2, remaining=2, physical_remaining=2,
            original_stick_quantity=2, physical_stick_quantity=2, available_stick_quantity=2,
            unit_cost_cny=10, remaining_cost_cny=20, original_cost_cny=20,
        )
        movement = apps.get_model('cigars', 'StockMovement').objects.create(
            operator_id=user.pk, cigar_id=cigar.pk, purchase_batch_id=batch.pk, movement_type='receive', quantity=2,
        )
        facts = {obj._meta.model_name: type(obj).objects.values().get(pk=obj.pk) for obj in (line, batch, movement)}
        MigrationExecutor(connection).migrate(after)
        # During rollout the old workers still use the 0050 model definitions.
        self.assertEqual(type(line).objects.get(pk=line.pk).cigar_id, cigar.pk)
        late_line = type(line).objects.create(
            purchase_order_id=order.pk, cigar_id=cigar.pk, quantity=1, purchase_unit='stick',
            unit_price_rub_per_stick=120, packaging_status='normalized',
        )
        apps = MigrationExecutor(connection).loader.project_state(after).apps
        self.assertIsNone(apps.get_model('cigars', 'PurchaseOrderItem').objects.get(pk=late_line.pk).accessory_id)
        for name, fields in facts.items():
            row = apps.get_model('cigars', name).objects.values().get(pk=fields['id'])
            self.assertIsNone(row['accessory_id'])
            self.assertEqual({k: row[k] for k in fields}, fields)
        accessory = apps.get_model('cigars', 'Accessory').objects.create(sku='other', name='另一款', category='other')
        with self.assertRaises(IntegrityError), transaction.atomic():
            apps.get_model('cigars', 'StockMovement').objects.filter(pk=movement.pk).update(accessory_id=accessory.pk)
