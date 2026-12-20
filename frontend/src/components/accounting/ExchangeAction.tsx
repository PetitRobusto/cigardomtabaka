import { useQuery } from '@tanstack/react-query';
import DateField from '../DateField';
import { accountOption } from './accountLabel';
import { useMemo, useRef, useState, type FormEvent } from 'react';
import type { AccountingApiError, ExchangeActionPayload, FundAccount } from '../../types';
import { fetchLoanRegister, exchangeToRub, parseAccountingApiError } from '../../api';
import type { ActionState } from '../../features/accounting/actionState';
import { moscowBusinessDate } from '../../utils/businessDate';
import { partialAmounts, selectActiveAccountId, type Settlement } from './ExchangeAction.logic';
import { formatDecimalAmount, formatDecimalRatio } from '../../utils/decimalDisplay';
import { useDialogFocus } from '../../hooks/useDialogFocus';
import { exchangeScope, pendingIncomeRequest } from '../../features/accounting/incomeRequests';
import { dividendCents } from './DividendRoundsAction.logic';

export interface ExchangeActionValue {
  source_account_id?: number | '';
  rub_account_id?: number | '';
  source_amount: string;
  rub_amount: string;
  business_date: string;
}

interface ExchangeActionProps {
  accounts: FundAccount[];
  businessDate?: string;
  value?: Partial<ExchangeActionValue>;
  state?: ActionState;
  onChange?: (value: Partial<ExchangeActionValue>) => void;
  onSubmit?: (payload?: ExchangeActionPayload) => void | Promise<unknown>;
  /** 允许工作台注入 mutation；未注入时直接调用正式 API。 */
  submit?: (payload: ExchangeActionPayload, retryKey?: string) => Promise<unknown>;
}

// 换汇默认日期按 Moscow 业务日，避免浏览器/UTC 日界造成错期。
const today = () => moscowBusinessDate();
const emptyValue = (businessDate: string): ExchangeActionValue => ({ source_amount: '', rub_amount: '', business_date: businessDate });

function readUnresolvedExchange() {
  try {
    return pendingIncomeRequest<ExchangeActionPayload>(exchangeScope);
  } catch {
    // writeIncomeRequest also checks storage and refuses to submit if it cannot be read.
    return null;
  }
}

function isConflict(error: AccountingApiError) {
  return error.status === 409 || error.code === 'version_conflict' || error.code === 'conflict';
}

