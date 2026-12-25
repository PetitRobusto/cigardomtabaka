// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AccountingDashboardPage from './AccountingDashboardPage';
import OperatingAssetsCard from '../components/accounting/OperatingAssetsCard';
import { moscowBusinessMonth } from '../utils/businessDate';

const api = vi.hoisted(() => ({
  fetchLoanRegister: vi.fn(), fetchAccountingActivity: vi.fn(),
  fetchDashboardMonthStats: vi.fn(), fetchAccountingDashboard: vi.fn(), fetchAccountingAccounts: vi.fn(), fetchAccountingActions: vi.fn(),
  fetchAccountingSummary: vi.fn(), fetchMonthlyProfit: vi.fn(), fetchMonthlyBusinessReport: vi.fn(), fetchReconciliations: vi.fn(),
  fetchOtherIncomes: vi.fn(), fetchAccountingExpenses: vi.fn(), fetchAccountingExchangeTransactions: vi.fn(), recordExpense: vi.fn(),
  exchangeToRub: vi.fn(), reverseExpense: vi.fn(), refundExpense: vi.fn(), fetchAccountingExpense: vi.fn(), reverseExchange: vi.fn(), setMeta: vi.fn(),
  apiErrorMessage: (error: Error) => error.message,
  parseAccountingApiError: (error: Error) => ({ code: 'unknown', message: error.message }),
}));
vi.mock('../api', () => api);
vi.mock('../hooks/usePageMeta', () => ({ usePageMeta: () => ({ setMeta: api.setMeta }) }));
vi.mock('../components/sales/AccountingPanel', () => ({
  default: ({ beforeReconciliation }: { beforeReconciliation: React.ReactNode }) => beforeReconciliation,
}));
vi.mock('../components/accounting/MonthlyBusinessReportPanel', () => ({ default: () => null }));
vi.mock('../components/accounting/OtherIncomeDetails', () => ({ default: () => null }));
vi.mock('../components/accounting/ExpenseDetails', () => ({ default: () => null }));
vi.mock('../components/accounting/ExchangeDetails', () => ({ default: () => null }));
vi.mock('../components/accounting/DividendSummaryCard', () => ({ default: () => <p>全部分红总览</p> }));
vi.mock('../components/accounting/DividendDetails', () => ({ default: ({ month }: { month: string }) => <p>分红明细月份 {month}</p> }));
vi.mock('../components/accounting/PurchaseAction', () => ({ default: () => null }));
vi.mock('../components/accounting/DividendRoundsAction', () => ({ default: () => <p>新分红轮次</p> }));
afterEach(cleanup);

function GuideNavigation() {
  const navigate = useNavigate();
  return <button onClick={() => navigate('/accounting', { state: { guideTourId: 'accounting-actions-exchange' } })}>启动换汇引导</button>;
}

