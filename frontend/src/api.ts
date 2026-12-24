import type { ExchangeActionPayload, AccountingExpense, ExpenseRefundPayload, FundReceipt, FundReceiptPayload, FundReceiptsResponse, OtherIncome, OtherIncomePayload, OtherIncomesResponse } from './types';
import { privnoteDeviceHeaders } from './api/privnoteAccess';
import { exchangeScope, incomeCreateScope, incomeReverseScope, type IncomeWriteOptions, writeIncomeRequest } from './features/accounting/incomeRequests';
import type { HistoryRange } from './types';
import axios from 'axios';
import type {
  PriceSnapshot, PriceHistoryResponse, Source, AlertItem, CigarListItem,
  BrandListResponse, BrandDetailResponse, CigarDetailResponse,
  InventoryResponse, PrivnoteResponse,
  PaymentMethod, SearchCigarResult, InventoryViewData,
  CustomerResult, CustomerAddress, ShippingAddress, ShippingSelection, SalesCustomer, SalesCustomerDirectory, QuoteProduct, RecentChangesResponse,
  SalesOrder, SalesOrderListResponse, PaymentOrder, SalesOrderPayload, ConfirmedOrderItemInput, FundAccount, MonthlyProfitReport, MonthlyBusinessReport, PaymentSubmission,
  AccountingSummary, AccountingDashboard, DashboardMonthSnapshot, Reconciliation,
  Day1State,
} from './types';
import { writeWithIdempotency, acquireIdempotencyKey, isRetryableWriteError, releaseIdempotencyKey } from './api/idempotency';
import type { DividendRound, DividendRoundsResponse, DividendRoundPayload, DividendRoundConfirmPayload, DividendPayoutPayload, DividendPayout, PaidDividendPayload } from './types';

import type { AccountingActionsResponse, InventoryPurchaseDirectory, PurchaseAction, PurchaseActionCreatePayload, PurchaseActionUpdatePayload, PurchasePayPayload, PurchaseReceivePayload, PurchaseCancelPayload, PurchaseSupplier, ExpenseActionPayload, AccountingExpensesResponse, AccountingTransaction, AccountingTransactionsResponse, DividendAction, DividendPreview, DividendCreatePayload, DividendUpdatePayload, DividendConfirmPayload, AccountingApiError } from './types';
function getCSRFToken(): string {
  const match = typeof document === 'undefined' ? null : document.cookie.match(/csrftoken=([^;]+)/);
  return match ? match[1] : '';
}

export const API_CLIENT_CONFIG = {
  baseURL: '/api',
  // Django login rotates the CSRF token. Axios reads this cookie for every
  // unsafe request instead of freezing the pre-login token at module load.
  xsrfCookieName: 'csrftoken',
  xsrfHeaderName: 'X-CSRFToken',
};

const api = axios.create(API_CLIENT_CONFIG);

export function apiErrorMessage(error: unknown, fallback = '操作失败，请稍后重试'): string {
  const insufficientBalance = '账户余额不足，请先补充余额或选择其他付款账户';
  if (axios.isAxiosError(error)) {
    const message = error.response?.data?.error;
    if (error.response?.data?.code === 'insufficient_balance' || message === 'insufficient_balance') return insufficientBalance;
    if (typeof message === 'string' && message) return message;
  }
  if (error instanceof Error && error.message === 'insufficient_balance') return insufficientBalance;
  return error instanceof Error && error.message ? error.message : fallback;
}

// DRF 列表可能直接返回数组，也可能包装在 results 中；其他形状安全降级为空数组。
function unwrapResults<T>(value: unknown): T[] {
  if (Array.isArray(value)) return value as T[];
  if (!value || typeof value !== 'object' || !('results' in value)) return [];
  const results = value.results;
  return Array.isArray(results) ? results as T[] : [];
}

// 员工内部价格，客户文档单独读取对外报价。
import type { Batch, Directory, HistoryEntry, Spec } from './features/pricing/pricing';
import type { PriceBook } from './features/pricing/references';

export const fetchPricing = (): Promise<Directory> => api.get('/product-prices/').then(r => r.data);
export const fetchPriceBook = (): Promise<PriceBook> => api.get('/product-prices/', { params: { references: 1 } }).then(r => r.data);
export const fetchPricingHistory = (id: string): Promise<HistoryEntry[]> =>
  api.get('/product-prices/', { params: { history: id } }).then(r => r.data.history);
export function savePricing(specs: Spec[]): Promise<Batch> {
  const rows = specs.map(({ cigarId, boxQty, version, wholesale, retail, rub, active, presale, ord }) =>
    ({ cigarId, boxQty, version, wholesale, retail, rub, active, presale, ord }));
  return writeWithIdempotency<Batch>('product-prices', { rows }, config => api.post('/product-prices/', { rows }, config));
}

// Price tracker APIs
export const fetchSources = (): Promise<Source[]> =>
  api.get<unknown>('/prices/sources/').then(r => unwrapResults<Source>(r.data));

export const fetchLatestPrices = (): Promise<PriceSnapshot[]> =>
  api.get<unknown>('/prices/snapshots/latest/').then(r => unwrapResults<PriceSnapshot>(r.data));

export const fetchPriceHistory = (cigarId: string, days: HistoryRange = 30, source?: string): Promise<PriceHistoryResponse> =>
  api.get<PriceHistoryResponse>('/prices/snapshots/history/', { params: { cigar_id: cigarId, days, source: source || undefined } }).then(r => r.data);

export const fetchAlerts = (): Promise<AlertItem[]> =>
  api.get<unknown>('/prices/alerts/').then(r => unwrapResults<AlertItem>(r.data));
