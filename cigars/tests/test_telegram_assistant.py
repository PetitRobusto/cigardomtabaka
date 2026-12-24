from io import StringIO
from unittest.mock import Mock, call, patch

from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from cigars.management.commands import telegram_bot
from cigars.models import Cigar, CigarPrice, SalesOrder, StockMovement, User
from cigars.tests import test_sales_order_api as sales
from internal_notifications.assistant import catalog, orders
from internal_notifications.assistant.bot import Bot, parse
from internal_notifications.assistant.ui import launcher_card, notification_buttons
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
        self.message('/q D4')
        self.message('/stock', uid=999)
        self.message('/stock D4', chat=-11)
        self.api.assert_not_called()
        self.message('/order', chat=42)
        self.assertEqual(self.api.call_args.kwargs['chat_id'], 42)
        self.assertIn('按单号查询', str(self.api.call_args.kwargs))
        self.assertNotIn('ephemeral_message_parameters', self.api.call_args.kwargs)

    def test_button_bound_to_employee_and_message_and_expiration(self):
        self.message('/menu')
        key = button(self.api.call_args.kwargs, '待发货')
        self.click(key, uid=43, ephemeral_message_id=75)
        self.click(key, ephemeral_message_id=76)
        with patch('internal_notifications.assistant.bot.time.monotonic', return_value=10**12):
            self.click(key, ephemeral_message_id=75)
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

    def test_shipping_notice_has_no_address_and_opens_only_for_verified_staff(self):
        from internal_notifications import business

        self.prepare_dispatch()
        SalesOrder.objects.update(shipping_recipient_name='收件甲', shipping_phone='+7 000 000 0000',
                                  shipping_address='示例路 1 号')
        order = SalesOrder.objects.get()
        with patch.object(business, 'dispatch') as dispatch, patch.object(business, 'send_text') as send:
            with self.captureOnCommitCallbacks(execute=True):
                business.schedule_order_notification('waiting_shipment', order, self.operator)
            dispatch.call_args.args[0]()
        notice = send.call_args.kwargs
        for value in ('收件甲', '+7 000 000 0000', '示例路 1 号', 'copy_text'):
            self.assertNotIn(value, str(send.call_args))
        key = button(notice, '查看收货地址')
        self.click(key, uid=999)
        self.click(key.replace('shipping:', 'order:'))
        self.click(key + 'x')
        self.assertTrue(all(call.args[0] == 'answerCallbackQuery' for call in self.api.call_args_list))
        self.click(key)
        reply = self.api.call_args.kwargs
        self.assertNotIn('chat_id', reply)
        self.assertEqual(reply['ephemeral_message_parameters'], {'callback_query_id': 'cb'})
        self.assertIn('收件甲\n+7 000 000 0000\n示例路 1 号', reply['text'])
        self.assertIn('复制收货消息', str(reply['reply_markup']))
        self.assertNotIn('待发商品', reply['text'])
        self.assertNotIn('示例路', str(self.bot.sessions))
        SalesOrder.objects.update(fulfillment_status='shipped')
        self.click(key)
        self.assertIn('示例路 1 号', self.api.call_args.kwargs['text'])
        for status in ('cancelled', 'returned'):
            SalesOrder.objects.update(fulfillment_status=status)
            self.click(key)
            self.assertNotIn('示例路', str(self.api.call_args.kwargs))
            self.assertNotIn('copy_text', str(self.api.call_args.kwargs))

    def test_pending_shipping_refresh_and_copy_after_partial_dispatch(self):
        base, ship = self.prepare_dispatch()
        order = SalesOrder.objects.get()
        self.message('/pending')
        self.click(button(self.api.call_args.kwargs, '1. 接口客户'), ephemeral_message_id=75)
        empty = self.api.call_args.kwargs
        self.assertIn('暂无收货地址', empty['text'])
        self.assertNotIn('copy_text', str(empty))
        self.assertIn('打开后台', str(empty))
        data = dict(shipping_address=sales.SalesOrderApiTest.shipping,
                    expected_revision=ship['expected_revision'], business_date=ship['business_date'])
        saved = self.request('post', base + 'shipping-address/', data, 'address').json()['sales_order']
        ship['expected_revision'] = saved['price_revision']
        self.assertEqual(self.request('post', base + 'dispatch/', ship, 'partial').status_code, 200)
        self.click(button(empty, '刷新'), ephemeral_message_id=75)
        reply = self.api.call_args.kwargs
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        self.assertEqual(reply['receiver_user_id'], 42)
        self.assertIn('部分发货', reply['text'])
        copies = [b for row in reply['reply_markup']['inline_keyboard'] for b in row if 'copy_text' in b]
        self.assertEqual(copies, [{'text': '复制收货消息', 'copy_text': {'text': '收件甲\n+7 000 000 0000\n示例路 1 号'}}])

    def test_private_order_address_copy_limit_and_refresh(self):
        self.prepare_dispatch()
        pk = SalesOrder.objects.get().pk
        SalesOrder.objects.update(shipping_recipient_name='甲', shipping_phone='123', shipping_address='路' * 250)
        self.message(f'/order {pk}', chat=42)
        self.assertNotIn('路' * 250, str(self.api.call_args.kwargs))

        def tap(label):
            self.bot.handle({'callback_query': {
                'id': 'cb', 'from': {'id': 42}, 'data': button(self.api.call_args.kwargs, label),
                'message': {'chat': {'type': 'private', 'id': 42}, 'message_id': 7},
            }})
            self.assertEqual(self.api.call_args.args[0], 'editMessageText')
            return self.api.call_args.kwargs

        short = tap('查看收货地址')
        self.assertIn('copy_text', str(short))
        SalesOrder.objects.update(shipping_address='路' * 251)
        long = tap('刷新')
        self.assertIn('路' * 251, long['text'])
        self.assertIn('手动复制', long['text'])
        self.assertNotIn('copy_text', str(long))

    def test_ephemeral_commands_and_legacy_fallback(self):
        self.prepare_dispatch()
        self.message('/pending', ephemeral_message_id=71)
        self.assertEqual(self.api.call_args.kwargs['ephemeral_message_parameters'], {'receiver_user_id': 42})
        self.assertEqual(self.api.call_args.kwargs['reply_parameters'], {'ephemeral_message_id': 71})
        self.message('/order 1')
        self.assertEqual(self.api.call_args.kwargs['ephemeral_message_parameters'], {'receiver_user_id': 42})
        self.assertNotIn('reply_parameters', self.api.call_args.kwargs)
        self.assertEqual(parse('order', 'SO-009471'), ('order', 9471))
        self.assertEqual(parse('order', '9471abc')[0], 'invalid')
        self.api.reset_mock()
        self.api.side_effect = telegram_bot.TelegramError(400)
        with self.assertRaises(telegram_bot.TelegramError):
            self.message('/pending', ephemeral_message_id=72)
        self.assertEqual(self.api.call_count, 1)

    def test_internal_stock_shortcut_includes_fully_reserved_and_refreshes_privately(self):
        base, payload = self.prepare_dispatch()
        self.create_batch(quantity=3)
        self.create_batch(quantity=2, box_size=10)
        self.message('/menu')
        panel = self.api.call_args.kwargs
        labels = [b['text'] for row in panel['reply_markup']['inline_keyboard'] for b in row]
        self.assertEqual([label for label in labels if '库存' in label], ['🔒 查看库存'])
        self.assertFalse(any('查商品' in label for label in labels))

        def tap(label):
            self.click(button(self.api.call_args.kwargs, label), ephemeral_message_id=75)
            self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
            return self.api.call_args.kwargs['text']

        with patch.object(catalog, 'live_quote') as quote, patch.object(catalog, 'create_stock_quote') as link:
            first = tap('查看库存')
            self.assertIn('25支装\n在手 3盒 · 已预留 3盒 · 可售 0盒', first)
            self.assertIn('散支\n在手 5支 · 已预留 0支 · 可售 5支', first)
            self.assertNotIn('¥', first)
            self.assertNotIn('链接', str(self.api.call_args.kwargs))
            tap('选择品牌')
            self.assertIn('内部库存 · 接口品牌', tap('接口品牌'))
            self.assertEqual(self.request('post', base+'dispatch/', payload, 'first').status_code, 200)
            self.assertIn('在手 2盒 · 已预留 2盒 · 可售 0盒', tap('刷新'))
            self.assertIn('员工工作台', tap('主菜单'))
            quote.assert_not_called()
            link.assert_not_called()
        self.assertFalse(Privnote.objects.exists())

    def test_stock_search_keeps_separate_quantities_for_same_name_editions(self):
        self.create_batch(quantity=25)
        self.cigar = Cigar.objects.create(brand=self.cigar.brand, name=self.cigar.name,
                                          english_name=self.cigar.english_name,
                                          release_type='Limited', release_type_cn='限量版', release_name='2025')
        self.create_batch(quantity=50)
        self.message('/stock 接口雪茄', chat=42)
        body = self.api.call_args.kwargs['text']
        self.assertIn('接口雪茄 · 25支装\n在手 1盒', body)
        self.assertIn('接口雪茄 · 限量版 · 2025 · 25支装\n在手 2盒', body)

    def test_stock_search_reuses_stock_command_and_keeps_filter_on_next_page(self):
        for size in range(10, 17):
            self.create_batch(quantity=size, box_size=size)
        self.message('/stock 接口雪茄', ephemeral_message_id=71)
        first = self.api.call_args.kwargs
        self.assertEqual(first['ephemeral_message_parameters'], {'receiver_user_id': 42})
        self.assertIn('第 1/2 页', first['text'])
        next_page = button(first, '下一页')
        self.click(next_page, uid=43, ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'answerCallbackQuery')
        self.click(next_page, ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        second = self.api.call_args.kwargs['text']
        self.assertIn('内部库存 · 接口雪茄', second)
        self.assertIn('第 2/2 页', second)
        for size in range(10, 17):
            self.assertEqual((first['text'] + second).count(f'{size}支装'), 1)
        self.message('/stock zzzzzzzzzzz', chat=42)
        self.assertIn('暂无匹配库存', self.api.call_args.kwargs['text'])
        self.message('/stock API Cigar', chat=42)
        self.assertIn('接口雪茄', self.api.call_args.kwargs['text'])
        self.assertNotIn('ephemeral_message_parameters', self.api.call_args.kwargs)
        self.assertFalse(StockMovement.objects.exists())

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
            self.click(button(self.api.call_args.kwargs, label), ephemeral_message_id=75)
        note = Privnote.objects.get(burn_after_read=True)
        self.assertAlmostEqual((note.expires_at-note.created_at).total_seconds(), 21600, delta=5)
        url = f'/api/privnote/{note.token}/'
        self.assertEqual(self.client.get(url).json()['data']['brand_groups'][0]['items'][0]['box_price'], 1611)
        self.assertEqual(self.client.get(url).status_code, 410)
        self.assertFalse(SalesOrder.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_partial_dispatch_summary_drill_down_and_refund_block(self):
        base, payload = self.prepare_dispatch()
        self.assertIn('暂无可售', catalog.quote('w').text)
        self.assertIn('暂', catalog.link(self.operator, 'empty', catalog.Options('w')).text)
        self.assertFalse(Privnote.objects.exists())
        self.request('post', base+'dispatch/', payload, 'first')
        order = SalesOrder.objects.get()
        self.assertEqual(orders.pending_counts(), (0, 1))
        self.assertIn('未发 2盒', orders.pending().text)
        self.assertIn('2盒', orders.detail(order.pk).text)
        self.assertIn('第 1 批', orders.detail(order.pk, tab='history').text)
        pivot = orders.pending('sku')
        self.assertIn('未发 2盒', pivot.text)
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
        self.assertEqual(orders.pending_counts(), (0, 1))
        self.assertIn('部分发货 · 1 单 · 未发 1盒', orders.pending('partial').text)
        self.assertIn('待退差额 ¥20', pending)
        self.assertNotIn('可发', pending)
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
        self.assertEqual(orders.pending_counts(), (2, 0))
        text = orders.pending().text
        self.assertLess(text.index('1. 散客  ·  1盒 + 2支'), text.index('2. 散客  ·  2支'))
        self.assertIn(one.order_number, text)
        self.assertIn(two.order_number, text)
        self.assertNotIn('SO-', str(orders.pending().rows))
        self.assertIn('───', text)
        self.assertIn('25支装', text)
        self.assertIn('散支', text)
        self.assertIn('待到货', text)
        self.assertIn('未发 1盒 + 4支', text)
        self.assertNotIn('备货', text)
        self.assertNotIn('可发', text)
        self.assertIn('未发 4支 · 已预留 4支', orders.pending('sku').text)

    def test_quote_includes_long_brand_headings_in_page_limit(self):
        groups = [dict(brand_cn=str(n) + '牌' * 99, items=[dict(name='品' * 167, box_size=25,
                       box_price=100, available_boxes=1)]) for n in range(10)]
        with patch.object(catalog, 'live_quote', return_value={'brand_groups': groups}):
            pages = [catalog.quote('w', page=n).text for n in range(2)]
        self.assertIn('第 1/2 页', pages[0])
        self.assertTrue(all(len(text) <= 4096 for text in pages))
        self.assertEqual(''.join(pages).count('可售 1盒'), 10)

    def test_first_page_brand_filter_and_forwardable_quote(self):
        for size in range(10, 22):
            self.create_batch(quantity=size, box_size=size)
        self.message('/quote')
        self.click(button(self.api.call_args.kwargs, '选择品牌'), ephemeral_message_id=75)
        self.click(button(self.api.call_args.kwargs, '接口品牌'), ephemeral_message_id=75)
        self.click(button(self.api.call_args.kwargs, '零售 · 文字'), ephemeral_message_id=75)
        first = self.api.call_args.kwargs
        self.assertNotIn('ephemeral_message_parameters', first)
        self.assertIn('第 1/2 页', first['text'])
        self.assertEqual(first['text'].count('可售'), 10)
        self.click(button(first, '下一页'))
        self.assertEqual(self.api.call_args.args[0], 'editMessageText')
        self.assertIn('第 2/2 页', self.api.call_args.kwargs['text'])
        self.click(button(self.api.call_args.kwargs, '生成完整链接'))
        self.assertEqual(Privnote.objects.get().data_json['brand'], self.cigar.brand)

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
                             set(telegram_bot.COMMANDS))
        with patch.object(telegram_bot, 'api', side_effect=[*setup, group['commands'], True]) as api:
            self.assertEqual(telegram_bot.register().username, 'testbot')
            api.assert_called_with('setChatMenuButton', menu_button={'type': 'commands'})
            self.assertEqual(api.call_args_list[2].kwargs['scope'], {'type': 'all_private_chats'})

    @override_settings(TELEGRAM_BUSINESS_CHAT_ID='')
    def test_default_menu_error_does_not_disable_commands(self):
        with patch.object(telegram_bot, 'api', side_effect=[
            {}, {'username': 'testbot'}, True, telegram_bot.TelegramError(400),
        ]), self.assertLogs(telegram_bot.logger, level='WARNING'):
            self.assertEqual(telegram_bot.register().username, 'testbot')

    def test_private_chat_restores_menu_after_sending_workbench_only_for_staff(self):
        self.message('/menu', chat=999, uid=999)
        self.api.assert_not_called()
        for command, uid in (('/start', 42), ('/menu', 43)):
            self.message(command, uid=uid, chat=uid)
            self.api.assert_called_with('setChatMenuButton', chat_id=uid, menu_button={'type': 'commands'})
            panel = self.api.call_args_list[-2].kwargs
            self.assertIn('当前没有待发货订单', panel['text'])
            for label in ('查看订单', '按单号查询', '查看库存', '生成价格单', '按商品汇总', '使用帮助', '刷新'):
                self.assertTrue(button(panel, label))
            self.api.reset_mock()
            self.message('/menu', uid=uid, chat=uid)
            self.assertEqual([c.args[0] for c in self.api.call_args_list], ['sendMessage'])

    def test_group_launcher_published_once_and_pin_retried_without_polling(self):
        output = StringIO()
        command = telegram_bot.Command(stdout=output)
        with patch.object(telegram_bot, 'api', side_effect=[
            {'message_id': 71}, telegram_bot.TelegramError(403), True,
        ]) as api:
            with self.assertRaises(CommandError):
                command.handle(publish_menu=True)
            self.assertIn('--pin-menu 71', output.getvalue())
            command.handle(pin_menu=71)
            pin = call('pinChatMessage', chat_id='-10', message_id=71, disable_notification=True)
            self.assertEqual(api.call_args_list, [call('sendMessage', chat_id='-10', **launcher_card('-10')), pin, pin])
        with patch.object(telegram_bot, 'api') as api:
            with override_settings(TELEGRAM_BUSINESS_CHAT_ID='42'), self.assertRaises(CommandError):
                command.handle(publish_menu=True)
            with self.assertRaises(CommandError):
                command.handle(pin_menu=0)
            api.assert_not_called()

    def test_group_keypad_stays_private_and_opens_selected_order(self):
        self.prepare_dispatch()
        self.message('/menu')
        self.click(button(self.api.call_args.kwargs, '查看订单'), ephemeral_message_id=75)
        self.click(button(self.api.call_args.kwargs, '按单号查询'), ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        for digit in str(SalesOrder.objects.get().pk):
            self.click(button(self.api.call_args.kwargs, digit), ephemeral_message_id=75)
        self.click(button(self.api.call_args.kwargs, '查订单'), ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        self.assertIn('接口客户', self.api.call_args.kwargs['text'])

    def test_permanent_launcher_survives_restart_and_authenticates_each_click(self):
        card = launcher_card('-10')
        self.assertTrue(card['disable_notification'])
        for label in ('打开工作菜单', '价格单', '查看库存', '查看订单', '待发货'):
            key = button(card, label)
            self.assertLessEqual(len(key.encode()), 64)
            for uid in (42, 43):
                self.bot = Bot(self.api, 'testbot')
                self.click(key, uid=uid)
                self.assertEqual(self.api.call_args.args[0], 'sendMessage')
                payload = self.api.call_args.kwargs
                self.assertEqual(payload['ephemeral_message_parameters'], {'callback_query_id': 'cb'})
                self.assertNotIn('chat_id', payload)
        entry = button(card, '打开工作菜单')
        self.api.reset_mock()
        self.click(entry + 'x')
        self.click(entry, uid=999)
        self.click(entry, ephemeral_message_id=75)
        self.click(button(launcher_card(-11), '打开工作菜单'))
        self.click(entry, chat={'id': -11, 'type': 'supergroup'})
        User.objects.filter(pk=self.operator.pk).update(is_active=False)
        self.click(entry)
        self.assertEqual(self.api.call_count, 6)
        self.assertTrue(all(c.args[0] == 'answerCallbackQuery' for c in self.api.call_args_list))

    @patch('internal_notifications.assistant.bot.time.monotonic')
    def test_group_idle_timer_refreshes_and_never_edits_pinned_or_order_notice(self, clock):
        clock.return_value = 0
        notice = notification_buttons(3, -10)
        key = button({'reply_markup': notice}, '工作菜单')
        self.click(key)
        menu = self.api.call_args.kwargs
        clock.return_value = 119
        self.assertEqual(self.bot.poll_timeout(), 1)
        self.click(button(menu, '查看订单'), ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        self.api.reset_mock()
        clock.return_value = 238
        self.bot.expire(self.fail)
        self.api.assert_not_called()
        clock.return_value = 239
        self.bot.expire(self.fail)
        self.bot.expire(self.fail)
        self.api.assert_called_once_with('deleteEphemeralMessage', chat_id=-10, receiver_user_id=42,
                                         ephemeral_message_id=75)
        self.assertFalse(self.bot.sessions)

    @patch('internal_notifications.assistant.bot.time.monotonic')
    def test_close_only_and_new_id_reuse_cancel_cleanup_retry(self, clock):
        clock.return_value = 10
        self.message('/help')
        self.assertIn('ephemeral_message_parameters', self.api.call_args.kwargs)
        clock.return_value = 130
        errors = []
        self.api.side_effect = telegram_bot.TelegramError(429, 6)
        self.bot.expire(errors.append)
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.bot.poll_timeout(), 6)
        self.api.side_effect = None
        self.message('/order')
        self.assertIn('查看订单', self.api.call_args.kwargs['text'])
        self.api.reset_mock()
        clock.return_value = 136
        self.bot.expire(self.fail)
        self.api.assert_not_called()
        clock.return_value = 250
        self.bot.expire(self.fail)
        self.api.assert_called_once_with('deleteEphemeralMessage', chat_id=-10, receiver_user_id=42,
                                         ephemeral_message_id=75)

    @patch('internal_notifications.assistant.bot.time.monotonic')
    def test_private_chat_and_published_quote_text_survive_group_expiration(self, clock):
        clock.return_value = 0
        self.message('/menu', chat=42)
        self.message('/quote w')
        self.api.reset_mock()
        clock.return_value = 120
        self.bot.expire(self.fail)
        self.api.assert_called_once_with('editMessageReplyMarkup', chat_id=-10, message_id=7,
                                        reply_markup={'inline_keyboard': []})
        self.assertEqual(len(self.bot.sessions), 1)
        self.assertEqual(next(iter(self.bot.sessions))[0], 42)

    def test_recent_orders_open_and_return_in_place(self):
        self.prepare_dispatch()
        order = SalesOrder.objects.get()
        card = launcher_card(-10)
        self.assertIn('查看库存', str(card))
        self.assertNotIn('查商品', str(card))
        self.click(button(card, '查看订单'))
        first = self.api.call_args.kwargs
        self.assertEqual(first['ephemeral_message_parameters'], {'callback_query_id': 'cb'})
        self.assertIn('接口客户', str(first['reply_markup']))
        self.click(button(first, order.order_number), ephemeral_message_id=75)
        self.assertIn('订单总额', self.api.call_args.kwargs['text'])
        self.click(button(self.api.call_args.kwargs, '返回订单列表'), ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
        self.assertIn(order.order_number, str(self.api.call_args.kwargs['reply_markup']))

    @patch('internal_notifications.assistant.bot.time.monotonic')
    def test_expired_actions_fail_and_transient_cleanup_failures_retry(self, clock):
        clock.return_value = 0
        self.message('/menu')
        key = button(self.api.call_args.kwargs, '查看订单')
        clock.return_value = 120
        self.click(key, ephemeral_message_id=75)
        self.assertEqual(self.api.call_args.args[0], 'answerCallbackQuery')
        self.api.reset_mock()
        self.api.side_effect = [telegram_bot.TelegramError('network'), telegram_bot.TelegramError(429, 8), True]
        errors = []
        self.bot.expire(errors.append)
        clock.return_value = 124
        self.bot.expire(errors.append)
        self.assertEqual(self.bot.poll_timeout(), 8)
        clock.return_value = 132
        self.bot.expire(errors.append)
        self.bot.expire(errors.append)
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(len(errors), 2)
        self.assertEqual(self.api.call_args.args[0], 'deleteEphemeralMessage')

    def test_order_times_and_monospace_ranges_across_midnight(self):
        from datetime import datetime, timezone
        self.prepare_dispatch()
        SalesOrder.objects.update(created_at=datetime(2026, 12, 1, 22, 15, tzinfo=timezone.utc),
                                  confirmed_at=datetime(2026, 12, 2, 1, 30, tzinfo=timezone.utc),
                                  customer_name='客户👍<示例>')
        self.message('/order')
        payload = self.api.call_args.kwargs
        self.assertIn('12/02 01:15', payload['text'])
        self.assertEqual(payload['entities'][0]['type'], 'pre')
        pending = orders.pending()
        self.assertIn('12/02 04:30', pending.text)
        encoded = pending.text.encode('utf-16-le')
        self.assertEqual([e['type'] for e in pending.entities], ['bold', 'bold', 'pre'])
        for entity, start in zip(pending.entities, ['🚚 待发货', '1. 客户👍<示例>', '商品'], strict=True):
            offset = entity['offset'] * 2
            block = encoded[offset:offset + entity['length'] * 2].decode('utf-16-le')
            self.assertTrue(block.startswith(start))
        self.assertIn('3盒', block)
        self.assertIn('接口雪茄', block)
        self.assertNotIn('未发货', block)
        detail = orders.detail(SalesOrder.objects.get().pk)
        self.assertIn('下单 2026-12-02 01:15', detail.text)
        self.assertIn('确认 2026-12-02 04:30', detail.text)
        self.assertIn('累计实收已扣差额退款', detail.text)
        encoded = detail.text.encode('utf-16-le')
        for entity, start in zip(detail.entities, ['项目', '订购'], strict=True):
            offset = entity['offset'] * 2
            block = encoded[offset:offset + entity['length'] * 2].decode('utf-16-le')
            self.assertTrue(block.startswith(start))

    def test_pending_limits_long_names_without_losing_quantity_or_edition(self):
        self.prepare_dispatch()
        SalesOrder.objects.update(customer_name='老客\n' + '甲' * 4200)
        Cigar.objects.filter(pk=self.cigar.pk).update(name='雪茄' * 70, release_type_cn='限量版', release_name='2025')
        listing = orders.pending()
        detail = orders.detail(SalesOrder.objects.get().pk, tab='remaining')
        for screen in (listing, detail, orders.pending('sku')):
            self.assertLessEqual(len(screen.text), 4096)
            self.assertIn('3盒', screen.text)
        self.assertNotIn('老客\n', listing.text)
        self.assertIn('限量版 · 2025 × 3盒', detail.text)
        self.assertIn('限量版 · 2025', orders.pending('sku').text)

    def test_both_pending_routes_open_remaining_items_and_refresh_after_completion(self):
        base, payload = self.prepare_dispatch()
        partial = self.request('post', base+'dispatch/', payload, 'first').json()['sales_order']
        order = SalesOrder.objects.get()

        def tap(label):
            self.click(button(self.api.call_args.kwargs, label), ephemeral_message_id=75)
            self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
            return self.api.call_args.kwargs['text']

        self.message('/pending', ephemeral_message_id=71)
        listing = self.api.call_args.kwargs
        self.assertNotIn(order.order_number, str(listing))
        self.assertIn('接口雪茄', listing['text'])
        self.assertIn('25支装', listing['text'])
        self.assertNotIn('3盒', listing['text'])
        first = tap('1. 接口客户 · 2盒')
        self.assertIn('待发商品', first)
        self.assertIn('接口雪茄 × 2盒\n25支装 · 已预留 2盒', first)
        self.assertLess(first.index('接口雪茄'), first.index(order.order_number))
        self.assertNotIn('订单总额', first)
        self.assertNotIn('3盒', first)
        self.assertIn('订单总额', tap('订单概览'))
        self.assertEqual(tap('待发商品'), first)
        tap('返回待发货')
        tap('按商品汇总')
        breakdown = tap('1.')
        self.assertEqual(tap('接口客户 × 2盒'), first)
        self.assertEqual(tap('返回待发货'), breakdown)
        tap('接口客户 × 2盒')
        payload['expected_revision'] = partial['price_revision']
        payload['items'][0]['quantity'] = 2
        self.assertEqual(self.request('post', base+'dispatch/', payload, 'last').status_code, 200)
        closed = tap('刷新')
        self.assertIn('当前没有待发商品', closed)
        self.assertNotIn('接口雪茄', closed)
        self.assertIn('暂无待发货', tap('返回待发货'))

    def test_pending_new_confirmations_first_and_status_filters_survive_paging(self):
        from cigars.services import confirm_sales_order, create_sales_order_draft

        base, payload = self.prepare_dispatch()
        self.assertEqual(self.request('post', base+'dispatch/', payload, 'first').status_code, 200)
        partial = SalesOrder.objects.get()
        self.create_batch(quantity=14)
        fresh = []
        for i in range(6):
            order = create_sales_order_draft(items=self.body()['items'], operator=self.operator, customer_name=f'新客{i}')
            confirm_sales_order(sales_order_id=order.pk, operator=self.operator)
            fresh.append(order)
        create_sales_order_draft(items=self.body()['items'], operator=self.operator, customer_name='草稿客户')

        def tap(label):
            self.click(button(self.api.call_args.kwargs, label), ephemeral_message_id=75)
            self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
            return self.api.call_args.kwargs

        self.message('/menu')
        panel = self.api.call_args.kwargs
        self.assertIn('待发货 7 单', panel['text'])
        self.assertIn('未发货 6 单', panel['text'])
        self.assertIn('部分发货 1 单', panel['text'])
        self.assertIn('ephemeral_message_parameters', panel)
        listing = tap('全部待发货')
        self.assertIn('第 1/2 页', listing['text'])
        self.assertIn('未发 2盒 + 12支', listing['text'])
        self.assertIn('1. 新客5', str(listing['reply_markup']))
        self.assertNotIn('草稿客户', str(listing))
        self.assertNotIn(partial.customer_name, str(listing))
        self.assertIn('7. 接口客户', str(tap('下一页')['reply_markup']))
        self.assertIn('未发货 · 6 单', tap('未发货')['text'])
        second = tap('下一页')
        self.assertNotIn(partial.customer_name, str(second))
        detail = tap('6. 新客0')['text']
        self.assertIn('未发 2支', detail)
        self.assertIn(fresh[0].order_number, detail)
        self.assertEqual(tap('返回待发货')['text'], second['text'])
        self.assertEqual(tap('刷新')['text'], second['text'])
        self.assertIn('员工工作台', tap('主菜单')['text'])
        remaining = tap('部分发货')
        self.assertIn('部分发货 · 1 单 · 未发 2盒', remaining['text'])
        self.assertIn(partial.customer_name, str(remaining['reply_markup']))
        self.assertNotIn('新客', str(remaining))

    def test_pending_filters_finished_lines_and_excludes_nonconfirmed_orders(self):
        self.prepare_dispatch()
        order = SalesOrder.objects.get()
        done = orders.Line((1, 25), '已发完', '盒', 1, 1, 0, '')
        loose = orders.Line((1, None), '散支商品', '支', 5, 2, 3, orders.ARRIVAL)
        self.assertEqual(orders._outstanding(order, [done, loose]), [loose])
        self.assertIn('未发 3支', orders._remaining(loose))
        self.assertIn('待到货', orders._remaining(loose))
        for status in ('cancelled', 'returned', 'draft', 'shipped'):
            order.fulfillment_status = status
            self.assertEqual(orders._outstanding(order, [loose]), [])

    def test_pending_details_keep_order_context_across_pages(self):
        from cigars.services import confirm_sales_order, create_sales_order_draft

        items = []
        for size in range(10, 17):
            self.create_batch(quantity=size, box_size=size)
            items.extend(self.body(sale_unit='box', box_size=size)['items'])
        order = create_sales_order_draft(items=items, operator=self.operator)
        confirm_sales_order(sales_order_id=order.pk, operator=self.operator)

        def tap(label):
            self.click(button(self.api.call_args.kwargs, label), ephemeral_message_id=75)
            self.assertEqual(self.api.call_args.args[0], 'editEphemeralMessageText')
            return self.api.call_args.kwargs['text']

        self.message('/pending', ephemeral_message_id=71)
        listing = self.api.call_args.kwargs['text']
        self.assertIn('另有 4 项', listing)
        first = tap('1. 散客')
        second = tap('下一页')
        self.assertIn('第 2/2 页', second)
        self.assertIn('待发商品 · 未发 7盒', second)
        self.assertIn('7. ', second)
        for size in range(10, 17):
            self.assertEqual((first + second).count(f'{size}支装'), 1)
        self.assertEqual(tap('刷新'), second)
        self.assertEqual(tap('上一页'), first)
        self.assertEqual(tap('返回待发货'), listing)

    def test_dispatch_notifies_once_per_committed_batch_including_last(self):
        self.operator.first_name = '李小明'
        self.operator.save(update_fields=['first_name'])
        base, payload = self.prepare_dispatch(units=5)
        order = SalesOrder.objects.get()
        for key, units, left in [('first', 2, 3), ('middle', 1, 2), ('last', 2, 0)]:
            payload['items'][0]['quantity'] = units
            with patch('internal_notifications.business.dispatch') as dispatch:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.request('post', base+'dispatch/', payload, key)
                    self.assertEqual(response.status_code, 200)
                    replay = self.request('post', base+'dispatch/', payload, key)
                    self.assertEqual(replay.json(), response.json())
                    dispatch.assert_not_called()
                dispatch.assert_called_once()
            with patch('internal_notifications.business.send_text') as send:
                dispatch.call_args.args[0]()
            send.assert_called_once()
            chat, text = send.call_args.args
            self.assertEqual(chat, '-10')
            self.assertIn(order.order_number, text)
            self.assertIn('经办 李小明', text)
            self.assertIn('李小明', orders.detail(order.pk, tab='history').text)
            self.assertIn('部分发货' if left else '全部发完', text)
            self.assertIn(f'本次发出 {units}盒', text)
            self.assertIn('接口雪茄', text)
            self.assertIn('25支装', text)
            self.assertIn(f'接口雪茄 × {units}盒</b>', text)
            self.assertLess(text.index('接口雪茄'), text.index(order.order_number))
            self.assertNotIn('× 5盒', text)
            self.assertNotIn('成本', text)
            if left:
                self.assertIn(f'剩余待发 {left}盒', text)
            else:
                self.assertNotIn('剩余待发', text)
            self.assertIn('查看订单', str(send.call_args.kwargs['reply_markup']))
            payload['expected_revision'] = response.json()['sales_order']['price_revision']

    def test_dispatch_rollback_is_silent_and_single_shipment_is_not_duplicated(self):
        from django.db import transaction

        base, payload = self.prepare_dispatch()
        with patch('internal_notifications.business.dispatch') as dispatch:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    response = self.request('post', base+'dispatch/', payload, 'rollback')
                    self.assertEqual(response.status_code, 200)
                    transaction.set_rollback(True)
            dispatch.assert_not_called()
            payload['items'][0]['quantity'] = 3
            with self.captureOnCommitCallbacks(execute=True):
                response = self.request('post', base+'dispatch/', payload, 'full')
                self.assertEqual(response.status_code, 200)
            dispatch.assert_called_once()
            with patch('internal_notifications.business.send_text') as send:
                dispatch.call_args.args[0]()
            self.assertIn('出库成功', send.call_args.args[1])
            self.operator.first_name = '李小明'
            self.operator.save(update_fields=['first_name'])
            self.assertIn('李小明', orders.detail(SalesOrder.objects.get().pk, tab='history').text)
