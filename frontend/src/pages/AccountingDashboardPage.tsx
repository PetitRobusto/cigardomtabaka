import { useEffect, useState } from 'react';
import { ChartPie, RefreshCw } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation } from 'react-router-dom';
import { apiErrorMessage, fetchOtherIncomes, fetchAccountingAccounts, fetchAccountingActions, fetchAccountingDashboard, fetchAccountingExchangeTransactions, fetchAccountingExpenses, fetchAccountingSummary, fetchReconciliations, reverseExchange, reverseExpense, refundExpense, fetchAccountingExpense } from '../api';
import { usePageMeta } from '../hooks/usePageMeta';
import AccountingPanel from '../components/sales/AccountingPanel';
import AccountingActionCenter, { type AccountingActionKind } from '../components/accounting/AccountingActionCenter';
import ExpenseDetails from '../components/accounting/ExpenseDetails';
import OtherIncomeDetails from '../components/accounting/OtherIncomeDetails';
import ExchangeDetails from '../components/accounting/ExchangeDetails';
import DividendSummaryCard from '../components/accounting/DividendSummaryCard';
import DividendDetails from '../components/accounting/DividendDetails';
import LoanRegisterCard from '../components/accounting/LoanRegister';
import AccountingActivity from '../components/accounting/AccountingActivity';
import { formatCny, formatSignedCny } from '../components/sales/salesState';
import { dashboardDay1Action, dashboardRegionStates, dashboardStatDisplay } from './businessRoutes';
import { moscowBusinessDate, moscowBusinessMonth, recentMoscowBusinessMonths } from '../utils/businessDate';
import { DelayedAppSkeleton } from '../components/layout/AppSkeleton';

