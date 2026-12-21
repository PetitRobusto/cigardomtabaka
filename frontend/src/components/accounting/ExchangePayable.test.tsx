// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import ExchangeAction from './ExchangeAction';
import ExchangeDetails from './ExchangeDetails';
import LoanRegisterCard from './LoanRegister';
import { partialAmounts } from './ExchangeAction.logic';
import { accountOption } from './accountLabel';
import { fetchLoanRegister } from '../../api';

vi.mock('../../api', () => ({ fetchLoanRegister: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); window.localStorage.clear(); });
const accounts = [
  { id: 1, name: '人民币', currency: 'CNY', custodian_id: null, is_active: true },
  { id: 2, name: '卢布', currency: 'RUB', custodian_id: null, is_active: true },
  { id: 3, name: '美元币', currency: 'USDT', custodian_id: null, is_active: true },
];
const register = { initialized: true, receipts: [], handlers: [{ id: 7, name: '石' }] };
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

it('总额自动算汇率，差额按原币计算，实收可以为零', () => {
  expect(accountOption({ ...accounts[1], original_balance: '0E-8' })).toBe('卢布 · 0.00 RUB');
  expect(partialAmounts('14038.02', '184600', 'payable', '11800').rate).toBe('13.15');
  expect(partialAmounts('14038.02', '184600', 'payable', '11800').due).toBe('¥2,238.02');
  expect(partialAmounts('14038.02', '184600', 'receivable', '180000').due).toBe('₽4,600.00');
  expect(partialAmounts('100', '1300', 'receivable', '0')).toEqual({ rate: '13', due: '₽1,300.00' });
  for (const paid of ['0', '100', '101', '99.999']) expect(partialAmounts('100', '1300', 'payable', paid).error).toBeTruthy();
  for (const rub of ['1300', '1301', '-1', '']) expect(partialAmounts('100', '1300', 'receivable', rub).error).toBeTruthy();
});

it.each([
  ['我们欠人民币', '本次实付（CNY）', '11800', '184600', '¥2,238.02'],
  ['对方欠卢布', '本次实收（RUB）', '14038.02', '180000', '₽4,600.00'],
])('%s 输入两项总额和实际金额，切换 USDT 不带欠款', async (mode, label, paid, received, due) => {
  vi.mocked(fetchLoanRegister).mockResolvedValue({ ...register, loans: [] });
  const submit = vi.fn().mockResolvedValue({});
  render(<QueryClientProvider client={new QueryClient()}><ExchangeAction accounts={accounts} submit={submit} /></QueryClientProvider>);
  change('人民币总额（CNY）', '14038.02');
  change('卢布总额（RUB）', '184600');
  fireEvent.click(screen.getByRole('radio', { name: mode }));
  await screen.findByText('石');
  change(label, mode === '我们欠人民币' ? paid : received);
  change('换汇方', '卢布人');
  change('经手人', '7');
  fireEvent.click(screen.getByRole('button', { name: '记录换汇' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText('¥14,038.02')).toBeTruthy();
  expect(dialog.getByText(due)).toBeTruthy();
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByText('确认换汇并入账'));
  await screen.findByText(/欠款已加入/);
  expect(submit).toHaveBeenCalledTimes(1);
  expect(submit).toHaveBeenCalledWith(expect.objectContaining({ source_amount: paid, rub_amount: received,
    partial_payment: { handler_id: 7, counterparty: '卢布人', total_cny: '14038.02', total_rub: '184600' } }));
  fireEvent.click(screen.getByRole('radio', { name: mode }));
  change('转出账户', '3');
  expect(screen.queryByText(mode)).toBeNull();
  change('实际转出数量', '100');
  change('实际转入数量（RUB）', '9500');
  fireEvent.click(screen.getByRole('button', { name: '记录换汇' }));
  fireEvent.click(screen.getByText('确认换汇并入账'));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(submit.mock.lastCall?.[0]).not.toHaveProperty('partial_payment');
});

it('待收卢布单列，补收时只选择卢布账户', async () => {
  vi.mocked(fetchLoanRegister).mockResolvedValue({ ...register, loans: [], receivables: [
    { id: 3, handler_id: 7, handler: '石', counterparty: '卢布人', registration_date: '2026-12-15',
      total_rub: '184600.00', outstanding_rub: '4600.00', events: [], account_id: 2 }] });
  render(<QueryClientProvider client={new QueryClient()}><LoanRegisterCard open onOpen={vi.fn()} onClose={vi.fn()}
    accounts={accounts} onChanged={vi.fn()} /></QueryClientProvider>);
  expect((await screen.findByText('合计待还')).nextElementSibling?.textContent).toBe('¥0.00');
  expect(screen.queryByText('公司账户还款')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /卢布人.*待收/ }));
  fireEvent.click(screen.getByText('补收卢布'));
  expect(screen.getByLabelText('本次到账（RUB）').getAttribute('max')).toBe('4600.00');
  expect(screen.getByLabelText('卢布收款账户').textContent).not.toContain('人民币');
  change('本次到账（RUB）', '1000');
  fireEvent.click(screen.getByText('核对入账内容'));
  expect(screen.getByText(/剩余待收 ₽3,600.00/)).toBeTruthy();
});

