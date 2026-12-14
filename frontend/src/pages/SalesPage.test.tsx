// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { SalesOrder } from '../types';
import SalesPage from './SalesPage';
import { shanghaiBusinessDate } from '../utils/businessDate';

const mocks = vi.hoisted(() => ({ fetchSalesOrderList: vi.fn(), fetchAccountingAccounts: vi.fn(), setMeta: vi.fn() }));
vi.mock('../api', () => ({ ...mocks, apiErrorMessage: (error: Error) => error.message, createSalesOrder: vi.fn() }));
vi.mock('../hooks/usePageMeta', () => ({ usePageMeta: () => ({ setMeta: mocks.setMeta }) }));
vi.mock('../components/sales/SalesCustomerModal', () => ({ default: () => null }));
vi.mock('../components/sales/SalesOrderForm', () => ({ default: () => null }));
vi.mock('../components/sales/SalesOrderWorkbench', () => ({ default: ({ orders, loading, selectedId, onSelect, onChanged, onHistoryBack }: {
  orders: SalesOrder[]; loading?: boolean; selectedId: number | null; onSelect: (id: number) => void; onHistoryBack?: () => void; onChanged: () => void;
}) => loading ? <p role="status">正在加载订单…</p> : <div>{orders.map(order => <span key={order.id}>订单 {order.id}</span>)}<span>选中 {selectedId || '无'}</span><button onClick={() => onSelect(orders[0].id)}>选订单</button>{onHistoryBack && <button onClick={onHistoryBack}>返回订单列表</button>}<button onClick={onChanged}>动作成功</button><button>动作失败</button></div> }));
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe('销售动作后的查询刷新', () => {
  it('财务待收入口查询所有日期的待收订单', async () => {
    mocks.fetchSalesOrderList.mockResolvedValue({ results: [] });
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/sales?payment=pending_collection']}><SalesPage /></MemoryRouter></QueryClientProvider>);
    await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({
      payment_status: 'pending_collection', page: 1, recent_only: 0, date_from: undefined, date_to: undefined,
    })));
  });

  it('从采购预售入口跳转后自动选中新单，日期不隐藏目标订单', async () => {
    mocks.fetchSalesOrderList.mockResolvedValue({ results: [{ id: 19, items: [], fulfillment_status: 'draft', available_actions: [], amount_due_cny: 3000 }] });
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/sales?order=19']}><SalesPage /></MemoryRouter></QueryClientProvider>);
    expect(await screen.findByText('选中 19')).toBeTruthy();
    expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'SO-000019', date_from: undefined, date_to: undefined, recent_only: 0 }));
  });
  it.each([
    ['2026-10-21T00:00:00Z', '2026-09-01', '2026-09-30'],
    ['2026-01-15T00:00:00Z', '2025-12-01', '2025-12-31'],
    ['2024-02-29T16:30:00Z', '2024-02-01', '2024-02-29'],
  ])('上个月按上海日期筛选完整自然月：%s', async (now, start, end) => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(now));
    mocks.fetchSalesOrderList.mockClear().mockResolvedValue({ results: [] });
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><MemoryRouter><SalesPage /></MemoryRouter></QueryClientProvider>);
    fireEvent.click(await screen.findByRole('button', { name: '上个月' }));
    await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ date_from: start, date_to: end, recent_only: 0 })));
    expect((screen.getByLabelText('订单日期') as HTMLInputElement).value).toBe(start);
    expect((screen.getByLabelText('结束日期') as HTMLInputElement).value).toBe(end);
    expect(screen.getByRole('button', { name: '上个月' }).className).toContain('bg-fg');
    fireEvent.click(screen.getByRole('button', { name: '本月' }));
    await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ date_to: shanghaiBusinessDate() })));
  });

  it('切换月份保留日历，点日期后才应用筛选', async () => {
    mocks.fetchSalesOrderList.mockReset().mockResolvedValue({ results: [] });
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient();
    render(<QueryClientProvider client={client}><MemoryRouter><SalesPage /></MemoryRouter></QueryClientProvider>);
    const field = await screen.findByLabelText('订单日期') as HTMLInputElement;
    fireEvent.click(field);
    const calendar = document.querySelector('.flatpickr-calendar.open')!;
    const month = calendar.querySelector('select')!;
    const calls = mocks.fetchSalesOrderList.mock.calls.length;
    fireEvent.change(month, { target: { value: month.value === '0' ? '1' : '0' } });
    expect(calendar.classList.contains('open')).toBe(true);
    expect(mocks.fetchSalesOrderList).toHaveBeenCalledTimes(calls);
    const day = calendar.querySelector<HTMLElement>('.flatpickr-day:not(.prevMonthDay):not(.nextMonthDay)')!;
    const selected = day.getAttribute('aria-label');
    fireEvent.click(day);
    expect(field.value).toBe(selected);
    expect(calendar.classList.contains('open')).toBe(false);
    await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ date_from: selected })));
  });

  it('默认排除已取消，待核实筛选更新全量统计', async () => {
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    mocks.fetchSalesOrderList.mockImplementation(async ({ review_only }) => ({
      results: [],
      stats: { order_count: review_only ? 3 : 120, amount_due_cny: review_only ? '55' : '750', contribution_profit_cny: '4' },
      pending_collection: { order_count: 1, amount_cny: review_only ? '22' : '75' }, review_count: 3,
    }));
    const client = new QueryClient();
    render(<QueryClientProvider client={client}><MemoryRouter><SalesPage /></MemoryRouter></QueryClientProvider>);
    expect(await screen.findByText('120')).toBeTruthy();
    expect(screen.getByDisplayValue('未取消订单')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /待核实/ }));
    expect(await screen.findByText('¥55.00')).toBeTruthy();
    expect(screen.getByText('¥22.00')).toBeTruthy();
    expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ review_only: 1, fulfillment_status: 'non_cancelled' }));
  });

  it('订单轨道默认跨月份按时间查询最近60条，每页20条', async () => {
    mocks.fetchSalesOrderList.mockResolvedValue({ results: [], pending_collection: { order_count: 2, amount_cny: '88.00' } });
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><MemoryRouter><SalesPage /></MemoryRouter></QueryClientProvider>);

    await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenCalledWith(expect.objectContaining({
      date_from: undefined,
      date_to: undefined,
      recent_only: 1, page: 1, limit: 20,
    })));
    expect((await screen.findByLabelText('订单日期') as HTMLInputElement).value).toBe('');
    expect((screen.getByLabelText('结束日期') as HTMLInputElement).value).toBe('');
    expect(screen.getByRole('button', { name: '最近 60 条' }).className).toContain('bg-fg');
    expect(screen.getByText('¥88.00')).toBeTruthy();
    expect(screen.getByText('2 笔待收订单，含部分收款')).toBeTruthy();
  });

  it('刷新所有关联缓存，包括非活动收款单、客户列表；保留筛选和选单', async () => {
    const order: SalesOrder = {
      id: 1, order_number: 'SO-1', status: 'confirmed', display_status: '已确认',
      fulfillment_status: 'confirmed', payment_status: 'unpaid', customer_id: null, customer_name: '客户甲',
      goods_amount_cny: 10, customer_transport_fee_cny: 0, transport_payer: 'company', amount_due_cny: 10,
      total_revenue: 10, total_cost: 0, total_profit: 10, fifo_cost: 0, contribution_profit: 10,
      actual_transport_cost_cny: 0, locked: true, created_at: null, confirmed_at: null, cancelled_at: null,
      note: '', items: [], sales_shipment: null, sales_receipt: null, sales_refund: null, sales_transport_cost: null, available_actions: [],
    };
    mocks.fetchSalesOrderList.mockResolvedValue({ results: [order], pending_collection: { order_count: 1, amount_cny: '10.00' } });
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 300000 } } });
    const keys = ['inventory', 'accounting-dashboard', 'accounting-summary', 'monthly-profit', 'accounting-actions', 'sales-customer', 'sales-customers', 'sales-receipts', 'dividend-rounds'];
    for (const key of keys) client.setQueryData([key], { old: true });
    client.setQueryData(['preorder-source', 5], { old: true });
    render(<QueryClientProvider client={client}><MemoryRouter><SalesPage /></MemoryRouter></QueryClientProvider>);
    await screen.findByRole('button', { name: '选订单' });
    fireEvent.change(screen.getByPlaceholderText('搜索订单号或客户'), { target: { value: '客户甲' } });
    fireEvent.change(screen.getByLabelText('订单日期'), { target: { value: '2026-09-01' } });
    fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-09-14' } });
    fireEvent.change(screen.getByLabelText('付款'), { target: { value: 'unpaid' } });
    await screen.findByRole('button', { name: '选订单' });
    fireEvent.click(screen.getByRole('button', { name: '选订单' }));
    expect(screen.getByText('选中 1')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '动作失败' }));
    for (const key of keys) expect(client.getQueryState([key])?.isInvalidated).toBe(false);
    expect(client.getQueryState(['preorder-source', 5])?.isInvalidated).toBe(false);
    const calls = mocks.fetchSalesOrderList.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: '动作成功' }));
    await waitFor(() => expect(mocks.fetchSalesOrderList.mock.calls.length).toBeGreaterThan(calls));
    for (const key of keys) expect(client.getQueryState([key])?.isInvalidated).toBe(true);
    expect(client.getQueryState(['preorder-source', 5])?.isInvalidated).toBe(true);
    expect(screen.getByDisplayValue('客户甲')).toBeTruthy();
    expect(screen.getByDisplayValue('2026-09-01')).toBeTruthy();
    expect(screen.getByDisplayValue('2026-09-14')).toBeTruthy();
    expect((screen.getByLabelText('付款') as HTMLSelectElement).value).toBe('unpaid');
    expect(screen.getByText('选中 1')).toBeTruthy();
    const freshReceipts = vi.fn().mockResolvedValue({ fresh: true });
    await expect(client.fetchQuery({ queryKey: ['sales-receipts'], queryFn: freshReceipts })).resolves.toEqual({ fresh: true });
    expect(freshReceipts).toHaveBeenCalledTimes(1);
  });
});

