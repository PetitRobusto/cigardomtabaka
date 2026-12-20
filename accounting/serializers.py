from accounting.selectors import account_snapshot


def serialize_account(account):
    return {
        'id': account.pk,
        'name': account.name,
        'currency': account.currency,
        'custodian_id': account.custodian_id,
        'is_active': account.is_active,
    }


def serialize_snapshot(account):
    snapshot = account_snapshot(account)
    moving_average = snapshot.moving_average_cny
    return {
        **serialize_account(account),
        'original_balance': format(snapshot.original_balance, 'f'),
        'cny_book_cost': format(snapshot.cny_book_cost, 'f'),
        'moving_average_cny': None if moving_average is None else format(moving_average, 'f'),
    }


def serialize_transaction(ledger_transaction, *, activity=False):
    postings = list(ledger_transaction.postings.all())
    reversal = getattr(ledger_transaction, 'reversed_by', None)
    description = ledger_transaction.description
    if activity and ledger_transaction.source_type == 'operating_loan' and hasattr(ledger_transaction, 'loanevent'):
        event = ledger_transaction.loanevent
        loan = event.loan
        # Only render the generated handler slot. Preserve custom descriptions and the original ledger.
        if description == f'{event.get_kind_display()} · {loan.handler_name} · {loan.creditor}':
            description = f'{event.get_kind_display()} · {loan.handler.display_name} · {loan.creditor}'
    partial = {}
    if ledger_transaction.source_type in ('exchange_payable', 'exchange_receivable') and hasattr(ledger_transaction, 'loanevent'):
        event = ledger_transaction.loanevent
        details = {
            'exchange_rate': format(event.exchange_rate, 'f').rstrip('0').rstrip('.'),
            'handler': event.loan.handler.display_name,
        }
        if ledger_transaction.source_type == 'exchange_receivable':
            partial['partial_receipt'] = dict(details, counterparty=event.loan.creditor, total_rub=str(event.total_rub),
                                              due_rub=str(event.rub_amount), rub_account_id=event.account_id)
        else:
            partial['partial_payment'] = dict(details, creditor=event.loan.creditor, principal=str(event.principal))
    return {
        **partial,
        'id': ledger_transaction.pk,
        'transaction_type': ledger_transaction.transaction_type,
        'status': ledger_transaction.status,
        'business_date': ledger_transaction.business_date.isoformat(),
        'effective_sequence': ledger_transaction.effective_sequence,
        'description': description,
        'operator_id': ledger_transaction.operator_id,
        'source_type': ledger_transaction.source_type,
        'source_id': ledger_transaction.source_id,
        'reversed_by_id': ledger_transaction.reversed_by_id,
        'reversal_business_date': reversal.business_date.isoformat() if reversal is not None else None,
        'postings': [
            {
                'account_id': posting.account_id,
                'category': posting.category,
                'currency': posting.currency,
                'amount': str(posting.amount),
                'cny_amount': str(posting.cny_amount),
            }
            for posting in postings
        ],
    }
