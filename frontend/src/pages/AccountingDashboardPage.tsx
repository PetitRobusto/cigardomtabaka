import { useEffect, useState } from 'react';
import { AlertTriangle, ArrowUpRight, ChartPie, Info, Landmark, RefreshCw } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation } from 'react-router-dom';
import { apiErrorMessage, fetchAccountingAccounts, fetchAccountingActions, fetchAccountingDashboard, fetchDashboardMonthStats, fetchAccountingSummary, fetchReconciliations } from '../api';
import LoanRegisterCard from '../components/accounting/LoanRegister';
import FinanceHistory, { type LedgerKind } from '../components/accounting/FinanceHistory';
import '../components/accounting/workbench.css';
import { usePageMeta } from '../hooks/usePageMeta';
import AccountingPanel from '../components/sales/AccountingPanel';
import AccountingActionCenter, { type AccountingActionKind } from '../components/accounting/AccountingActionCenter';
import DividendSummaryCard from '../components/accounting/DividendSummaryCard';
import OperatingAssetsCard from '../components/accounting/OperatingAssetsCard';
import { useAuthStore } from '../store/authStore';
import { formatCny, formatSignedCny } from '../components/sales/salesState';
import { dashboardDay1Action, dashboardStatDisplay } from './businessRoutes';
import { moscowBusinessDate, moscowBusinessMonth, recentMoscowBusinessMonths } from '../utils/businessDate';
import { DelayedAppSkeleton } from '../components/layout/AppSkeleton';