function paginatedResponse(page = 1, count = 42) {
  const current = Math.min(page, Math.max(1, Math.ceil(count / 20)));
  return {
    results: Array.from({ length: Math.max(0, Math.min(20, count - (current - 1) * 20)) }, (_, index) => ({
      id: (current - 1) * 20 + index + 1, items: [], fulfillment_status: 'confirmed',
      amount_due_cny: 10, available_actions: [],
    })),
    count, page: current, pages: Math.max(1, Math.ceil(count / 20)), limit: 20, review_count: 21,
    pending_collection: { order_count: 42, amount_cny: '420.00' },
  };
}
function renderPagination() {
  mocks.fetchSalesOrderList.mockReset().mockImplementation(({ page = 1 }) => Promise.resolve(paginatedResponse(page)));
  mocks.fetchAccountingAccounts.mockResolvedValue([]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><SalesPage /></MemoryRouter></QueryClientProvider>);
}

describe('订单分页', () => {
  it('每页请求20条，跨页清除选单，末页禁止向后翻页，返回保留查询条件', async () => {
    renderPagination();
    await screen.findByText('共 42 条 · 每页 20 条 · 第 1 / 3 页');
    expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, limit: 20 }));
    expect(screen.getByText('订单 20')).toBeTruthy();
    expect(screen.queryByText('订单 21')).toBeNull();
    expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '选订单' }));
    expect(screen.getByText('选中 1')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await screen.findByText('订单 21');
    expect(screen.getByText('选中 无')).toBeTruthy();
    expect(screen.queryByText('订单 1')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await screen.findByText('订单 42');
    expect(screen.getByText('共 42 条 · 每页 20 条 · 第 3 / 3 页')).toBeTruthy();
    expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '上一页' }));
    await screen.findByText('订单 21');
    expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, limit: 20, review_only: 0 }));
    expect(screen.getByText('按商品成本估算')).toBeTruthy();
  });

  it.each(['search', 'dateFrom', 'dateTo', 'fulfillment', 'payment', 'review', 'quickDate'])('改变%s筛选后从第一页查询', async filter => {
    renderPagination();
    await screen.findByText('订单 1');
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await screen.findByText('订单 21');
    const changes: Record<string, () => void> = {
      search: () => fireEvent.change(screen.getByPlaceholderText('搜索订单号或客户'), { target: { value: '客户甲' } }),
      dateFrom: () => fireEvent.change(screen.getByLabelText('订单日期'), { target: { value: '2026-01-01' } }),
      dateTo: () => fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-12-31' } }),
      fulfillment: () => fireEvent.change(screen.getByLabelText('订单'), { target: { value: 'shipped' } }),
      payment: () => fireEvent.change(screen.getByLabelText('付款'), { target: { value: 'unpaid' } }),
      review: () => fireEvent.click(screen.getByRole('button', { name: '待核实 21' })),
      quickDate: () => fireEvent.click(screen.getByRole('button', { name: '全部' })),
    };
    changes[filter]();
    await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, limit: 20, ...(filter === 'review' ? { review_only: 1 } : {}) })));
    await screen.findByText('订单 1');
  });

  it('翻页请求中不展示旧页可操作订单；失败可重试并采用服务端规范页码', async () => {
    renderPagination();
    await screen.findByText('订单 1');
    let rejectPage!: (error: Error) => void;
    mocks.fetchSalesOrderList.mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectPage = reject; }));
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await screen.findByRole('status');
    expect(screen.queryByRole('button', { name: '选订单' })).toBeNull();
    expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true);
    rejectPage(new Error('网络错误'));
    await screen.findByText('网络错误');
    expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(false);
    mocks.fetchSalesOrderList.mockResolvedValueOnce(paginatedResponse(1, 1));
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    await screen.findByText('共 1 条 · 每页 20 条 · 第 1 / 1 页');
    expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true);
  });
});