export const createAlert = (data: unknown) => api.post('/prices/alerts/', data).then(r => r.data);
export const updateAlert = (id: number, data: unknown) => api.patch(`/prices/alerts/${id}/`, data).then(r => r.data);
export const deleteAlert = (id: number) => api.delete(`/prices/alerts/${id}/`).then(r => r.data);

export const fetchAggregatedPrices = (params = {} as Record<string, string>): Promise<CigarListItem[]> =>
  api.get<unknown>('/prices/snapshots/list/', { params }).then(r => unwrapResults<CigarListItem>(r.data));

export const fetchRecentChanges = (): Promise<RecentChangesResponse> =>
  api.get<RecentChangesResponse>('/prices/snapshots/changes/').then(r => r.data);

// Catalog APIs
export const fetchBrandList = (): Promise<BrandListResponse> =>
  api.get('/brands/').then(r => r.data);

export const fetchBrandDetail = (slug: string): Promise<BrandDetailResponse> =>
  api.get(`/brands/${slug}/`).then(r => r.data);

export const fetchCigarDetail = (id: string | number): Promise<CigarDetailResponse> =>
  api.get(`/cigars/${id}/`).then(r => r.data);

// Inventory API
export const fetchInventory = (params?: { brand?: string; q?: string }): Promise<InventoryResponse> =>
  api.get('/inventory/', { params }).then(r => r.data);

// Sales order workflow APIs. Equivalent pending writes share an idempotency key.
export const fetchSalesOrders = (params?: { q?: string; fulfillment_status?: string; payment_status?: string; date_from?: string; date_to?: string; limit?: number }): Promise<SalesOrder[]> =>
  api.get('/sales/orders/', { params }).then(r => r.data.results || []);

export const fetchSalesOrderList = (params?: { page?: number; review_only?: number; recent_only?: number; q?: string; fulfillment_status?: string; payment_status?: string; date_from?: string; date_to?: string; limit?: number }): Promise<SalesOrderListResponse> =>
  api.get('/sales/orders/', { params }).then(r => r.data);

export const fetchSalesCustomers = (q = ''): Promise<CustomerResult[]> =>
  api.get('/sales/customers/', { params: { q } }).then(r => r.data.results || []);

export const fetchSalesCustomerDirectory = (params?: {
  q?: string;
  activity?: 'all' | 'with_orders' | 'without_orders' | 'recent';
  limit?: number;
}): Promise<SalesCustomerDirectory> =>
  api.get('/sales/customers/', { params }).then(r => r.data);

export const fetchSalesCustomer = (id: number): Promise<SalesCustomer> =>
  api.get(`/sales/customers/${id}/`).then(r => r.data.customer);

export const createSalesCustomer = (payload: { name: string; phone: string; remark: string }): Promise<SalesCustomer> =>
  writeWithIdempotency<{ customer: SalesCustomer }>('create-sales-customer', payload, config =>
    api.post('/sales/customers/', payload, config),
  ).then(r => r.customer);

export const updateSalesCustomer = (id: number, payload: { name: string; phone: string; remark: string }): Promise<SalesCustomer> =>
  writeWithIdempotency<{ customer: SalesCustomer }>(`update-sales-customer-${id}`, payload, config =>
    api.patch(`/sales/customers/${id}/`, payload, config),
  ).then(r => r.customer);

export const deleteSalesCustomer = (id: number): Promise<SalesCustomer> =>
  writeWithIdempotency<{ customer: SalesCustomer }>(`delete-sales-customer-${id}`, {}, config =>
    api.delete(`/sales/customers/${id}/`, { ...config, data: {} }),
  ).then(r => r.customer);

const addressPath = (id: number) => `/sales/customers/${id}/addresses/`;

export const fetchCustomerAddresses = (id: number): Promise<CustomerAddress[]> =>
  api.get(addressPath(id)).then(r => r.data.results);

export const addCustomerAddress = (id: number, payload: ShippingAddress & { is_default: boolean }) =>
  writeWithIdempotency(`add-address-${id}`, payload, config => api.post(addressPath(id), payload, config));

export const editCustomerAddress = (id: number, row: CustomerAddress, changes: ShippingAddress | { is_default: true }) => {
  const body = { ...changes, updated_at: row.updated_at };
  return writeWithIdempotency(`edit-address-${id}-${row.id}`, body, config =>
    api.patch(`${addressPath(id)}${row.id}/`, body, config));
};

export const deleteCustomerAddress = (id: number, row: CustomerAddress) => {
  const data = { updated_at: row.updated_at };
  return writeWithIdempotency(`delete-address-${id}-${row.id}`, data, config =>
    api.delete(`${addressPath(id)}${row.id}/`, { ...config, data }));
};

export const fetchSalesOrder = (id: number): Promise<SalesOrder> =>
  api.get(`/sales/orders/${id}/`).then(r => r.data.sales_order);

export const createSalesOrder = (payload: SalesOrderPayload): Promise<SalesOrder> =>
  writeWithIdempotency<{ sales_order: SalesOrder }>('create-sales-order', payload, config =>
    api.post('/sales/orders/', payload, config),
  ).then(r => r.sales_order);

export const updateSalesOrder = (id: number, payload: SalesOrderPayload): Promise<SalesOrder> =>
  writeWithIdempotency<{ sales_order: SalesOrder }>(`update-sales-order-${id}`, payload, config =>
    api.patch(`/sales/orders/${id}/`, payload, config),
  ).then(r => r.sales_order);