export default function AccountingDashboardPage() {
  const { setMeta } = usePageMeta();
  const queryClient = useQueryClient();
  const location = useLocation();
  const [month, setMonth] = useState(moscowBusinessMonth());
  const [expensePage, setExpensePage] = useState(1);
  const [incomePage, setIncomePage] = useState(1);
  const [reconciliationOpen, setReconciliationOpen] = useState(false);
  const [loansOpen, setLoansOpen] = useState(false);
  const monthOptions = recentMoscowBusinessMonths();
  const guideTourId = (location.state as { guideTourId?: string } | null)?.guideTourId;
  const initialAction = accountingActionForGuide(guideTourId);
  useEffect(() => { setMeta({ title: '账务工作台', breadcrumbs: [{ label: '首页', to: '/' }, { label: '账务工作台' }] }); }, [setMeta]);
  const dashboard = useQuery({ queryKey: ['accounting-dashboard'], queryFn: fetchAccountingDashboard });
  const day1Completed = dashboard.data?.day1_status === 'completed' && !dashboard.data.requires_day1;
  const accounts = useQuery({ queryKey: ['accounting-accounts'], queryFn: fetchAccountingAccounts, enabled: Boolean(dashboard.data && !dashboard.data.requires_day1) });
  const summary = useQuery({ queryKey: ['accounting-summary'], queryFn: () => fetchAccountingSummary(moscowBusinessDate()), enabled: Boolean(dashboard.data && !dashboard.data.requires_day1) });
  const reconciliations = useQuery({ queryKey: ['reconciliations'], queryFn: fetchReconciliations, enabled: Boolean(dashboard.data && !dashboard.data.requires_day1) });
  // 动作列表单独查询，局部失败时不清空 dashboard 的统计快照。
  const actions = useQuery({ queryKey: ['accounting-actions'], queryFn: fetchAccountingActions, enabled: day1Completed });
  const expenses = useQuery({ queryKey: ['accounting-expenses', month, expensePage], queryFn: () => fetchAccountingExpenses(month, expensePage), enabled: day1Completed });
  const incomes = useQuery({ queryKey: ['other-incomes', month, incomePage], queryFn: () => fetchOtherIncomes(month, incomePage), enabled: day1Completed });
  const exchangeTransactions = useQuery({ queryKey: ['accounting-exchange-transactions', month], queryFn: () => fetchAccountingExchangeTransactions(month), enabled: day1Completed });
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
  if (dashboard.isLoading) return <DelayedAppSkeleton path="/accounting" label="加载账务工作台…" />;
  const data = dashboard.data;
  const monthNetProfit = data?.stats.month_net_profit_cny;
  const rubRate = data?.stats.rub_exchange_rate?.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '') ?? '—';
  const profitMonth = data?.monthly_profit?.period_start.slice(0, 7) ?? moscowBusinessMonth();
  const regionStates = dashboardRegionStates({
    accounts: { isError: accounts.isError, hasData: Boolean(accounts.data) },
    summary: { isError: summary.isError, hasData: Boolean(summary.data) },
    reconciliation: { isError: reconciliations.isError, hasData: Boolean(reconciliations.data) },
  });
  return <div className="w-full">
    <header className="mb-6 flex flex-col justify-between gap-4 sm:flex-row sm:items-end"><div><p className="text-[11px] font-bold uppercase tracking-[.12em] text-accent">账务操作</p><h1 className="mt-1 font-display text-3xl font-semibold tracking-tight sm:text-4xl">账务工作台</h1><p className="mt-2 text-sm text-muted">记录费用、其他收入、换汇、采购付款和对账。</p></div><div className="flex flex-wrap gap-2"><Link to="/accounting/reports/monthly" className="inline-flex items-center gap-1.5 rounded border border-gold/50 bg-[#FFFAF3] px-3 py-2 text-sm font-semibold text-accent hover:border-gold"><ChartPie className="h-4 w-4" />月度经营报告</Link><label className="text-xs font-semibold text-muted"><span className="sr-only">明细月份</span><select aria-label="明细月份" value={month} onChange={event => { setMonth(event.target.value); setExpensePage(1); setIncomePage(1); }} className="rounded border border-border bg-white px-3 py-2 text-sm font-normal text-fg hover:border-gold">{monthOptions.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label><button type="button" onClick={refresh} className="inline-flex items-center gap-1 rounded border border-border bg-white px-3 py-2 text-sm hover:border-gold"><RefreshCw className="h-4 w-4" />刷新</button></div></header>
    {dashboard.error && <div className="mb-5 rounded border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{apiErrorMessage(dashboard.error, '账务数据加载失败')}</div>}
    {data && <>
      <section className="mb-7 grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6"><Stat label="经营资产" value={moneyStat(data.stats.operating_assets_cny)} note="资金账面成本 + 库存 + 在途采购 + 应收款 − 客户预收款；分红实际支付后扣减" /><Stat label="库存成本" value={moneyStat(data.stats.inventory_book_cost_cny)} /><Stat label="人民币资金" value={moneyStat(data.stats.cny_funds_total)} /><Stat label="综合卢布汇率" value={rubRate} note="RUB / CNY · 当前卢布余额 ÷ 人民币账面成本" /><Stat label="待收金额" value={moneyStat(data.stats.pending_collection_cny)} note={`${data.stats.pending_collection_order_count ?? 0} 笔已确认未收款订单`} /><Stat label="本月经营净利润" value={monthNetProfit == null ? '—' : formatSignedCny(monthNetProfit)} tone={monthNetProfit == null ? '' : Number(monthNetProfit) < 0 ? 'text-accent' : 'text-success'} note={`当前业务月 ${profitMonth} · 含其他收入、库存及对账调整`} /></section>
      {!day1Completed ? <Day1Card status={data.day1_status} /> : <>
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1.35fr)_minmax(320px,0.65fr)] lg:items-start">
          <AccountingActionCenter accounts={accounts.data || data.accounts || []} summaryAccounts={data.accounts} actions={actions.data} businessDate={moscowBusinessDate()} actionsLoading={actions.isLoading} actionsError={actions.isError ? apiErrorMessage(actions.error, '账务动作列表加载失败') : undefined} onChanged={refresh} initialAction={initialAction} onOpenLoans={() => setLoansOpen(true)} onOpenReconciliation={() => setReconciliationOpen(true)} />
        <AccountingPanel
      beforeReconciliation={<><DividendSummaryCard /><LoanRegisterCard accounts={accounts.data || data.accounts || []} open={loansOpen} onOpen={() => setLoansOpen(true)} onClose={() => setLoansOpen(false)} onChanged={refresh} /></>}
      accounts={regionStates.accounts === 'ready' ? accounts.data : undefined}
      summary={regionStates.summary === 'ready' ? summary.data : undefined}
      reconciliations={regionStates.reconciliation === 'ready' ? reconciliations.data : undefined}
      accountsError={regionStates.accounts === 'error' ? apiErrorMessage(accounts.error, '资金账户数据加载失败') : undefined}
      summaryError={regionStates.summary === 'error' ? apiErrorMessage(summary.error, '库存与账务摘要加载失败') : undefined}
      reconciliationError={regionStates.reconciliation === 'error' ? apiErrorMessage(reconciliations.error, '账户对账加载失败') : undefined}
      month={month} onChanged={refresh} showStats={false} showProfit={false}
      reconciliationOpen={reconciliationOpen}
            onReconciliationOpenChange={setReconciliationOpen} />
        </div>
        <AccountingActivity key={'activity-' + month} month={month} accounts={accounts.data || data.accounts || []} />
        <ExpenseDetails month={month} expenses={expenses.data?.expenses} loanInterest={expenses.data?.loan_interest}
          refunds={expenses.data?.refunds} summary={expenses.data?.summary}
          accounts={accounts.data || data.accounts || []} page={expensePage} nextPage={expenses.data?.next_page}
          onPageChange={setExpensePage} onLoadExpense={fetchAccountingExpense}
          onRefund={async (expense, payload) => { const updated = await refundExpense(expense.id, payload); refresh(); return updated; }} loading={expenses.isLoading} error={expenses.isError ? apiErrorMessage(expenses.error, '费用明细加载失败') : undefined} onReverse={async (expense, reason) => { await reverseExpense(expense.id, { business_date: moscowBusinessDate(), note: reason }); refresh(); }} />
        <OtherIncomeDetails month={month} data={incomes.data} loading={incomes.isLoading} error={incomes.isError ? apiErrorMessage(incomes.error, '收入明细加载失败') : undefined} page={incomePage} onPageChange={setIncomePage} onChanged={refresh} />
        <ExchangeDetails month={month} transactions={exchangeTransactions.data} accounts={accounts.data || data.accounts || []} loading={exchangeTransactions.isLoading} error={exchangeTransactions.isError ? apiErrorMessage(exchangeTransactions.error, '换汇明细加载失败') : undefined} onReverse={async (exchange, businessDate, reason) => { await reverseExchange(exchange.id, { business_date: businessDate, note: reason }); refresh(); }} />
        <DividendDetails key={month} month={month} accounts={accounts.data || data.accounts || []} businessDate={moscowBusinessDate()} onChanged={refresh} />
        </>}</>}
  </div>;
}