it('最近60条最多三页，全部解除上限，再选最近60条清除日期并回到第一页', async () => {
  renderPagination();
  await screen.findByText('订单 1');
  mocks.fetchSalesOrderList.mockImplementation(({ page = 1, recent_only }) => Promise.resolve(paginatedResponse(page, recent_only ? 60 : 85)));
  fireEvent.click(screen.getByRole('button', { name: '刷新' }));
  await screen.findByText('共 60 条 · 每页 20 条 · 第 1 / 3 页');
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  await screen.findByText('订单 21');
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  await screen.findByText('订单 60');
  expect(screen.getByText('共 60 条 · 每页 20 条 · 第 3 / 3 页')).toBeTruthy();
  expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: '全部' }));
  await screen.findByText('共 85 条 · 每页 20 条 · 第 1 / 5 页');
  expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, recent_only: 0 }));
  fireEvent.click(screen.getByRole('button', { name: '本月' }));
  await waitFor(() => expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ recent_only: 0, date_to: shanghaiBusinessDate() })));
  fireEvent.click(screen.getByRole('button', { name: '最近 60 条' }));
  await screen.findByText('共 60 条 · 每页 20 条 · 第 1 / 3 页');
  expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, limit: 20, recent_only: 1, date_from: undefined, date_to: undefined }));
  expect((screen.getByLabelText('订单日期') as HTMLInputElement).value).toBe('');
  expect((screen.getByLabelText('结束日期') as HTMLInputElement).value).toBe('');
});

