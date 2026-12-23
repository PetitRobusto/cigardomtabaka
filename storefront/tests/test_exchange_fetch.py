import io
import json
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import TestCase
from django.utils import timezone

from price_tracker.models import ExchangeRate


class ExchangeFetchTests(TestCase):
    def setUp(self):
        self.source_time = int(timezone.now().timestamp()) - 3600

    def fetch(self, **rub):
        def response(url, **kwargs):
            code = url.rsplit('/', 1)[-1]
            data = dict(result='success', base_code=code, rates={'CNY': 0.08333333},
                        time_last_update_unix=self.source_time)
            if code == 'RUB':
                data.update(rub)
            return io.BytesIO(json.dumps(data).encode())

        with patch('urllib.request.urlopen', side_effect=response):
            call_command('fetch_exchange_rates', stdout=io.StringIO())

    def test_rub_fetch_keeps_source_timestamp_and_updates_same_day(self):
        self.fetch()
        self.fetch()
        self.assertEqual(ExchangeRate.objects.count(), 4)
        rub = ExchangeRate.objects.get(currency='RUB')
        self.assertAlmostEqual(rub.rate, 0.08333333)
        self.assertEqual(int(rub.source_updated_at.timestamp()), self.source_time)

    def test_invalid_last_response_does_not_publish_partial_batch(self):
        for fields in (dict(rates={'CNY': -1}), dict(rates={'CNY': True}), dict(rates={'CNY': float('inf')}),
                       dict(base_code='USD'), dict(result='error'), dict(time_last_update_unix=None),
                       dict(time_last_update_unix=self.source_time + 7200),
                       dict(time_last_update_unix=self.source_time - 172800)):
            with self.subTest(fields=fields), self.assertRaisesRegex(CommandError, 'RUB'):
                self.fetch(**fields)
            self.assertFalse(ExchangeRate.objects.exists())

    def test_older_response_rolls_back_all_currencies(self):
        ExchangeRate.objects.create(currency='RUB', rate=0.08, source_updated_at=timezone.now())
        with self.assertRaisesRegex(CommandError, 'RUB'):
            self.fetch()
        self.assertEqual(ExchangeRate.objects.get().rate, 0.08)

    def test_timeout_exits_with_error(self):
        with patch('urllib.request.urlopen', side_effect=TimeoutError), self.assertRaises(CommandError):
            call_command('fetch_exchange_rates')