export default function ExchangeAction({ accounts, businessDate, value, state, onChange, onSubmit, submit }: ExchangeActionProps) {
  const defaults = useMemo(() => emptyValue(businessDate || today()), [businessDate]);
  const [localValue, setLocalValue] = useState<ExchangeActionValue>({ ...defaults, ...value });
  const [localState, setLocalState] = useState<ActionState>({ status: 'idle', input: {} });
  const current = value ? { ...localValue, ...value } : localValue;
  const actionState = state || localState;
  const [fallbackError, setFallbackError] = useState('');
  const [unresolved, setUnresolved] = useState(readUnresolvedExchange);
  const [confirmation, setConfirmation] = useState<ExchangeActionPayload | null>(unresolved?.payload ?? null);
  const [rateWarning, setRateWarning] = useState('');
  const requestInFlight = useRef(false);
  const sources = accounts.filter(account => account.is_active && (account.currency === 'CNY' || account.currency === 'USDT'));
  const rubAccounts = accounts.filter(account => account.is_active && account.currency === 'RUB');
  const sourceId = selectActiveAccountId(sources, current.source_account_id);
  const rubId = selectActiveAccountId(rubAccounts, current.rub_account_id);

  const cny = sources.find(a => a.id === sourceId)?.currency === 'CNY';
  const [mode, setMode] = useState<Settlement>('full');
  const [actual, setActual] = useState('');
  const [counterparty, setCounterparty] = useState('');
  const [handler, setHandler] = useState<{ id: number; name: string } | null>(null);
  const partial = mode !== 'full';
  const amounts = partialAmounts(current.source_amount, current.rub_amount, mode, actual);
  const changeMode = (next: Settlement) => {
    setMode(next);
    setActual('');
    setFallbackError('');
  };

  const update = (patch: Partial<ExchangeActionValue>) => {
    setFallbackError('');
    if (actionState.status === 'success') setActionState({ status: 'idle', input: {} });
    const next = { ...current, ...patch };
    if (!value) setLocalValue(next);
    onChange?.(patch);
  };

  const setActionState = (next: ActionState) => {
    if (!state) setLocalState(next);
  };

  const submitForm = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFallbackError('');
    const payload: ExchangeActionPayload = {
      source_account_id: Number(sourceId),
      rub_account_id: Number(rubId),
      source_amount: current.source_amount,
      rub_amount: current.rub_amount,
      business_date: current.business_date,
    };
    if (!payload.source_account_id || !payload.rub_account_id || !payload.source_amount || !payload.rub_amount || !payload.business_date) {
      setFallbackError('请选择账户并填写换出、换入金额和业务日期');
      return;
    }
    if (partial) {
      if (!cny || !handler || !counterparty.trim() || !amounts.due) {
        setFallbackError(amounts.error || '请核对人民币账户、换汇方和经手人');
        return;
      }
      payload.partial_payment = { total_cny: current.source_amount, total_rub: current.rub_amount,
        counterparty: counterparty.trim(), handler_id: handler.id };
      if (mode === 'payable') payload.source_amount = actual;
      else payload.rub_amount = actual;
    }
    setActionState({ status: 'idle', input: { ...current }, error: undefined });
    setRateWarning('');
    setConfirmation({ ...payload });
  };

  const confirmExchange = async () => {
    if (!confirmation || busy || requestInFlight.current) return;
    const pending = confirmation;
    requestInFlight.current = true;
    setActionState({ status: 'loading', input: { ...current }, error: undefined });
    try {
      const send = submit ?? exchangeToRub;
      const result = unresolved ? await send(pending, unresolved.key)
        : onSubmit && !submit ? await onSubmit(pending) : await send(pending);
      setUnresolved(null);
      if (pending.partial_payment) {
        update({ source_amount: '', rub_amount: '' });
        changeMode('full');
        setCounterparty('');
        setHandler(null);
      }
      setActionState({ status: 'success', input: { ...current, partial: Boolean(pending.partial_payment) }, result, error: undefined });
      setConfirmation(currentConfirmation => currentConfirmation === pending ? null : currentConfirmation);
    } catch (requestError) {
      const recovery = readUnresolvedExchange();
      setUnresolved(recovery);
      if (recovery) {
        setConfirmation(recovery.payload);
        setRateWarning('');
      }
      const parsed = parseAccountingApiError(requestError);
      if (parsed.code === 'exchange_rate_confirmation_required' && typeof parsed.details?.rate_confirmation === 'string') {
        setConfirmation({ ...pending, rate_confirmation: parsed.details.rate_confirmation });
        setRateWarning(parsed.message);
        setActionState({ status: 'idle', input: { ...current } });
        return;
      }
      const nextStatus = isConflict(parsed) ? 'conflict' : 'error';
      // 失败不清空 current，经营者可直接修正后重试。
      setActionState({ status: nextStatus, input: { ...current }, error: { code: parsed.code, message: parsed.message, details: parsed.details } });
    } finally {
      requestInFlight.current = false;
    }
  };

  const errorMessage = fallbackError || actionState.error?.message;
  const busy = actionState.status === 'loading';
  return (
    <section tabIndex={-1} data-guide="accounting-actions-exchange" className="expense-entry expense-panel">
      <div className="expense-panel-head">
        <div><h2 className="font-display text-lg font-semibold">记录换汇</h2><p className="mt-0.5 text-xs text-muted">先填双方约定的总额，再按本次实际收付记账。</p></div>
      </div>
      {unresolved && !confirmation && <div role="alert" className="p-5 text-sm">
        上次换汇结果待确认，请先核对原操作。
        <button type="button" className="expense-button" onClick={() => setConfirmation(unresolved.payload)}>查看原换汇</button>
      </div>}
      <form onSubmit={submitForm} inert={confirmation !== null || Boolean(unresolved)} className="space-y-3 p-5">
        {errorMessage && <p role="alert" className={`rounded border px-3 py-2 text-sm ${actionState.status === 'conflict' ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-red-200 bg-red-50 text-red-700'}`}>{errorMessage}</p>}
        {actionState.status === 'success' && <p className="rounded border border-green-200 bg-green-50 px-3 py-2 text-sm text-green-800" role="status">{actionState.input.partial ? '换汇已记录，欠款已加入「借款与欠款」台账' : '换汇已记录'}</p>}
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-xs font-medium text-muted">转出账户<select data-guide="accounting-exchange-source-account" required value={sourceId} onChange={event => {
            const id = Number(event.target.value);
            if (sources.find(a => a.id === id)?.currency !== 'CNY') {
              changeMode('full');
              setCounterparty('');
            }
            setHandler(null);
            update({ source_account_id: id });
          }} className="expense-field"><option value="" disabled>选择 CNY 或 USDT 账户</option>{sources.map(account => <option key={account.id} value={account.id}>{accountOption(account)}</option>)}</select></label>
          <label className="block text-xs font-medium text-muted">转入账户<select data-guide="accounting-exchange-rub-account" required value={rubId} onChange={event => update({ rub_account_id: Number(event.target.value) })} className="expense-field"><option value="" disabled>选择 RUB 账户</option>{rubAccounts.map(account => <option key={account.id} value={account.id}>{accountOption(account)}</option>)}</select></label>
          <label className="block text-xs font-medium text-muted">{cny ? '人民币总额（CNY）' : '实际转出数量'}<input data-guide="accounting-exchange-source-amount" required value={current.source_amount} onChange={event => update({ source_amount: event.target.value })} inputMode="decimal" placeholder="例如 1000.00" className="expense-field" /></label>
          <label className="block text-xs font-medium text-muted">{cny ? '卢布总额（RUB）' : '实际转入数量（RUB）'}<input data-guide="accounting-exchange-rub-amount" required value={current.rub_amount} onChange={event => update({ rub_amount: event.target.value })} inputMode="decimal" placeholder="例如 12000.00" className="expense-field" /></label>
        </div>
        {cny && <fieldset className="space-y-2">
          <legend className="text-xs text-muted">本次结算{amounts.rate && ' · 汇率 ' + amounts.rate + ' RUB / CNY'}</legend>
          <div className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
            {(['full', 'payable', 'receivable'] as const).map((key, i) =>
              <label key={key} className="inline-flex cursor-pointer items-center gap-1.5">
                <input className="size-4 accent-accent" type="radio" name="settlement" checked={mode === key}
                  onChange={() => { changeMode(key); update({}); }} />
                {['已结清', '我们欠人民币', '对方欠卢布'][i]}
              </label>)}
          </div>
        </fieldset>}
        {cny && partial && <div className="space-y-3 rounded border border-gold/30 bg-[#FFFDF7] p-3">
          <div className="grid gap-3 text-xs font-medium text-muted sm:grid-cols-3">
            <label>{mode === 'payable' ? '本次实付（CNY）' : '本次实收（RUB）'}
              <input className="expense-field" required inputMode="decimal" value={actual}
                placeholder={mode === 'payable' ? '实际付了多少' : '未到账填 0'}
                onChange={e => { setActual(e.target.value); setFallbackError(''); }} /></label>
            <label>换汇方<input className="expense-field" required maxLength={160} placeholder="姓名或称呼"
              value={counterparty} onChange={e => { setCounterparty(e.target.value); setFallbackError(''); }} /></label>
            <HandlerField selected={handler} onChange={value => { setHandler(value); setFallbackError(''); }} />
          </div>
          <div aria-live="polite" className="flex flex-wrap justify-between gap-2 border-t border-gold/30 pt-2 text-sm">
            <span>{mode === 'payable' ? '卢布已收齐' : '人民币已付清'}</span>
            {amounts.due ? <strong className="break-all text-accent">
              {mode === 'payable' ? '我们还要付 ' : '对方还要给 '}{amounts.due}
            </strong> : actual && <span className="text-accent">{amounts.error}</span>}
          </div>
        </div>}
        <label className="block text-xs font-medium text-muted">业务日期<DateField data-guide="accounting-exchange-date" required value={current.business_date} onChange={event => update({ business_date: event.target.value })} className="expense-field" /></label>
        <div data-guide="accounting-exchange-submit" className="flex items-center justify-between border-t border-border pt-3"><span className="text-xs text-muted">{mode === 'receivable' ? '仅计入实收卢布' : partial ? '仅扣除实付人民币' : '仅支持 CNY / USDT → RUB'}</span><button type="submit" disabled={busy || !sourceId || !rubId} className="expense-button expense-button--primary">{busy ? '记录中…' : '记录换汇'}</button></div>
      </form>
      {confirmation && <ExchangeConfirmationModal
        payload={confirmation}
        recovering={Boolean(unresolved)}
        handlerName={unresolved ? '#' + confirmation.partial_payment?.handler_id : handler?.name}
        sourceLabel={accountName(accounts, confirmation.source_account_id)}
        rubLabel={accountName(accounts, confirmation.rub_account_id)}
        sourceCurrency={accounts.find(account => account.id === confirmation.source_account_id)?.currency || ''}
        busy={busy}
        error={actionState.error?.message}
        rateWarning={rateWarning}
        onCancel={() => { if (!busy) setConfirmation(null); }}
        onConfirm={confirmExchange}
      />}
    </section>
  );
}

