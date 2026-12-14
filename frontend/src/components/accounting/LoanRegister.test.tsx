// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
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