const salesAction = (id: number, action: string, payload: Record<string, unknown> = {}): Promise<SalesOrder> =>
  writeWithIdempotency<{ sales_order: SalesOrder }>(`${action}-sales-order-${id}`, payload, config =>
    api.post(`/sales/orders/${id}/${action}/`, payload, config),
  ).then(r => r.sales_order);

export const confirmSalesOrder = (id: number): Promise<SalesOrder> => salesAction(id, 'confirm');
export const changeShippingAddress = (id: number, shipping_address: ShippingSelection, expected_revision: number | string, business_date: string) =>
  salesAction(id, 'shipping-address', { shipping_address, expected_revision, business_date });
export const changeSalesItems = (id: number, expected_revision: string, items: ConfirmedOrderItemInput[]) =>
  salesAction(id, 'items', { expected_revision, items });
export const changeSalesPrices = (id: number, expected_revision: string, items: { id: number; unit_price: string }[]) =>
  salesAction(id, 'prices', { expected_revision, items });
export const cancelSalesOrder = (id: number): Promise<SalesOrder> => salesAction(id, 'cancel');
export const shipSalesOrder = (id: number, business_date: string, expected_revision?: string): Promise<SalesOrder> =>
  salesAction(id, 'ship', { business_date, ...(expected_revision ? { expected_revision } : {}) });
export const changeSalesCharge = (id: number, payload: {
  expected_revision: string | number; business_date: string; charge: { payer: 'customer' | 'company'; fee: string };
}) => salesAction(id, 'customer-charge', payload);
export const dispatchSalesItems = (id: number, payload: {
  expected_revision: string; business_date: string; items: { id: number; quantity: number }[];
  charge?: { payer: 'customer' | 'company'; fee: string };
}) => salesAction(id, 'dispatch', payload);
export const payDispatchCost = (id: number, payload: import('./types').DispatchExpense & {
  business_date: string; batch_id: number;
}) => salesAction(id, 'dispatch-cost', { ...payload });
export const adjustSalesRemainder = (id: number, payload: {
  business_date: string; expected_revision: string; items: { id: number; quantity: number }[];
}) => salesAction(id, 'adjust-remainder', payload);
export const refundSalesDifference = (id: number, payload: {
  business_date: string; expected_revision: string; fund_account_id: number;
}) => salesAction(id, 'refund-difference', payload);
export const prepareSalesPreorder = (id: number, business_date: string): Promise<SalesOrder> => salesAction(id, 'prepare-preorder', { business_date });
export const fetchPreorderSource = (id: number): Promise<import('./types').PreorderSource> => api.get(`/sales/preorder-sources/${id}/`).then(response => response.data);
export const receiveSalesOrder = (id: number, payload: { amount_cny: string; fund_account_id: number; business_date: string }): Promise<SalesOrder> => salesAction(id, 'receive', payload);
export const withdrawSalesOrderReceipt = (id: number, payload: { business_date: string; reason: string; sales_receipt_id?: number }): Promise<SalesOrder> => salesAction(id, 'withdraw-receipt', payload);
export const refundSalesOrder = (id: number, business_date: string): Promise<SalesOrder> => salesAction(id, 'refund', { business_date });
export const recordSalesTransportCost = (id: number, payload: { actual_cost_cny: string; fund_account_id: number; business_date: string }): Promise<SalesOrder> => salesAction(id, 'transport-cost', payload);
export const returnSalesOrder = (id: number, payload: { business_date: string; reason: string }): Promise<SalesOrder> => salesAction(id, 'return', payload);

export const fetchAccountingDashboard = (): Promise<AccountingDashboard> =>
  api.get('/accounting/dashboard/').then(r => r.data);

export const fetchDashboardMonthStats = (month: string): Promise<DashboardMonthSnapshot> =>
  api.get('/accounting/reports/dashboard-stats/', { params: { month } }).then(r => r.data);

export const fetchDay1State = (): Promise<Day1State> =>
  api.get('/accounting/day1/').then(r => r.data);

export function day1WriteHeaders(version: number, idempotencyKey?: string): Record<string, string> {
  const headers: Record<string, string> = { 'If-Match': String(version) };
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  return headers;
}

export const saveDay1Draft = (payload: unknown, version: number): Promise<Day1State> =>
  api.put('/accounting/day1/draft/', payload, { headers: day1WriteHeaders(version) }).then(r => r.data);

export const confirmDay1 = (version: number, idempotencyKey: string): Promise<Day1State> =>
  api.post('/accounting/day1/confirm/', { version }, { headers: day1WriteHeaders(version, idempotencyKey) }).then(r => r.data);

export function day1ErrorMessage(error: unknown, fallback = 'Day 1 保存失败，请稍后重试'): string {
  if (axios.isAxiosError(error)) {
    if (error.response?.status === 409 && error.response.data?.code === 'version_conflict') return '另一位经营者已更新，请刷新';
    const message = error.response?.data?.error;
    if (typeof message === 'string' && message) return message;
  }
  return error instanceof Error && error.message ? error.message : fallback;
}

export function day1ValidationDetails(error: unknown): Record<string, string> {
  if (!axios.isAxiosError(error)) return {};
  const details = error.response?.data?.details;
  if (!details || typeof details !== 'object' || Array.isArray(details)) return {};
  return Object.fromEntries(Object.entries(details).map(([key, value]) => [
    key,
    Array.isArray(value) ? value.join('、') : String(value),
  ]));
}

export function clearDay1ValidationDetails(details: Record<string, string>, prefix: string): Record<string, string> {
  return Object.fromEntries(Object.entries(details).filter(([key]) => key !== prefix && !key.startsWith(prefix + '[') && !key.startsWith(prefix + '.')));
}

