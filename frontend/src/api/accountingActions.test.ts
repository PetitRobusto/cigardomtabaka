// @vitest-environment jsdom
import { exchangeScope, pendingIncomeRequest } from '../features/accounting/incomeRequests';
import { installIncomeTestLocks } from '../features/accounting/incomeTestLocks';
installIncomeTestLocks();

import { beforeEach, describe, expect, it, vi } from 'vitest';

// 资金动作必须把金额作为 Decimal 字符串传给后端，不能先转成 JS number。
const client = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
}));

vi.mock('axios', () => ({
  default: {
    create: () => client,
    isAxiosError: (value: unknown) => Boolean((value as { isAxiosError?: boolean })?.isAxiosError),
  },
}));

import {
  API_CLIENT_CONFIG,
  apiErrorMessage,
  cancelPurchaseOrder,
  changeSalesItems,
  confirmReconciliation,
  confirmSalesOrder,
  confirmDividend,
  fetchDividendRounds,
  previewDividendRound,
  confirmDividendRound,
  recordDividendPayout,
  createDividend,
  createPurchaseOrder,
  createReconciliation,
  createSalesOrder,
  exchangeToRub,
  fetchAccountingActions,
  fetchAccountingExchangeTransactions,
  parseAccountingApiError,
  payPurchaseOrder,
  previewDividend,
  receivePurchaseOrder,
  reverseExchange,
  reverseReceivedPurchaseOrder,
  reverseInventoryAdjustment,
  fetchInventoryAudit,
  returnSalesOrder,
  recordExpense,
  recordFundReceipt,
  recordOtherIncome,
  reverseOtherIncome,
  fetchOtherIncomes,
  fetchOtherIncome,
  fetchFundReceipts,
  refundExpense,
  fetchAccountingExpense,
  updateDividend,
  updatePurchaseOrder,
  updateSalesOrder,
} from '../api';

const businessDate = '2026-08-15';

function response<T>(data: T) {
  return Promise.resolve({ data });
}