function HistoryControls() {
  const navigate = useNavigate();
  const location = useLocation();
  return <><output>{location.pathname}{location.search}</output>
    <button onClick={() => void navigate(-1)}>系统返回</button>
    <button onClick={() => void navigate(1)}>系统前进</button></>;
}

it('手机从筛选后的第 2 页打开订单，系统返回恢复原位置，前进再打开同一单', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  vi.stubGlobal('scrollY', 810);
  const restoreScroll = vi.fn();
  vi.stubGlobal('scrollTo', restoreScroll);
  const originalScroll = HTMLElement.prototype.scrollIntoView;
  HTMLElement.prototype.scrollIntoView = vi.fn();
  try {
    mocks.fetchSalesOrderList.mockReset().mockImplementation(({ page = 1 }) => Promise.resolve(paginatedResponse(page)));
    mocks.fetchAccountingAccounts.mockResolvedValue([]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/sales']}><HistoryControls /><SalesPage /></MemoryRouter></QueryClientProvider>);
    await screen.findByText('订单 1');
    fireEvent.change(screen.getByPlaceholderText('搜索订单号或客户'), { target: { value: 'UK' } });
    await screen.findByText('订单 1');
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await screen.findByText('订单 21');
    const calls = mocks.fetchSalesOrderList.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: '选订单' }));
    await screen.findByText('/sales?order=21');
    expect(screen.getByText('选中 21')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '系统返回' }));
    await screen.findByText('/sales');
    expect(screen.getByText('选中 无')).toBeTruthy();
    expect(screen.getByDisplayValue('UK')).toBeTruthy();
    expect(screen.getByText('共 42 条 · 每页 20 条 · 第 2 / 3 页')).toBeTruthy();
    expect(restoreScroll).toHaveBeenCalledWith(0, 810);
    fireEvent.click(screen.getByRole('button', { name: '系统前进' }));
    await screen.findByText('选中 21');
    expect(mocks.fetchSalesOrderList).toHaveBeenCalledTimes(calls);
  } finally {
    HTMLElement.prototype.scrollIntoView = originalScroll;
    vi.unstubAllGlobals();
  }
});

it('手机订单直达链接可返回完整列表，移除地址中的订单号', async () => {
  mocks.fetchSalesOrderList.mockReset().mockImplementation(() => Promise.resolve(paginatedResponse(1)));
  mocks.fetchAccountingAccounts.mockResolvedValue([]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/sales?order=11&source=link']}><HistoryControls /><SalesPage /></MemoryRouter></QueryClientProvider>);
  await screen.findByText('选中 11');
  fireEvent.click(screen.getByRole('button', { name: '返回订单列表' }));
  await screen.findByText('/sales?source=link');
  expect(await screen.findByText('选中 无')).toBeTruthy();
  expect(mocks.fetchSalesOrderList).toHaveBeenLastCalledWith(expect.objectContaining({ q: undefined, recent_only: 1 }));
});
