"""Single Telegram long poller. Do not start from Django's application lifecycle."""
import logging
import time

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from internal_notifications.assistant.bot import Bot, COMMANDS
from internal_notifications.assistant.ui import launcher_card

logger = logging.getLogger(__name__)


class TelegramError(Exception):
    def __init__(self, code, retry_after=0):
        super().__init__(f'Telegram API error {code}')
        self.code = code
        self.retry_after = retry_after


def api(method, **kwargs):
    try:
        response = requests.post(f'https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/{method}',
                                 json=kwargs, timeout=(4, kwargs.get('timeout', 0) + 8))
        data = response.json()
    except (requests.RequestException, ValueError):
        # The request exception may include the full URL with the bot token.
        raise TelegramError('network') from None
    if not data.get('ok'):
        raise TelegramError(data.get('error_code'), data.get('parameters', {}).get('retry_after', 0))
    return data['result']


def register():
    if api('getWebhookInfo').get('url'):
        raise CommandError('此机器人已有 webhook，请先核对更新接收方式。')
    username = api('getMe')['username']
    commands = [{'command': name, 'description': desc} for name, desc in COMMANDS.items()]
    api('setMyCommands', scope={'type': 'all_private_chats'}, commands=commands)
    if settings.TELEGRAM_BUSINESS_CHAT_ID:
        scope = {'type': 'chat', 'chat_id': settings.TELEGRAM_BUSINESS_CHAT_ID}
        group_commands = [dict(c, is_ephemeral=True) for c in commands]
        api('setMyCommands', scope=scope, commands=group_commands)
        ephemeral = {c['command'] for c in api('getMyCommands', scope=scope) if c.get('is_ephemeral')}
        if not COMMANDS.keys() <= ephemeral:
            raise CommandError('Telegram 未确认临时消息支持，停止接收命令。')
    try:
        api('setChatMenuButton', menu_button={'type': 'commands'})
    except TelegramError as exc:
        logger.warning('Telegram default menu setup failed (%s)', exc.code)
    return Bot(api, username)


def _cleanup_error(exc):
    logger.warning('Telegram menu cleanup failed (%s)', getattr(exc, 'code', type(exc).__name__))


def _backoff(bot, remaining):
    while remaining > 0:
        step = min(remaining, bot.poll_timeout())
        time.sleep(step)
        remaining -= step
        bot.expire(_cleanup_error)


def poll(bot):
    offset = None
    delay = 1
    while True:
        bot.expire(_cleanup_error)
        try:
            updates = api('getUpdates', offset=offset, timeout=bot.poll_timeout(),
                          allowed_updates=['message', 'callback_query'])
        except TelegramError as exc:
            if exc.code in (401, 409):
                raise CommandError('请检查机器人凭据和单实例配置。') from None
            logger.warning('Telegram polling failed (%s)', exc.code)
            _backoff(bot, max(delay, exc.retry_after))
            delay = min(delay * 2, 60)
            continue
        delay = 1
        for update in updates:
            bot.expire(_cleanup_error)
            if offset is not None and update['update_id'] < offset:
                continue
            close_old_connections()
            try:
                message = update.get('message', {})
                if message.get('date', time.time()) >= time.time() - 900:
                    bot.handle(update)
            except Exception as exc:
                logger.warning('Telegram update %s failed (%s)', update['update_id'], type(exc).__name__)
                if isinstance(exc, TelegramError) and exc.retry_after:
                    _backoff(bot, exc.retry_after)
            finally:
                offset = update['update_id'] + 1
                close_old_connections()


class Command(BaseCommand):
    help = '启动 Telegram 员工助手（每个 Bot 仅运行一个进程）'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument('--publish-menu', action='store_true', help='向指定内部群发送并置顶工作台入口，然后退出')
        group.add_argument('--pin-menu', type=int, metavar='ID', help='仅置顶指定内部群已有的入口消息，然后退出')

    def pin_menu(self, message_id):
        chat = settings.TELEGRAM_BUSINESS_CHAT_ID
        if not chat or not chat.startswith('-') or not chat[1:].isdigit():
            raise CommandError('请先配置内部群数字 ID。')
        if message_id is not None and message_id <= 0:
            raise CommandError('入口消息 ID 必须为正数。')
        if message_id is None:
            result = api('sendMessage', chat_id=chat, **launcher_card(chat))
            message_id = result['message_id']
            self.stdout.write(f'已发送入口，消息 ID {message_id}。置顶失败时请用 --pin-menu {message_id} 重试。')
        api('pinChatMessage', chat_id=chat, message_id=message_id, disable_notification=True)
        self.stdout.write(f'已置顶工作台入口 {message_id}。')

    def handle(self, *args, **options):
        if not settings.TELEGRAM_COMMANDS_ENABLED or not settings.TELEGRAM_BOT_TOKEN:
            raise CommandError('请先配置 TELEGRAM_COMMANDS_ENABLED 和 TELEGRAM_BOT_TOKEN。')
        try:
            if options.get('publish_menu') or options.get('pin_menu') is not None:
                return self.pin_menu(options.get('pin_menu'))
            bot = register()
        except TelegramError as exc:
            raise CommandError(str(exc)) from None
        poll(bot)
