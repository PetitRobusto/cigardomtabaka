import { AddressCard } from './ShippingAddress';
import { useRef, useState } from 'react';
import { Minus, Plus, Truck, X } from 'lucide-react';
import type { FundAccount, SalesOrder } from '../../types';
import { adjustSalesRemainder, apiErrorMessage, changeSalesCharge, dispatchSalesItems, payDispatchCost, refundSalesDifference } from '../../api';
import { formatShanghaiDateTime } from '../../utils/businessDate';
import DateField from '../DateField';
import PaymentDialog from '../privnote/PaymentDialog';
import { remainingUnits, salesOrderActionBusinessDate, totalUnits } from './SalesOrderCard.logic';
import { formatCny, validatePositiveMoneyInput } from './salesState';

import { AccessoryPhoto } from '../AccessoryPicker';
import { saleProductName, saleUnit } from './salesProducts';
type Props = { order: SalesOrder; accounts: FundAccount[]; onChanged: () => void };
type Mode = '出库' | '修改客户人肉费' | '调整余货' | '登记人肉成本' | '登记退款';
const button = 'inline-flex items-center justify-center gap-1 rounded border border-border px-3 py-1.5 text-xs font-semibold hover:border-gold disabled:opacity-40';
const input = 'mt-1 block w-full min-w-0 rounded border border-border bg-white px-3 py-2 text-sm text-fg';

export default function SalesDispatchPanel({ order, accounts, onChanged }: Props) {
  const [dialog, setDialog] = useState<{ mode: Mode; batch?: number; snapshot: SalesOrder }>();
  const open = (mode: Mode, batch?: number) => setDialog({ mode, batch, snapshot: order });
  const batches = order.dispatches ?? [];
  const pending = order.fulfillment_status === 'confirmed';
  return <>
    {!order.refund_due && (order.can_dispatch ?? order.available_actions.includes('ship')) &&
      <button type="button" className={button} onClick={() => open('出库')}><Truck className="h-4 w-4" />出库</button>}
    {!batches.length && ((pending && order.price_revision) || (order.fulfillment_status === 'draft' && order.draft_revision != null)) &&
      <button type="button" className={button} onClick={() => open('修改客户人肉费')}>修改客户人肉费</button>}
    {pending && !order.refund_due && batches.length > 0 && <button type="button" className={button} onClick={() => open('调整余货')}>调整余货</button>}
    {!!order.refund_due && <button type="button" className={button + ' text-red-700'} onClick={() => open('登记退款')}>登记退款 {formatCny(order.refund_due)}</button>}
    {batches.length > 0 && <section className="order-last mt-2 w-full rounded border border-border text-xs">
      <h3 className="bg-[#FAF6EF] px-3 py-2 font-semibold">出库记录 · {batches.length} 次</h3>
      {batches.map((batch, index) => <div key={batch.id} className="space-y-1.5 border-t border-border px-3 py-3">
        <div className="flex flex-wrap items-center gap-2"><strong>第 {index + 1} 批 · {batch.business_date}</strong>
          <span className="text-muted">{batch.operator_name} 于 {formatShanghaiDateTime(batch.at)} 提交</span></div>
        {batch.lines.map(line => <div key={line.id} className="flex justify-between gap-3">
          <span className="flex items-center gap-2">
            {line.accessory_id != null && <AccessoryPhoto item={line} />}
            <span>{line.brand} {line.name}<span className="block text-muted">{line.specification || line.article || line.sku}</span></span>
          </span>
          <strong className="shrink-0">{line.quantity} {line.unit_label || line.unit}</strong>
        </div>)}
        <div className="flex flex-wrap items-center gap-2 text-muted">
          <span>商品 {formatCny(batch.goods)} · 客户人肉费 {formatCny(batch.fee)}</span>
          {batch.expense ? <span>实际成本 {formatCny(batch.expense.amount)} · {accounts.find(a => a.id === batch.expense?.account_id)?.name ?? '#' + batch.expense.account_id}</span> :
            !order.sales_transport_cost && <button type="button" className={button + ' ml-auto text-accent'} onClick={() => open('登记人肉成本', batch.id)}>单独登记本批支出</button>}
        </div>
      </div>)}
      {order.dispatch_adjustments?.map(change => <p className="border-t border-border px-3 py-2" key={change.id}>{change.business_date} · {change.operator_name} · {change.summary}</p>)}
    </section>}
    {dialog && <DispatchDialog order={dialog.snapshot} accounts={accounts} mode={dialog.mode} batch={dialog.batch}
      onClose={() => setDialog(undefined)} onChanged={onChanged} />}
  </>;
}

