import ReconciliationDialog from '../accounting/ReconciliationDialog';
import AccountingActivity from '../accounting/AccountingActivity';
import ExpenseAction from '../accounting/ExpenseAction';
import { PageControls, ReconciliationRow } from '../accounting/LedgerRows';
import { useState, type ReactNode } from 'react';
import { AlertTriangle, ListOrdered, ReceiptText, RefreshCw } from 'lucide-react';
import type { AccountingSummary, FundAccount, MonthlyProfitReport, Reconciliation } from '../../types';
import { recordExpense } from '../../api';
import { formatCny, formatSignedCny } from './salesState';
import FundAccountManager from '../accounting/FundAccountManager';

interface Props {
  pendingPage?: number;
  nextPage?: number | null;
  onPageChange?: (page: number) => void;
  onShowHistory?: () => void;
  accounts?: FundAccount[];
  summary?: AccountingSummary;
  profit?: MonthlyProfitReport;
  reconciliations?: Reconciliation[];
  accountsError?: string;
  summaryError?: string;
  profitError?: string;
  reconciliationError?: string;
  month: string;
  onChanged: () => void;
  showStats?: boolean;
  showProfit?: boolean;
  beforeReconciliation?: ReactNode;
  reconciliationOpen?: boolean;
  onReconciliationOpenChange?: (open: boolean) => void;
}

const incomeMoney = (value: string | number | null | undefined) => value == null ? '—' : formatCny(Math.abs(Number(value)));
const expenseMoney = (value: string | number | null | undefined) => value == null ? '—' : formatCny(Math.abs(Number(value)));