describe('财务默认动作及刷新', () => {

  it('配件比例按员工记忆，月份无法估值时明确显示全额，恢复后沿用原选择', () => {
    const stats = { operating_assets_cny: '70.00',
      accessory_valuation: { cost_cny: '10.00', excluded_cny: '60.00', at_30_percent_cny: '63.00' } };
    const view = render(<OperatingAssetsCard key="a" username="a" stats={stats} />);
    fireEvent.click(screen.getByRole('button', { name: '经营资产显示设置' }));
    fireEvent.click(screen.getByRole('button', { name: /按成本的 30% 计入/ }));
    view.rerender(<OperatingAssetsCard key="b" username="b" stats={stats} />);
    expect(screen.getByText('¥70.00')).toBeTruthy();
    view.rerender(<OperatingAssetsCard key="a" username="a" stats={{ ...stats, accessory_valuation: null }} />);
    expect(screen.getByText('配件估值不可用，显示全额')).toBeTruthy();
    expect(screen.getByText('¥70.00')).toBeTruthy();
    view.rerender(<OperatingAssetsCard key="a" username="a" stats={stats} />);
    expect(screen.getByText('¥63.00')).toBeTruthy();
    localStorage.removeItem('accounting.accessoryRate.a');
  });

  it('默认费用；成功更新相关查询不重置月份和输入；同页换汇引导仍能打开', async () => {
    vi.clearAllMocks();
    const accounts = [{ id: 1, name: '公司人民币', currency: 'CNY', custodian_id: null, is_active: true }];
    api.fetchAccountingDashboard.mockResolvedValue({ day1_status: 'completed', requires_day1: false, accounts,
      stats: { total_funds_cny: '100.00', net_assets_cny: '65.00', operating_assets_cny: '70.00', customer_prepayments_cny: '30.00', dividend_payable_cny: '5.00', rub_exchange_rate: '13.0000', inventory_book_cost_cny: '0.00', month_net_profit_cny: '-25.00', accounts_receivable_cny: '0.00', pending_collection_cny: '45.00', pending_collection_order_count: 2 } });
    api.fetchLoanRegister.mockResolvedValue({ loans: [], receipts: [], handlers: [], initialized: false });
    api.fetchAccountingActivity.mockResolvedValue({ transactions: [], next_page: null });
    const currentStats = { operating_assets_cny: '70.00', inventory_book_cost_cny: '20.00', cny_funds_total: '50.00',
      accessory_valuation: { cost_cny: '10.00', excluded_cny: '60.00', at_30_percent_cny: '63.00' },
      pending_collection_cny: '45.00', pending_collection_order_count: 2, rub_exchange_rate: '13.0000', month_net_profit_cny: '-25.00' };
    const previousStats = { operating_assets_cny: '110.00', inventory_book_cost_cny: '11.00', cny_funds_total: '22.00',
      pending_collection_cny: '33.00', pending_collection_order_count: 1, rub_exchange_rate: '12.5000', month_net_profit_cny: '44.00' };
    api.fetchDashboardMonthStats.mockImplementation(async (month: string) => ({
      as_of: month + '-15', stats: month === moscowBusinessMonth() ? currentStats : previousStats,
    }));
    api.fetchAccountingAccounts.mockResolvedValue(accounts);
    api.fetchAccountingActions.mockResolvedValue({ purchases: [], dividends: [] });
    api.fetchAccountingSummary.mockResolvedValue({});
    api.fetchMonthlyProfit.mockResolvedValue({ net_profit_cny: '0.00' });
    api.fetchMonthlyBusinessReport.mockResolvedValue({ profit: { net_operating_profit_cny: '0.00' } });
    api.fetchReconciliations.mockResolvedValue({ reconciliations: [] });
    api.fetchAccountingExpenses.mockResolvedValue({ expenses: [] });
    api.fetchOtherIncomes.mockResolvedValue({ incomes: [], reversals: [], summary: { received_cny: '0.00', reversed_cny: '0.00', net_cny: '0.00' } });
    api.fetchAccountingExchangeTransactions.mockResolvedValue({ transactions: [], next_page: 2 });
    api.recordExpense.mockResolvedValue({ id: 3 });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 300000 } } });
    client.setQueryData(['dividend-rounds', 2], { old: true });
    const purchaseRelatedKeys = [['other-incomes', '2026-08', 1], ['sales-orders', 'confirmed'], ['sales-customer', 1], ['inventory'], ['inventory-purchases'], ['inventory-purchase', 9], ['preorder-source', 9]];
    for (const key of purchaseRelatedKeys) client.setQueryData(key, { old: true });
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/accounting']}><GuideNavigation /><AccountingDashboardPage /></MemoryRouter></QueryClientProvider>);
    await screen.findByRole('heading', { name: '记录经营费用' });
    expect(screen.getByText('待收金额').closest('a')?.getAttribute('href')).toBe('/sales?payment=pending_collection');
    const operatingAssetsCard = screen.getByText('经营资产').closest('.finance-stat') as HTMLElement;
    expect(await within(operatingAssetsCard).findByText('¥70.00')).toBeTruthy();
    const settings = within(operatingAssetsCard).getByRole('button', { name: '经营资产显示设置' });
    fireEvent.click(settings);
    expect(screen.getByRole('button', { name: /全额计入.*70.00/, pressed: true })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /按成本的 30% 计入/ }));
    expect(within(operatingAssetsCard).getByText('¥63.00')).toBeTruthy();
    expect(within(operatingAssetsCard).getByText('配件按 30% 计入')).toBeTruthy();
    expect(screen.getByText('¥20.00')).toBeTruthy();
    fireEvent.click(settings);
    fireEvent.click(screen.getByRole('button', { name: /不计入/ }));
    expect(within(operatingAssetsCard).getByText('¥60.00')).toBeTruthy();
    fireEvent.click(settings);
    fireEvent.click(screen.getByRole('button', { name: /全额计入/ }));
    expect(within(operatingAssetsCard).getByText('¥70.00')).toBeTruthy();
    expect(screen.queryByText('总资产')).toBeNull();
    expect(screen.getByText('¥45.00')).toBeTruthy();
    expect(screen.getByText('2 笔已确认未收清订单')).toBeTruthy();
    const rubCard = screen.getByText('综合卢布汇率').closest('.finance-stat') as HTMLElement;
    expect(within(rubCard).getByText('13')).toBeTruthy();
    expect(within(rubCard).getByText('RUB / CNY · 统计日卢布余额 ÷ 人民币账面成本')).toBeTruthy();
    const profitCard = screen.getByText('月度经营净利润').closest('.finance-stat') as HTMLElement;
    expect(within(profitCard).getByText('-¥25.00')).toBeTruthy();
    expect(within(profitCard).getByText(`${moscowBusinessMonth()} · 含其他收入、库存及对账调整`)).toBeTruthy();
    expect(screen.queryByText('待收订单')).toBeNull();
    expect(screen.getByRole('link', { name: '月度经营报告' }).getAttribute('href')).toBe('/accounting/reports/monthly?month=' + moscowBusinessMonth());
    expect(screen.getByRole('button', { name: '费用', pressed: true })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '借款与欠款' }));
    expect(await screen.findByRole('dialog', { name: '借款与欠款台账' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    const toggle = screen.getByRole('button', { name: '财务明细', expanded: true });
    expect(toggle.closest('section')?.nextElementSibling).toBeNull();
    expect(screen.getByRole('button', { name: '费用支出', pressed: true })).toBeTruthy();
    expect(api.fetchAccountingExpenses).toHaveBeenCalledWith(moscowBusinessMonth(), 1);
    expect(api.fetchAccountingActivity).not.toHaveBeenCalled();
    fireEvent.click(toggle);
    expect(screen.queryByRole('button', { name: '费用支出' })).toBeNull();
    const month = screen.getByLabelText('明细月份') as HTMLSelectElement;
    const chosenMonth = month.options[1].value;
    fireEvent.change(month, { target: { value: chosenMonth } });
    expect(screen.getByText('待收金额').closest('a')).toBeNull();
    expect(screen.getByRole('link', { name: '月度经营报告' }).getAttribute('href')).toBe('/accounting/reports/monthly?month=' + chosenMonth);
    expect(screen.getByText('月度经营净利润').closest('a')?.getAttribute('href')).toBe('/accounting/reports/monthly?month=' + chosenMonth);
    expect(api.fetchAccountingExpenses).not.toHaveBeenCalledWith(chosenMonth, 1);
    fireEvent.click(toggle);
    expect(api.fetchAccountingExpenses).toHaveBeenCalledWith(chosenMonth, 1);
    expect(api.fetchOtherIncomes).not.toHaveBeenCalled();
    expect(api.fetchAccountingExchangeTransactions).not.toHaveBeenCalled();
    const history = within(document.getElementById('ledger-content')!);
    fireEvent.click(history.getByRole('button', { name: '账务流水' }));
    expect(api.fetchAccountingActivity).toHaveBeenCalledWith(chosenMonth, 1);
    fireEvent.click(history.getByRole('button', { name: '换汇' }));
    fireEvent.click(await history.findByRole('button', { name: '下一页' }));
    expect(api.fetchAccountingExchangeTransactions).toHaveBeenCalledWith(chosenMonth, 2);
    fireEvent.click(history.getByRole('button', { name: '分红' }));
    expect(screen.getByText(`分红明细月份 ${chosenMonth}`)).toBeTruthy();
    expect(await within(profitCard).findByText('¥44.00')).toBeTruthy();
    const cards = within(screen.getByRole('region', { name: '月份统计' }));
    for (const value of ['¥110.00', '¥11.00', '¥22.00', '12.5', '¥33.00', '1 笔已确认未收清订单']) {
      expect(cards.getByText(value)).toBeTruthy();
    }

    fireEvent.change(screen.getByLabelText('金额（CNY）'), { target: { value: '10.00' } });
    fireEvent.change(screen.getByLabelText('备注'), { target: { value: '保留输入' } });
    fireEvent.click(within(document.querySelector('[data-guide="accounting-actions-expense"]') as HTMLElement).getByRole('button', { name: '记录费用' }));
    expect(api.recordExpense).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '确认费用并入账' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(api.fetchAccountingDashboard.mock.calls.length).toBeGreaterThan(1));
    expect((screen.getByLabelText('明细月份') as HTMLSelectElement).value).toBe(chosenMonth);
    expect(screen.getByDisplayValue('保留输入')).toBeTruthy();
    expect(screen.getByDisplayValue('10.00')).toBeTruthy();
    expect(client.getQueryState(['dividend-rounds', 2])?.isInvalidated).toBe(true);
    for (const key of purchaseRelatedKeys) expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '启动换汇引导' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '换汇', pressed: true })).toBeTruthy());
    expect(document.querySelector('[data-guide="accounting-actions-exchange"]')).toBeTruthy();
    api.fetchDashboardMonthStats.mockResolvedValueOnce({ as_of: chosenMonth + '-15',
      stats: { ...previousStats, operating_assets_cny: null, rub_exchange_rate: null } });
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));
    await within(rubCard).findByText('—');
    expect(within(operatingAssetsCard).getByText('—')).toBeTruthy();
    const unavailableMonth = month.options[2].value;
    api.fetchDashboardMonthStats.mockRejectedValueOnce(new Error('统计暂时不可用'));
    fireEvent.change(month, { target: { value: unavailableMonth } });
    await screen.findByText('统计暂时不可用');
    expect(within(profitCard).getByText('—')).toBeTruthy();
    expect(screen.getByRole('button', { name: '换汇', pressed: true })).toBeTruthy();
    fireEvent.change(month, { target: { value: moscowBusinessMonth() } });
    await within(profitCard).findByText('-¥25.00');
  });
});
