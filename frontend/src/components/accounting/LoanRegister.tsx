import { useRef, useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiErrorMessage, fetchLoanRegister, recordOperatingLoan } from '../../api';
import type { ExchangeReceivable, FundAccount, LoanRegister, OperatingLoan } from '../../types';
import { formatDecimalAmount } from '../../utils/decimalDisplay';
import { ChevronDown, Landmark } from 'lucide-react';
import AccountDialog from './AccountDialog';
import { isRetryableIncomeWriteError, pendingIncomeRequest } from '../../features/accounting/incomeRequests';
import { cents, groupByCreditor } from './LoanRegister.logic';
import { moscowBusinessDate } from '../../utils/businessDate';
import { dividendMoney } from './DividendRoundsAction.logic';

const button = 'expense-button';
const input = 'expense-field w-full';
const today = moscowBusinessDate;
const labels = { opening: '登记期初借款', borrow: '新增借款', repay: '公司账户还款', advance: '经手人垫还', reimburse: '归还经手人垫款' };
type Action = keyof typeof labels;
type Payload = Record<string, unknown>;
const emptyRow = () => ({ handler_id: '', creditor: '', registration_date: today(), amount: '', receipt_ids: [] as number[], opening_evidence: '' });
type Row = ReturnType<typeof emptyRow>;
const yuan = (value: string | number) => '¥' + formatDecimalAmount(String(value), 'CNY');
const formatCents = (value: bigint) => yuan(dividendMoney(value));
const rubles = (value: bigint) => '₽' + formatDecimalAmount(dividendMoney(value), 'RUB');
const rubDue = (rows: ExchangeReceivable[]) => rows.reduce((sum, row) => sum + cents(row.outstanding_rub), 0n);
const loanLabel = (row: OperatingLoan) => (row.origin === 'exchange' ? '换汇欠款 #' : '经营借款 #') + row.id;
const totalDue = (loans: OperatingLoan[]) => formatCents(loans.reduce((n, l) => n + cents(l.outstanding) + cents(l.advanced), 0n));

export default function LoanRegisterCard({ open, onOpen, onClose, accounts, onChanged }: {
  open: boolean; onOpen: () => void; onClose: () => void; accounts: FundAccount[]; onChanged: () => void;
}) {
  const query = useQuery({ queryKey: ['operating-loans'], queryFn: fetchLoanRegister });
  const loans = query.data?.loans || [];
  const receivables = query.data?.receivables || [];
  const [handler, setHandler] = useState<number | null>(null);
  const handlers = [...new Map([...loans, ...receivables].map(l => [l.handler_id, l.handler])).entries()];
  const sum = (rows: OperatingLoan[], key: 'outstanding' | 'advanced') => formatCents(rows.reduce((n, l) => n + cents(l[key]), 0n));
  return <section className="expense-panel" aria-labelledby="loan-summary-title">
    <header className="expense-panel-head">
      <h2 id="loan-summary-title" className="expense-panel-title flex items-center gap-2"><Landmark size={17} aria-hidden="true" />借款与欠款</h2>
      <button type="button" aria-haspopup="dialog" className={button} onClick={() => { setHandler(null); onOpen(); }}>查看台账</button>
    </header>
    {query.isError ? <p className="expense-hint expense-hint--danger" role="alert">{apiErrorMessage(query.error, '借款加载失败')}</p>
      : !query.data ? <p role="status" className="p-4 text-sm text-muted">正在读取借款…</p> : <>
        <dl className="grid grid-cols-2 gap-3 bg-[#FFFDFA] px-4 py-3">
          <div><dt className="text-xs text-muted">未还借款</dt><dd className="break-all font-mono font-semibold">{sum(loans.filter(l => l.origin !== 'exchange'), 'outstanding')}</dd></div>
          <div><dt className="text-xs text-muted">换汇欠款</dt><dd className="break-all font-mono font-semibold">{sum(loans.filter(l => l.origin === 'exchange'), 'outstanding')}</dd></div>
          <div className="border-t border-dashed border-border pt-2"><dt className="text-xs text-muted">应付垫款</dt><dd className="break-all font-mono font-semibold">{sum(loans, 'advanced')}</dd></div>
          <div className="border-t border-dashed border-border pt-2"><dt className="text-xs text-muted">合计待还</dt><dd className="break-all font-mono font-semibold text-accent">{totalDue(loans)}</dd></div>
        </dl>
        {receivables.length > 0 && <div className="flex flex-wrap justify-between gap-2 border-t border-dashed border-border px-4 py-3 text-sm">
          <span>对方欠我们 · 待收卢布</span><strong className="font-mono">{rubles(rubDue(receivables))}</strong>
        </div>}
        {handlers.length > 0 && <div className="flex flex-wrap gap-2 border-t border-dashed border-border px-4 py-2">
          {handlers.map(([id, name]) => <button type="button" aria-haspopup="dialog" className="expense-button max-w-full break-all" key={id}
            onClick={() => { setHandler(id); onOpen(); }}>{name} · 待还 {totalDue(loans.filter(l => l.handler_id === id))}
            {receivables.some(r => r.handler_id === id && cents(r.outstanding_rub) > 0n) &&
              ' · 待收 ' + rubles(rubDue(receivables.filter(r => r.handler_id === id)))}</button>)}
        </div>}
      </>}
    {open && <LoanDialog data={query.data} error={query.isError ? '借款加载失败' : ''} initialHandler={handler} accounts={accounts}
      onClose={() => { setHandler(null); onClose(); }} onChanged={onChanged} />}
  </section>;
}

