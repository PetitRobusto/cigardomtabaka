// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import type { MonthlyBusinessReport } from '../../types';
import MonthlyBusinessReportPanel from './MonthlyBusinessReportPanel';

afterEach(cleanup);

const comparison = {
  current_cny: '100.00', previous_cny: '0.00', delta_cny: '100.00',
  change_rate: null, status: 'new' as const,
};

const report: MonthlyBusinessReport = {
  posting_groups: {
    expenses: [{ label: '销售与营销 · 客户礼品', total_cny: '10.00', entries: [
      { posting_id: 1, transaction_id: 11, business_date: '2026-08-15', note: '合作方礼物', amount_cny: '12.00' },
      { posting_id: 2, transaction_id: 12, business_date: '2026-08-20', note: '退还差额', amount_cny: '-2.00' },
    ] }],
    other_income: [],
  },
  dividends: { allocated_cny: '30.00', settled_cny: '40.00', income_offset_cny: '5.00', outstanding_cny: '15.00' },
  period: { month: '2026-08', period_start: '2026-08-01', period_end: '2026-08-31', is_current_month: false, business_date_cutoff: '2026-08-31' },
  sales: { fulfilled_sales_revenue_cny: '190.00', return_reduction_cny: '0.00', net_sales_revenue_cny: '190.00', fulfillment_order_count: 2, return_order_count: 0 },
  profit: {
    sales_revenue_cny: '190.00', product_cost_cny: '70.00', human_cost_cny: '20.00',
    sales_profit_cny: '100.00', sales_profit_rate: '0.5263', operating_expenses_cny: '10.00',
    operating_expense_breakdown: { salary_cny: '0.00', rent_cny: '0.00', transport_cny: '0.00', professional_services_cny: '0.00', financial_cny: '0.00', other_cny: '10.00' },
    core_operating_profit_cny: '90.00', inventory_adjustment_cny: '0.00', reconciliation_adjustment_cny: '0.00', net_operating_profit_cny: '90.00',
  },
  cash: { sales_receipts_cny: '150.00', refunds_cny: '10.00', net_receipts_cny: '140.00', accounts_receivable_cny: '40.00', customer_prepayments_cny: '20.00' },
  inventory: {
    opening_cost_cny: '200.00', received_cost_cny: '50.00', product_cost_consumed_cny: '70.00', adjustment_net_cny: '0.00', closing_cost_cny: '180.00', average_cost_cny: '190.00', monthly_turnover_rate: '0.3684',
    warnings: { status: 'unavailable', reason: '历史商品级月末库存成本尚无独立业务日期快照', items: [] },
  },
  customers: { fulfilled_customer_count: 1, new_customer_count: 1, repeat_customer_count: 1, new_customer_rate: '1.0000', repeat_customer_rate: '1.0000', fulfilled_order_count: 2, average_order_revenue_cny: '95.00', identified_customer_revenue_cny: '190.00', guest_orders_excluded: true },
  rankings: {
    default_sort: 'sales_profit_cny', allocation_rule: '测试分摊规则', unallocated_human_cost_cny: '0.00',
    brands: [{ key: 'Cohiba', name: '高希霸', net_sales_revenue_cny: '190.00', quantity: 2, product_cost_cny: '70.00', human_cost_cny: '20.00', sales_profit_cny: '100.00', sales_profit_rate: '0.5263' }],
    products: [{ key: 1, name: '高希霸 罗布图', net_sales_revenue_cny: '190.00', quantity: 2, product_cost_cny: '70.00', human_cost_cny: '20.00', sales_profit_cny: '100.00', sales_profit_rate: '0.5263' }],
    customers: [{ key: 1, name: '王先生', net_sales_revenue_cny: '190.00', quantity: 2, product_cost_cny: '70.00', human_cost_cny: '20.00', sales_profit_cny: '100.00', sales_profit_rate: '0.5263' }],
  },
  metrics: { sales_revenue_cny: '190.00', sales_profit_cny: '100.00', core_operating_profit_cny: '90.00', net_operating_profit_cny: '90.00' },
  comparison: {
    mode: 'full_previous_month', previous_period_start: '2026-07-01', previous_period_end: '2026-07-31',
    metrics: { sales_revenue_cny: comparison, sales_profit_cny: comparison, core_operating_profit_cny: comparison, net_operating_profit_cny: comparison },
  },
  conclusions: [{ code: 'sales_margin', status: 'available', metric_keys: ['profit.sales_profit_cny'], text: '本月销售利润 ¥100.00，利润率 52.6%。' }],
};

