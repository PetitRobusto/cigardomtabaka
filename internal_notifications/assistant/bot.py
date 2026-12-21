"""Single-consumer command handling. Navigation never trusts arguments from callback_data."""
import re
import secrets
import time
from collections import OrderedDict

from django.conf import settings
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accounting.business_time import MOSCOW_TIME_ZONE
from cigars.models import User
from . import catalog, orders, stock
from .ui import CopyText, Screen, group_entry, notification_action

GROUP_IDLE_SECONDS = 120

COMMANDS = {
    'menu': '员工工作台', 'pending': '待发货 · 查未发和部分发货',
    'stock': '查看库存 · 可追加商品关键词',
    'order': '查看订单 · 可追加单号', 'quote': '现货价格单 · 批发和零售', 'help': '使用帮助',
}
HELP = ('/menu 工作菜单\n/quote 现货报价，w 批发，r 零售，例如 /quote r 或 /quote w link'
        '\n/stock 内部库存 · /stock D4 查商品库存，仅本人可见'
        '\n/order 查看订单 · /order 9471 查单号\n/pending 待发货'
        '\n群内菜单和查询仅本人可见，闲置 2 分钟自动收起。发出的报价和链接全群可见。')
ROUTES = {
    'quotes': catalog.quote_menu, 'quote': catalog.quote, 'custom': catalog.custom, 'brands': catalog.brands,
    'recent': orders.recent,
    'stock': stock.listing, 'stock_brands': stock.brands,
    'pending': orders.pending, 'order': orders.detail,
}


def menu():
    unshipped, partial = orders.pending_counts()
    total = unshipped + partial
    summary = (f'🚚 待发货 {total} 单\n未发货 {unshipped} 单  ·  部分发货 {partial} 单'
               if total else '当前没有待发货订单')
    updated = timezone.localtime(timezone.now(), MOSCOW_TIME_ZONE)
    title = 'CDM 助手 · 员工工作台'
    screen = Screen(f'{title}\n莫斯科时间 {updated:%m/%d %H:%M}\n\n{summary}', private=True)
    screen.entities.append({'type': 'bold', 'offset': 0, 'length': len(title)})
    screen.row(('🚚 全部待发货', ('pending',)), ('📦 按商品汇总', ('pending', 'sku')))
    screen.row(('查看未发货', ('pending', 'unshipped')), ('查看部分发货', ('pending', 'partial')))
    screen.row(('📋 查看订单', ('recent',)), ('🔎 按单号查询', ('ask', 'order')))
    screen.row(('🔒 查看库存', ('stock',)), ('💰 生成价格单', ('quotes',)))
    return screen.row(('🔄 刷新', ('menu',)), ('❓ 使用帮助', ('help',)), ('✕ 关闭', ('close',)))


def keypad(number=''):
    screen = Screen(f'请输入销售单号 · SO-{number or "…"}', private=True)
    for row in ('123', '456', '789'):
        screen.row(*[(digit, ('digits', number + digit)) for digit in row])
    screen.row(('⌫', ('digits', number[:-1])), ('0', ('digits', number + '0')), ('✕', ('close',)))
    if number:
        screen.row(('查订单', ('order', int(number))))
    return screen


def parse(command, arg):
    if command not in COMMANDS and command != 'start':
        return None
    if len(arg) > 100:
        return ('invalid', command)
    if command in ('start', 'menu'):
        return ('menu',)
    if command == 'stock':
        return ('stock', arg)
    if command == 'order' and arg:
        match = re.fullmatch(r'(?:SO-)?([0-9]{1,18})', arg, re.I)
        return ('order', int(match[1])) if match else ('invalid', command)
    if command == 'order':
        return ('recent',)
    if command == 'quote':
        if not arg:
            return ('quotes',)
        match = re.fullmatch(r'(w|r|wholesale|retail)(?:\s+(text|link|privlink))?', arg.lower())
        if not match:
            return ('invalid', command)
        tier = match[1][0]
        if match[2] in ('link', 'privlink'):
            return ('link', catalog.Options(tier))
        return ('quote', tier)
    if command in ('pending', 'help'):
        return (command,)


def render(action, operator, request_id, group):
    route, *args = action
    if route == 'menu':
        return menu()
    if route == 'link':
        return catalog.link(operator, request_id, *args)
    if route == 'ask':
        if group:
            return keypad()
        return Screen('请回复这条消息，输入销售单号，例如 9471', prompt='order', separate=True)
    if route == 'digits':
        return keypad(args[0][:18])
    if route == 'invalid':
        return Screen('请输入完整订单号，例如 /order 9471。', private=True) if args[0] == 'order' else Screen(HELP)
    if route == 'help':
        return Screen(HELP).row(('◀ 主菜单', ('menu',)))
    return ROUTES[route](*args)


