import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeftRight, BookOpen, ChevronDown, CircleDollarSign, ClipboardCheck, HandCoins, ListOrdered, ReceiptText } from 'lucide-react';
import AccountingActivity from './AccountingActivity';
import { apiErrorMessage, fetchAccountingExpense, fetchAccountingExpenses, fetchAccountingExchangeTransactions,
  fetchOtherIncomes, fetchReconciliations, refundExpense, reverseExpense, reverseExchange } from '../../api';
import type { FundAccount } from '../../types';
import { moscowBusinessDate, recentMoscowBusinessMonths } from '../../utils/businessDate';
import ExpenseDetails from './ExpenseDetails';
import OtherIncomeDetails from './OtherIncomeDetails';
import ExchangeDetails from './ExchangeDetails';
import DividendDetails from './DividendDetails';
import { PageControls, ReconciliationRow } from './LedgerRows';

const categories = {
  expense: { label: '费用支出', Icon: ReceiptText },
  income: { label: '其他收入', Icon: CircleDollarSign },
  exchange: { label: '换汇', Icon: ArrowLeftRight },
  dividend: { label: '分红', Icon: HandCoins },
  reconciliation: { label: '已确认对账', Icon: ClipboardCheck },
  activity: { label: '账务流水', Icon: ListOrdered },
};
export type LedgerKind = keyof typeof categories;
interface Props {
  kind: LedgerKind | null;
  onSelect: (kind: LedgerKind | null) => void;
  month: string;
  onMonth: (month: string) => void;
  accounts: FundAccount[];
  onChanged: () => void;
}

export default function FinanceHistory({ kind, onSelect, month, onMonth, accounts, onChanged }: Props) {
  return <section id="finance-history" className="expense-panel finance-history">
    <header className="expense-panel-head">
      <h2 className="expense-panel-title">
        <button type="button" aria-expanded={!!kind} aria-controls="ledger-content" className="inline-flex min-h-11 items-center gap-2"
          onClick={() => onSelect(kind ? null : 'expense')}>
          <BookOpen size={18} aria-hidden="true" />财务明细 <ChevronDown aria-hidden="true" size={17} className={kind ? 'rotate-180' : ''} />
        </button>
      </h2>
      <label className="flex items-center gap-2 text-xs text-muted">明细月份
        <select aria-label="明细月份" value={month} onChange={e => onMonth(e.target.value)}
          className="min-h-10 rounded border border-border bg-white px-2 text-sm text-fg">
          {recentMoscowBusinessMonths().map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
    </header>
    <div id="ledger-content" hidden={!kind}>
      <div className="finance-buttons" aria-label="明细分类">
        {(Object.keys(categories) as LedgerKind[]).map(key => {
          const { label, Icon } = categories[key];
          return <button key={key} type="button" className="expense-button" aria-pressed={kind === key} onClick={() => onSelect(key)}>
            <Icon size={16} aria-hidden="true" />{label}
          </button>;
        })}
      </div>
      {kind && <LedgerContent key={kind + month} kind={kind} month={month} accounts={accounts} onChanged={onChanged} />}
    </div>
  </section>;
}

function LedgerContent({ kind, month, accounts, onChanged }: Pick<Props, 'accounts' | 'month' | 'onChanged'> & { kind: LedgerKind }) {
  const [page, setPage] = useState(1);
  const expenses = useQuery({ queryKey: ['accounting-expenses', month, page], queryFn: () => fetchAccountingExpenses(month, page), enabled: kind === 'expense' });
  const incomes = useQuery({ queryKey: ['other-incomes', month, page], queryFn: () => fetchOtherIncomes(month, page), enabled: kind === 'income' });
  const exchanges = useQuery({ queryKey: ['accounting-exchange-transactions', month, page], queryFn: () => fetchAccountingExchangeTransactions(month, page), enabled: kind === 'exchange' });
  const history = useQuery({ queryKey: ['reconciliations', 'confirmed', month, page], queryFn: () => fetchReconciliations('confirmed', page, month), enabled: kind === 'reconciliation' });
  const today = moscowBusinessDate();
  switch (kind) {
    case 'activity':
      return <AccountingActivity month={month} accounts={accounts} />;
    case 'expense':
      return <ExpenseDetails month={month} expenses={expenses.data?.expenses}
        loanInterest={expenses.data?.loan_interest} refunds={expenses.data?.refunds} summary={expenses.data?.summary} accounts={accounts}
        page={page} nextPage={expenses.data?.next_page} onPageChange={setPage} onLoadExpense={fetchAccountingExpense}
        onRefund={async (expense, payload) => { const updated = await refundExpense(expense.id, payload); onChanged(); return updated; }}
        loading={expenses.isLoading} error={expenses.isError ? apiErrorMessage(expenses.error, '费用明细加载失败') : undefined}
        onReverse={async (expense, reason) => { await reverseExpense(expense.id, { business_date: moscowBusinessDate(), note: reason }); onChanged(); }} />;
    case 'income':
      return <OtherIncomeDetails month={month} data={incomes.data} loading={incomes.isLoading}
        error={incomes.isError ? apiErrorMessage(incomes.error, '收入明细加载失败') : undefined} page={page} onPageChange={setPage} onChanged={onChanged} />;
    case 'dividend':
      return <DividendDetails month={month} accounts={accounts} businessDate={today} onChanged={onChanged} />;
    case 'exchange':
      return <>
        <ExchangeDetails month={month} transactions={exchanges.data?.transactions} accounts={accounts} loading={exchanges.isLoading}
          error={exchanges.isError ? apiErrorMessage(exchanges.error, '换汇明细加载失败') : undefined}
          onReverse={async (exchange, date, reason) => { await reverseExchange(exchange.id, { business_date: date, note: reason }); onChanged(); }} />
        <PageControls page={page} next={exchanges.data?.next_page} onChange={setPage} />
      </>;
    case 'reconciliation':
      return <>
        {history.isError ? <p role="alert" className="expense-hint expense-hint--danger">{apiErrorMessage(history.error, '对账记录加载失败')}</p>
          : history.isLoading ? <p role="status" className="p-4">加载中…</p>
          : !history.data?.reconciliations.length ? <p className="expense-empty">{month} 暂无已确认对账</p>
          : history.data.reconciliations.map(item => <ReconciliationRow key={item.id} item={item} accounts={accounts} />)}
        <PageControls page={page} next={history.data?.next_page} onChange={setPage} />
      </>;
  }
}
