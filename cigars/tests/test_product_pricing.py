import json
from datetime import date
from decimal import Decimal

from django.test import TestCase

from accounting.models import Day1Initialization, FundAccount, LedgerPosting
from accounting.purchase_actions import pay_purchase_order, receive_paid_purchase_order
from accounting.services import record_opening_balance
from cigars.models import Cigar, CigarPrice, IdempotencyRecord, PurchaseOrder, PurchaseOrderItem, Supplier, User
from cigars.product_pricing import COMMAND, latest_costs, version


class PricingTests(TestCase):
    url = '/api/product-prices/'

    def setUp(self):
        self.staff = User.objects.create_user(username='pricing', is_staff=True)
        self.client.force_login(self.staff)
        self.cigar = Cigar.objects.create(brand='Hoyo de Monterrey', english_name='Epicure No.2', name='逍遥 2 号')
        self.price = CigarPrice.objects.create(cigar=self.cigar, box_size=25, wholesale_price=1000,
                                               can_preorder=True)
        self.row = dict(cigarId=self.cigar.pk, boxQty=25, version=version(self.price),
                        wholesale=1234, retail=1400, rub=15555.75, ord=0, active=True, presale=True)
        self.new = dict(self.row, boxQty=10, version=None, wholesale=500, retail=None, rub=None)

    def post(self, *rows, key='price-1'):
        return self.client.post(self.url, {'rows': rows}, content_type='application/json',
                                headers={'Idempotency-Key': key})

    def test_staff_only_and_idempotency_required(self):
        self.assertEqual(self.post(self.row, key='').status_code, 400)
        self.client.force_login(User.objects.create_user(username='customer'))
        for path in ['', '?references=1', '?history=1:25']:
            self.assertEqual(self.client.get(self.url + path).status_code, 403)
        self.assertEqual(self.post(self.row).status_code, 403)
        self.assertFalse(IdempotencyRecord.objects.filter(command_name=COMMAND).exists())

    def test_batch_history_replay_and_references(self):
        response = self.post(self.row, self.new)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.post(self.row, self.new).json(), response.json())
        self.assertEqual(self.post(self.new).status_code, 409)
        self.assertEqual(self.post(self.new, key='other').status_code, 409)
        self.price.refresh_from_db()
        self.assertEqual(self.price.retail_price_rub, Decimal('15555.75'))
        self.assertEqual(CigarPrice.objects.count(), 2)
        spec = f'{self.cigar.pk}:25'
        rows = self.client.get(self.url).json()['rows']
        row = next(s for s in rows if s['id'] == spec)
        self.assertEqual(row['version'], response.json()['changes'][spec]['version'])
        self.assertEqual(row['cn'], '好友逍遥 2 号')
        history = self.client.get(self.url, {'history': spec}).json()['history']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['before']['wholesale'], 1000)
        self.assertEqual(history[0]['after']['wholesale'], 1234)
        self.assertEqual(history[0]['operator'], self.staff.username)
        self.staff.first_name = '李小明'
        self.staff.save(update_fields=['first_name'])
        self.assertEqual(self.client.get(self.url, {'history': spec}).json()['history'][0]['operator'], '李小明')
        self.assertEqual(self.post(self.row, self.new).json(), response.json())
        self.assertEqual(self.client.get(self.url + '?references=1').json()[str(self.cigar.pk)]['25']['retail'], 1400)
        self.assertEqual(self.post(dict(self.row, version=row['version'], active=False), key='disable').status_code, 200)
        self.assertNotIn('25', self.client.get(self.url + '?references=1').json()[str(self.cigar.pk)])

    def test_invalid_and_stale_rows_rollback_all_writes(self):
        for patch in [dict(retail=-1), dict(wholesale=True), dict(rub=1.001), dict(wholesale=0),
                      dict(boxQty=0), dict(active=1), dict(cost=100), dict(cigarId=999999)]:
            self.assertEqual(self.post(self.new, dict(self.row, **patch)).status_code, 400)
        self.assertEqual(self.post(self.row, self.row).status_code, 400)
        self.price.wholesale_price = 3000
        self.price.save()
        self.assertEqual(self.post(self.new, self.row).status_code, 409)
        self.assertEqual(CigarPrice.objects.count(), 1)
        self.assertFalse(IdempotencyRecord.objects.filter(command_name=COMMAND).exists())

    def test_latest_paid_order_including_free_box_and_loose_sticks(self):
        day = date(2026, 8, 14)
        Day1Initialization.objects.create(singleton_key='company', status='completed', business_date=date(2026, 8, 10),
                                          completed_by=self.staff)
        account = FundAccount.objects.create(name='rub', currency='RUB', creation_idempotency_key='fund',
                                             custodian=self.staff)
        record_opening_balance(account, Decimal('1000.00'), Decimal('120.00'),
                               LedgerPosting.Category.OPENING_CAPITAL, date(2026, 8, 10), self.staff, 'open')
        supplier = Supplier.objects.create(name="供货方")
        for index in range(2):
            order = PurchaseOrder.objects.create(supplier=supplier, rub_total=Decimal('400'), operator=self.staff,
                                                 draft_business_date=day)
            for rub in [300, 0] if index else [300]:
                PurchaseOrderItem.objects.create(purchase_order=order, cigar=self.cigar, quantity=25,
                    box_size=25, box_quantity=1, unit_price_rub_per_box=Decimal(rub),
                    packaging_status='unrepresentable')
            PurchaseOrderItem.objects.create(purchase_order=order, cigar=self.cigar, quantity=10,
                purchase_unit='stick', unit_price_rub_per_stick=Decimal('10'), packaging_status='normalized')
            if not index:
                self.assertFalse(latest_costs())
            pay_purchase_order(purchase_order_id=order.pk, rub_account_id=account.pk, business_date=day,
                               operator=self.staff, idempotency_key=f'payment-{index}')
        cost = latest_costs()[(self.cigar.pk, 25)]
        self.assertTrue(cost['transit'])
        self.assertEqual(cost['order']['id'], order.pk)
        self.assertEqual(cost['cost'], 18)
        self.assertEqual(cost['boxes'], 2)
        self.assertEqual(len(latest_costs()), 1)
        receive_paid_purchase_order(purchase_order_id=order.pk, business_date=day,
                                    operator=self.staff, idempotency_key='receive')
        row = self.client.get(self.url).json()['rows'][0]
        self.assertFalse(row['latest']['transit'])
        self.assertEqual(row['latest']['cost'], 18)
        self.assertEqual(row['stock'], 50)

    def test_quotes_keep_only_overrides_and_never_expose_internal_costs(self):
        self.post(self.row, self.new)
        for mode in ['full', 'custom']:
            response = self.client.post('/privnote/create/', {
                'note_type': 'quote', 'duration': 24, 'burn': 'off', 'quote_mode': mode,
                'selected_ids': json.dumps([self.cigar.pk]),
                'custom_prices': json.dumps({f'{self.cigar.pk}:25': 1400}),
            })
            url = '/api/privnote/' + response.json()['token'] + '/'
            for price in (800, 900):
                CigarPrice.objects.filter(box_size=10).update(wholesale_price=price)
                CigarPrice.objects.filter(box_size=25).update(wholesale_price=2000)
                items = self.client.get(url).json()['data']['brand_groups'][0]['items']
                self.assertEqual({i['box_size']: i['wholesale_price'] for i in items}, {10: price, 25: 1400})
                for item in items:
                    self.assertFalse({'cost', 'latest', 'retail_price', 'reference', 'margin'} & item.keys())

    def test_custom_editor_includes_other_active_sizes_for_selected_cigar(self):
        CigarPrice.objects.create(cigar=self.cigar, box_size=10, wholesale_price=450)
        CigarPrice.objects.create(cigar=self.cigar, box_size=15, wholesale_price=550, is_active=False)
        for mode, sizes in [('full', {25}), ('custom', {25, 10})]:
            items = self.client.get('/privnote/api/quote-products/', {'mode': mode}).json()['products']
            self.assertEqual({item['box_size'] for item in items}, sizes)
            self.assertTrue(all('cost' not in item for item in items))