function OpeningRow({ row, data, onChange }: { row: Row; data: LoanRegister; onChange: (row: Row) => void }) {
  const receipts = data.receipts.filter(r => r.contributor_id === Number(row.handler_id));
  const linked = receipts.filter(r => row.receipt_ids.includes(r.id)).reduce((n, r) => n + cents(r.amount_cny), 0n);
  return <fieldset className="grid gap-2 rounded border border-border p-3 sm:grid-cols-2">
    <label>经手人<select className={input} required value={row.handler_id} onChange={e => onChange({ ...row, handler_id: e.target.value, receipt_ids: [] })}>
      <option value="">请选择</option>{data.handlers.map(h => <option key={h.id} value={h.id}>{h.name}</option>)}</select></label>
    <label>债权人<input className={input} required maxLength={160} value={row.creditor} onChange={e => onChange({ ...row, creditor: e.target.value })} /></label>
    <label>登记日期<input className={input} required type="date" max={today()} value={row.registration_date} onChange={e => onChange({ ...row, registration_date: e.target.value })} /></label>
    <label>原借本金（元）<input className={input} required type="number" min=".01" step=".01" value={row.amount} onChange={e => onChange({ ...row, amount: e.target.value })} /></label>
    {receipts.length > 0 && <div className="sm:col-span-2">已计入投入资本的原到账{receipts.map(r => <label key={r.id} className="block"><input type="checkbox" checked={row.receipt_ids.includes(r.id)} onChange={e => onChange({ ...row, receipt_ids: e.target.checked ? [...row.receipt_ids, r.id] : row.receipt_ids.filter(i => i !== r.id) })} /> {r.business_date} · {yuan(r.amount_cny)} · 凭证 #{r.ledger_transaction_id}</label>)}</div>}
    {cents(row.amount) > linked && <label className="sm:col-span-2">期初本金 {formatCents(cents(row.amount) - linked)} 的核对依据<input className={input} maxLength={500} required value={row.opening_evidence} onChange={e => onChange({ ...row, opening_evidence: e.target.value })} /></label>}
  </fieldset>;
}

function LoanDialog({ data, error, initialHandler, accounts, onClose, onChanged }: {
  data?: LoanRegister; error: string; initialHandler: number | null; accounts: FundAccount[]; onClose: () => void; onChanged: () => void;
}) {
  const [handler, setHandler] = useState(initialHandler || 0);
  const [action, setAction] = useState<Action | null>(null);
  const [loan, setLoan] = useState<OperatingLoan | null>(null);
  const [collection, setCollection] = useState<ExchangeReceivable | null>(null);
  const receivables = data?.receivables ?? [];
  const groups = groupByCreditor(data?.loans ?? [], receivables, handler);
  const [rows, setRows] = useState<Row[]>([emptyRow()]);
  const [openingLoss, setOpeningLoss] = useState('');
  const [amount, setAmount] = useState('');
  const [interest, setInterest] = useState('0');
  const [advance, setAdvance] = useState(0);
  const [preview, setPreview] = useState<{ payload: Payload; summary: string; retryKey?: string } | null>(() => {
    try {
      const pending = pendingIncomeRequest<Payload>('operating-loan');
      return pending ? { retryKey: pending.key, payload: pending.payload, summary: '上次操作结果待确认。重试将沿用原内容和操作编号。' } : null;
    } catch { return null; }
  });
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [uncertain, setUncertain] = useState(Boolean(preview));
  const [message, setMessage] = useState('');
  const start = (next: Action, selected: OperatingLoan | null = null, advanceId = 0) => {
    setOpeningLoss('');
    setAction(next); setLoan(selected); setAdvance(advanceId); setAmount(''); setInterest('0'); setRows([emptyRow()]); setMessage('');
  };
  const prepare = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    if (collection) {
      const account = accounts.find(a => a.id === Number(fields.get('account_id')));
      const cash = cents(amount);
      const remaining = cents(collection.outstanding_rub) - cash;
      if (!account || cash <= 0n || remaining < 0n) {
        setMessage('请核对收款账户和本次到账卢布'); return;
      }
      setMessage('');
      setPreview({
        payload: { action: 'collect', loan_id: collection.id, account_id: account.id, amount,
          business_date: fields.get('business_date'), note: fields.get('note'), agent_source: 'accounting-workbench' },
        summary: '换汇 #' + collection.id + ' · ' + collection.handler + ' · ' + fields.get('business_date') + ' · ' + account.name + ' 收到 ' + collection.counterparty +
          ' 补付的 ' + rubles(cash) + '，剩余待收 ' + rubles(remaining) + '。人民币不再扣款。',
      });
      return;
    }
    if (!action) return;
    let summary: string;
    let payload: Payload;
    if (action === 'opening') {
      payload = { action, rows: rows.map(row => ({ ...row, handler_id: Number(row.handler_id) })) };
      summary = rows.map(r => (data?.handlers.find(h => h.id === Number(r.handler_id))?.name || '') + '向' + r.creditor + '借款 ' + yuan(r.amount)).join('；') + '。登记后公司资金变化为零。';
      if (openingLoss) {
        payload.opening_loss_cny = openingLoss;
        payload.opening_loss_note = fields.get('opening_loss_note');
        summary += ' 公司建账前亏损 ' + yuan(openingLoss) + '，计入期初未分配利润。依据：' + payload.opening_loss_note;
      }
    } else {
      const account = accounts.find(a => a.id === Number(fields.get('account_id')));
      const source = account?.name || loan?.handler || '';
      payload = { action, amount, business_date: fields.get('business_date'), note: fields.get('note') || '' };
      if (account) payload.account_id = account.id;
      if (action === 'borrow') Object.assign(payload, { handler_id: Number(fields.get('handler_id')), creditor: fields.get('creditor') });
      else payload.loan_id = loan?.id;
      if (action === 'reimburse') payload.advance_id = advance;
      if (action === 'repay' || action === 'advance') payload.interest = interest || '0';
      summary = action === 'repay' || action === 'advance'
        ? source + '付给' + loan?.creditor + '，本金 ' + yuan(amount) + '，利息 ' + yuan(interest || 0) + '，合计 ' + formatCents(cents(amount) + cents(interest)) + '。剩余本金 ' + formatCents(cents(loan?.outstanding || '0') - cents(amount))
        : action === 'borrow' ? source + '收到来自' + fields.get('creditor') + '的借款 ' + yuan(amount) : source + '向' + loan?.handler + '归还垫款 ' + yuan(amount);
    }
    if (loan) summary = loanLabel(loan) + ' · ' + loan.handler + ' · ' + loan.creditor + '。' + summary;
    setPreview({ payload: { ...payload, agent_source: 'accounting-workbench' }, summary }); setMessage('');
  };
  const submit = async () => {
    if (!preview || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    try {
      await recordOperatingLoan(preview.payload, {
        retryKey: preview.retryKey,
        onKey: retryKey => setPreview(current => current && { ...current, retryKey }),
      });
      setUncertain(false); setPreview(null); setAction(null); setCollection(null); setMessage('已入账'); onChanged();
    } catch (err) {
      const retryable = isRetryableIncomeWriteError(err);
      setUncertain(retryable);
      if (!retryable) setPreview(null);
      setMessage(apiErrorMessage(err, '入账失败'));
    } finally { inFlight.current = false; setBusy(false); }
  };
  return <AccountDialog title="借款与欠款台账" busy={busy} onClose={onClose}>
      {message && <p role="status">{message}</p>}
      {preview && <div className="flex flex-wrap gap-2"><p className="w-full">{preview.summary}</p><button className={button} disabled={busy} onClick={submit}>{uncertain ? '重试原操作' : '确认入账'}</button><button className={button} disabled={busy || uncertain} onClick={() => setPreview(null)}>返回</button></div>}
      <div hidden={Boolean(preview)} inert={Boolean(preview)}>
      {!data ? <p>{error || '正在读取…'}</p> : collection ? <form className="grid gap-3 text-sm" onSubmit={prepare} key="collect">
        <h3 className="font-semibold">补收卢布 #{collection.id} · {collection.handler} · {collection.counterparty} · 待收 {rubles(cents(collection.outstanding_rub))}</h3>
        <label>到账日期<input name="business_date" className={input} type="date" defaultValue={today()}
          min={collection.events[collection.events.length - 1]?.date} max={today()} required /></label>
        <label>本次到账（RUB）<input className={input} type="number" required min=".01" step=".01"
          max={collection.outstanding_rub} value={amount} onChange={e => setAmount(e.target.value)} /></label>
        <label>卢布收款账户<select className={input} name="account_id" defaultValue={collection.account_id} required>
          <option value="">请选择卢布账户</option>
          {accounts.filter(a => a.is_active && a.currency === 'RUB').map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select></label>
        <label>备注<input className={input} name="note" maxLength={500} /></label>
        <div><button className={button}>核对入账内容</button><button className={button} type="button" onClick={() => setCollection(null)}>取消</button></div>
      </form> : action ? <form className="grid gap-3 text-sm" onSubmit={prepare} key={action}>
        <h3 className="font-semibold">{labels[action]} {loan && '· ' + loanLabel(loan) + ' · ' + loan.handler + ' / ' + loan.creditor}</h3>
        {action === 'opening' ? <>{rows.map((row, index) => <div key={index}>
          <OpeningRow data={data} row={row} onChange={value => setRows(rows.map((r, i) => i === index ? value : r))} />
          {rows.length > 1 && <button type="button" className={button} onClick={() => setRows(rows.filter((_, i) => i !== index))}>移除此行</button>}
        </div>)}<button type="button" className={button} onClick={() => setRows([...rows, emptyRow()])}>再加一笔</button>
          <label>公司已确认的建账前亏损（元，选填）<input type="number" min=".01" step=".01" className={input} value={openingLoss} onChange={e => setOpeningLoss(e.target.value)} /></label>
          {openingLoss && <label>期初亏损依据<input name="opening_loss_note" required maxLength={500} className={input} /></label>}</> : <>
          {action === 'borrow' && <>
            <label>经手人<select name="handler_id" className={input} defaultValue="" required>
              <option value="">请选择</option>{data.handlers.map(h => <option key={h.id} value={h.id}>{h.name}</option>)}
            </select></label>
            <label>债权人<input name="creditor" required maxLength={160} className={input}
              list="loan-creditors" placeholder="选择已有债权人或输入新名称" /></label>
            <datalist id="loan-creditors">
              {[...new Set(data.loans.map(l => l.creditor))].map(name => <option key={name} value={name} />)}
            </datalist>
          </>}
          <label>业务日期<input name="business_date" className={input} type="date" defaultValue={today()} max={today()} required /></label>
          <label>{action === 'reimburse' ? '归还垫款' : '本金'}（元）<input className={input} type="number" required min=".01" step=".01" value={amount} max={action === 'reimburse' ? loan?.events.find(e => e.id === advance)?.refundable : loan?.outstanding} onChange={e => setAmount(e.target.value)} /></label>
          {(action === 'repay' || action === 'advance') && <label>利息（元）<input className={input} type="number" min="0" step=".01" value={interest} onChange={e => setInterest(e.target.value)} /></label>}
          {action !== 'advance' && <label>公司{action === 'borrow' ? '收款' : '付款'}账户<select className={input} name="account_id" defaultValue="" required><option value="">请选择人民币账户</option>{accounts.filter(a => a.is_active && a.currency === 'CNY').map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>}
          <label>备注<input className={input} name="note" maxLength={500} /></label>
        </>}
        <div><button className={button}>核对入账内容</button><button className={button} type="button" onClick={() => setAction(null)}>取消</button></div>
      </form> : <>
        <div className="mb-3 flex flex-wrap gap-2"><button className={button} onClick={() => start('borrow')}>新增借款</button>{!data.initialized && <button className={button} onClick={() => start('opening')}>登记期初借款</button>}
        <select className={input + ' min-w-0 flex-1 sm:max-w-48'} aria-label="筛选经手人" value={handler} onChange={e => setHandler(Number(e.target.value))}><option value={0}>全部经手人</option>{[...new Map([...data.loans, ...receivables].map(l => [l.handler_id, l.handler])).entries()].map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></div>
        {!groups.length && <p>暂无借款或欠款。</p>}
        {groups.map(group => <CreditorGroup key={group.name} group={group} start={start}
          collect={row => { setCollection(row); setAmount(''); setMessage(''); }} />)}
      </>}</div>
  </AccountDialog>;
}

function CreditorGroup({ group, start, collect }: {
  group: ReturnType<typeof groupByCreditor>[number];
  start: (action: 'repay' | 'advance' | 'reimburse', loan: OperatingLoan, advanceId?: number) => void;
  collect: (row: ExchangeReceivable) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const { name, handlers, rows, payable, advanced, rubDue, closed, allClosed } = group;
  return <article className="border-t border-border text-sm [overflow-wrap:anywhere]">
    <h3>
      <button type="button" className="flex w-full items-center gap-2 py-3 text-left hover:bg-[#FFFAF5]"
        aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        <span className="min-w-0 flex-1">
          <span className="block font-semibold">{name}</span>
          <span className="text-xs text-muted">{handlers.join('、')} · {rows.length} 笔
            {!allClosed && closed > 0 && ' · 已结清 ' + closed + ' 笔'}</span>
        </span>
        <span className="max-w-[58%] space-y-1 text-right tabular-nums">
          {allClosed && <span className="text-xs text-muted">已结清</span>}
          {payable > 0n && <span className="block font-semibold text-accent">待还 {formatCents(payable)}</span>}
          {advanced > 0n && <span className="block">应付经手人 {formatCents(advanced)}</span>}
          {rubDue > 0n && <span className="block font-semibold">待收 {rubles(rubDue)}</span>}
        </span>
        <ChevronDown size={16} aria-hidden="true" className={'shrink-0 text-muted ' + (expanded ? 'rotate-180' : '')} />
      </button>
    </h3>
    {expanded && <div className="mb-3 divide-y divide-border rounded-md border border-border bg-[#FFFDFA] px-3">
      {rows.map(row => {
        const rub = 'counterparty' in row;
        const label = rub ? '换汇 #' + row.id : loanLabel(row);
        return <section key={row.id} className="space-y-2 py-3">
          <h4 className="flex flex-wrap items-center gap-2 font-semibold">
            <span className="rounded bg-[#F5EEE1] px-2 py-1 text-xs text-accent">{label}</span>
            {row.handler} <span className="text-xs font-normal text-muted">{row.registration_date}</span>
          </h4>
          {rub ? <>
            <p>约定 {rubles(cents(row.total_rub))} · 已收 {rubles(cents(row.total_rub) - cents(row.outstanding_rub))}</p>
            {cents(row.outstanding_rub) > 0n ? <>
              <p>对方还欠 <strong>{rubles(cents(row.outstanding_rub))}</strong></p>
              <button className={button} onClick={() => collect(row)}>补收卢布</button>
            </> : <p>已收齐</p>}
            <details><summary className="cursor-pointer" tabIndex={0}>往来记录（{row.events.length}）</summary>
              {row.events.map(e => <p key={e.id} className="my-1">{e.date} · {e.label} · {rubles(cents(e.rub_amount))} · 凭证 #{e.ledger_id} {e.note}</p>)}
            </details>
          </> : <>
            <p>{row.origin === 'exchange' ? '原欠' : '原借'} {yuan(row.borrowed)} · 已还 {formatCents(cents(row.borrowed) - cents(row.outstanding))}</p>
            {cents(row.outstanding) > 0n && <>
              <p>{row.origin === 'exchange' ? '剩余欠款' : '未还本金'} <strong>{yuan(row.outstanding)}</strong></p>
              <div className="flex flex-wrap gap-2">
                <button className={button} onClick={() => start('repay', row)}>公司账户还款</button>
                <button className={button} onClick={() => start('advance', row)}>经手人垫还</button>
              </div>
            </>}
            {cents(row.advanced) > 0n && <p>应付经手人 <strong>{yuan(row.advanced)}</strong></p>}
            {!cents(row.outstanding) && !cents(row.advanced) && <p>已结清</p>}
            {row.events.filter(e => cents(e.refundable) > 0n).map(e =>
              <button key={e.id} className={button} onClick={() => start('reimburse', row, e.id)}>
                归还垫款（凭证 #{e.ledger_id} · 余 {yuan(e.refundable)}）
              </button>)}
            <details><summary className="cursor-pointer" tabIndex={0}>往来记录（{row.events.length}）</summary>
              {row.events.map(e => <p key={e.id} className="my-1">
                {e.date} · {e.label} · {yuan(e.principal)}{cents(e.interest) > 0n && ' + 利息 ' + yuan(e.interest)} · 凭证 #{e.ledger_id}
                {e.original_ledger_id && ' · 原到账 #' + e.original_ledger_id} {e.note}
              </p>)}
            </details>
          </>}
        </section>;
      })}
    </div>}
  </article>;
}
