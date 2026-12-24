import json
from decimal import Decimal

from django.test import Client, TestCase

from accounting.models import FundAccount
from cigars.models import Accessory, AccessoryImage, Cigar, CigarPrice, SalesOrder, SalesOrderItem, User
from privnote.models import PaymentMethod, Privnote


class AccessoryDocumentsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user('accessory-documents', is_staff=True)
        cls.accessory = Accessory.objects.create(
            sku='INTERNAL-01', article='supplier-42', name='雪茄剪', name_ru='Гильотина',
            unit='把', category='cutter', is_active=True, wholesale_price=Decimal('120.50'),
        )
        cls.image = AccessoryImage.objects.create(
            accessory=cls.accessory, image='accessories/test-cutter.png', sha256='0' * 64,
        )
        cls.cigar = Cigar.objects.create(brand='Test', english_name='Test Cigar')
        CigarPrice.objects.create(cigar=cls.cigar, box_size=10, wholesale_price=400, can_preorder=True)

    def setUp(self):
        self.client.force_login(self.staff)
        self.customer = Client()

    def create_note(self, **data):
        response = self.client.post('/privnote/create/', data)
        self.assertEqual(response.status_code, 200, response.content)
        return f"/api/privnote/{response.json()['token']}/"

    def test_accessories_are_opt_in_and_use_live_price_and_image(self):
        default = self.create_note(note_type='quote')
        default_data = self.customer.get(default).json()['data']
        self.assertEqual(default_data['total_items'], 1)
        self.assertNotIn('accessories', default_data)

        Accessory.objects.create(sku='not-active', name='未启用配件', category='other')
        all_accessories = self.create_note(note_type='quote', accessory_mode='all', shipping_included='true')
        Accessory.objects.filter(pk=self.accessory.pk).update(wholesale_price=Decimal('123.45'))
        data = self.customer.get(all_accessories).json()['data']
        self.assertEqual(data['brand_groups'][0]['items'][0]['wholesale_price'], 600)
        self.assertEqual(data['accessories'], [{
            'name': '雪茄剪', 'unit_label': '把', 'wholesale_price': 123.45,
            'thumb_url': self.image.image.url, 'image_url': self.image.image.url,
        }])
        self.assertFalse(SalesOrder.objects.exists())

    def test_custom_accessory_only_quote_excludes_cigars_and_rejects_invalid_ids(self):
        choice = dict(note_type='quote', quote_mode='custom', accessory_mode='custom')
        for invalid in ('{}', '[]', '["1"]', '[true]', '[999999]', '[99999999999999999999999]'):
            with self.subTest(invalid=invalid):
                response = self.client.post('/privnote/create/', {**choice, 'accessory_ids': invalid})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Privnote.objects.exists())
        url = self.create_note(**choice, accessory_ids=json.dumps([self.accessory.pk]))
        data = self.customer.get(url).json()['data']
        self.assertEqual(data['brand_groups'], [])
        self.assertEqual([accessory['name'] for accessory in data['accessories']], ['雪茄剪'])

    def test_payment_link_shows_mixed_items_and_only_public_accessory_fields(self):
        account = FundAccount.objects.create(
            name='内部人民币账户', currency='CNY', creation_idempotency_key='accessory-payment-cny',
        )
        method = PaymentMethod.objects.create(
            method_type='bank_card', label='内部收款标签', bank_name='银行',
            card_number='1234', card_holder='公司', fund_account=account,
        )
        order = SalesOrder.objects.create(
            operator=self.staff, customer_name='客户', fulfillment_status='confirmed',
            payment_status='unpaid', status='pending_payment', goods_amount_cny=260,
            amount_due_cny=260, total_revenue=260,
        )
        SalesOrderItem.objects.create(
            sales_order=order, accessory=self.accessory, sale_unit='piece', sale_quantity=2,
            quantity=2, unit_price=105, unit_cost=60, revenue=210, cost=120, profit=90,
        )
        SalesOrderItem.objects.create(
            sales_order=order, cigar=self.cigar, sale_unit='stick', sale_quantity=1,
            quantity=1, unit_price=50, unit_cost=25, revenue=50, cost=25, profit=25,
        )
        staff_orders = self.client.get('/privnote/api/payment-orders/').json()['orders']
        self.assertEqual(staff_orders[0]['items'][0]['cigar_name'], '雪茄剪')
        self.assertEqual(staff_orders[0]['items'][0]['unit_label'], '把')

        url = self.create_note(note_type='payment', sales_order_id=order.pk, payment_method_id=method.pk)
        response = self.customer.get(url)
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        product = next(item for item in data['items'] if item['sale_unit'] == 'piece')
        self.assertEqual(product, {
            'name': '雪茄剪', 'unit_label': '把', 'sale_unit': 'piece', 'sale_quantity': 2,
            'quantity': 2, 'unit_price': 105, 'subtotal': 210,
            'thumb_url': self.image.image.url, 'image_url': self.image.image.url,
        })
        self.assertEqual(data['grand_total'], 260)
        self.assertNotContains(response, 'INTERNAL-01')
        self.assertNotContains(response, 'supplier-42')
        self.assertNotContains(response, '内部收款标签')
