// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AccountingDashboardPage from './AccountingDashboardPage';
import { moscowBusinessMonth } from '../utils/businessDate';

const api = vi.hoisted(() => ({
  fetchAccountingActivity: vi.fn().mockResolvedValue({ transactions: [], next_page: null }),
  fetchDashboardMonthStats: vi.fn(), fetchAccountingDashboard: vi.fn(), fetchAccountingAccounts: vi.fn(), fetchAccountingActions: vi.fn(),
  fetchAccountingSummary: vi.fn(), fetchMonthlyProfit: vi.fn(), fetchMonthlyBusinessReport: vi.fn(), fetchReconciliations: vi.fn(),
  fetchOtherIncomes: vi.fn(), fetchAccountingExpenses: vi.fn(), fetchAccountingExchangeTransactions: vi.fn(), recordExpense: vi.fn(),
  exchangeToRub: vi.fn(), reverseExpense: vi.fn(), refundExpense: vi.fn(), fetchAccountingExpense: vi.fn(), reverseExchange: vi.fn(), setMeta: vi.fn(),
  apiErrorMessage: (error: Error) => error.message,
  parseAccountingApiError: (error: Error) => ({ code: 'unknown', message: error.message }),
}));
vi.mock('../api', () => api);
vi.mock('../hooks/usePageMeta', () => ({ usePageMeta: () => ({ setMeta: api.setMeta }) }));
vi.mock('../components/sales/AccountingPanel', () => ({ default: () => null }));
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
  it('默认费用；成功更新相关查询不重置月份和输入；同页换汇引导仍能打开', async () => {
    vi.clearAllMocks();
    vi.stubGlobal('localStorage', { getItem: () => null });
    const accounts = [{ id: 1, name: '公司人民币', currency: 'CNY', custodian_id: null, is_active: true }];
    api.fetchAccountingDashboard.mockResolvedValue({ day1_status: 'completed', requires_day1: false, accounts,
      stats: { total_funds_cny: '100.00', net_assets_cny: '65.00', operating_assets_cny: '70.00', customer_prepayments_cny: '30.00', dividend_payable_cny: '5.00', rub_exchange_rate: '13.0000', inventory_book_cost_cny: '0.00', month_net_profit_cny: '-25.00', accounts_receivable_cny: '0.00', pending_collection_cny: '45.00', pending_collection_order_count: 2 } });
    const currentStats = { operating_assets_cny: '70.00', inventory_book_cost_cny: '20.00', cny_funds_total: '50.00',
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
    api.fetchReconciliations.mockResolvedValue([]);
    api.fetchAccountingExpenses.mockResolvedValue({ expenses: [] });
    api.fetchOtherIncomes.mockResolvedValue({ incomes: [], reversals: [], summary: { received_cny: '0.00', reversed_cny: '0.00', net_cny: '0.00' } });
    api.fetchAccountingExchangeTransactions.mockResolvedValue([]);
    api.recordExpense.mockResolvedValue({ id: 3 });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 300000 } } });
    client.setQueryData(['dividend-rounds', 2], { old: true });
    const purchaseRelatedKeys = [['other-incomes', '2026-08', 1], ['sales-orders', 'confirmed'], ['sales-customer', 1], ['inventory'], ['inventory-purchases'], ['inventory-purchase', 9], ['preorder-source', 9]];
    for (const key of purchaseRelatedKeys) client.setQueryData(key, { old: true });
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/accounting']}><GuideNavigation /><AccountingDashboardPage /></MemoryRouter></QueryClientProvider>);
    await screen.findByRole('heading', { name: '记录经营费用' });
    expect(screen.getByText('待收金额')).toBeTruthy();
    const operatingAssetsCard = screen.getByText('经营资产').parentElement as HTMLElement;
    expect(await within(operatingAssetsCard).findByText('¥70.00')).toBeTruthy();
    expect(within(operatingAssetsCard).getByText('资金账面成本 + 库存 + 在途采购 + 应收款 − 客户预收款；分红实际支付后扣减')).toBeTruthy();
    expect(screen.queryByText('总资产')).toBeNull();
    expect(screen.getByText('¥45.00')).toBeTruthy();
    expect(screen.getByText('2 笔已确认未收清订单')).toBeTruthy();
    const rubCard = screen.getByText('综合卢布汇率').parentElement as HTMLElement;
    expect(within(rubCard).getByText('13')).toBeTruthy();
    expect(within(rubCard).getByText('RUB / CNY · 截至统计日的卢布余额 ÷ 人民币账面成本')).toBeTruthy();
    const profitCard = screen.getByText('月度经营净利润').parentElement as HTMLElement;
    expect(within(profitCard).getByText('-¥25.00')).toBeTruthy();
    expect(within(profitCard).getByText(`${moscowBusinessMonth()} · 含其他收入、库存及对账调整`)).toBeTruthy();
    expect(screen.queryByText('待收订单')).toBeNull();
    expect(screen.getByRole('link', { name: '月度经营报告' }).getAttribute('href')).toBe(`/accounting/reports/monthly?month=${moscowBusinessMonth()}`);
    expect(screen.getByRole('button', { name: '费用与其他收入', pressed: true })).toBeTruthy();
    const month = screen.getByLabelText('统计与明细月份') as HTMLSelectElement;
    const chosenMonth = month.options[1].value;
    fireEvent.change(month, { target: { value: chosenMonth } });
    expect(screen.getByText(`分红明细月份 ${chosenMonth}`)).toBeTruthy();
    expect(within(profitCard).queryByText('-¥25.00')).toBeNull();
    expect(await within(profitCard).findByText('¥44.00')).toBeTruthy();
    const cards = within(screen.getByRole('region', { name: '月份统计' }));
    for (const value of ['¥110.00', '¥11.00', '¥22.00', '12.5', '¥33.00', '1 笔已确认未收清订单']) {
      expect(cards.getByText(value)).toBeTruthy();
    }
    expect(screen.getByRole('link', { name: '月度经营报告' }).getAttribute('href')).toContain(`?month=${chosenMonth}`);
    fireEvent.change(screen.getByLabelText('金额（CNY）'), { target: { value: '10.00' } });
    fireEvent.change(screen.getByLabelText('备注'), { target: { value: '保留输入' } });
    fireEvent.click(within(document.querySelector('[data-guide="accounting-actions-expense"]') as HTMLElement).getByRole('button', { name: '记录费用' }));
    expect(api.recordExpense).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '确认费用并入账' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(api.fetchAccountingDashboard.mock.calls.length).toBeGreaterThan(1));
    expect((screen.getByLabelText('统计与明细月份') as HTMLSelectElement).value).toBe(chosenMonth);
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
