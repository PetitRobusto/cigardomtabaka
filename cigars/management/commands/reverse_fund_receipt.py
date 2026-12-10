from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounting.fund_receipts import reverse_fund_receipt
from accounting.guards import Day1IncompleteError
from accounting.services import LedgerError, _retry_sqlite_locked


class Command(BaseCommand):
    help = '按原流水号撤销合伙人投入，默认试算回滚'

    def add_arguments(self, parser):
        parser.add_argument('--ledger', type=int, required=True)
        parser.add_argument('--date', type=date.fromisoformat, required=True)
        parser.add_argument('--operator', type=int, required=True)
        parser.add_argument('--reason', required=True)
        parser.add_argument('--apply', action='store_true')

    @_retry_sqlite_locked
    @transaction.atomic
    def handle(self, *args, **options):
        operator = get_user_model().objects.filter(pk=options['operator']).first()
        try:
            reversal = reverse_fund_receipt(
                ledger_id=options['ledger'], business_date=options['date'],
                operator=operator, reason=options['reason'],
            )
        except (LedgerError, Day1IncompleteError) as error:
            raise CommandError(str(error)) from error
        if not options['apply']:
            transaction.set_rollback(True)
        status = '已撤销' if options['apply'] else '试算回滚'
        return f'{status} · 原流水 #{options["ledger"]} · 冲正流水 #{reversal.pk}'
