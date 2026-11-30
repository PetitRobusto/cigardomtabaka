"""核对一批多录的 Day 1 原盒库存；默认试算并回滚。"""
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounting.models import Day1Initialization
from accounting.services import LedgerError, _acquire_sqlite_writer_gate
from cigars.audit import AgentContext
from cigars.models import AdjustmentRecord, InventoryAdjustmentAction, PurchaseBatch, User
from cigars.services import OrderServiceError, adjust_stock


class Command(BaseCommand):
    help = '按原盒和期初成本更正多录库存，未指定 --apply 时回滚整个批次'

    def add_arguments(self, parser):
        parser.add_argument('--line', action='append', nargs=3, required=True,
                            metavar=('BATCH_ID', 'STICKS', 'EXPECTED_CNY'))
        parser.add_argument('--operator', type=int, required=True)
        parser.add_argument('--key', required=True)
        parser.add_argument('--reason', required=True)
        parser.add_argument('--apply', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        key = options['key']
        if not key.strip() or len(key) > 80:
            raise CommandError('操作编号须为 1 至 80 字符')
        _acquire_sqlite_writer_gate()
        day1 = Day1Initialization.objects.filter(status='completed').first()
        operator = User.objects.filter(pk=options['operator'], is_active=True).first()
        if not day1 or not operator or not operator.is_operator:
            raise CommandError('请核对 Day 1 状态与操作员')
        seen = set()
        results = []
        for raw_batch, raw_sticks, raw_cost in options['line']:
            try:
                batch_id, sticks, expected = int(raw_batch), int(raw_sticks), Decimal(raw_cost)
                batch = PurchaseBatch.objects.select_for_update().get(pk=batch_id, source='opening')
            except (ValueError, InvalidOperation, PurchaseBatch.DoesNotExist) as error:
                raise CommandError('批次、数量或成本无效') from error
            if batch_id in seen or sticks <= 0 or not expected.is_finite() or expected <= 0:
                raise CommandError('请逐个批次指定正数支数与成本')
            seen.add(batch_id)
            if expected != batch.unit_cost_cny * sticks:
                raise CommandError(f'批次 #{batch_id} 与预期成本不符')
            line_key = f'{key}:batch:{batch_id}'
            try:
                adjust_stock(cigar_id=batch.cigar_id, quantity_delta=-sticks, inventory_form='box',
                             adjustment_type=AdjustmentRecord.AdjustType.OPENING_CORRECTION,
                             batch_id=batch_id, operator=operator, reason=options['reason'],
                             business_date=day1.business_date, agent_context=AgentContext(
                                 command_name='correct_day1_stock', agent_name='management_command',
                                 idempotency_key=line_key))
            except (OrderServiceError, LedgerError) as error:
                raise CommandError(str(error)) from error
            action = InventoryAdjustmentAction.objects.get(idempotency_key=line_key)
            if action.reversal_transaction_id or action.lines.get().cost_delta_cny != -expected:
                raise CommandError(f'批次 #{batch_id} 更正凭证已撤销或成本不符')
            results.append(f'批次 #{batch_id} 核减 {sticks} 支 / {expected} 元，凭证 #{action.ledger_transaction_id}')
        if not options['apply']:
            transaction.set_rollback(True)
        return ('正式入账' if options['apply'] else '试算回滚') + '\n' + '\n'.join(results)