type Handler = { id: number; name: string };

function HandlerField({ selected, onChange }: { selected: Handler | null; onChange: (handler: Handler | null) => void }) {
  const query = useQuery({ queryKey: ['operating-loans'], queryFn: fetchLoanRegister });
  const handlers = query.data?.handlers || [];
  return <label>经手人<select className="expense-field" required value={selected?.id || ''}
    onChange={e => onChange(handlers.find(h => h.id === Number(e.target.value)) ?? null)}>
    <option value="">{query.isError ? '经手人加载失败，请刷新' : '请选择经手人'}</option>
    {handlers.map(h => <option key={h.id} value={h.id}>{h.name}</option>)}
  </select></label>;
}

function accountName(accounts: FundAccount[], accountId: number): string {
  const account = accounts.find(item => item.id === accountId);
  return account ? `${account.name} · ${account.currency}` : `账户 #${accountId}`;
}

export function ExchangeConfirmationModal({ payload, recovering, handlerName, sourceLabel, rubLabel, sourceCurrency, busy, error, rateWarning, onCancel, onConfirm }: {
  payload: ExchangeActionPayload;
  recovering?: boolean;
  handlerName?: string;
  sourceLabel: string;
  rubLabel: string;
  sourceCurrency: string;
  busy: boolean;
  error?: string;
  rateWarning?: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const dialogRef = useDialogFocus(onCancel, busy);
  const partial = payload.partial_payment;
  const receive = partial && dividendCents(partial.total_rub) !== dividendCents(payload.rub_amount);
  const preview = partial && partialAmounts(partial.total_cny, partial.total_rub,
    receive ? 'receivable' : 'payable', receive ? payload.rub_amount : payload.source_amount);
  const rate = preview?.rate ?? formatDecimalRatio(payload.rub_amount, payload.source_amount);
  return <div role="presentation" className="expense-modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onCancel(); }}>
    <div ref={dialogRef} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="exchange-confirmation-title" aria-describedby="exchange-confirmation-risk" className="expense-modal">
      <div className="border-b border-border px-5 py-4"><h2 id="exchange-confirmation-title" className="mt-1 font-display text-xl font-semibold">确认换汇</h2><p className="mt-1 text-xs text-muted">请按实际账户流水逐项核对；确认后会写入正式会计事实。</p></div>
      <div className="expense-modal-body space-y-4">
        <div className="rounded border border-gold/30 bg-[#FFFDF7] p-4"><dl className="space-y-2 text-sm"><div className="flex justify-between gap-4"><dt className="text-muted">转出账户</dt><dd className="text-right font-semibold">{sourceLabel}</dd></div><div className="flex justify-between gap-4"><dt className="text-muted">实际转出</dt><dd className="font-mono font-semibold">{formatDecimalAmount(payload.source_amount, sourceCurrency)} {sourceCurrency}</dd></div><div className="flex justify-between gap-4"><dt className="text-muted">转入账户</dt><dd className="text-right font-semibold">{rubLabel}</dd></div><div className="flex justify-between gap-4"><dt className="text-muted">实际转入</dt><dd className="font-mono font-semibold">{formatDecimalAmount(payload.rub_amount, 'RUB')} RUB</dd></div><div className="flex justify-between gap-4 border-t border-border pt-2"><dt className="text-muted">实际汇率</dt><dd className="font-mono font-semibold">{rate == null ? '—' : `${rate} RUB / ${sourceCurrency}`}</dd></div><div className="flex justify-between gap-4"><dt className="text-muted">业务日期</dt><dd className="font-mono font-semibold">{payload.business_date}</dd></div></dl></div>
        {partial && <div className="space-y-3 text-sm">
          <p className="break-all">换汇方 <strong>{partial.counterparty}</strong> · 经手人 {handlerName}</p>
          <p>约定总额 <strong>¥{formatDecimalAmount(partial.total_cny, 'CNY')}</strong> 换 <strong>₽{formatDecimalAmount(partial.total_rub, 'RUB')}</strong></p>
          <p className="text-accent">{receive ? '对方欠我们' : '我们欠对方'} <strong>{preview?.due}</strong></p>
        </div>}
        <p id="exchange-confirmation-risk" className="rounded border border-[#E3C3C6] bg-[#FAF1F0] px-3 py-3 text-xs leading-5 text-accent">换汇会同时改变两边账户的原币余额和人民币账面成本。若账户随后发生其他资金动作，系统将禁止直接回撤，以保护移动平均成本。</p>
        {recovering && <p role="status">上次换汇结果待确认。重试沿用原操作编号，已入账的换汇不会重复扣款。</p>}
        {rateWarning && <p role="alert" className="rounded border border-amber-300 bg-amber-50 p-3 text-sm">{rateWarning}</p>}
        {error && <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      </div>
      <footer className="expense-modal-foot"><button type="button" disabled={busy} onClick={onCancel} className="expense-button">{recovering ? '稍后核对' : '返回修改'}</button><button type="button" disabled={busy} onClick={onConfirm} className="expense-button expense-button--primary">{busy ? '入账中…' : recovering ? '重试原换汇' : rateWarning ? '已核对异常汇率，确认入账' : '确认换汇并入账'}</button></footer>
    </div>
  </div>;
}