function accountingActionForGuide(guideTourId?: string): AccountingActionKind {
  if (guideTourId?.includes('purchase')) return 'purchase';
  if (guideTourId?.includes('expense')) return 'expense';
  if (guideTourId?.includes('dividend')) return 'dividend';
  if (guideTourId?.includes('exchange')) return 'exchange';
  return 'expense';
}

function moneyStat(value: string | null): string { return dashboardStatDisplay(value == null ? null : formatCny(value)); }
function Stat({ label, value, tone = '', note }: { label: string; value: string; tone?: string; note?: string }) { return <div className="rounded-md border border-border bg-white p-4 shadow-sm"><p className="text-[11px] uppercase tracking-wider text-muted">{label}</p><p className={`mt-2 font-mono text-2xl font-semibold ${tone}`}>{value}</p>{note && <p className="mt-1 text-[10px] text-muted">{note}</p>}</div>; }
function Day1Card({ status }: { status: string }) {
  const action = dashboardDay1Action(status);
  if (!action) return null;
  return <section className="rounded-md border border-gold/40 bg-[#FFFAF3] p-6 shadow-sm"><p className="text-[11px] font-bold uppercase tracking-wider text-accent">Day 1</p><h2 className="mt-2 font-display text-xl font-semibold">先完成一次性初始化</h2><p className="mt-2 max-w-xl text-sm text-muted">初始化完成后，资金、库存成本和利润才会显示为真实数据。</p><a href="/accounting/day1" className="mt-4 inline-flex rounded bg-accent px-4 py-2 text-sm font-semibold text-white">{action === 'continue' ? '继续初始化' : '开始初始化'}</a></section>;
}