export const fetchAccountingAccounts = (): Promise<FundAccount[]> =>
  api.get('/accounting/accounts/').then(r => r.data.accounts || []);

export const fetchFundReceipts = (page = 1): Promise<FundReceiptsResponse> =>
  api.get('/accounting/fund-receipts/', { params: { page } }).then(r => r.data);

export const fetchLoanRegister = (): Promise<import('./types').LoanRegister> =>
  api.get<import('./types').LoanRegister>('/accounting/loans/').then(({ data }) => {
    if (!Array.isArray(data?.loans) || !Array.isArray(data.handlers) || !Array.isArray(data.receipts)
      || typeof data.initialized !== 'boolean') throw new Error('借款台账数据不完整，请重新加载');
    return data;
  });

export const recordOperatingLoan = (payload: Record<string, unknown>, options?: IncomeWriteOptions) =>
  writeIncomeRequest<{ command_id: number }, typeof payload>('operating-loan', payload, config =>
    api.post('/accounting/loans/', payload, config), options);

export const fetchAccountingActivity = (month: string, page: number, scope?: { accountId: number; through: string }): Promise<{
  transactions: (AccountingTransaction & { label: string })[]; next_page: number | null;
}> => api.get('/accounting/transactions/', { params: {
  activity: '1', page, limit: 20, account_id: scope?.accountId, business_date_from: scope ? undefined : month + '-01',
  business_date_to: scope?.through ?? new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5)), 0)).toISOString().slice(0, 10),
} }).then(response => response.data);

export const recordDividendIncomeOffset = (roundId: number, payload: Omit<DividendPayoutPayload, 'fund_account_id'> & { income_reference: string }) => {
  const body = { ...payload, confirmed_unrecognized_income: true, agent_source: 'accounting-workbench' };
  return writeWithIdempotency('dividend-income-offset-' + roundId, body, config =>
    api.post('/accounting/dividend-rounds/' + roundId + '/income-offset/', body, config));
};

export const fetchOtherIncomes = (month: string, page = 1): Promise<OtherIncomesResponse> =>
  api.get('/accounting/other-incomes/', { params: { month, page } }).then(r => r.data);

export const fetchOtherIncome = (id: number): Promise<OtherIncome> =>
  api.get(`/accounting/other-incomes/${id}/`).then(r => r.data.income);

export const recordOtherIncome = (payload: OtherIncomePayload): Promise<OtherIncome> =>
  writeIncomeRequest<{ income: OtherIncome }, OtherIncomePayload>(incomeCreateScope, payload, config =>
    api.post('/accounting/other-incomes/', payload, config),
  ).then(r => r.income);

export const reverseOtherIncome = (id: number, payload: { business_date: string; note: string }): Promise<OtherIncome> =>
  writeIncomeRequest<{ income: OtherIncome }, typeof payload>(incomeReverseScope(id), payload, config =>
    api.post(`/accounting/other-incomes/${id}/reverse/`, payload, config),
  ).then(r => r.income);

export const recordFundReceipt = (payload: FundReceiptPayload): Promise<FundReceipt> =>
  writeWithIdempotency<{ receipt: FundReceipt }>('record-fund-receipt', payload, config =>
    api.post('/accounting/fund-receipts/', payload, config),
  ).then(r => r.receipt);


export const createAccountingAccount = (payload: { name: string; currency: string }): Promise<FundAccount> =>
  writeWithIdempotency<{ account: FundAccount }>('create-account', payload, config =>
    api.post('/accounting/accounts/', payload, config),
  ).then(r => r.account);

export const updateAccountingAccount = (id: number, payload: { name?: string; is_active?: boolean }): Promise<FundAccount> =>
  writeWithIdempotency<{ account: FundAccount }>(`update-account-${id}`, payload, config =>
    api.patch(`/accounting/accounts/${id}/`, payload, config),
  ).then(r => r.account);
export const fetchAccountingSummary = (asOf: string): Promise<AccountingSummary> =>
  api.get('/accounting/reports/summary/', { params: { as_of: asOf } }).then(r => r.data);

export const fetchMonthlyProfit = (month: string): Promise<MonthlyProfitReport> =>
  api.get('/accounting/reports/monthly-profit/', { params: { month } }).then(r => r.data);

export const fetchMonthlyBusinessReport = (month: string): Promise<MonthlyBusinessReport> =>
  api.get('/accounting/reports/monthly-business/', { params: { month } }).then(r => r.data);

export const fetchReconciliations = (status: 'pending' | 'confirmed', page: number, month?: string) =>
  api.get<{ reconciliations: Reconciliation[]; next_page: number | null }>('/accounting/reconciliations/', {
    params: { status, page, month, limit: status === 'pending' ? 3 : 20 },
  }).then(r => r.data);

export const previewReconciliation = (account_id: number, business_date: string): Promise<{
  system_amount: string; reconciliation: Reconciliation | null;
}> => api.get('/accounting/reconciliations/', { params: { account_id, business_date } }).then(r => r.data);

export const createReconciliation = (payload: { confirm_if_matched?: boolean; account_id: number; business_date: string; actual_amount: string; note: string }): Promise<Reconciliation> =>
  writeWithIdempotency<{ reconciliation: Reconciliation }>('create-reconciliation', payload, config =>
    api.post('/accounting/reconciliations/', payload, config),
  ).then(r => r.reconciliation);

export const confirmReconciliation = (id: number, actual_amount: string): Promise<Reconciliation> =>
  writeWithIdempotency<{ reconciliation: Reconciliation }>(`confirm-reconciliation-${id}`, { actual_amount }, config =>
    api.post(`/accounting/reconciliations/${id}/confirm/`, { actual_amount }, config),
  ).then(r => r.reconciliation);

