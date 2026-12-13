// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { previewReconciliation, createReconciliation, confirmReconciliation } from '../../api';
import AccountingPanel from './AccountingPanel';

vi.mock('../../api', () => ({ createReconciliation: vi.fn(), previewReconciliation: vi.fn(), confirmReconciliation: vi.fn(), apiErrorMessage: (e: Error) => e.message }));
vi.mock('../accounting/FundAccountManager', () => ({ default: () => null }));
afterEach(() => { cleanup(); vi.useRealTimers(); });

it('对账使用莫斯科业务日，按币种校验并完整提交八位 USDT 余额', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-12T22:30:00Z'));
  const close = vi.fn();
  const changed = vi.fn();
  vi.mocked(previewReconciliation).mockResolvedValue({ system_amount: '0.00000000', reconciliation: null });
  vi.mocked(createReconciliation).mockResolvedValue({ status: 'pending' } as Awaited<ReturnType<typeof createReconciliation>>);
  const accounts = (['CNY', 'RUB', 'USDT'] as const).map((currency, index) => ({
    id: index + 1, currency, name: currency, is_active: true, custodian_id: null,
  }));
  const view = render(<QueryClientProvider client={new QueryClient()}><AccountingPanel month="2026-09" showStats={false} showProfit={false}
    accounts={accounts} reconciliationOpen onReconciliationOpenChange={close} onChanged={changed} /></QueryClientProvider>);
  const modal = screen.getByRole('dialog');
  const field = within(modal);
  expect((field.getByLabelText('业务日期') as HTMLInputElement).value).toBe('2026-12-13');
  for (const account of accounts) {
    fireEvent.change(field.getByRole('combobox'), { target: { value: account.id } });
    const precision = account.currency === 'USDT' ? 8 : 2;
    fireEvent.change(field.getByLabelText(/实际余额/), { target: { value: '1.' + '3'.repeat(precision + 1) } });

    expect(field.getByRole('alert').textContent).toContain(`最多保留 ${precision} 位小数`);
    expect(createReconciliation).not.toHaveBeenCalled();
  }
  fireEvent.change(field.getByLabelText(/实际余额/), { target: { value: '0.00000001' } });
  expect(await field.findByText(/实际比账面多 0.00000001 USDT/)).toBeTruthy();
  fireEvent.click(field.getByRole('button', { name: '保存差异' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(createReconciliation).toHaveBeenCalledWith({ account_id: 3, business_date: '2026-12-13', actual_amount: '0.00000001', note: '', confirm_if_matched: false });
  expect(close).toHaveBeenCalledWith(false);
  view.unmount();
});

it('对账弹窗保留键盘焦点，Esc 关闭后回到入口', () => {
  const trigger = document.createElement('button');
  document.body.appendChild(trigger);
  trigger.focus();
  const close = vi.fn();
  const view = render(<QueryClientProvider client={new QueryClient()}><AccountingPanel month="2026-09" showStats={false} showProfit={false}
    reconciliationOpen onReconciliationOpenChange={close} accounts={[]} onChanged={vi.fn()} /></QueryClientProvider>);
  expect(document.activeElement).toBe(screen.getByRole('dialog'));
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(close).toHaveBeenCalledWith(false);
  view.unmount();
  expect(document.activeElement).toBe(trigger);
  trigger.remove();
});

it('余额相符时单次提交，空待办隐藏', async () => {
  vi.mocked(previewReconciliation).mockResolvedValue({ system_amount: '12.30000000', reconciliation: null });
  vi.mocked(createReconciliation).mockResolvedValue({ status: 'confirmed' } as Awaited<ReturnType<typeof createReconciliation>>);
  const changed = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><AccountingPanel month="2026-09" showStats={false} showProfit={false}
    accounts={[{ id: 1, currency: 'CNY', name: '银行', is_active: true, custodian_id: null }]} reconciliations={[]}
    reconciliationOpen onChanged={changed} /></QueryClientProvider>);
  expect(screen.queryByText('待确认对账')).toBeNull();
  fireEvent.change(screen.getByLabelText(/实际余额/), { target: { value: '12.30' } });
  fireEvent.click(await screen.findByRole('button', { name: '确认对账' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(createReconciliation).toHaveBeenLastCalledWith(expect.objectContaining({ actual_amount: '12.30', confirm_if_matched: true }));
  expect(confirmReconciliation).not.toHaveBeenCalled();
});

it('复核时按原业务日读取，差额未消除禁止确认，核实后复用同一条记录', async () => {
  const item = { operator_id: 1, confirmer_id: null, created_at: '', updated_at: '', id: 21, status: 'pending' as const, account_id: 1, business_date: '2026-09-05',
    actual_amount: '8.00000000', system_amount: '10.00000000', difference: '-2.00000000', note: '' };
  vi.mocked(previewReconciliation).mockResolvedValue({ system_amount: '9.00000000', reconciliation: item });
  vi.mocked(confirmReconciliation).mockResolvedValue({ ...item, status: 'confirmed' });
  const changed = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><AccountingPanel month="2026-12" showStats={false} showProfit={false}
    accounts={[{ id: 1, currency: 'RUB', name: '银行', is_active: true, custodian_id: null }]} reconciliations={[item]}
    onChanged={changed} /></QueryClientProvider>);
  fireEvent.click(screen.getByRole('button', { name: '重新核对' }));
  expect(previewReconciliation).toHaveBeenCalledWith(1, item.business_date);
  const modal = within(screen.getByRole('dialog'));
  fireEvent.change(modal.getByLabelText(/实际余额/), { target: { value: '8.00' } });
  expect(await modal.findByText(/实际比账面少 1.00 RUB/)).toBeTruthy();
  expect((modal.getByRole('button', { name: '确认对账' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(modal.getByLabelText(/实际余额/), { target: { value: '9' } });
  fireEvent.click(modal.getByRole('button', { name: '确认对账' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(confirmReconciliation).toHaveBeenCalledWith(21, '9');
});
