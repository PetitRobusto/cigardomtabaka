// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import type { OperatingLoan, ExchangeReceivable } from '../../types';
import LoanRegisterCard from './LoanRegister';
import { fetchLoanRegister, recordOperatingLoan } from '../../api';

vi.mock('../../api', () => ({
  fetchLoanRegister: vi.fn(), recordOperatingLoan: vi.fn(),
  apiErrorMessage: (error: Error) => error.message,
}));
afterEach(() => { cleanup(); localStorage.clear(); vi.clearAllMocks(); });

it('恢复借款核对页面后即使其他标签页清空缓存，也保留原操作编号', async () => {
  const payload = { action: 'borrow', amount: '123.45' };
  localStorage.setItem('cdt:income-pending:v1:session:operating-loan', JSON.stringify({ key: 'original', payload }));
  vi.mocked(fetchLoanRegister).mockResolvedValue({ initialized: false, loans: [], receipts: [], handlers: [] });
  vi.mocked(recordOperatingLoan).mockResolvedValue({ command_id: 3 });
  render(<QueryClientProvider client={new QueryClient()}><LoanRegisterCard open onOpen={vi.fn()} onClose={vi.fn()}
    onChanged={vi.fn()} accounts={[]} /></QueryClientProvider>);
  const retry = await screen.findByRole('button', { name: '重试原操作' });
  localStorage.clear();
  fireEvent.click(retry);
  await waitFor(() => expect(recordOperatingLoan).toHaveBeenCalledWith(payload, expect.objectContaining({ retryKey: 'original' })));
});

it('在整批期初确认中保留建账前亏损和依据', async () => {
  vi.mocked(fetchLoanRegister).mockResolvedValue({
    initialized: false, loans: [], receipts: [], handlers: [{ id: 5, name: '甲' }],
  });
  vi.mocked(recordOperatingLoan).mockImplementationOnce(async (_, options) => {
    options?.onKey?.('first-attempt');
    throw new Error('timeout');
  }).mockResolvedValue({ command_id: 2 });
  render(<QueryClientProvider client={new QueryClient()}><LoanRegisterCard open onOpen={vi.fn()} onClose={vi.fn()}
    onChanged={vi.fn()} accounts={[]} /></QueryClientProvider>);
  fireEvent.click(await screen.findByText('登记期初借款'));
  const set = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  set('经手人', '5'); set('债权人', '测试债权人'); set('登记日期', '2026-01-01'); set('原借本金（元）', '85.00');
  set(/期初本金.*核对依据/, '期初清单'); set(/公司已确认的建账前亏损/, '2.35'); set('期初亏损依据', '经营者确认');
  fireEvent.click(screen.getByText('核对入账内容'));
  expect(screen.getByText(/计入期初未分配利润/).textContent).toContain('2.35');
  fireEvent.click(screen.getByRole('button', { name: '确认入账' }));
  await waitFor(() => expect(recordOperatingLoan).toHaveBeenCalledWith(expect.objectContaining({
    action: 'opening', opening_loss_cny: '2.35', opening_loss_note: '经营者确认',
  }), expect.objectContaining({ onKey: expect.any(Function) })));
  fireEvent.click(await screen.findByRole('button', { name: '重试原操作' }));
  await screen.findByText('已入账');
  expect(recordOperatingLoan).toHaveBeenLastCalledWith(expect.objectContaining({
    action: 'opening', opening_loss_cny: '2.35',
  }), expect.objectContaining({ retryKey: 'first-attempt' }));
});

it('借款核对后返回仍保留原日期、债权人和收款账户，确认只写入一次', async () => {
  vi.clearAllMocks();
  vi.mocked(fetchLoanRegister).mockResolvedValue({
    initialized: false, loans: [], receipts: [], handlers: [{ id: 3, name: '经手人甲' }],
  });
  vi.mocked(recordOperatingLoan).mockResolvedValue({ command_id: 1 });
  const onChanged = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><LoanRegisterCard open onOpen={vi.fn()} onClose={vi.fn()}
    onChanged={onChanged} accounts={[{ id: 7, name: '公司资金', is_active: true, currency: 'CNY', custodian_id: null }]} /></QueryClientProvider>);
  fireEvent.click(await screen.findByText('新增借款'));
  const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  set('经手人', '3'); set('债权人', '示例债权人'); set('业务日期', '2026-08-25');
  set('本金（元）', '123.45'); set('公司收款账户', '7');
  fireEvent.click(screen.getByText('核对入账内容'));
  expect(recordOperatingLoan).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '返回' }));
  expect(screen.getByDisplayValue('2026-08-25')).toBeTruthy();
  expect(screen.getByDisplayValue('示例债权人')).toBeTruthy();
  expect(screen.getByDisplayValue('公司资金')).toBeTruthy();
  fireEvent.click(screen.getByText('核对入账内容'));
  fireEvent.click(screen.getByRole('button', { name: '确认入账' }));
  await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  expect(recordOperatingLoan).toHaveBeenCalledTimes(1);
  expect(recordOperatingLoan).toHaveBeenCalledWith(expect.objectContaining({
    action: 'borrow', creditor: '示例债权人', handler_id: 3, business_date: '2026-08-25',
    amount: '123.45', account_id: 7,
  }), expect.objectContaining({ onKey: expect.any(Function) }));
});

