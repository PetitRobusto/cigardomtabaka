from unittest.mock import Mock, patch

from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from cigars.management.commands import telegram_bot
from cigars.models import CigarPrice, SalesOrder, StockMovement, User
from cigars.tests import test_sales_order_api as sales
from internal_notifications.assistant import catalog, orders
from internal_notifications.assistant.bot import Bot, parse
from internal_notifications.assistant.ui import notification_buttons
from privnote.models import Privnote


def button(msg, label):
    return next(b['callback_data'] for row in msg['reply_markup']['inline_keyboard']
                for b in row if label in b['text'])


@override_settings(TELEGRAM_COMMANDS_ENABLED=True, TELEGRAM_BOT_TOKEN='test-only',
                   TELEGRAM_BUSINESS_CHAT_ID='-10', PRIVNOTE_BASE_URL='https://example.test')
class TelegramAssistantTests(TestCase):
    # Use the sales API fixtures to exercise the actual reservation and dispatch commands.
    create_batch = sales.SalesOrderApiTest.create_batch
    prepare_dispatch = sales.SalesOrderApiTest.prepare_dispatch
    create_order = sales.SalesOrderApiTest.create_order
    body = sales.SalesOrderApiTest.body
    request = sales.SalesOrderApiTest.request
    login = sales.SalesOrderApiTest.login
    action_account = sales.SalesOrderApiTest.action_account

    @classmethod
    def setUpTestData(cls):
        sales.SalesOrderApiTest.setUpTestData.__func__(cls)
        cls.operator.telegram_id = '42'
        cls.operator.save()
        User.objects.create(username='another', is_staff=True, telegram_id='43')
        cls.price = CigarPrice.objects.create(cigar=cls.cigar, box_size=25, wholesale_price=1111, retail_price=2222)

    def setUp(self):
        self.api = Mock(return_value={'message_id': 7, 'ephemeral_message_id': 75})
        self.bot = Bot(self.api, 'testbot')

    def message(self, text, uid=42, chat=-10, **kwargs):
        msg = {'chat': {'type': 'supergroup' if chat < 0 else 'private', 'id': chat},
               'from': {'id': uid}, 'message_id': 3, 'text': text, **kwargs}
        self.bot.handle({'update_id': 22, 'message': msg})

    def click(self, key, uid=42, mid=7, **kwargs):
        self.bot.handle({'update_id': 23, 'callback_query': {
            'id': 'cb', 'from': {'id': uid}, 'data': key, 'message': {
                'chat': {'type': 'supergroup', 'id': -10}, 'message_id': mid, **kwargs,
            }}})

    def test_scope_and_explicit_lookup(self):
        self.message('/menu', uid=999)
        self.message('/menu', chat=-11)
        self.message('/menu', chat=43)
        self.message('/menu', sender_chat={'id': -10})
        self.message('/menu', forward_origin={'type': 'user'})
        self.message('/menu@other')
        self.message('API Cigar')
        self.api.assert_not_called()
        self.message('/q@testbot')
        self.assertTrue(self.api.call_args.kwargs['reply_markup']['force_reply'])
        self.api.reset_mock()
        self.message('API Cigar', uid=43, reply_to_message={'message_id': 7})
        self.api.assert_not_called()
        self.message('API Cigar', reply_to_message={'message_id': 7})
        self.assertIn('零售 ¥2,222', self.api.call_args.kwargs['text'])
        self.message('/stock', chat=42)
        self.assertEqual(self.api.call_args.kwargs['chat_id'], 42)

    def test_button_bound_to_employee_and_message_and_expiration(self):
        self.message('/menu')
        key = button(self.api.call_args.kwargs, '待发货')
        self.click(key, uid=43)
        self.click(key, mid=6)
        with patch('internal_notifications.assistant.bot.time.monotonic', return_value=10**12):
            self.click(key)
        User.objects.filter(pk=self.operator.pk).update(is_active=False)
        self.click(key)
        for call in self.api.call_args_list[1:]:
            self.assertEqual(call.args[0], 'answerCallbackQuery')

    def test_group_order_private_reply_edit_and_close_preserve_notice(self):
        self.prepare_dispatch()
        pk = SalesOrder.objects.get().pk
        key = notification_buttons(pk, -10)['inline_keyboard'][0][0]['callback_data']
        self.click(key + 'x')
        self.assertEqual(self.api.call_args.args[0], 'answerCallbackQuery')
        self.click(key)
        reply = self.api.call_args.kwargs
        self.assertEqual(self.api.call_args.args[0], 'sendMessage')
        self.assertEqual(reply['ephemeral_message_parameters'], {'callback_query_id': 'cb'})
        self.assertIn('接口客户', reply['text'])
        self.assertNotIn('chat_id', reply)
        self.click(button(reply, '商品明细'), ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        self.assertEqual(self.api.call_args.kwargs['receiver_user_id'], 42)
        self.assertIn('3盒', self.api.call_args.kwargs['text'])
        close = button(self.api.call_args.kwargs, '关闭')
        self.bot.sessions.clear()
        self.click(close, uid=43, ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'answerCallbackQuery')
        self.click(close, ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'deleteEphemeralMessage')
        self.assertEqual(self.api.call_args.kwargs['ephemeral_message_id'], 75)

    def test_ephemeral_commands_and_legacy_fallback(self):
        self.prepare_dispatch()
        self.message('/pending', ephemeral_message_id=71)
        self.assertEqual(self.api.call_args.kwargs['ephemeral_message_parameters'], {'receiver_user_id': 42})
        self.assertEqual(self.api.call_args.kwargs['reply_parameters'], {'ephemeral_message_id': 71})
        self.message('/order 1')
        self.assertNotIn('接口客户', self.api.call_args.kwargs['text'])
        self.assertEqual(parse('order', 'SO-009471'), ('order', 9471))
        self.assertEqual(parse('order', '9471abc')[0], 'invalid')
        self.api.reset_mock()
        self.api.side_effect = telegram_bot.TelegramError(400)
        with self.assertRaises(telegram_bot.TelegramError):
            self.message('/pending', ephemeral_message_id=72)
        self.assertEqual(self.api.call_count, 1)

    def test_price_tiers_loose_stock_shipping_burn_and_idempotency(self):
        self.create_batch(quantity=53)
        self.create_batch(quantity=2, box_size=10)
        self.message('/quote w')
        text = self.api.call_args.kwargs['text']
        self.assertIn('¥1,111', text)
        self.assertIn('可售 2盒', text)
        self.assertIn('可售 5支', text)
        self.assertNotIn('2,222', text)
        self.message('/quote retail text')
        text = self.api.call_args.kwargs['text']
        self.assertIn('¥2,222', text)
        self.assertIn('可售 5支', text)
        self.assertNotIn('1,111', text)
        key = button(self.api.call_args.kwargs, '生成完整链接')
        self.click(key)
        self.click(key)
        note = Privnote.objects.get()
        self.assertEqual(note.created_by, self.operator)
        self.assertFalse(note.burn_after_read)
        self.assertEqual(note.max_views, 0)
        self.assertAlmostEqual((note.expires_at-note.created_at).total_seconds(), 86400, delta=5)
        url = f'/api/privnote/{note.token}/'
        self.assertIn(f'/p/{note.token}/', self.api.call_args.kwargs['text'])
        self.assertTrue(self.api.call_args.kwargs['link_preview_options']['is_disabled'])
        result = self.client.get(url).json()['data']
        self.assertNotIn('wholesale', str(result))
        items = result['brand_groups'][0]['items']
        self.assertEqual(items[0]['box_price'], 2222)
        self.assertEqual(items[1]['available_sticks'], 5)
        self.price.retail_price = None
        self.price.save()
        self.assertIsNone(self.client.get(url).json()['data']['brand_groups'][0]['items'][0]['box_price'])
        self.assertNotIn('1,111', catalog.quote('r').text)
        self.message('/quote')
        for label in ['自定义链接', '6小时', '改为阅后即焚', '改为含运费', '生成链接']:
            self.click(button(self.api.call_args.kwargs, label))
        note = Privnote.objects.get(burn_after_read=True)
        self.assertAlmostEqual((note.expires_at-note.created_at).total_seconds(), 21600, delta=5)
        url = f'/api/privnote/{note.token}/'
        self.assertEqual(self.client.get(url).json()['data']['brand_groups'][0]['items'][0]['box_price'], 1611)
        self.assertEqual(self.client.get(url).status_code, 410)
        self.assertFalse(SalesOrder.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_partial_dispatch_summary_drill_down_and_refund_block(self):
        base, payload = self.prepare_dispatch()
        self.assertIn('预留 3盒', catalog.stock().text)
        self.assertIn('暂无可售', catalog.quote('w').text)
        self.assertIn('暂', catalog.link(self.operator, 'empty', catalog.Options('w')).text)
        self.assertFalse(Privnote.objects.exists())
        self.request('post', base+'dispatch/', payload, 'first')
        order = SalesOrder.objects.get()
        self.assertEqual(orders.pending_count(), 1)
        self.assertIn('部分出库', orders.pending().text)
        self.assertIn('待出 2盒', orders.detail(order.pk).text)
        self.assertIn('第 1 批', orders.detail(order.pk, tab='history').text)
        pivot = orders.pending('sku')
        self.assertIn('× 2盒', pivot.text)
        action = pivot.rows[1][0][1]
        breakdown = orders.pending(*action[1:])
        self.assertIn('接口客户 × 2盒', breakdown.text)
        paid = self.request('post', base+'receive/', {
            'business_date': '2026-11-02', 'fund_account_id': self.action_account().pk, 'amount_cny': '63.00',
        }, 'paid').json()['sales_order']
        self.assertIn('+¥63', orders.detail(order.pk, tab='payments').text)
        self.request('post', base+'adjust-remainder/', dict(
            payload, expected_revision=paid['price_revision'], business_date='2026-11-03'), 'adjust')
        pending = orders.pending().text
        self.assertIn('待退差额 ¥20', pending)
        self.assertNotIn('可备货', pending)
        self.assertIn('已预留 1盒', orders.pending('sku').text)
        self.assertIn('可售 1盒', catalog.quote('w').text)

    def test_mixed_preorder_sorted_and_split_by_unit(self):
        from cigars.services import confirm_sales_order, create_sales_order_draft
        source = self.create_batch(quantity=50).purchase_order_item.purchase_order
        source.items.update(packaging_status='normalized', box_quantity=2, unit_price_rub_per_box=25)
        self.create_batch(quantity=6)
        preorder = dict(self.body(sale_unit='box')['items'][0], fulfillment_type='preorder',
                        source_purchase_order_id=source.pk)
        one = create_sales_order_draft(items=[preorder, *self.body()['items']], operator=self.operator)
        two = create_sales_order_draft(items=self.body()['items'], operator=self.operator)
        for order in (two, one):
            confirm_sales_order(sales_order_id=order.pk, operator=self.operator)
        self.assertEqual(orders.pending_count(), 2)
        text = orders.pending().text
        self.assertLess(text.index(two.order_number), text.index(one.order_number))
        self.assertIn('待到货  1盒', text)
        self.assertIn('可备货  4支', text)
        self.assertIn('× 4支', orders.pending('sku').text)

    def test_first_page_brand_filter_and_single_forwardable_quote(self):
        for size in range(10, 22):
            self.create_batch(quantity=size, box_size=size)
        self.message('/quote')
        self.click(button(self.api.call_args.kwargs, '选择品牌'))
        self.click(button(self.api.call_args.kwargs, '接口品牌'))
        self.click(button(self.api.call_args.kwargs, '零售 · 文字'))
        first = self.api.call_args.kwargs
        self.assertIn('第 1/2 页', first['text'])
        self.assertEqual(first['text'].count('可售'), 10)
        self.click(button(first, '下一页'))
        self.assertEqual(self.api.call_args.args[0], 'editMessageText')
        self.assertIn('第 2/2 页', self.api.call_args.kwargs['text'])
        self.click(button(self.api.call_args.kwargs, '生成完整链接'))
        self.assertEqual(Privnote.objects.get().data_json['brand'], self.cigar.brand)
        self.message('/q API Cigar')
        self.click(button(self.api.call_args.kwargs, '发批发价'))
        self.assertEqual(self.api.call_args.args[0], 'sendMessage')
        self.assertNotIn('预留', self.api.call_args.kwargs['text'])

    def test_burning_quote_loses_race_before_response(self):
        self.create_batch(quantity=25)
        catalog.link(self.operator, 'race', catalog.Options('r', burn=True))
        note = Privnote.objects.get()

        def competing_reader(*args):
            # A second request claims the last view between our read and response.
            Privnote.objects.filter(pk=note.pk).update(view_count=1)
            return {'sensitive': True}

        with patch('privnote.views.live_quote', side_effect=competing_reader):
            response = self.client.get(f'/api/privnote/{note.token}/')
        self.assertEqual(response.status_code, 410)
        self.assertNotIn('data', response.json())
        note.refresh_from_db()
        self.assertEqual(note.view_count, 1)

    def test_disabled_worker_and_webhook_are_safe(self):
        with patch.object(telegram_bot, 'api') as api:
            with override_settings(TELEGRAM_COMMANDS_ENABLED=False), self.assertRaises(CommandError):
                telegram_bot.Command().handle()
            api.assert_not_called()
            api.return_value = {'url': 'configured'}
            with self.assertRaises(CommandError):
                telegram_bot.register()
            api.assert_called_once_with('getWebhookInfo')

    def test_poll_advances_offset_past_duplicate_and_failed_update(self):
        bot = Mock()
        bot.handle.side_effect = [RuntimeError('invalid'), None]
        with patch.object(telegram_bot, 'api', side_effect=[
            [{'update_id': 30}, {'update_id': 30}, {'update_id': 31}], KeyboardInterrupt,
        ]) as api, self.assertRaises(KeyboardInterrupt):
            telegram_bot.poll(bot)
        self.assertEqual(bot.handle.call_count, 2)
        self.assertEqual(api.call_args.kwargs['offset'], 32)

    def test_register_requires_confirmed_group_privacy(self):
        setup = [{}, {'username': 'testbot'}, True, True]
        with patch.object(telegram_bot, 'api', side_effect=[*setup, []]) as api:
            with self.assertRaises(CommandError):
                telegram_bot.register()
            group = api.call_args_list[3].kwargs
            self.assertEqual(group['scope'], {'type': 'chat', 'chat_id': '-10'})
            self.assertEqual({c['command'] for c in group['commands'] if c.get('is_ephemeral')},
                             {'order', 'pending'})
        with patch.object(telegram_bot, 'api', side_effect=[*setup, group['commands']]):
            self.assertEqual(telegram_bot.register().username, 'testbot')

    def test_group_keypad_stays_private_and_opens_selected_order(self):
        self.prepare_dispatch()
        self.message('/menu')
        self.click(button(self.api.call_args.kwargs, '查订单'))
        self.assertEqual(self.api.call_args.kwargs['ephemeral_message_parameters'], {'callback_query_id': 'cb'})
        for digit in str(SalesOrder.objects.get().pk):
            self.click(button(self.api.call_args.kwargs, digit), ephemeral_message_id=75)
        self.click(button(self.api.call_args.kwargs, '查订单'), ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        self.assertIn('接口客户', self.api.call_args.kwargs['text'])
