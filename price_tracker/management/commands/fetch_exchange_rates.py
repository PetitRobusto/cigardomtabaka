"""每日展示汇率，先验证整组响应，再短事务写入。"""
from datetime import date, datetime, timezone as datetime_timezone
import json
import math
import urllib.request

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from price_tracker.models import ExchangeRate
from price_tracker.pricing import RATE_MAX_AGE


def fetch(currency):
    with urllib.request.urlopen(f'https://open.er-api.com/v6/latest/{currency}', timeout=15) as response:
        data = json.load(response)
    if data.get('result') != 'success' or data.get('base_code') != currency:
        raise ValueError('unexpected currency or unsuccessful response')
    updated = data.get('time_last_update_unix')
    if type(updated) is not int:
        raise ValueError('missing source timestamp')
    source_time = datetime.fromtimestamp(updated, datetime_timezone.utc)
    now = timezone.now()
    if not now - RATE_MAX_AGE <= source_time <= now:
        raise ValueError('expired or future source timestamp')
    value = data['rates']['CNY']
    if type(value) not in (int, float) or not math.isfinite(value) or round(value, 8) <= 0:
        raise ValueError('invalid CNY rate')
    return round(value, 8), source_time


class Command(BaseCommand):
    help = '从 open.er-api.com 抓取 USD/CHF/EUR/RUB 对 CNY 展示汇率'
    CURRENCIES = ('USD', 'CHF', 'EUR', 'RUB')

    def handle(self, *args, **options):
        rates = {}
        for currency in self.CURRENCIES:
            try:
                rates[currency] = fetch(currency)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                raise CommandError(f'{currency} 汇率更新失败，整批未写入。{exc}') from exc

        # DateField(auto_now_add=True) uses date.today().
        today = date.today()
        with transaction.atomic():
            for currency, (rate, updated) in rates.items():
                if ExchangeRate.objects.filter(currency=currency, source_updated_at__gt=updated).exists():
                    raise CommandError(f'{currency} 来源时间倒退，整批未写入')
                ExchangeRate.objects.update_or_create(
                    currency=currency, date=today,
                    defaults={'rate': rate, 'fetched_at': timezone.now(), 'source_updated_at': updated},
                )
        self.stdout.write(self.style.SUCCESS(f'汇率更新完成 ({today}) ' + ', '.join(rates)))