export default function AccountingDashboardPage() {
  const { setMeta } = usePageMeta();
  const queryClient = useQueryClient();
  const username = useAuthStore(state => state.user?.username);
  const location = useLocation();
  const [month, setMonth] = useState(moscowBusinessMonth());
  const [loansOpen, setLoansOpen] = useState(false);
  const [reconciliationOpen, setReconciliationOpen] = useState(false);
  const guideTourId = (location.state as { guideTourId?: string } | null)?.guideTourId;
  const initialAction = accountingActionForGuide(guideTourId);
  useEffect(() => { setMeta({ title: '账务工作台', breadcrumbs: [{ label: '首页', to: '/' }, { label: '账务工作台' }] }); }, [setMeta]);
  const dashboard = useQuery({ queryKey: ['accounting-dashboard'], queryFn: fetchAccountingDashboard });
  const day1Completed = dashboard.data?.day1_status === 'completed' && !dashboard.data.requires_day1;
  const snapshot = useQuery({
    queryKey: ['accounting-dashboard', 'stats', month],
    queryFn: () => fetchDashboardMonthStats(month),
    enabled: day1Completed,
  });
  const accounts = useQuery({ queryKey: ['accounting-accounts'], queryFn: fetchAccountingAccounts, enabled: Boolean(dashboard.data && !dashboard.data.requires_day1) });
  const summary = useQuery({ queryKey: ['accounting-summary'], queryFn: () => fetchAccountingSummary(moscowBusinessDate()), enabled: Boolean(dashboard.data && !dashboard.data.requires_day1) });
  // 动作列表单独查询，局部失败时不清空 dashboard 的统计快照。
  const actions = useQuery({ queryKey: ['accounting-actions'], queryFn: fetchAccountingActions, enabled: day1Completed });
  // 一次刷新账务快照及其关联操作数据，避免页面各区域时间点不一致。
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['operating-loans'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-activity'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-dashboard'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-accounts'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-summary'] });
    queryClient.invalidateQueries({ queryKey: ['reconciliations'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-actions'] });
    // 账务工作台也可确认采购到货，同步更新库存与关联预售。
    queryClient.invalidateQueries({ queryKey: ['inventory'] });
    queryClient.invalidateQueries({ queryKey: ['inventory-purchases'] });
    queryClient.invalidateQueries({ queryKey: ['inventory-purchase'] });
    queryClient.invalidateQueries({ queryKey: ['sales-orders'] });
    queryClient.invalidateQueries({ queryKey: ['sales-customer'] });
    queryClient.invalidateQueries({ queryKey: ['preorder-source'] });
    queryClient.invalidateQueries({ queryKey: ['dividend-rounds'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-expenses'] });
    queryClient.invalidateQueries({ queryKey: ['other-incomes'] });
    queryClient.invalidateQueries({ queryKey: ['monthly-business-report'] });
    queryClient.invalidateQueries({ queryKey: ['monthly-profit'] });
    queryClient.invalidateQueries({ queryKey: ['accounting-exchange-transactions'] });
  };
  const [ledger, setLedger] = useState<LedgerKind | null>('expense');
  const [pendingPage, setPendingPage] = useState(1);
  const pending = useQuery({
    queryKey: ['reconciliations', 'pending', pendingPage],
    queryFn: () => fetchReconciliations('pending', pendingPage),
    enabled: day1Completed,
  });
  const openLedger = (kind: LedgerKind) => {
    setLedger(kind);
    requestAnimationFrame(() => {
      const history = document.getElementById('finance-history');
      history?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus({ preventScroll: true });
      history?.scrollIntoView?.({ block: 'start' });
    });
  };
  if (dashboard.isLoading) return <DelayedAppSkeleton path="/accounting" label="加载账务工作台…" />;
  const data = dashboard.data;
  const stats = snapshot.data?.stats;
  const profit = stats?.month_net_profit_cny;
  const profitMonth = month;
  const available = accounts.data ?? [];
  const balances = new Map(data?.accounts.map(item => [item.id, item.original_balance]));
  const withBalances = available.map(account => ({ ...account, original_balance: balances.get(account.id) }));
  const report = '/accounting/reports/monthly?month=';
  return <div className="finance-workbench">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="font-display text-2xl font-semibold sm:text-3xl">账务工作台</h1>
        <p className="mt-1 text-xs text-muted">莫斯科业务日 · {moscowBusinessDate()}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {day1Completed && !!pending.data?.reconciliations.length &&
          <a href="#pending-reconciliation" className="expense-button text-accent"><AlertTriangle size={16} />待确认对账</a>}
        {day1Completed && <select aria-label="统计与明细月份" className="expense-button" value={month} onChange={e => setMonth(e.target.value)}>
          {recentMoscowBusinessMonths().map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>}
        {day1Completed && <button type="button" className="expense-button" aria-haspopup="dialog" onClick={() => setLoansOpen(true)}>
          <Landmark size={16} aria-hidden="true" />借款与欠款
        </button>}
        <Link to={report + month} className="expense-button" aria-label="月度经营报告" title={month + ' 月度经营报告'}><ChartPie size={16} />{month} 月报</Link>
        <button type="button" onClick={refresh} className="expense-button"><RefreshCw size={15} className={dashboard.isFetching ? 'animate-spin' : ''} />刷新</button>
      </div>
    </header>
    {dashboard.error && <p role="alert" className="expense-hint expense-hint--danger">{apiErrorMessage(dashboard.error, '账务数据加载失败')}</p>}
    {data && <>
      {day1Completed && <p role="status" className="mb-2 text-xs text-muted">
        {snapshot.isError ? apiErrorMessage(snapshot.error, '月份统计加载失败，请刷新重试')
          : !snapshot.data ? `正在加载 ${month} 统计…`
          : stats ? `统计截至 ${snapshot.data.as_of}` : `${month} 尚无期初账务数据`}
      </p>}
      <section aria-label="月份统计" className="finance-stats expense-panel">
        <OperatingAssetsCard key={username} username={username} stats={stats} />
        <Stat label="人民币资金" value={moneyStat(stats?.cny_funds_total)} />
        <Stat label="月度经营净利润" to={report + profitMonth} value={profit == null ? '—' : formatSignedCny(profit)}
          tone={profit == null ? '' : Number(profit) < 0 ? 'text-accent' : 'text-success'} note={`${profitMonth} · 含其他收入、库存及对账调整`} />
        <Stat label="库存成本" value={moneyStat(stats?.inventory_book_cost_cny)} />
        <Stat label="待收金额" to={month === moscowBusinessMonth() ? '/sales?payment=pending_collection' : undefined} value={moneyStat(stats?.pending_collection_cny)}
          note={stats?.pending_collection_order_count != null ? `${stats.pending_collection_order_count} 笔已确认未收清订单` : stats ? '历史订单日期不完整' : undefined} />
        <Stat label="综合卢布汇率" value={stats?.rub_exchange_rate?.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '') ?? '—'} note="RUB / CNY · 统计日卢布余额 ÷ 人民币账面成本" />
      </section>
      {!day1Completed ? <Day1Card status={data.day1_status} /> : <>
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.65fr)_minmax(350px,1fr)]">
          <AccountingActionCenter accounts={withBalances} actions={actions.data} businessDate={moscowBusinessDate()}
            actionsLoading={actions.isLoading} actionsError={actions.isError ? apiErrorMessage(actions.error, '账务动作列表加载失败') : undefined}
            onChanged={refresh} initialAction={initialAction} onOpenDividendDetails={() => openLedger('dividend')} onOpenReconciliation={() => setReconciliationOpen(true)} />
          <AccountingPanel
            beforeReconciliation={<>
              <DividendSummaryCard onOpenDetails={() => openLedger('dividend')} />
              <LoanRegisterCard accounts={withBalances} open={loansOpen} onOpen={() => setLoansOpen(true)}
                onClose={() => setLoansOpen(false)} onChanged={refresh} />
            </>}
            accounts={accounts.data} summary={summary.data}
            reconciliations={pending.data?.reconciliations}
            pendingPage={pendingPage} nextPage={pending.data?.next_page} onPageChange={setPendingPage}
            onShowHistory={() => openLedger('reconciliation')}
            accountsError={accounts.isError ? apiErrorMessage(accounts.error, '资金账户数据加载失败') : undefined}
            summaryError={summary.isError ? apiErrorMessage(summary.error, '库存与账务摘要加载失败') : undefined}
            reconciliationError={pending.isError ? apiErrorMessage(pending.error, '账户对账加载失败') : undefined}
            month={month} onChanged={() => { setPendingPage(1); refresh(); }} showStats={false} showProfit={false}
            reconciliationOpen={reconciliationOpen} onReconciliationOpenChange={setReconciliationOpen} />
        </div>
        <FinanceHistory kind={ledger} onSelect={setLedger} month={month} onMonth={setMonth} accounts={withBalances} onChanged={refresh} />
      </>}
    </>}
  </div>;
}

function accountingActionForGuide(guideTourId?: string): AccountingActionKind {
  if (guideTourId?.includes('purchase')) return 'purchase';
  if (guideTourId?.includes('expense')) return 'expense';
  if (guideTourId?.includes('dividend')) return 'dividend';
  if (guideTourId?.includes('exchange')) return 'exchange';
  return 'expense';
}

function moneyStat(value: string | null | undefined): string { return dashboardStatDisplay(value == null ? null : formatCny(value)); }
function Stat({ label, value, tone, note, to }: { label: string; value: string; tone?: string; note?: string; to?: string }) {
  const content = <><span>{label}{to && <ArrowUpRight size={13} className="ml-1 inline" />}</span><strong className={tone}>{value}</strong></>;
  return <div className="finance-stat">
    {to ? <Link to={to}>{content}</Link> : <div>{content}</div>}
    {note && <details name="finance-stat-description" className="finance-info" onBlur={e => { e.currentTarget.open = false; }} onKeyDown={e => { if (e.key === 'Escape') e.currentTarget.open = false; }}><summary aria-label={label + '说明'}><Info size={14} /></summary><p>{note}</p></details>}
  </div>;
}
function Day1Card({ status }: { status: string }) {
  const action = dashboardDay1Action(status);
  if (!action) return null;
  return <section className="rounded-md border border-gold/40 bg-[#FFFAF3] p-6 shadow-sm"><p className="text-[11px] font-bold uppercase tracking-wider text-accent">Day 1</p><h2 className="mt-2 font-display text-xl font-semibold">先完成一次性初始化</h2><p className="mt-2 max-w-xl text-sm text-muted">初始化完成后，资金、库存成本和利润才会显示为真实数据。</p><a href="/accounting/day1" className="mt-4 inline-flex rounded bg-accent px-4 py-2 text-sm font-semibold text-white">{action === 'continue' ? '继续初始化' : '开始初始化'}</a></section>;
}