function DispatchDialog({ order, accounts, mode, batch, onClose, onChanged }: Props & {
  mode: Mode; batch?: number; onClose: () => void;
}) {
  const shipping = mode === '出库';
  const editing = mode === '调整余货';
  const charging = mode === '修改客户人肉费';
  const revision = order.fulfillment_status === 'draft' ? order.draft_revision : order.price_revision;
  const refund = mode === '登记退款';
  const rows = order.items.filter(i => remainingUnits(i) > 0);
  const ready = rows.filter(i => editing || i.dispatch_ready !== false);
  const maximum = () => Object.fromEntries(ready.map(i => [i.id, String(remainingUnits(i))]));
  const [counts, setCounts] = useState<Record<number, string>>(maximum);
  const [date, setDate] = useState(salesOrderActionBusinessDate);
  const [amount, setAmount] = useState('');
  const [account, setAccount] = useState(0);
  const locked = Boolean(order.dispatches?.length);
  const originalFee = Number(order.customer_transport_fee_cny);
  const [chargeCustomer, setChargeCustomer] = useState(originalFee > 0);
  const [fee, setFee] = useState(originalFee ? String(originalFee) : '');
  const feeValid = !chargeCustomer || validatePositiveMoneyInput(fee);
  const customerFee = chargeCustomer && feeValid ? Number(fee) : 0;
  const chargeChanged = customerFee !== originalFee;
  const newDue = (Math.round(Number(order.goods_amount_cny) * 100) + Math.round(customerFee * 100)) / 100;
  const overpaid = chargeChanged && newDue < Number(order.received_amount_cny ?? 0);
  const pendingProof = chargeChanged && order.payment_review?.status === 'pending';
  const withCost = mode === '登记人肉成本';
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const set = (id: number, value?: string) => setCounts(previous => {
    const next = { ...previous };
    if (value === undefined) delete next[id];
    else next[id] = value;
    return next;
  });
  const picked = ready.filter(i => counts[i.id] !== undefined);
  const items = picked.map(i => ({ id: i.id, quantity: Number(counts[i.id]) }));
  const valid = date && revision != null && (!charging || chargeChanged)
    && (!(charging || shipping) || (feeValid && !overpaid && !pendingProof && newDue < 1e10))
    && (!withCost || validatePositiveMoneyInput(amount))
    && (!(withCost || refund) || accounts.some(a => a.id === account))
    && (!(editing || shipping) || (editing || items.length > 0) && picked.every(i => {
      const count = Number(counts[i.id]);
      return counts[i.id] !== '' && Number.isSafeInteger(count) && count >= (editing ? 0 : 1) &&
        count <= (editing ? 99999 : remainingUnits(i));
    }) && (!editing || rows.some(i => Number(counts[i.id]) !== remainingUnits(i))));
  const goods = picked.reduce((sum, i) => sum + Math.round(Number(i.unit_price) * 100) * Number(counts[i.id]), 0);
  const prior = (order.dispatches ?? []).reduce((sum, b) => sum + Math.round(Number(b.goods) * 100), 0);
  const due = (prior + goods) / 100 + Number(order.customer_transport_fee_cny);
  const difference = Math.max(0, Number(order.received_amount_cny) - due);
  const submit = async () => {
    if (!valid || sending.current || revision == null) return;
    sending.current = true;
    setBusy(true);
    setError('');
    const charge = { payer: chargeCustomer ? 'customer' as const : 'company' as const, fee: chargeCustomer ? fee : '0' };
    try {
      if (charging) {
        await changeSalesCharge(order.id, { business_date: date, expected_revision: revision, charge });
      } else if (typeof revision === 'string') {
        const base = { business_date: date, expected_revision: revision };
        if (shipping) await dispatchSalesItems(order.id, { ...base, items, ...(chargeChanged ? { charge } : {}) });
        else if (editing) await adjustSalesRemainder(order.id, { ...base, items });
        else if (refund) await refundSalesDifference(order.id, { ...base, fund_account_id: account });
        else if (batch) await payDispatchCost(order.id, {
          business_date: date, batch_id: batch, actual_cost_cny: amount, fund_account_id: account,
        });
      }
      onClose();
      onChanged();
    } catch (e) {
      setError(apiErrorMessage(e, '提交失败，请重新核对订单'));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };
  return <PaymentDialog title={mode} width={shipping || editing ? '3xl' : 'md'} busy={busy} onClose={onClose}>
    <div className="w-full bg-white text-sm">
      <header className="sticky top-0 z-10 flex justify-between border-b border-border bg-[#FFFDFA] p-4 sm:px-6">
        <div><h3 className="font-display text-xl font-semibold">{shipping ? '确认出库' : mode}</h3>
          <p className="mt-1 text-xs text-muted">{order.order_number} · {order.customer_name || '散客'}</p></div>
        <button type="button" disabled={busy} onClick={onClose} className="self-start p-1" aria-label="关闭"><X size={18} /></button>
      </header>
      <fieldset disabled={busy} className="min-w-0 space-y-4 p-4 sm:px-6">
        {shipping && <section className="rounded border border-border bg-[#FFFDFA] p-3">
          <h4 className="mb-2 text-xs font-bold">核对收货地址</h4>
          <AddressCard value={order.shipping_address} />
          {!order.shipping_address && !locked && <p className="mt-1 text-xs text-muted">如需补填，请在首次出库前返回订单添加。</p>}
        </section>}
        {(shipping || editing) && <div>
          {shipping ? <div className="mb-2 flex items-center gap-2">
            <strong className="mr-auto text-xs">已选 {picked.length} / {ready.length} 项</strong>
            <button type="button" className={button + ' text-accent'} onClick={() => setCounts(maximum())}>全选</button>
            <button type="button" className={button} onClick={() => setCounts({})}>清空</button>
          </div> : <div className="mb-2 flex items-center gap-2 text-xs">
            <span className="mr-auto">已出库数量锁定，余货填 0 即取消该项。</span>
            <button type="button" className={button} onClick={() => setCounts(Object.fromEntries(rows.map(i => [i.id, '0'])))}>取消全部余货</button>
          </div>}
          <div className="divide-y divide-border overflow-hidden rounded border border-border">
            {rows.map(item => {
              const max = remainingUnits(item);
              const selected = counts[item.id] !== undefined;
              const value = Number(counts[item.id] ?? 0);
              const enabled = editing || item.dispatch_ready !== false;
              const min = editing ? 0 : 1;
              const limit = editing ? 99999 : max;
              const name = saleProductName(item);
              const unit = saleUnit(item);
              return <div key={item.id} className={'flex flex-wrap items-center justify-between gap-2 p-3 ' + (selected ? 'bg-[#FFFCF7]' : '')}>
                {item.accessory_id != null && <AccessoryPhoto item={{ ...item, name }} />}
                <label className="flex min-w-0 flex-1 basis-40 items-center gap-3">
                  {shipping && <input type="checkbox" className="h-4 w-4 shrink-0 accent-accent" checked={selected} disabled={!enabled}
                    onChange={e => set(item.id, e.target.checked ? String(max) : undefined)} />}
                  <span className="min-w-0">
                    <strong className="block break-words">{item.cigar_brand_cn || item.cigar_brand} {name}</strong>
                    <span className="mt-1 block text-xs text-muted">{item.specification || (item.accessory_id != null ? item.article || item.sku : item.box_size ? item.box_size + ' 支/盒' : '散支')}</span>
                    <span className="mt-1 block text-xs">已出 {totalUnits(item) - max} · 剩余 {max} {unit}</span>
                  </span>
                </label>
                {enabled ? <div className="ml-auto flex items-center gap-2">
                  <div className="flex items-center rounded border border-border bg-white">
                    <button type="button" disabled={!selected || value <= min} aria-label={'减少' + name} className="p-2.5 disabled:opacity-30" onClick={() => set(item.id, String(value - 1))}><Minus size={14} /></button>
                    <input type="number" aria-label={name + (editing ? '剩余数量' : '出库数量')} min={min} max={limit} step="1" inputMode="numeric" disabled={!selected}
                      className="w-14 border-x border-border py-2 text-center font-mono [appearance:textfield] invalid:text-red-700 [&::-webkit-inner-spin-button]:appearance-none"
                      value={counts[item.id] ?? ''} onChange={e => set(item.id, e.target.value)} />
                    <button type="button" disabled={!selected || value >= limit} aria-label={'增加' + name} className="p-2.5 disabled:opacity-30" onClick={() => set(item.id, String(value + 1))}><Plus size={14} /></button>
                  </div><span className="text-xs text-muted">{unit}</span>
                </div> : <span className="text-xs text-muted">待到货</span>}
              </div>;
            })}
          </div>
          {editing && <p className="mt-3 text-xs">调整后应收 {formatCny(due)}（保留原人肉费）{difference > 0 && ' · 待退款 ' + formatCny(difference)}</p>}
        </div>}
        {refund && <p>本次退清 <strong>{formatCny(order.refund_due)}</strong>，请在实际付款后登记。</p>}
        {(shipping || charging) && <section className="rounded border border-border text-xs">
          <div className="space-y-2 bg-[#FFFCF7] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <strong>整单人肉费</strong>
              {locked ? <span className="text-muted">首批出库已确认</span> :
                <div role="group" aria-label="人肉费承担方" className="inline-flex rounded border border-border bg-white p-0.5">
                  {[false, true].map(charge => <button type="button" key={String(charge)} aria-pressed={chargeCustomer === charge}
                    className={'rounded px-3 py-2 font-semibold ' + (chargeCustomer === charge ? 'bg-accent text-white' : 'text-muted')}
                    onClick={() => setChargeCustomer(charge)}>{charge ? '向客户收费' : '公司承担'}</button>)}
                </div>}
            </div>
            {chargeCustomer && !locked && <label className="flex flex-wrap items-center justify-between gap-2">
              向客户收取的整单人肉费（元）
              <input type="number" inputMode="decimal" min="0.01" step="0.01" className="w-36 rounded border border-border bg-white px-3 py-2 text-right text-sm" value={fee} placeholder="请输入金额" onChange={e => setFee(e.target.value)} />
            </label>}
            <div className="flex flex-wrap justify-between gap-2">
              <span className="text-muted">{chargeCustomer
                ? feeValid ? '向客户收取 ' + formatCny(customerFee) + '，按各批商品金额分摊' : '请填写整单收费金额'
                : '公司承担，向客户收取 ¥0.00'}</span>
              <strong>整单应收 {feeValid ? formatCny(newDue) : '待填写'}</strong>
            </div>
            {pendingProof && <p role="alert" className="text-red-700">请先核实已有的付款凭证，再修改客户人肉费。</p>}
            {newDue >= 1e10 && <p role="alert" className="text-red-700">整单应收超出可记录范围。</p>}
            {feeValid && overpaid && <p role="alert" className="text-red-700">调整后应收低于已收金额，请先核对收款。</p>}
          </div>
        </section>}
        {withCost && <p className="rounded border border-border bg-[#FFFCF7] p-3 text-sm">
          仅登记本批单独支付的人肉费，会扣减所选账户余额。已在账务工作台集中结算的支出，请勿重复登记。
        </p>}
        <div className="grid gap-3 text-xs">
          <label>业务日期<DateField value={date} onChange={e => setDate(e.target.value)} className={input} /></label>
          {withCost && <label>付给带货人的金额（元）<input type="number" min="0.01" step="0.01" value={amount} className={input} onChange={e => setAmount(e.target.value)} /></label>}
          {(withCost || refund) && <label>付款账户<select value={account} className={input} onChange={e => setAccount(Number(e.target.value))}>
            <option value={0}>请选择人民币账户</option>{accounts.map(a => <option value={a.id} key={a.id}>{a.name}</option>)}
          </select></label>}
        </div>
        {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
      </fieldset>
      <footer className="sticky bottom-0 flex flex-wrap items-center justify-end gap-2 border-t border-border bg-[#FFFDFA] p-4 sm:px-6">
        {shipping && <span className="mr-auto text-xs">本次商品 <strong className="block font-mono text-base">{formatCny(goods / 100)}</strong></span>}
        <button type="button" className={button + ' min-h-10'} disabled={busy} onClick={onClose}>取消</button>
        <button type="button" className="min-h-10 rounded bg-accent px-4 font-semibold text-white disabled:opacity-40" disabled={!valid || busy} onClick={submit}>{busy ? '提交中…' : shipping ? '确认出库' : editing ? '确认调整' : charging ? '保存客户人肉费' : '确认登记'}</button>
      </footer>
    </div>
  </PaymentDialog>;
}
