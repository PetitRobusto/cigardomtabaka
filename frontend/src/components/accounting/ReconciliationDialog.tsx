import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiErrorMessage, confirmReconciliation, createReconciliation, previewReconciliation } from '../../api';
import type { FundAccount } from '../../types';
import { moscowBusinessDate } from '../../utils/businessDate';
import { formatDecimalAmount } from '../../utils/decimalDisplay';
import DateField from '../DateField';
import AccountDialog from './AccountDialog';
import { ReconciliationRow } from './LedgerRows';

interface Props {
  accounts: FundAccount[];
  initial?: { id: number; day?: string };
  onClose: () => void;
  onSaved: (message: string) => void;
}

// 对齐后端原币精度，避免浮点运算把一亿分之一 USDT 的差额抹掉。
function units(value: string) {
  const [integer, fraction = ''] = value.split('.');
  return BigInt(integer + fraction.padEnd(8, '0'));
}

function deltaLabel(delta: bigint, currency: string) {
  const digits = (delta < 0n ? -delta : delta).toString().padStart(9, '0');
  return (delta < 0n ? '少 ' : '多 ') + formatDecimalAmount(digits.slice(0, -8) + '.' + digits.slice(-8), currency);
}

export default function ReconciliationDialog({ accounts, initial, onClose, onSaved }: Props) {
  const active = accounts.filter(account => account.is_active || account.id === initial?.id);
  const [accountId, setAccountId] = useState(initial?.id || 0);
  const [date, setDate] = useState(initial?.day || moscowBusinessDate());
  const [actual, setActual] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const id = accountId || active[0]?.id;
  const selected = active.find(account => account.id === id);
  const currency = selected?.currency ?? '';
  const usdt = currency === 'USDT';
  const preview = useQuery({
    queryKey: ['reconciliations', 'preview', id, date],
    queryFn: () => previewReconciliation(id, date),
    enabled: !!selected && !!date,
    staleTime: 0, retry: false,
  });
  const record = preview.data?.reconciliation;
  const system = preview.data?.system_amount;
  const value = actual.trim();
  const valid = (usdt ? /^\d{1,12}(?:\.\d{1,8})?$/ : /^\d{1,12}(?:\.\d{1,2})?$/).test(value);
  const delta = system && valid ? units(value) - units(system) : null;
  const matched = delta === 0n;
  const disabled = busy || !selected || !date || preview.isError || preview.isFetching || delta === null || (!!record && !matched);
  const reset = () => { setActual(''); setNote(''); setError(''); };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (disabled || record?.status === 'confirmed') return;
    setBusy(true);
    setError('');
    try {
      const result = record ? await confirmReconciliation(record.id, value) :
        await createReconciliation({ account_id: id, business_date: date, actual_amount: value, note, confirm_if_matched: matched });
      onSaved(selected.name + ' · ' + date + (result.status === 'confirmed' ? ' 对账已确认' : ' 差异已保存，请在待确认对账中处理。'));
    } catch (failure) {
      setError(apiErrorMessage(failure));
      await preview.refetch();
    } finally { setBusy(false); }
  };
  return <AccountDialog title={initial?.day ? '重新核对' : '账户对账'} busy={busy} onClose={onClose}>
    <form onSubmit={submit}>
      <fieldset disabled={busy} className="min-w-0 space-y-3">
        <label className="expense-field-label">资金账户
          <select data-guide="accounting-reconciliation-account" required value={selected?.id ?? ''} disabled={!!initial?.day}
            onChange={e => { setAccountId(Number(e.target.value)); reset(); }} className="expense-field">
            <option disabled value="">请选择可用账户</option>
            {active.map(account => <option key={account.id} value={account.id}>{account.name} · {account.currency}</option>)}
          </select>
        </label>
        <label className="expense-field-label">业务日期
          <DateField data-guide="accounting-reconciliation-date" required min="2026-08-10" max={moscowBusinessDate()}
            disabled={!!initial?.day} value={date} onChange={e => { setDate(e.target.value); reset(); }} className="expense-field" />
        </label>
        {preview.isError ? <p role="alert" className="expense-hint expense-hint--danger">{apiErrorMessage(preview.error)}</p>
          : system ? <p className="text-sm">当前重算至当日的账面余额 <strong className="font-mono">{formatDecimalAmount(system, currency)} {currency}</strong></p>
          : selected && date && <p role="status">正在读取账面余额…</p>}
        {record?.status === 'pending' && <p className="text-xs text-muted">首次核对记录</p>}
        {record && <ReconciliationRow item={record} accounts={accounts} />}
        {record?.status === 'confirmed' ? <p className="expense-hint">该日已确认，记录保留确认时的余额。</p> : <>
          <label className="expense-field-label">实际余额（{currency}）
            <input data-guide="accounting-reconciliation-actual" required value={actual} onChange={e => { setAccountId(id); setActual(e.target.value); setError(''); }}
              inputMode="decimal" className="expense-field font-mono" placeholder="按银行或钱包余额填写" />
          </label>
          {value && !valid && <p role="alert" className="text-sm text-accent">请输入非负余额，整数最多 12 位，{currency} 最多保留 {usdt ? 8 : 2} 位小数</p>}
          {delta !== null && <p role="status" className={matched ? 'expense-hint expense-hint--success' : 'expense-hint expense-hint--warning'}>
            {matched ? '余额一致，请在当日收支记全后确认。确认后，该账户当日及之前的其他收入和借款入账将受限，部分流水无法冲正。' :
              '实际比账面' + deltaLabel(delta, currency) + ' ' + currency + (record ? '，请核查流水或补录后再确认。' : '，保存差异不会调账。')}
          </p>}
          {!record && <label className="expense-field-label">备注<textarea data-guide="accounting-reconciliation-note" value={note} onChange={e => setNote(e.target.value)} rows={2} className="expense-field" /></label>}
          <button type="submit" data-guide="accounting-reconciliation-submit" disabled={disabled} className="expense-button expense-button--primary w-full">{busy ? '提交中…' : record || matched ? '确认对账' : delta === null ? '核对余额' : '保存差异'}</button>
        </>}
        {(record?.status === 'pending' || preview.isError) && <button type="button" className="expense-button" onClick={() => preview.refetch()}>刷新账面余额</button>}
        {error && <p role="alert" className="expense-hint expense-hint--danger">{error}</p>}
      </fieldset>
    </form>
  </AccountDialog>;
}