const baseLoan: OperatingLoan = {
  id: 10, handler_id: 1, handler: '甲', creditor: '同一债权人', registration_date: '2026-01-01',
  borrowed: '100000', outstanding: '100000', advanced: '0', events: [],
};
const event = { id: 21, label: '公司还款', date: '2026-12-21', principal: '18457', interest: '500.00',
  ledger_id: 33, original_ledger_id: null, note: '进货借款', refundable: '0' };

async function renderLoans(loans: OperatingLoan[], receivables: ExchangeReceivable[] = []) {
  vi.mocked(fetchLoanRegister).mockResolvedValue({ initialized: true, loans, receivables, receipts: [], handlers: [] });
  vi.mocked(recordOperatingLoan).mockResolvedValue({ command_id: 42 });
  render(<QueryClientProvider client={new QueryClient()}><LoanRegisterCard open onOpen={vi.fn()} onClose={vi.fn()}
    onChanged={vi.fn()} accounts={[{ id: 7, name: '公司资金', is_active: true, currency: 'CNY', custodian_id: null }]} /></QueryClientProvider>);
  return within(await screen.findByRole('dialog', { name: '借款与欠款台账' })).findByRole('button', { name: /同一债权人/ });
}

it('同名债权人只出现一次，结清的进货借款保留利息明细，不再提供还款按钮', async () => {
  const group = await renderLoans([
    { ...baseLoan, id: 11, borrowed: '18457', outstanding: '0', events: [event] }, baseLoan,
    { ...baseLoan, id: 12, creditor: '另一债权人', outstanding: '0' },
  ]);
  expect(group.getAttribute('aria-expanded')).toBe('false');
  expect(group.textContent).toContain('待还 ¥100,000.00');
  expect(group.textContent).toContain('已结清 1 笔');
  expect(screen.getByRole('button', { name: /另一债权人.*已结清/ }).getAttribute('aria-expanded')).toBe('false');
  expect(screen.queryByText('经营借款 #11')).toBeNull();
  fireEvent.click(group);
  expect(screen.getAllByText('公司账户还款')).toHaveLength(1);
  const paid = screen.getByText('经营借款 #11').closest('section')!;
  expect(within(paid).queryByRole('button')).toBeNull();
  fireEvent.click(within(paid).getByText('往来记录（1）'));
  expect(within(paid).getByText(/利息 ¥500.00 · 凭证 #33/)).toBeTruthy();
  fireEvent.click(screen.getByText('新增借款'));
  const field = screen.getByLabelText('债权人') as HTMLInputElement;
  expect(Array.from(field.list!.options, o => o.value)).toEqual(['同一债权人', '另一债权人']);
});

it('先筛选经手人再汇总，同名多笔的还款金额上限和请求均对应选中的借款', async () => {
  const group = await renderLoans([
    { ...baseLoan, outstanding: '0.11' },
    { ...baseLoan, id: 11, handler: '乙', handler_id: 2, outstanding: '12.22', origin: 'exchange' },
  ]);
  expect(group.textContent).toContain('待还 ¥12.33');
  const filter = screen.getByLabelText('筛选经手人');
  fireEvent.change(filter, { target: { value: '2' } });
  expect(group.textContent).toContain('待还 ¥12.22');
  fireEvent.click(group);
  expect(screen.queryByText('经营借款 #10')).toBeNull();
  fireEvent.change(filter, { target: { value: '0' } });
  expect(screen.getAllByText('公司账户还款')).toHaveLength(2);
  const loan = screen.getByText('换汇欠款 #11').closest('section')!;
  fireEvent.click(within(loan).getByText('公司账户还款'));
  const amount = screen.getByLabelText('本金（元）');
  expect(amount.getAttribute('max')).toBe('12.22');
  fireEvent.change(amount, { target: { value: '12.22' } });
  fireEvent.change(screen.getByLabelText('公司付款账户'), { target: { value: '7' } });
  fireEvent.click(screen.getByText('核对入账内容'));
  expect(screen.getByText(/换汇欠款 #11 · 乙 · 同一债权人/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '确认入账' }));
  await waitFor(() => expect(recordOperatingLoan).toHaveBeenCalledWith(expect.objectContaining({
    action: 'repay', loan_id: 11, amount: '12.22', account_id: 7,
  }), expect.anything()));
});

it('同一人有垫款和卢布待收时分币种显示，不冲抵也不误标为已结清', async () => {
  const group = await renderLoans([
    { ...baseLoan, outstanding: '0', advanced: '15.10', events: [{ ...event, refundable: '15.10', label: '经手人垫还' }] },
  ], [{ id: 16, handler_id: 1, handler: '甲', counterparty: '同一债权人', registration_date: '2026-12-12',
    total_rub: '80', outstanding_rub: '30.90', account_id: 8, events: [] }]);
  expect(group.textContent).toContain('应付经手人 ¥15.10');
  expect(group.textContent).toContain('待收 ₽30.90');
  expect(group.textContent).not.toContain('已结清');
  fireEvent.click(group);
  expect(screen.getByText('补收卢布')).toBeTruthy();
  expect(screen.queryByText('公司账户还款')).toBeNull();
  fireEvent.click(screen.getByText(/归还垫款（凭证 #33/));
  expect(screen.getByLabelText('归还垫款（元）').getAttribute('max')).toBe('15.10');
});
