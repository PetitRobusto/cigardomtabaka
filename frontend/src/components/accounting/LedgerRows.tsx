import type { ReactNode } from 'react';
import type { FundAccount, Reconciliation } from '../../types';
import { formatDecimalAmount } from '../../utils/decimalDisplay';

export function PageControls({ page, next, onChange }: { page: number; next?: number | null; onChange: (p: number) => void }) {
  if (page === 1 && !next) return null;
  return <div className="expense-pagination">
    <button type="button" className="expense-button" disabled={page <= 1} onClick={() => onChange(page - 1)}>上一页</button>
    <span className="text-xs">第 {page} 页</span>
    <button type="button" className="expense-button" disabled={!next} onClick={() => next && onChange(next)}>下一页</button>
  </div>;
}

export function ReconciliationRow({ item, accounts, children }: { item: Reconciliation; accounts?: FundAccount[]; children?: ReactNode }) {
  const account = accounts?.find(a => a.id === item.account_id);
  const amount = (value: string) => formatDecimalAmount(value, account?.currency ?? '');
  return <article className="border-t border-border px-4 py-3 text-sm">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <strong className="break-all">{account?.name || `账户 #${item.account_id}`} · {account?.currency ?? '币种未知'}</strong>
      <time className="font-mono text-xs text-muted">{item.business_date}</time>
    </div>
    {item.confirmed_balance != null && <p className="mt-2 font-semibold text-success">确认时余额相符 · {amount(item.confirmed_balance)} {account?.currency}</p>}
    {item.confirmed_balance != null && Number(item.difference) !== 0 && <p className="mt-2 text-xs text-muted">首次核对</p>}
    <dl className="mt-2 flex flex-wrap justify-between gap-3 text-right text-xs max-w-lg">
      <div><dt>系统余额</dt><dd className="font-mono">{amount(item.system_amount)}</dd></div>
      <div><dt>实际余额</dt><dd className="font-mono">{amount(item.actual_amount)}</dd></div>
      <div><dt>差异</dt><dd className={Number(item.difference) === 0 ? 'font-mono text-success' : 'font-mono text-accent'}>{amount(item.difference)}</dd></div>
    </dl>
    {item.note && <p className="mt-2 break-words text-xs text-muted">{item.note}</p>}
    {children}
  </article>;
}