// Accounting action helpers.
export const fetchAccountingActions = (): Promise<AccountingActionsResponse> =>
  api.get('/accounting/actions/').then(r => r.data);
export const fetchAccountingExpenses = (month?: string, page = 1): Promise<AccountingExpensesResponse> =>
  api.get('/accounting/expenses/', { params: { month, limit: 100, page } }).then(r => r.data);

export const fetchAccountingExpense = (id: number): Promise<AccountingExpense> =>
  api.get(`/accounting/expenses/${id}/`).then(r => r.data.expense);

export const refundExpense = (id: number, payload: ExpenseRefundPayload): Promise<AccountingExpense> =>
  writeWithIdempotency<{ expense: AccountingExpense }>(`refund-expense-${id}`, payload, config =>
    api.post(`/accounting/expenses/${id}/refund/`, payload, config),
  ).then(r => r.expense);

export const fetchAccountingExchangeTransactions = (month: string, page = 1): Promise<AccountingTransactionsResponse> => {
  const year = month ? Number(month.slice(0, 4)) : NaN;
  const monthNumber = month ? Number(month.slice(5, 7)) : NaN;
  const dateFrom = month ? `${month}-01` : undefined;
  const dateTo = month && Number.isFinite(year) && Number.isFinite(monthNumber)
    ? new Date(Date.UTC(year, monthNumber, 0)).toISOString().slice(0, 10)
    : undefined;
  return api.get<AccountingTransactionsResponse>('/accounting/transactions/', {
    params: { transaction_type: 'exchange', business_date_from: dateFrom, business_date_to: dateTo, page, limit: 20 },
  }).then(response => response.data);
};

export const reverseExpense = (id: number, payload: { business_date: string; note: string }): Promise<unknown> =>
  writeWithIdempotency<{ expense: unknown }>(`reverse-expense-${id}`, payload, config =>
    api.post(`/accounting/expenses/${id}/reverse/`, payload, config),
  ).then(r => r.expense);

export const fetchInventoryPurchases = (params?: {
  q?: string;
  status?: string;
  date_from?: string;
  date_to?: string;
  limit?: number;
}): Promise<InventoryPurchaseDirectory> =>
  api.get('/inventory/purchases/', { params }).then(r => r.data);

export const fetchInventoryPurchase = (id: number): Promise<PurchaseAction> =>
  api.get(`/inventory/purchases/${id}/`).then(r => r.data.purchase_order);

export const searchPurchaseSuppliers = (q = ''): Promise<PurchaseSupplier[]> =>
  api.get('/inventory/suppliers/', { params: { q } }).then(r => r.data.results || []);

export const createPurchaseSupplier = (payload: { name: string; phone: string }): Promise<PurchaseSupplier> =>
  writeWithIdempotency<{ supplier: PurchaseSupplier }>('create-purchase-supplier', payload, config =>
    api.post('/inventory/suppliers/', payload, config),
  ).then(r => r.supplier);

// A rate warning confirms that nothing was posted. The signed confirmation still
// needs the original key, but the operator may freely edit or abandon this draft.
const warnedExchanges = new Map<string, string>();
export const exchangeToRub = async (payload: ExchangeActionPayload, retryKey?: string) => {
  const { rate_confirmation, ...exchange } = payload;
  const url = exchange.partial_payment ? '/accounting/exchanges/partial/' : '/accounting/exchanges/';
  const draft = JSON.stringify(exchange);
  let usedKey = '';
  const result = await writeIncomeRequest(exchangeScope, exchange, async config => {
    const response = await api.post<{ transaction: AccountingTransaction }>(url, payload, config);
    const entry = response.data.transaction;
    if (!entry?.id || (exchange.partial_payment && !entry.partial_payment && !entry.partial_receipt)) {
      throw new Error('未能核实换汇凭证，请使用原操作重试。');
    }
    return response;
  }, {
    retryKey,
    initialKey: rate_confirmation ? warnedExchanges.get(draft) : undefined,
    onKey: key => { usedKey = key; },
    isDefiniteRejection: error => {
      if (!axios.isAxiosError(error) || error.response?.data?.code !== 'exchange_rate_confirmation_required') return false;
      warnedExchanges.set(draft, usedKey);
      return true;
    },
  });
  warnedExchanges.delete(draft);
  return result.transaction;
};

export const reverseExchange = (id: number, payload: { business_date: string; note: string }): Promise<AccountingTransaction> =>
  writeWithIdempotency<{ transaction: AccountingTransaction }>(`reverse-exchange-${id}`, payload, config =>
    api.post(`/accounting/exchanges/${id}/reverse/`, payload, config),
  ).then(r => r.transaction);

export const createPurchaseOrder = (payload: PurchaseActionCreatePayload): Promise<PurchaseAction> =>
  writeWithIdempotency<{ purchase_order: PurchaseAction }>('create-purchase-order', payload, config =>
    api.post('/accounting/purchases/', payload, config),
  ).then(r => r.purchase_order);

export const updatePurchaseOrder = (id: number, payload: PurchaseActionUpdatePayload): Promise<PurchaseAction> =>
  writeWithIdempotency<{ purchase_order: PurchaseAction }>(`update-purchase-order-${id}`, payload, config =>
    api.patch(`/accounting/purchases/${id}/`, payload, config),
  ).then(r => r.purchase_order);

export const payPurchaseOrder = (id: number, payload: PurchasePayPayload): Promise<PurchaseAction> =>
  writeWithIdempotency<{ purchase_order: PurchaseAction }>(`pay-purchase-order-${id}`, payload, config =>
    api.post(`/accounting/purchases/${id}/pay/`, payload, config),
  ).then(r => r.purchase_order);

