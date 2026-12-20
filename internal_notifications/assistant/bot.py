"""Single-consumer command handling. Navigation never trusts arguments from callback_data."""
import re
import secrets
import time
from collections import OrderedDict

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

from cigars.models import User
from . import catalog, orders
from .ui import Screen, notification_order

COMMANDS = {
    'menu': '打开工作菜单', 'quote': '现货价格单', 'stock': '内部库存',
    'q': '查商品', 'order': '按编号查订单', 'pending': '待发货', 'help': '使用帮助',
}
HELP = ('/menu 工作菜单\n/quote 现货报价，w 批发，r 零售，例如 /quote r 或 /quote w link'
        '\n/stock 内部库存，可加关键词\n/q D4 查商品\n/order 9471 查订单\n/pending 待发货'
        '\n群内报价、查商品和库存回复全群可见。订单详情和待发货仅本人可见。')
ROUTES = {
    'quotes': catalog.quote_menu, 'quote': catalog.quote, 'custom': catalog.custom, 'brands': catalog.brands,
    'share': catalog.share, 'stock': catalog.stock, 'product': catalog.product, 'search': catalog.search,
    'pending': orders.pending, 'order': orders.detail,
}


def menu():
    screen = Screen('员工工作菜单 · 群内报价和库存全群可见')
    screen.row(('生成价格单', ('quotes',)), ('内部库存', ('stock',)))
    screen.row(('查商品', ('ask', 'q')), ('查订单', ('ask', 'order')))
    return screen.row((f'🚚 待发货 · {orders.pending_count()} 单', ('pending',)))


def keypad(number=''):
    screen = Screen(f'请输入销售单号 · SO-{number or "…"}', private=True)
    for row in ('123', '456', '789'):
        screen.row(*[(digit, ('digits', number + digit)) for digit in row])
    screen.row(('⌫', ('digits', number[:-1])), ('0', ('digits', number + '0')), ('✕', ('close',)))
    if number:
        screen.row(('查订单', ('order', int(number))))
    return screen


def parse(command, arg):
    if len(arg) > 100:
        return ('invalid', command)
    if command in ('start', 'menu'):
        return ('menu',)
    if command == 'order' and arg:
        match = re.fullmatch(r'(?:SO-)?([0-9]{1,18})', arg, re.I)
        return ('order', int(match[1])) if match else ('invalid', command)
    if command in ('q', 'order'):
        return ('search', arg) if arg else ('ask', command)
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
    if command == 'stock':
        return ('stock', arg)
    if command in ('pending', 'help'):
        return (command,)


def render(action, operator, request_id, group):
    route, *args = action
    if route == 'menu':
        return menu()
    if route == 'link':
        return catalog.link(operator, request_id, *args)
    if route == 'ask':
        if args[0] == 'order' and group:
            return keypad()
        prompt = '商品名或简称，例如 D4' if args[0] == 'q' else '销售单号，例如 9471'
        return Screen('请回复这条消息，输入' + prompt, prompt=args[0], separate=True)
    if route == 'digits':
        return keypad(args[0][:18])
    if route == 'invalid':
        return Screen('请输入完整订单号，例如 /order 9471。', private=True) if args[0] == 'order' else Screen(HELP)
    if route == 'help':
        return Screen(HELP)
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

    def _save(self, key, actions):
        self.sessions.pop(key, None)
        if actions:
            self.sessions[key] = (time.monotonic() + 900, actions)
        while len(self.sessions) > 1000:
            self.sessions.popitem(last=False)

    def _lookup(self, key, data):
        deadline, actions = self.sessions.get(key, (0, {}))
        if deadline > time.monotonic():
            return actions.get(data)
        self.sessions.pop(key, None)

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
            data = cb.get('data', '')
            pk = notification_order(data, chat) if group and not is_ephemeral else None
            action = ('order', pk) if pk else self._lookup(key, data)
            if is_ephemeral and constant_time_compare(data, _close_token(scope)):
                action = ('close',)
            if not action:
                self.api('answerCallbackQuery', callback_query_id=cb['id'], text='请使用自己的菜单，或重新发送 /menu。')
                return
            self.api('answerCallbackQuery', callback_query_id=cb['id'])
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
            return

        screen = render(action, operator, request_id, group)
        private = screen.private and group
        actions = {}
        payload = {'text': screen.text, 'link_preview_options': {'is_disabled': True}}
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
            elif is_ephemeral:
                payload['ephemeral_message_parameters'] = {'receiver_user_id': uid}
                payload['reply_parameters'] = {'ephemeral_message_id': mid}
            else:
                # Older clients can submit ordinary commands. Offer a safe callback.
                actions = {}
                hint = Screen('点击后仅本人可见。').row(('查看', action))
                payload = {'text': hint.text, 'reply_markup': _markup(hint, actions)}
                private = False
        elif screen.prompt and group:
            # ForceReply selective targets the replied-to user. On a menu click
            # the original sender is the bot, so explicitly mention the employee.
            if cb:
                payload['text'] = '请在这里' + screen.text[1:]
                payload['entities'] = [{'type': 'text_link', 'offset': 2, 'length': 2,
                                        'url': f'tg://user?id={uid}'}]
            else:
                payload['reply_parameters'] = {'message_id': mid}
        # A callback reply needs no chat target. Omitting it also prevents
        # delivery as a normal message if the API ignores the new parameter.
        if not (private and cb):
            payload['chat_id'] = chat
            if thread := message.get('message_thread_id'):
                payload['message_thread_id'] = thread
        result = self.api('sendMessage', **payload)
        if actions:
            sent_id = result['ephemeral_message_id' if private else 'message_id']
            self._save((*scope, private, sent_id), actions)