def _actor(sender, message):
    uid = sender.get('id')
    chat = message.get('chat', {})
    if not uid or sender.get('is_bot') or message.get('sender_chat') or message.get('forward_origin'):
        return None
    if chat.get('type') == 'private':
        if chat.get('id') != uid:
            return None
    elif (chat.get('type') not in ('group', 'supergroup')
          or str(chat.get('id')) != settings.TELEGRAM_BUSINESS_CHAT_ID):
        return None
    return User.objects.filter(telegram_id=str(uid), is_staff=True, is_active=True).first()


def _close_token(scope):
    # Only delete a message that is already ephemeral for this employee.
    tag = salted_hmac('telegram-close', str(scope), secret=settings.TELEGRAM_BOT_TOKEN).hexdigest()
    return 'close:' + tag[:24]


def _markup(screen, actions, ephemeral_scope=None):
    if screen.prompt:
        return {'force_reply': True, 'selective': True}
    rows = []
    for row in screen.rows:
        buttons = []
        for label, target in row:
            if target == ('close',) and ephemeral_scope:
                buttons.append({'text': label, 'callback_data': _close_token(ephemeral_scope)})
            elif isinstance(target, CopyText):
                if not screen.private:
                    raise ValueError('复制收货消息仅限个人卡片')
                buttons.append({'text': label, 'copy_text': {'text': target.text}})
            elif isinstance(target, str):
                buttons.append({'text': label, 'url': target})
            else:
                key = secrets.token_urlsafe(16)
                actions[key] = target
                buttons.append({'text': label, 'callback_data': key})
        rows.append(buttons)
    return {'inline_keyboard': rows} if rows else None


