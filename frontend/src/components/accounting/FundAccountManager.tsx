import AccountDialog from './AccountDialog';
import { useState, type FormEvent } from 'react';
import { ClipboardCheck, Pencil, Plus } from 'lucide-react';
import { apiErrorMessage, createAccountingAccount, updateAccountingAccount } from '../../api';
import type { AccountingSummaryFundAccount, FundAccount } from '../../types';
import { formatDecimalAmount } from '../../utils/decimalDisplay';
import FundReceiptAction from './FundReceiptAction';

interface Props {
  accounts?: FundAccount[];
  balances?: AccountingSummaryFundAccount[];
  accountsError?: string;
  summaryError?: string;
  onChanged: () => void;
  onReconcile?: (id: number) => void;
}

type AccountForm = { name: string; currency: string; is_active: boolean };
const emptyForm: AccountForm = { name: '', currency: 'CNY', is_active: true };

/** 资金账户是公司资产入口；改名安全，币种和历史流水不允许在这里改动。 */
export default function FundAccountManager({ accounts = [], balances = [], accountsError, summaryError, onChanged, onReconcile }: Props) {
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<FundAccount | null>(null);
  const [form, setForm] = useState<AccountForm>(emptyForm);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const balanceById = new Map(balances.map(balance => [balance.account_id, balance]));

  const openCreate = () => {
    setEditing(null); setForm(emptyForm); setError(''); setFormOpen(true);
  };
  const openEdit = (account: FundAccount) => {
    setEditing(account); setForm({ name: account.name, currency: account.currency, is_active: account.is_active }); setError(''); setFormOpen(true);
  };
  const closeForm = () => { if (!busy) setFormOpen(false); };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const name = form.name.trim();
    if (!name) { setError('请输入账户名称'); return; }
    setBusy(true); setError('');
    try {
      if (editing) await updateAccountingAccount(editing.id, { name, is_active: form.is_active });
      else await createAccountingAccount({ name, currency: form.currency });
      setFormOpen(false); onChanged();
    } catch (requestError) { setError(apiErrorMessage(requestError, '资金账户保存失败')); }
    finally { setBusy(false); }
  };

  return (
    <section className="expense-panel" data-guide="accounting-reconciliation">
      <div className="expense-panel-head">
        <div><h2 className="expense-panel-title">资金账户</h2><p className="text-xs text-muted">按账户原币显示余额</p></div>
        <button type="button" onClick={openCreate} className="expense-button shrink-0 whitespace-nowrap"><Plus className="h-3.5 w-3.5" />新建账户</button>
      </div>
      {(accountsError || summaryError) && <p className="px-5 py-3 text-xs text-red-700">{accountsError || summaryError}</p>}
      {!accountsError && !summaryError && accounts.length === 0 ? <p className="px-5 py-8 text-center text-sm text-muted">暂无资金账户</p> : <div className="divide-y divide-border">{accounts.map(account => {
        const balance = balanceById.get(account.id);
        const original = balance && formatDecimalAmount(balance.original_balance, account.currency);
        const amount = !original ? '—' : account.currency === 'CNY' ? '¥' + original : original + ' ' + account.currency;
        return <div key={account.id} className="flex flex-wrap items-center justify-between gap-1 px-4 py-2">
          <div className="flex min-w-0 flex-wrap items-baseline gap-2"><p className="break-all text-sm font-semibold">{account.name} {!account.is_active && <span className="ml-1 text-xs font-normal text-muted">已停用</span>}</p><p className="text-[11px] text-muted">{account.currency}</p>
            <span className="text-xs text-muted">{account.last_reconciled_on ? '上次对账 ' + account.last_reconciled_on : '尚未对账'}</span>
          </div>
          <div className="flex items-center gap-3"><span className="font-mono text-sm text-right">{amount}</span>
            {onReconcile && account.is_active && <button type="button" className="expense-button" aria-label={account.name + '对账'} disabled={!!accountsError}
              onClick={() => onReconcile(account.id)}><ClipboardCheck size={14} />对账</button>}
            <button type="button" onClick={() => openEdit(account)} aria-label={`编辑${account.name}`} className="rounded p-1.5 text-muted hover:bg-accent-light hover:text-fg"><Pencil className="h-3.5 w-3.5" /></button></div>
        </div>;
      })}</div>}
      <FundReceiptAction accounts={accounts} disabled={Boolean(accountsError)} onChanged={onChanged} />
      {formOpen && <AccountDialog title={editing ? '编辑资金账户' : '新建资金账户'} busy={busy} onClose={closeForm}>
        <form onSubmit={submit}>
          <div className="space-y-4">
            <label className="block text-xs font-medium text-muted">账户名称<input required maxLength={120} value={form.name} onChange={event => setForm(current => ({ ...current, name: event.target.value }))} className="expense-field" placeholder="例如：卢布银行卡" /></label>
            <label className="block text-xs font-medium text-muted">账户币种<select disabled={Boolean(editing) || busy} value={form.currency} onChange={event => setForm(current => ({ ...current, currency: event.target.value }))} className="expense-field"><option value="CNY">人民币（CNY）</option><option value="RUB">卢布（RUB）</option><option value="USDT">USDT</option></select></label>
            {editing && <label className="flex items-center gap-2 text-sm text-fg"><input type="checkbox" checked={form.is_active} onChange={event => setForm(current => ({ ...current, is_active: event.target.checked }))} />启用这个账户</label>}
            {editing && <p className="rounded bg-cream px-3 py-2 text-xs text-muted">币种不能修改；如币种录错，请停用旧账户后新建正确账户。</p>}
            {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
            <button type="submit" disabled={busy || !form.name.trim()} className="expense-button expense-button--primary w-full">{busy ? '保存中…' : editing ? '保存修改' : '创建账户'}</button>
          </div>
        </form>
      </AccountDialog>}
    </section>
  );
}
