from .settings import *

# DiscoverRunner may be called directly without a "test" CLI argument.
TELEGRAM_NOTIFICATIONS_ENABLED = False
TELEGRAM_COMMANDS_ENABLED = False
TELEGRAM_BOT_TOKEN = ''

PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.MD5PasswordHasher',
]