it('台账分列借款和换汇欠款，合计包含垫款，沿用还款入口', async () => {
  const loan = { id: 1, handler_id: 7, handler: '石', creditor: '甲', registration_date: '2026-12-15',
    borrowed: '100', outstanding: '80', advanced: '20', events: [] };
  vi.mocked(fetchLoanRegister).mockResolvedValue({ ...register, loans: [loan,
    { ...loan, id: 2, origin: 'exchange', creditor: '卢布人', borrowed: '2238.02', outstanding: '2238.02', advanced: '0' }] });
  render(<QueryClientProvider client={new QueryClient()}><LoanRegisterCard open onOpen={vi.fn()} onClose={vi.fn()}
    accounts={accounts} onChanged={vi.fn()} /></QueryClientProvider>);
  expect((await screen.findByText('合计待还')).nextElementSibling?.textContent).toBe('¥2,338.02');
  const group = screen.getByRole('button', { name: /卢布人.*待还/ });
  fireEvent.click(group);
  const article = group.closest('article')!;
  fireEvent.click(within(article).getByText('公司账户还款'));
  expect(screen.getByLabelText('本金（元）').getAttribute('max')).toBe('2238.02');
});

it('明细采用约定汇率和实际付款，不把负债分录当现金', () => {
  render(<ExchangeDetails month="2026-12" accounts={accounts} transactions={[{
    id: 1, transaction_type: 'exchange', business_date: '2026-12-15', status: 'posted', description: '',
    operator_id: 7, effective_sequence: 1, partial_payment: { creditor: '卢布人', handler: '石', principal: '2238.02', exchange_rate: '13.15' },
    postings: [{ account_id: null, category: 'loan_payable', currency: 'CNY', amount: '-2238.02', cny_amount: '-2238.02' },
      { account_id: 1, category: '', currency: 'CNY', amount: '-11800', cny_amount: '-11800' },
      { account_id: 2, category: '', currency: 'RUB', amount: '184600', cny_amount: '14038.02' }],
  }]} />);
  expect(screen.getByText('13.15 RUB / CNY')).toBeTruthy();
  expect(screen.getByText('¥11,800.00')).toBeTruthy();
  expect(screen.getByText('原欠 卢布人 ¥2,238.02')).toBeTruthy();
});

it('刷新后恢复原换汇，核对后才按原编号重试', async () => {
  const payload = { source_account_id: 1, rub_account_id: 2, business_date: '2026-12-15',
    source_amount: '11800', rub_amount: '184600',
    partial_payment: { total_cny: '14038.02', total_rub: '184600', handler_id: 7, counterparty: '卢布人' } };
  window.localStorage.setItem('cdt:income-pending:v1:session:exchange-to-rub', JSON.stringify({ payload, key: 'same-key' }));
  const submit = vi.fn().mockResolvedValue({});
  render(<ExchangeAction accounts={accounts} submit={submit} />);
  expect(screen.getByText('¥2,238.02')).toBeTruthy();
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('稍后核对'));
  fireEvent.click(screen.getByText('查看原换汇'));
  fireEvent.click(screen.getByText('重试原换汇'));
  await screen.findByText(/欠款已加入/);
  expect(submit).toHaveBeenCalledWith(payload, 'same-key');
});