function renderReport(value: MonthlyBusinessReport = report) {
  return render(<MemoryRouter><MonthlyBusinessReportPanel report={value} month="2026-08" /></MemoryRouter>);
}

describe('经营月报', () => {
  it('首屏从销售利润核对到经营净利润，跨月冲正保留负号', () => {
    renderReport({ ...report, profit: { ...report.profit, other_income_cny: '-500.00',
      inventory_adjustment_cny: '-2.00', net_operating_profit_cny: '-412.00' } });
    const section = screen.getByRole('heading', { name: '利润核算' }).closest('section')!;
    for (const amount of ['¥100.00', '-¥10.00', '-¥500.00', '-¥2.00', '-¥412.00']) {
      expect(within(section).getByText(amount)).toBeTruthy();
    }
    const next = screen.getByRole('heading', { name: '成本结构' });
    expect(section.compareDocumentPosition(next) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(section).queryByText('本月已领')).toBeNull();
  });

  it('按费用分类打开礼品，显示业务日期、原始备注、退回净额', () => {
    renderReport();
    const cost = screen.getByRole('heading', { name: '成本结构' }).closest('section')!;
    fireEvent.click(within(cost).getByText('经营费用明细'));
    const gift = within(cost).getByText('销售与营销 · 客户礼品');
    fireEvent.click(gift);
    expect(gift.closest('details')?.open).toBe(true);
    for (const label of ['2026-08-15', '合作方礼物', '退还差额', '-¥2.00']) {
      expect(within(cost).getByText(label)).toBeTruthy();
    }
    expect(screen.getByRole('link', { name: /查看完整经营贡献排行/ }).getAttribute('href'))
      .toBe('/accounting/reports/contributions?month=2026-08');
  });

  it('收入净额为零仍可查原凭证及冲正，两者均按业务日显示', () => {
    const entries = [
      { posting_id: 3, transaction_id: 13, business_date: '2026-08-21', note: '经销商收购旧平板', amount_cny: '15.00' },
      { posting_id: 4, transaction_id: 14, business_date: '2026-08-24', note: '撤销误收', amount_cny: '-15.00' },
    ];
    renderReport({ ...report, posting_groups: { ...report.posting_groups,
      other_income: [{ label: '其他收益', total_cny: '0.00', entries }] } });
    const income = screen.getByRole('heading', { name: '其他收入' }).closest('section')!;
    fireEvent.click(within(income).getByText('收入明细'));
    fireEvent.click(within(income).getByText('其他收益'));
    expect(within(income).getByText('经销商收购旧平板')).toBeTruthy();
    expect(within(income).getByText('-¥15.00')).toBeTruthy();
  });

  it('分红独立展示分配、含抵扣的领取和截止日余额', () => {
    renderReport();
    const dividends = screen.getByRole('heading', { name: '合伙人分红' }).closest('section')!;
    for (const amount of ['¥30.00', '¥40.00', '¥15.00']) {
      expect(within(dividends).getByText(amount)).toBeTruthy();
    }
    expect(within(dividends).getByText(/代收抵扣 ¥5.00/)).toBeTruthy();
  });

  it('经营费用退回大于支出时，成本为负，利润影响为正', () => {
    renderReport({ ...report, profit: { ...report.profit, operating_expenses_cny: '-5.00',
      net_operating_profit_cny: '105.00' } });
    const profit = screen.getByRole('heading', { name: '利润核算' }).closest('section')!;
    expect(within(profit).getByText('+¥5.00')).toBeTruthy();
    const cost = screen.getByRole('heading', { name: '成本结构' }).closest('section')!;
    expect(within(cost).getAllByText('-¥5.00').length).toBeGreaterThan(0);
    expect(within(cost).queryByRole('img')).toBeNull();
  });

  it('客户结构同时展示订单、客单价、复购覆盖与客户贡献', () => {
    renderReport();

    expect(screen.getByText('履约订单')).toBeTruthy();
    expect(screen.getByText('平均订单金额')).toBeTruthy();
    expect(screen.getByText('¥95.00')).toBeTruthy();
    expect(screen.getByText('覆盖履约客户 100.0%')).toBeTruthy();
    expect(screen.getByText('已识别客户销售额')).toBeTruthy();
    expect(screen.getByText('客户贡献前三名')).toBeTruthy();
    expect(screen.getAllByText('王先生').length).toBeGreaterThan(0);
  });

  it('零成本不会显示负零', () => {
    renderReport({ ...report, profit: { ...report.profit, human_cost_cny: '-0.00' } });
    expect(screen.queryByText('-¥0.00')).toBeNull();
  });

});