export const receivePurchaseOrder = (id: number, payload: PurchaseReceivePayload): Promise<number[]> =>
  writeWithIdempotency<{ purchase_batches: number[] }>(`receive-purchase-order-${id}`, payload, config =>
    api.post(`/accounting/purchases/${id}/receive/`, payload, config),
  ).then(r => r.purchase_batches);

export const cancelPurchaseOrder = (id: number, payload: PurchaseCancelPayload): Promise<PurchaseAction> =>
  writeWithIdempotency<{ purchase_order: PurchaseAction }>(`cancel-purchase-order-${id}`, payload, config =>
    api.post(`/accounting/purchases/${id}/cancel/`, payload, config),
  ).then(r => r.purchase_order);

export const reverseReceivedPurchaseOrder = (id: number, payload: { business_date: string; note: string }): Promise<PurchaseAction> =>
  writeWithIdempotency<{ purchase_order: PurchaseAction }>(`reverse-receive-purchase-order-${id}`, payload, config =>
    api.post(`/accounting/purchases/${id}/reverse-receive/`, payload, config),
  ).then(r => r.purchase_order);

export const reverseInventoryAdjustment = (id: number, payload: { business_date: string; reason: string }): Promise<unknown> =>
  writeWithIdempotency<{ adjustment: unknown }>(`reverse-inventory-adjustment-${id}`, payload, config =>
    api.post(`/inventory/adjustments/${id}/reverse/`, payload, config),
  ).then(r => r.adjustment);

export interface InventoryAuditIssue {
  batch_id?: number;
  code?: string;
  message?: string;
  [key: string]: unknown;
}

export interface InventoryAuditResult {
  ok: boolean;
  issue_count: number;
  issues: InventoryAuditIssue[];
  recent_adjustments?: InventoryAdjustmentSummary[];
}

export interface InventoryAdjustmentSummary {
  id: number;
  cigar_id: number;
  cigar_name: string;
  quantity_delta: number;
  inventory_form: string;
  business_date: string;
  reason: string;
  reversed_at: string | null;
  can_reverse: boolean;
}

export const fetchInventoryAudit = (): Promise<InventoryAuditResult> =>
  api.get<InventoryAuditResult>('/inventory/audit/').then(r => r.data);

export const recordExpense = (payload: ExpenseActionPayload): Promise<unknown> =>
  writeWithIdempotency<{ expense: unknown }>('record-expense', payload, config =>
    api.post('/accounting/expenses/', payload, config),
  ).then(r => r.expense);

export const createDividend = (payload: DividendCreatePayload): Promise<DividendAction> =>
  writeWithIdempotency<{ dividend: DividendAction }>('create-dividend', payload, config =>
    api.post('/accounting/dividends/', payload, config),
  ).then(r => r.dividend);

export const updateDividend = (id: number, payload: DividendUpdatePayload): Promise<DividendAction> =>
  writeWithIdempotency<{ dividend: DividendAction }>(`update-dividend-${id}`, payload, config =>
    api.patch(`/accounting/dividends/${id}/`, payload, config),
  ).then(r => r.dividend);

export const previewDividend = (id: number): Promise<DividendPreview> =>
  writeWithIdempotency<{ preview: DividendPreview }>(`preview-dividend-${id}`, {}, config =>
    api.post(`/accounting/dividends/${id}/preview/`, {}, config),
  ).then(r => r.preview);

export const confirmDividend = (id: number, payload: DividendConfirmPayload): Promise<DividendAction> =>
  writeWithIdempotency<{ dividend: DividendAction }>(`confirm-dividend-${id}`, payload, config =>
    api.post(`/accounting/dividends/${id}/confirm/`, payload, config),
  ).then(r => r.dividend);

export function parseAccountingApiError(error: unknown): AccountingApiError {
  if (axios.isAxiosError(error)) {
    const response = error.response;
    const data = response?.data as { error?: unknown; code?: unknown; details?: unknown } | undefined;
    const details = data?.details && typeof data.details === 'object' && !Array.isArray(data.details)
      ? data.details as Record<string, unknown> : undefined;
    return {
      code: typeof data?.code === 'string' && data.code ? data.code : 'unknown',
      message: data?.code === 'insufficient_balance' || data?.error === 'insufficient_balance'
        ? apiErrorMessage(error)
        : typeof data?.error === 'string' && data.error ? data.error : '账务动作失败，请稍后重试',
      ...(details ? { details } : {}),
      ...(typeof response?.status === 'number' ? { status: response.status } : {}),
    };
  }
  return {
    code: 'unknown',
    message: apiErrorMessage(error, '账务动作失败，请稍后重试'),
  };
}

export const fetchDividendRounds = (page = 1, month?: string): Promise<DividendRoundsResponse> =>
  api.get('/accounting/dividend-rounds/', { params: { page, ...(month ? { month } : {}) } }).then(r => r.data);

export const recordPaidDividend = (payload: PaidDividendPayload): Promise<DividendRound> =>
  writeWithIdempotency<{ round: DividendRound }>('record-paid-dividend', payload, config =>
    api.post('/accounting/dividend-rounds/record/', payload, config),
  ).then(r => r.round);

export const previewDividendRound = (payload: DividendRoundPayload): Promise<DividendPreview> =>
  api.post('/accounting/dividend-rounds/preview/', payload).then(r => r.data.preview);

export const confirmDividendRound = (payload: DividendRoundConfirmPayload): Promise<DividendRound> =>
  writeWithIdempotency<{ round: DividendRound }>('confirm-dividend-round', payload, config =>
    api.post('/accounting/dividend-rounds/confirm/', payload, config),
  ).then(r => r.round);