class Bot:
    """One expiring action map per message. Edits invalidate the previous revision."""

    def __init__(self, api, username):
        self.api = api
        self.username = username.lower()
        self.sessions = OrderedDict()
        self.cleanup_retries = {}
        self.private_menus = set()

    def _save(self, key, actions):
        # Telegram may reuse an expired message ID. Cancel stale deletion work
        # for this address even if the staff binding has since changed.
        self.sessions.pop(key, None)
        if key[0] != key[1]:
            address = (*key[:2], *key[3:])
            self.cleanup_retries.pop(address, None)
            for old in list(self.sessions):
                if (*old[:2], *old[3:]) == address:
                    del self.sessions[old]
        if actions or key[3]:
            ttl = GROUP_IDLE_SECONDS if key[0] != key[1] else 900
            self.sessions[key] = (time.monotonic() + ttl, actions)

    def _lookup(self, key, data):
        deadline, actions = self.sessions.get(key, (0, {}))
        if deadline > time.monotonic():
            return actions.get(data)

    def poll_timeout(self):
        """Wake the single poller at the next group deadline, even with no updates."""
        now = time.monotonic()
        deadline = min((end for key, (end, _) in self.sessions.items() if key[0] != key[1]),
                       default=now + 25)
        if self.cleanup_retries:
            deadline = min(deadline, min(end for end, _ in self.cleanup_retries.values()))
        return min(25, max(1, int(deadline - now)))

    def _cleanup(self, address):
        chat, uid, ephemeral, mid = address
        if ephemeral:
            self.api('deleteEphemeralMessage', chat_id=chat, receiver_user_id=uid,
                     ephemeral_message_id=mid)
        else:
            # A published quote remains forwardable after its controls expire.
            self.api('editMessageReplyMarkup', chat_id=chat, message_id=mid,
                     reply_markup={'inline_keyboard': []})

    def _try_cleanup(self, address, on_error, attempt=0):
        try:
            self._cleanup(address)
        except Exception as exc:
            on_error(exc)
            if attempt < 5 and getattr(exc, 'code', None) in ('network', 429):
                delay = max(3 * 2**attempt, exc.retry_after)
                self.cleanup_retries[address] = (time.monotonic() + delay, attempt + 1)

    def expire(self, on_error):
        for address, (deadline, attempt) in list(self.cleanup_retries.items()):
            if deadline <= time.monotonic():
                del self.cleanup_retries[address]
                self._try_cleanup(address, on_error, attempt)
        for key, (deadline, _) in list(self.sessions.items()):
            if len(self.sessions) <= 1000 and deadline > time.monotonic():
                continue
            del self.sessions[key]
            chat, uid, _, ephemeral, mid = key
            if chat == uid:
                continue
            self._try_cleanup((chat, uid, ephemeral, mid), on_error)

    def handle(self, update):
        cb = update.get('callback_query')
        message = (cb or update).get('message') or {}
        text = message.get('text', '').strip()
        reply = message.get('reply_to_message', {}).get('message_id')
        if not cb and (not text or (not text.startswith('/') and not reply)):
            return
        sender = (cb or message).get('from', {})
        operator = _actor(sender, message)
        if not operator:
            if cb:
                self.api('answerCallbackQuery', callback_query_id=cb['id'], text='无权使用。')
            return
        chat = message['chat']['id']
        group = message['chat']['type'] != 'private'
        uid = sender['id']
        scope = (chat, uid, operator.pk)
        ephemeral_id = message.get('ephemeral_message_id')
        is_ephemeral = ephemeral_id is not None
        mid = ephemeral_id if is_ephemeral else message.get('message_id')
        key = (*scope, is_ephemeral, mid)
        if cb:
            data = cb.get('data') or ''
            entry = None
            if group and not is_ephemeral:
                entry = notification_action(data, chat) or group_entry(data, chat)
            action = entry or self._lookup(key, data)
            if is_ephemeral and constant_time_compare(data, _close_token(scope)):
                action = ('close',)
            if not action:
                self.api('answerCallbackQuery', callback_query_id=cb['id'], text='请使用自己的菜单，或重新发送 /menu。')
                return
            self.api('answerCallbackQuery', callback_query_id=cb['id'])
            if key in self.sessions and not entry:
                self._save(key, self.sessions[key][1])
            request_id = data
        else:
            if text.startswith('/'):
                parts = text.split(maxsplit=1)
                command, _, target = parts[0][1:].lower().partition('@')
                if target and target != self.username:
                    return
                action = parse(command, parts[1] if len(parts) > 1 else '')
            else:
                prompt_key = (*scope, False, reply)
                prompt = self._lookup(prompt_key, 'prompt')
                if not prompt:
                    return
                self.sessions.pop(prompt_key)
                action = parse(prompt, text)
            if not action:
                return
            request_id = f'{self.username}:{chat}:{update["update_id"]}'

        address = {'chat_id': chat}
        if is_ephemeral:
            address.update(receiver_user_id=uid, ephemeral_message_id=mid)
        else:
            address['message_id'] = mid
        if action == ('close',):
            self.api('deleteEphemeralMessage' if is_ephemeral else 'deleteMessage', **address)
            self.sessions.pop(key, None)
            self.cleanup_retries.pop((chat, uid, is_ephemeral, mid), None)
            return

        screen = render(action, operator, request_id, group)
        # Only explicitly requested customer outputs may enter group history.
        private = group and (screen.private or action[0] not in ('quote', 'link'))
        if private:
            if action[0] == 'menu':
                screen.text += '\n\n仅本人可见 · 闲置 2 分钟自动收起'
            if action[0] in ('quotes', 'custom'):
                screen.text += '\n发出的报价和链接全群可见。'
            if not any(target == ('close',) for row in screen.rows for _, target in row):
                screen.row(('✕ 关闭', ('close',)))
        actions = {}
        payload = {'text': screen.text, 'link_preview_options': {'is_disabled': True}}
        if screen.entities:
            payload['entities'] = screen.entities
        if markup := _markup(screen, actions, scope if private else None):
            payload['reply_markup'] = markup
        if screen.prompt:
            actions['prompt'] = screen.prompt
        if cb and not screen.separate and private == is_ephemeral:
            self.api('editEphemeralMessageText' if private else 'editMessageText', **address, **payload)
            self._save(key, actions)
            return
        if private:
            if cb:
                payload['ephemeral_message_parameters'] = {'callback_query_id': cb['id']}
            else:
                # The group admin bot can also reply privately to legacy commands.
                payload['ephemeral_message_parameters'] = {'receiver_user_id': uid}
                if is_ephemeral:
                    payload['reply_parameters'] = {'ephemeral_message_id': mid}
        # A callback reply needs no chat target. Omitting it also prevents
        # delivery as a normal message if the API ignores the new parameter.
        if not (private and cb):
            payload['chat_id'] = chat
            if thread := message.get('message_thread_id'):
                payload['message_thread_id'] = thread
        result = self.api('sendMessage', **payload)
        if actions or private:
            sent_id = result['ephemeral_message_id' if private else 'message_id']
            self._save((*scope, private, sent_id), actions)
        if not group and not cb and action == ('menu',) and chat not in self.private_menus:
            # A per-chat override takes precedence over the bot's default menu.
            # Restore it after sending so the workbench remains usable on API errors.
            self.api('setChatMenuButton', chat_id=chat, menu_button={'type': 'commands'})
            self.private_menus.add(chat)