describe('accounting action API contracts', () => {
  beforeEach(() => vi.clearAllMocks());

  it('其他收入及冲正保留 Decimal 字符串，超时重试复用同一个操作编号', async () => {
    const payload = { category: 'interest' as const, fund_account_id: 2, amount: '11000.00', exchange_rate: '11.00000000', rate_source: '银行回单', business_date: businessDate, note: '存款利息' };
    client.post.mockRejectedValueOnce(new Error('timeout')).mockReturnValueOnce(response({ income: { id: 12 } }));
    await expect(recordOtherIncome(payload)).rejects.toThrow('timeout');
    await expect(recordOtherIncome(payload)).resolves.toEqual({ id: 12 });
    expect(client.post.mock.calls[0]).toEqual(client.post.mock.calls[1]);
    expect(client.post).toHaveBeenLastCalledWith('/accounting/other-incomes/', payload, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    const reversal = { business_date: businessDate, note: '重复登记' };
    client.post.mockRejectedValueOnce(new Error('timeout')).mockReturnValueOnce(response({ income: { id: 12, status: 'reversed' } }));
    await expect(reverseOtherIncome(12, reversal)).rejects.toThrow('timeout');
    await expect(reverseOtherIncome(12, reversal)).resolves.toEqual({ id: 12, status: 'reversed' });
    expect(client.post.mock.calls[2]).toEqual(client.post.mock.calls[3]);
    expect(client.post.mock.calls[2][0]).toBe('/accounting/other-incomes/12/reverse/');
    client.get.mockReturnValueOnce(response({ incomes: [], page: 2 })).mockReturnValueOnce(response({ income: { id: 12 } }));
    await fetchOtherIncomes('2026-08', 2);
    expect(client.get).toHaveBeenLastCalledWith('/accounting/other-incomes/', { params: { month: '2026-08', page: 2 } });
    await expect(fetchOtherIncome(12)).resolves.toEqual({ id: 12 });
    expect(client.get).toHaveBeenLastCalledWith('/accounting/other-incomes/12/');
  });

  it('余额不足显示中文并兼容旧接口，不改写其他错误', () => {
    const expected = '账户余额不足，请先补充余额或选择其他付款账户';
    for (const data of [{ code: 'insufficient_balance', error: 'insufficient_balance' }, { error: 'insufficient_balance' }]) {
      expect(apiErrorMessage({ isAxiosError: true, response: { data } })).toBe(expected);
      expect(parseAccountingApiError({ isAxiosError: true, response: { data } }).message).toBe(expected);
    }
    expect(apiErrorMessage(new Error('insufficient_balance'))).toBe(expected);
    expect(apiErrorMessage({ isAxiosError: true, response: { data: { error: '业务日期无效' } } })).toBe('业务日期无效');
  });

  it('人民币入账保留金额字符串，网络重试复用幂等键，支持分页读取', async () => {
    const payload = { contributor_id: 7, fund_account_id: 1, amount_cny: '30000.00', business_date: businessDate, note: '' };
    client.post.mockRejectedValueOnce(new Error('timeout')).mockResolvedValueOnce({ data: { receipt: { id: 9 } } });
    await expect(recordFundReceipt(payload)).rejects.toThrow('timeout');
    await expect(recordFundReceipt(payload)).resolves.toEqual({ id: 9 });
    expect(client.post.mock.calls[0]).toEqual(client.post.mock.calls[1]);
    expect(client.post.mock.calls[0][0]).toBe('/accounting/fund-receipts/');
    expect(client.post.mock.calls[0][1].amount_cny).toBe('30000.00');
    expect(client.post.mock.calls[0][2].headers['Idempotency-Key']).toBeTruthy();
    client.get.mockResolvedValueOnce({ data: { receipts: [], page: 2, next_page: null, contributors: [] } });
    await fetchFundReceipts(2);
    expect(client.get).toHaveBeenCalledWith('/accounting/fund-receipts/', { params: { page: 2 } });
  });

  it('delegates CSRF to Axios so login token rotation is read per request', () => {
    expect(API_CLIENT_CONFIG).toMatchObject({
      xsrfCookieName: 'csrftoken',
      xsrfHeaderName: 'X-CSRFToken',
    });
    expect(API_CLIENT_CONFIG).not.toHaveProperty('headers.X-CSRFToken');
  });

  it('lists actions through an independent accounting actions endpoint', async () => {
    client.get.mockReturnValueOnce(response({ purchases: [], dividends: [] }));

    await expect(fetchAccountingActions()).resolves.toEqual({ purchases: [], dividends: [] });
    expect(client.get).toHaveBeenCalledWith('/accounting/actions/');
  });


  it('loads exchange transactions for the selected month', async () => {
    client.get.mockReturnValueOnce(response({ transactions: [{ id: 1, transaction_type: 'exchange' }] }));

    await expect(fetchAccountingExchangeTransactions('2026-08')).resolves.toEqual({ transactions: [{ id: 1, transaction_type: 'exchange' }] });
    expect(client.get).toHaveBeenCalledWith('/accounting/transactions/', {
      params: {
        transaction_type: 'exchange',
        business_date_from: '2026-08-01',
        business_date_to: '2026-08-31',
        page: 1, limit: 20,
      },
    });
  });


  it('unwraps sales-order responses for create, update, and workflow actions', async () => {
    client.post
      .mockReturnValueOnce(response({ sales_order: { id: 61, status: 'draft' } }))
      .mockReturnValueOnce(response({ sales_order: { id: 61, status: 'confirmed' } }));
    client.patch.mockReturnValueOnce(response({ sales_order: { id: 61, status: 'draft', note: 'updated' } }));

    await expect(createSalesOrder({ items: [] })).resolves.toMatchObject({ id: 61, status: 'draft' });
    await expect(updateSalesOrder(61, { items: [], note: 'updated' })).resolves.toMatchObject({ id: 61, note: 'updated' });
    await expect(confirmSalesOrder(61)).resolves.toMatchObject({ id: 61, status: 'confirmed' });

    expect(client.post).toHaveBeenNthCalledWith(1, '/sales/orders/', { items: [] }, expect.anything());
    expect(client.patch).toHaveBeenCalledWith('/sales/orders/61/', { items: [], note: 'updated' }, expect.anything());
    expect(client.post).toHaveBeenNthCalledWith(2, '/sales/orders/61/confirm/', {}, expect.anything());
    client.post.mockReturnValueOnce(response({ sales_order: { id: 61, amount_due_cny: 240 } }));
    const items = [{ id: 81, sale_quantity: 2 }, { cigar_id: 9, sale_unit: 'stick', quantity: 1, unit_price: '40.00' }];
    await expect(changeSalesItems(61, '5:0.00', items)).resolves.toMatchObject({ id: 61, amount_due_cny: 240 });
    expect(client.post).toHaveBeenLastCalledWith('/sales/orders/61/items/', { expected_revision: '5:0.00', items },
      expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
  });

  it('unwraps reconciliation responses for create and confirm', async () => {
    const payload = { account_id: 11, business_date: businessDate, actual_amount: '100.00', note: '' };
    client.post
      .mockReturnValueOnce(response({ reconciliation: { id: 71, status: 'pending' } }))
      .mockReturnValueOnce(response({ reconciliation: { id: 71, status: 'confirmed' } }));

    await expect(createReconciliation(payload)).resolves.toMatchObject({ id: 71, status: 'pending' });
    await expect(confirmReconciliation(71, '100.00')).resolves.toMatchObject({ id: 71, status: 'confirmed' });

    expect(client.post).toHaveBeenNthCalledWith(1, '/accounting/reconciliations/', payload, expect.anything());
    expect(client.post).toHaveBeenNthCalledWith(2, '/accounting/reconciliations/71/confirm/', { actual_amount: '100.00' }, expect.anything());
  });
  it('posts CNY or USDT to RUB with Decimal strings and an idempotency header', async () => {
    client.post.mockReturnValueOnce(response({ transaction: { id: 1 } }));

    await exchangeToRub({
      source_account_id: 11,
      rub_account_id: 22,
      source_amount: '100.00000000',
      rub_amount: '1200.00',
      business_date: businessDate,
    });

    expect(client.post).toHaveBeenCalledWith(
      '/accounting/exchanges/',
      {
        source_account_id: 11,
        rub_account_id: 22,
        source_amount: '100.00000000',
        rub_amount: '1200.00',
        business_date: businessDate,
      },
      expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }),
    );
  });

  it('分次换汇专用接口在断网后保留原编号，跨页面重试成功后清理，过期重试被拒绝', async () => {
    const payload = { source_account_id: 1, rub_account_id: 2, business_date: businessDate,
      source_amount: '14038.02', rub_amount: '180000',
      partial_payment: { total_cny: '14038.02', total_rub: '184600', handler_id: 7, counterparty: '卢布人' } };
    client.post.mockRejectedValueOnce(new Error('offline'));
    await expect(exchangeToRub(payload)).rejects.toThrow('offline');
    const pending = pendingIncomeRequest<typeof payload>(exchangeScope)!;
    expect(pending.payload).toEqual(payload);
    expect(client.post).toHaveBeenCalledWith('/accounting/exchanges/partial/', payload,
      { headers: { 'Idempotency-Key': pending.key } });
    await expect(exchangeToRub({ ...payload, rub_amount: '180010' })).rejects.toThrow('尚未确认');
    client.post.mockReturnValueOnce(response({ transaction: { id: 2 } }));
    await expect(exchangeToRub(pending.payload, pending.key)).rejects.toThrow('未能核实换汇凭证');
    client.post.mockReturnValueOnce(response({ transaction: { id: 2, partial_receipt: { due_rub: '4600' } } }));
    await exchangeToRub(pending.payload, pending.key);
    expect(client.post.mock.lastCall?.[2]).toEqual(client.post.mock.calls[0][2]);
    expect(pendingIncomeRequest(exchangeScope)).toBeNull();
    await expect(exchangeToRub(pending.payload, pending.key)).rejects.toThrow('已变更');
    expect(client.post).toHaveBeenCalledTimes(3);
  });

  it('异常汇率再次确认时沿用同一笔换汇的操作编号', async () => {
    const payload = { source_account_id: 1, rub_account_id: 3, source_amount: '100.00', rub_amount: '131.00', business_date: businessDate };
    const warning = { isAxiosError: true, response: { status: 409, data: { code: 'exchange_rate_confirmation_required' } } };
    client.post.mockRejectedValueOnce(warning).mockReturnValueOnce(response({ transaction: { id: 2 } }));
    await expect(exchangeToRub(payload)).rejects.toEqual(warning);
    expect(pendingIncomeRequest(exchangeScope)).toBeNull();
    const confirmed = { ...payload, rate_confirmation: 'verified-token' };
    await expect(exchangeToRub(confirmed)).resolves.toEqual({ id: 2 });
    expect(client.post).toHaveBeenLastCalledWith('/accounting/exchanges/', confirmed, client.post.mock.calls[0][2]);
  });

  it('reverses one exchange through its narrow action endpoint', async () => {
    client.post.mockReturnValueOnce(response({ transaction: { id: 31, source_type: 'ledger_reversal' } }));
    const payload = { business_date: businessDate, note: '换汇金额录错' };

    await expect(reverseExchange(17, payload)).resolves.toMatchObject({ id: 31 });

    expect(client.post).toHaveBeenCalledWith(
      '/accounting/exchanges/17/reverse/',
      payload,
      expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }),
    );
  });

  it('uses canonical purchase box fields for create and update', async () => {
    const item = {
      cigar_id: 7,
      box_size: 25,
      box_quantity: 2,
      unit_price_rub_per_box: '25000.00',
    };
    client.post.mockReturnValueOnce(response({ purchase_order: { id: 31 } }));
    client.patch.mockReturnValueOnce(response({ purchase_order: { id: 31, version: 2 } }));

    await createPurchaseOrder({ supplier_id: 3, business_date: businessDate, items: [item], note: '' });
    await updatePurchaseOrder(31, { expected_version: 1, items: [item], note: '' });

    expect(client.post).toHaveBeenCalledWith(
      '/accounting/purchases/',
      { supplier_id: 3, business_date: businessDate, items: [item], note: '' },
      expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }),
    );
    expect(client.patch).toHaveBeenCalledWith(
      '/accounting/purchases/31/',
      { expected_version: 1, items: [item], note: '' },
      expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }),
    );
  });

  it('supports one whole-order payment, receipt, and draft cancellation', async () => {
    client.post
      .mockReturnValueOnce(response({ purchase_order: { id: 31, status: 'in_transit' } }))
      .mockReturnValueOnce(response({ purchase_batches: [99] }))
      .mockReturnValueOnce(response({ purchase_order: { id: 32, status: 'cancelled' } }));

    await payPurchaseOrder(31, { rub_account_id: 22, business_date: businessDate });
    await receivePurchaseOrder(31, { business_date: businessDate, note: '' });
    await cancelPurchaseOrder(32, { expected_version: 1, note: '' });

    expect(client.post).toHaveBeenNthCalledWith(1, '/accounting/purchases/31/pay/', {
      rub_account_id: 22,
      business_date: businessDate,
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.post).toHaveBeenNthCalledWith(2, '/accounting/purchases/31/receive/', {
      business_date: businessDate,
      note: '',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.post).toHaveBeenNthCalledWith(3, '/accounting/purchases/32/cancel/', {
      expected_version: 1,
      note: '',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
  });

  it('posts an expense with category-specific account and Decimal amount', async () => {
    client.post.mockReturnValueOnce(response({ expense: { id: 41, amount_cny: '88.00' } }));

    await recordExpense({
      category: 'rent',
      amount: '88.00',
      fund_account_id: 11,
      business_date: businessDate,
      note: '八月房租',
    });

    expect(client.post).toHaveBeenCalledWith('/accounting/expenses/', {
      category: 'rent', amount: '88.00', fund_account_id: 11, business_date: businessDate, note: '八月房租',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
  });

  it('retries an expense refund with the same key and Decimal payload, and reads the original', async () => {
    const payload = { amount: '3000.01', fund_account_id: 12, business_date: businessDate, note: '退回部分工资' };
    client.post.mockRejectedValueOnce(new Error('network')).mockReturnValueOnce(response({ expense: { id: 41 } }));
    await expect(refundExpense(41, payload)).rejects.toThrow('network');
    await refundExpense(41, payload);
    expect(client.post.mock.calls[0]).toEqual(client.post.mock.calls[1]);
    expect(client.post).toHaveBeenLastCalledWith('/accounting/expenses/41/refund/', payload,
      expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    client.get.mockReturnValueOnce(response({ expense: { id: 41 } }));
    await expect(fetchAccountingExpense(41)).resolves.toEqual({ id: 41 });
    expect(client.get).toHaveBeenCalledWith('/accounting/expenses/41/');
  });

  it('uses dedicated idempotent endpoints for return, receipt reversal, adjustment reversal, and audit', async () => {
    client.post
      .mockReturnValueOnce(response({ sales_order: { id: 61, fulfillment_status: 'returned' } }))
      .mockReturnValueOnce(response({ purchase_order: { id: 31, status: 'in_transit' } }))
      .mockReturnValueOnce(response({ adjustment: { id: 7, reversed_at: '2026-08-15T00:00:00Z' } }));
    client.get.mockReturnValueOnce(response({ ok: true, issue_count: 0, issues: [] }));

    await returnSalesOrder(61, { business_date: businessDate, reason: '客户整单退货' });
    await reverseReceivedPurchaseOrder(31, { business_date: businessDate, note: '录入错误' });
    await reverseInventoryAdjustment(7, { business_date: businessDate, reason: '盘点复核' });
    await expect(fetchInventoryAudit()).resolves.toEqual({ ok: true, issue_count: 0, issues: [] });

    expect(client.post).toHaveBeenNthCalledWith(1, '/sales/orders/61/return/', {
      business_date: businessDate, reason: '客户整单退货',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.post).toHaveBeenNthCalledWith(2, '/accounting/purchases/31/reverse-receive/', {
      business_date: businessDate, note: '录入错误',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.post).toHaveBeenNthCalledWith(3, '/inventory/adjustments/7/reverse/', {
      business_date: businessDate, reason: '盘点复核',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.get).toHaveBeenCalledWith('/inventory/audit/');
  });

  it('supports dividend create, update, preview, and warning-confirm', async () => {
    client.post
      .mockReturnValueOnce(response({ dividend: { id: 51, status: 'draft' } }))
      .mockReturnValueOnce(response({
        preview: {
          retained_earnings_cny: '500.00',
          requested_cny: '1000.00',
          warning: {
            code: 'retained_earnings_exceeded',
            retained_earnings_cny: '500.00',
            requested_cny: '1000.00',
            fingerprint: 'fp',
          },
          warning_fingerprint: 'fp',
        },
      }))
      .mockReturnValueOnce(response({ dividend: { id: 51, status: 'confirmed' } }));
    client.patch.mockReturnValueOnce(response({ dividend: { id: 51, version: 2 } }));

    await createDividend({ total_cny: '1000.00', business_date: businessDate, note: '' });
    await updateDividend(51, {
      total_cny: '1000.00', partner_a_amount_cny: '500.00', partner_b_amount_cny: '500.00',
      partner_a_account_id: 11, partner_b_account_id: 12, expected_version: 1, note: '',
    });
    await previewDividend(51);
    await confirmDividend(51, { expected_version: 2, warning_fingerprint: 'fp', warning_ack: true });

    expect(client.post).toHaveBeenNthCalledWith(1, '/accounting/dividends/', {
      total_cny: '1000.00', business_date: businessDate, note: '',
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.patch).toHaveBeenCalledWith('/accounting/dividends/51/', expect.objectContaining({ expected_version: 1 }), expect.anything());
    expect(client.post).toHaveBeenNthCalledWith(2, '/accounting/dividends/51/preview/', {}, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    expect(client.post).toHaveBeenNthCalledWith(3, '/accounting/dividends/51/confirm/', {
      expected_version: 2, warning_fingerprint: 'fp', warning_ack: true,
    }, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
  });

  it('normalizes the stable error envelope without losing code or details', () => {
    expect(parseAccountingApiError({
      isAxiosError: true,
      response: { status: 409, data: { error: '余额不足', code: 'insufficient_balance', details: { account_id: '11' } } },
    })).toEqual({ code: 'insufficient_balance', message: '账户余额不足，请先补充余额或选择其他付款账户', details: { account_id: '11' }, status: 409 });
    expect(parseAccountingApiError(new Error('网络失败'))).toMatchObject({ code: 'unknown', message: '网络失败' });
  });

  it('keeps round allocation and cash payout separate, decimal strings and retry identity intact', async () => {
    const payload = { total_cny: '100.02', partner_a_id: 1, partner_b_id: 2, business_date: businessDate, note: '分配' };
    client.get.mockReturnValueOnce(response({ rounds: [], recipients: [], count: 0, next_page: null, legacy_dividends: [] }));
    await fetchDividendRounds(2);
    expect(client.get).toHaveBeenCalledWith('/accounting/dividend-rounds/', { params: { page: 2 } });
    client.post.mockReturnValueOnce(response({ preview: { warning_fingerprint: 'fp' } }));
    await previewDividendRound(payload);
    expect(client.post).toHaveBeenLastCalledWith('/accounting/dividend-rounds/preview/', payload);
    const confirm = { ...payload, warning_fingerprint: 'fp', warning_ack: true };
    client.post.mockReturnValueOnce(response({ round: { id: 8 } }));
    await expect(confirmDividendRound(confirm)).resolves.toEqual({ id: 8 });
    expect(client.post).toHaveBeenLastCalledWith('/accounting/dividend-rounds/confirm/', confirm, expect.objectContaining({ headers: { 'Idempotency-Key': expect.any(String) } }));
    const payout = { recipient_id: 1, fund_account_id: 3, amount_cny: '20.01', business_date: businessDate };
    client.post.mockRejectedValueOnce(new Error('network timeout')).mockReturnValueOnce(response({ round: { id: 8 }, payout: { id: 9 } }));
    await expect(recordDividendPayout(8, payout)).rejects.toThrow('network timeout');
    const key = client.post.mock.calls.slice(-1)[0]?.[2].headers['Idempotency-Key'];
    await recordDividendPayout(8, payout);
    expect(client.post).toHaveBeenLastCalledWith('/accounting/dividend-rounds/8/payouts/', payout, { headers: { 'Idempotency-Key': key } });
  });
});