export const recordDividendPayout = (id: number, payload: DividendPayoutPayload): Promise<{ round: DividendRound; payout: DividendPayout }> =>
  writeWithIdempotency<{ round: DividendRound; payout: DividendPayout }>(`dividend-payout-${id}`, payload, config =>
    api.post(`/accounting/dividend-rounds/${id}/payouts/`, payload, config),
  );

// Privnote APIs
interface CreatePrivnoteResponse {
  url: string;
  token: string;
}

function isCreatePrivnoteResponse(value: unknown): value is CreatePrivnoteResponse {
  return Boolean(
    value
    && typeof value === 'object'
    && 'url' in value
    && typeof value.url === 'string'
    && 'token' in value
    && typeof value.token === 'string',
  );
}

function privnoteErrorMessage(value: unknown): string | null {
  if (!value || typeof value !== 'object' || !('error' in value)) return null;
  return typeof value.error === 'string' && value.error ? value.error : null;
}

export const fetchPrivnote = async (token: string): Promise<PrivnoteResponse> =>
  api.get(`/privnote/${token}/`, { headers: await privnoteDeviceHeaders() }).then(r => r.data);

export const verifyPrivnotePassword = async (token: string, password: string): Promise<PrivnoteResponse> =>
  api.post(`/privnote/${token}/`, { password }, { headers: await privnoteDeviceHeaders() }).then(r => r.data);

export const createPrivnote = async (data: FormData): Promise<CreatePrivnoteResponse> => {
  const payload = Object.fromEntries(Array.from(data.entries()).map(([key, value]) => [
    key,
    value instanceof File ? { name: value.name, size: value.size, modified: value.lastModified } : String(value),
  ]));
  // Server-side creation idempotency is implemented only for the payment
  // workflow. Do not promise retry safety for legacy note types yet.
  const paymentRequest = data.get('note_type') === 'payment';
  const key = paymentRequest ? acquireIdempotencyKey('create-privnote', payload) : '';
  try {
    const response = await fetch('/privnote/create/', {
      method: 'POST', body: data, credentials: 'same-origin',
      headers: {
        'X-CSRFToken': getCSRFToken(),
        ...(key ? { 'Idempotency-Key': key } : {}),
      },
    });
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      if (!response.ok) throw new Error('私密链接创建失败，请稍后重试');
      throw new Error('服务器返回格式错误');
    }
    if (!response.ok) {
      const existing = body && typeof body === 'object' && 'payment_note' in body
        ? body.payment_note : null;
      // A concurrent click (or a fresh request after a lost response) can
      // discover the same still-valid link.  It is a successful outcome for
      // the order UI, not an error requiring the user to rebuild the form.
      if (response.status === 409 && isCreatePrivnoteResponse(existing)) {
        if (paymentRequest) releaseIdempotencyKey('create-privnote', payload);
        return existing;
      }
      throw new Error(privnoteErrorMessage(body) || '私密链接创建失败');
    }
    if (!isCreatePrivnoteResponse(body)) throw new Error('服务器返回格式错误');
    if (paymentRequest) releaseIdempotencyKey('create-privnote', payload);
    return body;
  } catch (error) {
    if (paymentRequest && !isRetryableWriteError(error)) releaseIdempotencyKey('create-privnote', payload);
    throw error;
  }
};

export const submitPaymentEvidence = async (token: string, files: File[], idempotencyKey: string): Promise<PaymentSubmission> => {
  const form = new FormData();
  files.forEach(file => form.append('files', file));
  const response = await fetch(`/api/privnote/${token}/payment-submissions/`, {
    method: 'POST', body: form, credentials: 'same-origin',
    headers: { 'Idempotency-Key': idempotencyKey, ...await privnoteDeviceHeaders() },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || !body?.payment_submission) throw new Error(privnoteErrorMessage(body) || '付款凭证提交失败');
  return body.payment_submission as PaymentSubmission;
};

export const fetchPaymentSubmissions = (orderId: number): Promise<PaymentSubmission[]> =>
  api.get(`/sales/orders/${orderId}/payment-submissions/`).then(response => response.data.payment_submissions as PaymentSubmission[]);

export const acceptPaymentSubmission = (orderId: number, submissionId: number, businessDate: string, amount: string, accountId: number): Promise<PaymentSubmission> =>
  writeWithIdempotency<{ payment_submission: PaymentSubmission }>('accept-payment-submission-' + submissionId, { orderId, submissionId, businessDate, amount, accountId }, config =>
    api.post(`/sales/orders/${orderId}/payment-submissions/${submissionId}/accept/`, { business_date: businessDate, amount_cny: amount, fund_account_id: accountId }, config),
  ).then(response => response.payment_submission as PaymentSubmission);

export const requestMorePaymentEvidence = (orderId: number, submissionId: number, reviewNote: string): Promise<PaymentSubmission> =>
  writeWithIdempotency<{ payment_submission: PaymentSubmission }>('payment-submission-needs-more-' + submissionId, { orderId, submissionId, reviewNote }, config =>
    api.post(`/sales/orders/${orderId}/payment-submissions/${submissionId}/needs-more/`, { review_note: reviewNote }, config),
  ).then(response => response.payment_submission as PaymentSubmission);

export const paymentSubmissionAttachmentUrl = (orderId: number, submissionId: number, attachmentId: number): string =>
  `/api/sales/orders/${orderId}/payment-submissions/${submissionId}/attachments/${attachmentId}/`;

// ── Privnote upgrade APIs (NOT under /api/ prefix) ──

export const searchCigars = (q: string, stockOnly = false): Promise<SearchCigarResult[]> =>
  fetch(`/privnote/api/search-cigars/?q=${encodeURIComponent(q)}&stock_only=${stockOnly ? '1' : '0'}`, {
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken() },
  })
    .then(r => { if (!r.ok) throw new Error('雪茄搜索失败'); return r.json(); })
    .then(d => Array.isArray(d?.results) ? d.results : []);