export default function AccountingPanel({ pendingPage = 1, nextPage, onPageChange, onShowHistory, accounts, summary, profit, reconciliations, accountsError, summaryError, profitError, reconciliationError, month, onChanged, showStats = true, showProfit = true, beforeReconciliation, reconciliationOpen, onReconciliationOpenChange }: Props) {
  const [internalReconciliationOpen, setInternalReconciliationOpen] = useState(false);
  const [target, setTarget] = useState<{ id: number; day?: string }>();
  const [detail, setDetail] = useState<{ item: Reconciliation; kind: 'activity' | 'expense' }>();
  const [posting, setPosting] = useState(false);
  const [notice, setNotice] = useState('');
  const showRecon = reconciliationOpen ?? internalReconciliationOpen;
  const setShowRecon = (open: boolean) => {
    if (!open) setTarget(undefined);
    if (reconciliationOpen === undefined) setInternalReconciliationOpen(open);
    onReconciliationOpenChange?.(open);
  };
  const selected = accounts?.find(account => account.id === detail?.item.account_id);
  const reconciliationItems = reconciliations?.filter(item => item.status === 'pending') ?? [];
  const balances = summary?.fund_accounts ?? [];
  const availableCny = balances.filter(account => account.currency === 'CNY').reduce((sum, account) => sum + Number(account.cny_book_cost || 0), 0);

  const review = (id: number, day?: string) => {
    setTarget({ id, day });
    setNotice('');
    setShowRecon(true);
  };

  return <>
    <div className="min-w-0 space-y-4">
    {showStats && <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <div className="rounded-md border border-border bg-white p-4 shadow-sm"><p className="text-[11px] uppercase tracking-wider text-muted">可用余额（CNY 账面）</p><p className="mt-2 font-mono text-2xl font-semibold">{formatCny(availableCny)}</p><p className="mt-1 text-[11px] text-muted">{balances.length} 个账户 · 截至 {summary?.as_of || '—'}</p></div>
      <div className="rounded-md border border-border bg-white p-4 shadow-sm"><p className="text-[11px] uppercase tracking-wider text-muted">本月净利润</p><p className="mt-2 font-mono text-2xl font-semibold text-success">{formatSignedCny(profit?.net_profit_cny)}</p><p className="mt-1 text-[11px] text-muted">收入 {incomeMoney(profit?.sales_revenue_cny)} · {month}</p></div>
      <div className="rounded-md border border-border bg-white p-4 shadow-sm"><p className="text-[11px] uppercase tracking-wider text-muted">库存剩余成本</p><p className="mt-2 font-mono text-2xl font-semibold">{formatCny(summary?.inventory_remaining_cost_cny)}</p><p className="mt-1 text-[11px] text-muted">在途 {formatCny(summary?.purchase_in_transit_cny)}</p></div>
      <div className="rounded-md border border-border bg-[#FFFAF3] p-4 shadow-sm"><p className="text-[11px] uppercase tracking-wider text-muted">待核对差额</p><p className="mt-2 font-mono text-2xl font-semibold text-accent">{reconciliationItems.filter(item => item.status === 'pending').length}</p><p className="mt-1 text-[11px] text-muted">应收 {formatCny(summary?.accounts_receivable_cny)} · 预收 {formatCny(summary?.customer_prepayments_cny)}</p></div>
    </section>}
    <section className={showProfit ? 'grid gap-5 lg:grid-cols-[1fr_1.15fr]' : ''}>
      {notice && <p role="status" className="expense-hint">{notice}</p>}
      <FundAccountManager onReconcile={review} accounts={accounts} balances={balances} accountsError={accountsError} summaryError={summaryError} onChanged={onChanged} />
      {showProfit && <div data-guide="accounting-profit" className="rounded-md border border-border bg-white shadow-sm"><div className="flex items-center justify-between border-b border-border px-5 py-4"><div><h2 className="font-display text-lg font-semibold">月度利润</h2><p className="text-xs text-muted">商品成本和人肉成本均来自已入账流水</p></div><span className="font-mono text-xs text-muted">{profit?.transaction_count ?? '—'} {profit ? '笔流水' : ''}</span></div>{profitError ? <RegionError message={profitError} /> : !profit ? <RegionLoading /> : <div className="grid grid-cols-2 gap-3 p-5"><Metric label="销售收入" value={incomeMoney(Number(profit.sales_revenue_cny) + Number(profit.customer_transport_revenue_cny))} /><Metric label="商品成本" value={expenseMoney(profit.cost_of_goods_sold_cny)} /><Metric label="人肉成本" value={formatSignedCny(-(Math.abs(Number(profit.transport_expense_cny)) + Math.abs(Number(profit.transport_settlement_expense_cny || 0))))} /><div className="col-span-2 rounded border border-green-100 bg-green-50 p-3"><p className="text-[11px] text-muted">净利润</p><p className="mt-1 font-mono text-xl font-semibold text-success">{formatSignedCny(profit.net_profit_cny)}</p></div></div>}</div>}
    </section>
    {beforeReconciliation}
    </div>
    {(reconciliationError || reconciliationItems.length > 0 || pendingPage > 1) && <section id="pending-reconciliation" className="expense-panel finance-pending scroll-mt-28">
      <header className="expense-panel-head">
        <h2 className="expense-panel-title flex items-center gap-2 text-accent"><AlertTriangle size={17} />待确认对账</h2>
        {onShowHistory && <button type="button" className="text-sm text-accent" onClick={onShowHistory}>查看已确认记录</button>}
      </header>
      {reconciliationError ? <RegionError message={reconciliationError} /> : !reconciliations ? <RegionLoading /> :
        <div className="finance-pending-list">{reconciliationItems.map(item => {
          const account = accounts?.find(a => a.id === item.account_id);
          const expanded = detail?.item.id === item.id;
          return <ReconciliationRow key={item.id} item={item} accounts={accounts}>
            <p className="my-2 text-xs font-semibold text-accent" role="status">
              {Number(item.difference) !== 0 ? '首次核对有差异，请核查流水后重新核对。' : '首次余额一致，待复核确认。'}
            </p>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="expense-button" disabled={posting} aria-expanded={expanded && detail.kind === 'activity'}
                onClick={() => setDetail(expanded && detail.kind === 'activity' ? undefined : { item, kind: 'activity' })}><ListOrdered size={14} />查看流水</button>
              {account?.is_active && account.currency !== 'USDT' && <button type="button" className="expense-button" disabled={posting}
                aria-expanded={expanded && detail.kind === 'expense'} onClick={() => setDetail(expanded && detail.kind === 'expense' ? undefined : { item, kind: 'expense' })}><ReceiptText size={14} />补录费用</button>}
              <button data-guide="accounting-reconciliation-confirm" type="button" disabled={posting || !account || !!accountsError}
                onClick={() => review(item.account_id, item.business_date)} className="expense-button"><RefreshCw size={14} />重新核对</button>
            </div>
          </ReconciliationRow>;
        })}</div>}
      {detail && selected && <div key={detail.kind + detail.item.id} className="p-3">
        <p className="mb-2 text-sm font-semibold">{selected.name} · {detail.item.business_date}</p>
        {detail.kind === 'activity' ? <AccountingActivity accounts={accounts ?? []} month={detail.item.business_date.slice(0, 7)}
          scope={{ accountId: selected.id, through: detail.item.business_date }} /> :
          <ExpenseAction accounts={[selected]} businessDate={detail.item.business_date} submit={async payload => {
            setPosting(true);
            try {
              const result = await recordExpense(payload);
              setDetail(undefined);
              onChanged();
              review(selected.id, detail.item.business_date);
              return result;
            } finally { setPosting(false); }
          }} />}
      </div>}
      {onPageChange && <PageControls page={pendingPage} next={nextPage} onChange={page => { setDetail(undefined); onPageChange(page); }} />}
    </section>}
    {showRecon && <ReconciliationDialog accounts={accounts ?? []} initial={target} onClose={() => setShowRecon(false)}
      onSaved={message => { setDetail(undefined); setNotice(message); setShowRecon(false); onChanged(); }} />}
  </>;
}

function RegionError({ message }: { message: string }) { return <p className="px-5 py-8 text-center text-sm text-red-700">{message}</p>; }
function RegionLoading() { return <p className="px-5 py-8 text-center text-sm text-muted">加载中…</p>; }
function Metric({ label, value }: { label: string; value: string }) { return <div className="rounded border border-border bg-[#FFFDFA] p-3"><p className="text-[11px] text-muted">{label}</p><p className="mt-1 font-mono text-base font-semibold">{value}</p></div>; }
