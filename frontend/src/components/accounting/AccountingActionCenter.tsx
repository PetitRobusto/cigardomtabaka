import { useState } from 'react';
import { ArrowLeftRight, CircleDollarSign, ClipboardCheck, HandCoins, PackageCheck, ReceiptText } from 'lucide-react';
import type {
  AccountingActionsResponse,
  AccountingApiError,
  DividendAction,
  ExpenseActionPayload,
  FundAccount,
  PurchaseAction as PurchaseOrderAction,
} from '../../types';
import { apiErrorMessage, exchangeToRub, recordExpense } from '../../api';
import ExchangeAction from './ExchangeAction';
import PurchaseAction from './PurchaseAction';
import ExpenseAction from './ExpenseAction';
import OtherIncomeAction from './OtherIncomeAction';
import { incomeCreateScope, pendingIncomeRequest } from '../../features/accounting/incomeRequests';
import DividendRoundsAction from './DividendRoundsAction';
export type AccountingActionKind = 'exchange' | 'purchase' | 'expense' | 'dividend';

export interface AccountingActionCenterProps {
  accounts: FundAccount[];
  actions?: AccountingActionsResponse;
  purchases?: PurchaseOrderAction[];
  dividends?: DividendAction[];
  businessDate: string;
  /** 动作列表查询独立于 dashboard；失败只在中心显示。 */
  loading?: boolean;
  error?: string | AccountingApiError;
  actionsLoading?: boolean;
  actionsError?: string | AccountingApiError;
  onChanged?: () => void;
  initialAction?: AccountingActionKind;
  onOpenDividendDetails?: () => void;
  onOpenReconciliation?: () => void;
}

function actionErrorMessage(error: string | AccountingApiError | null | undefined): string | null {
  if (!error) return null;
  return typeof error === 'string' ? error : apiErrorMessage(error, '账务动作列表加载失败');
}

/** 低频账务动作共用一个区域，避免多个表单长期占用页面。 */
export default function AccountingActionCenter({
  accounts,
  actions,
  purchases = [],
  businessDate,
  loading = false,
  error,
  actionsLoading,
  actionsError,
  onChanged,
  initialAction = 'expense',
  onOpenDividendDetails,
  onOpenReconciliation,
}: AccountingActionCenterProps) {
  const [dividendOpen, setDividendOpen] = useState(initialAction === 'dividend');
  const [dividendOpened, setDividendOpened] = useState(initialAction === 'dividend');
  const [incomeRecovery] = useState(() => { try { return Boolean(pendingIncomeRequest(incomeCreateScope)); } catch { return true; } });
  const [activeAction, setActiveAction] = useState<AccountingActionKind | 'income'>(
    incomeRecovery ? 'income' : initialAction === 'dividend' ? 'expense' : initialAction,
  );
  const [incomeOpened, setIncomeOpened] = useState(incomeRecovery);
  const [previousInitialAction, setPreviousInitialAction] = useState(initialAction);
  // A guide can change the selected action without remounting an in-flight dividend.
  if (previousInitialAction !== initialAction) {
    setPreviousInitialAction(initialAction);
    if (initialAction === 'dividend') { setDividendOpened(true); setDividendOpen(true); }
    else setActiveAction(initialAction);
  }
  const isLoading = actionsLoading ?? loading;
  const actionPurchases = actions?.purchases ?? purchases;
  const listError = actionErrorMessage(actionsError ?? error);
  const submitExchange = async (payload: Parameters<typeof exchangeToRub>[0], retryKey?: string) => {
    const result = await exchangeToRub(payload, retryKey);
    onChanged?.();
    return result;
  };
  const submitExpense = async (payload: ExpenseActionPayload) => {
    const result = await recordExpense(payload);
    onChanged?.();
    return result;
  };

  const actionButtons = [
    { id: 'expense', label: '费用', Icon: ReceiptText },
    { id: 'income', label: '其他收入', Icon: CircleDollarSign },
    { id: 'exchange', label: '换汇', Icon: ArrowLeftRight },
    { id: 'purchase', label: '采购', Icon: PackageCheck },
    { id: 'dividend', label: '分红', Icon: HandCoins },
    { id: 'reconciliation', label: '账户对账', Icon: ClipboardCheck },
  ] as const;
  const pendingCount = actionPurchases.filter(order => order.status === 'draft' || order.status === 'in_transit').length;
  return <section className="finance-actions min-w-0" aria-label="日常操作">
    <div className="finance-buttons expense-panel" aria-label="账务操作">
      {actionButtons.map(({ id, label, Icon }) => {
        const dialog = id === 'dividend' || id === 'reconciliation';
        return <button key={id} type="button" className="expense-button"
          data-guide={id === 'reconciliation' ? 'accounting-reconciliation-open' : undefined}
          aria-pressed={dialog ? undefined : activeAction === id} aria-haspopup={dialog ? 'dialog' : undefined}
          onClick={() => {
            if (id === 'dividend') { setDividendOpened(true); setDividendOpen(true); return; }
            if (id === 'reconciliation') { onOpenReconciliation?.(); return; }
            if (id === 'income') setIncomeOpened(true);
            setActiveAction(id);
          }}>
          <Icon size={16} />{label}
          {id === 'purchase' && pendingCount > 0 && <span className="rounded-full bg-accent-light px-1.5 text-xs text-accent">{pendingCount}</span>}
        </button>;
      })}
    </div>
    {isLoading && <p role="status" className="expense-hint">正在加载待处理账务动作…</p>}
    {listError && <p role="alert" className="expense-hint expense-hint--danger">{listError}</p>}
    {activeAction === 'expense' && <ExpenseAction accounts={accounts} businessDate={businessDate} submit={submitExpense} />}
    {activeAction === 'exchange' && <ExchangeAction accounts={accounts} businessDate={businessDate} submit={submitExchange} />}
    {activeAction === 'purchase' && <PurchaseAction purchases={actionPurchases} rubAccounts={accounts} businessDate={businessDate} onChanged={onChanged} />}
    {/* 保持有待重试请求的表单挂载，避免丢失幂等请求状态。 */}
    <div hidden={activeAction !== 'income'}>{incomeOpened && <OtherIncomeAction accounts={accounts} businessDate={businessDate} onChanged={onChanged} />}</div>
    {dividendOpened && <DividendRoundsAction onOpenDetails={onOpenDividendDetails} open={dividendOpen} onClose={() => setDividendOpen(false)} accounts={accounts} businessDate={businessDate} onChanged={onChanged} />}
  </section>;
}