export const fetchManagedPaymentMethods = (): Promise<PaymentMethod[]> =>
  fetch('/privnote/api/payment-methods/?include_inactive=1', { credentials: 'same-origin', headers: { 'X-CSRFToken': getCSRFToken() } })
    .then(async response => { const data = await response.json(); if (!response.ok) throw new Error(privnoteErrorMessage(data) || '收款方式加载失败'); return Array.isArray(data?.methods) ? data.methods : []; });

async function paymentMethodWrite(path: string, method: 'POST', scope: string, payload: unknown, body?: BodyInit): Promise<PaymentMethod> {
  const key = acquireIdempotencyKey(scope, payload);
  const response = await fetch(path, { method, body, credentials: 'same-origin', headers: { 'X-CSRFToken': getCSRFToken(), 'Idempotency-Key': key } });
  const data = await response.json().catch(() => ({}));
  if (response.ok) { releaseIdempotencyKey(scope, payload); return data.payment_method as PaymentMethod; }
  if (response.status < 500) releaseIdempotencyKey(scope, payload);
  throw new Error(privnoteErrorMessage(data) || '收款方式操作失败');
}

export const createPaymentMethod = (form: FormData): Promise<PaymentMethod> => {
  const payload = Object.fromEntries(Array.from(form.entries()).filter(([key]) => key !== 'qr_image').map(([key, value]) => [key, String(value)]));
  return paymentMethodWrite('/privnote/api/payment-methods/', 'POST', 'create-payment-method', payload, form);
};

export const setPaymentMethodActive = (id: number, active: boolean): Promise<PaymentMethod> =>
  paymentMethodWrite('/privnote/api/payment-methods/' + id + '/' + (active ? 'activate' : 'deactivate') + '/', 'POST', (active ? 'activate' : 'deactivate') + '-payment-method-' + id, { id, active }, new URLSearchParams());

export const fetchPaymentMethods = (): Promise<PaymentMethod[]> =>
  fetch('/privnote/api/payment-methods/', {
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken() },
  })
    .then(r => { if (!r.ok) throw new Error('收款方式加载失败'); return r.json(); })
    .then(d => Array.isArray(d?.methods) ? d.methods : []);

export const fetchEligiblePaymentOrders = (): Promise<PaymentOrder[]> =>
  fetch('/privnote/api/payment-orders/', {
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken() },
  })
    .then(r => { if (!r.ok) throw new Error('待收款销售单加载失败'); return r.json(); })
    .then(d => Array.isArray(d?.orders) ? d.orders : []);

export const previewInventoryPrivnote = (): Promise<{ preview: InventoryViewData }> =>
  fetch('/privnote/create/', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken(), 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ note_type: 'inventory', preview: '1' }),
  }).then(r => r.json());

export const searchCustomers = (q: string): Promise<CustomerResult[]> =>
  fetchSalesCustomers(q);

export const fetchQuoteProducts = (mode: 'full' | 'custom' = 'full'): Promise<QuoteProduct[]> =>
  fetch('/privnote/api/quote-products/?mode=' + mode, {
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken() },
  })
    .then(async response => {
      if (!response.ok) throw Error('报价商品加载失败');
      const data = await response.json();
      if (!Array.isArray(data?.products)) throw Error('报价商品格式错误');
      return data.products;
    });

export const uploadPrivnoteImage = (file: File): Promise<{ url: string; name: string }> => {
  const form = new FormData();
  form.append('image', file);
  return fetch('/privnote/api/upload-image/', {
    method: 'POST',
    body: form,
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken() },
  }).then(r => r.json());
};
export interface GuideSummary {
  version: number;
  auto_show_enabled: boolean;
  should_show: boolean;
  completed_version: number;
  force_show_next_time: boolean;
}

// 引导状态控制自动展示，必须在写入全局状态前验证完整布尔契约。
function isGuideSummary(value: unknown): value is GuideSummary {
  if (!value || typeof value !== 'object') return false;
  const record = value as Record<string, unknown>;
  return (
    typeof record.version === 'number'
    && typeof record.auto_show_enabled === 'boolean'
    && typeof record.should_show === 'boolean'
    && typeof record.completed_version === 'number'
    && typeof record.force_show_next_time === 'boolean'
  );
}

function guideErrorMessage(value: unknown): string | null {
  if (!value || typeof value !== 'object' || !('error' in value)) return null;
  const error = value.error;
  return typeof error === 'string' && error ? error : null;
}

async function fetchGuideEndpoint(path: string, method: 'GET' | 'POST'): Promise<GuideSummary> {
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': getCSRFToken() },
  });
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new Error('引导状态加载失败');
  }
  if (!response.ok) throw new Error(guideErrorMessage(data) || '引导状态加载失败');
  if (!isGuideSummary(data)) throw new Error('引导状态返回格式错误');
  return data;
}

export const fetchGuideStatus = (): Promise<GuideSummary> => fetchGuideEndpoint('/api/guides/status/', 'GET');
export const completeGuide = (): Promise<GuideSummary> => fetchGuideEndpoint('/api/guides/complete/', 'POST');
export const replayGuide = (): Promise<GuideSummary> => fetchGuideEndpoint('/api/guides/replay/', 'POST');
