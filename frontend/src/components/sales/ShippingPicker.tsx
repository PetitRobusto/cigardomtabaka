import { useState } from 'react';
import type { SalesOrder } from '../../types';
import { apiErrorMessage, changeShippingAddress } from '../../api';
import { moscowBusinessDate } from '../../utils/businessDate';
import PaymentDialog from '../privnote/PaymentDialog';
import { AddressCard, AddressFields } from './ShippingAddress';
import { useShipping } from './useShipping';

const link = 'py-1 text-xs font-semibold hover:text-accent hover:underline';

export function ShippingPicker({ shipping, busy }: { shipping: ReturnType<typeof useShipping>; busy: boolean }) {
  const { customerId, rows, selected, choose, manual, pending, stale, book } = shipping;
  const [switching, setSwitching] = useState(false);
  function fill() {
    choose({ recipient_name: selected?.recipient_name ?? '', phone: selected?.phone ?? '', address: selected?.address ?? '' });
    setSwitching(false);
  }
  return <fieldset disabled={busy} className="min-w-0 space-y-2 rounded-md border border-border bg-[#FFFDFA] px-3 py-2 text-xs">
    <div className="flex flex-wrap items-center gap-x-3">
      <span className="mr-auto font-semibold">收货地址 <span className="font-normal text-muted">选填</span></span>
      {!!rows.length && <button type="button" className={link} aria-expanded={switching}
        onClick={() => setSwitching(!switching)}>{switching ? '收起地址簿' : '切换地址'}</button>}
      {!manual && <button type="button" className={link} onClick={fill}>{selected ? '修改' : '手动填写'}</button>}
      {(selected || manual || pending || stale) && <button type="button" className={link}
        onClick={() => { choose(null); setSwitching(false); }}>清空</button>}
      {customerId && shipping.value === undefined && !pending && <button type="button" className={link}
        onClick={() => { choose(null); setSwitching(false); }}>本单留空</button>}
    </div>
    {book.isError || book.isPaused || stale ? <p role="alert" className="text-accent">
      {stale ? '所选地址已变更，请重新选择。' : '地址簿加载失败，可手动填写或清空。'}
      <button type="button" className={link} onClick={() => book.refetch()}>重新加载</button>
    </p> : pending && <p className="text-muted">正在加载默认地址…</p>}
    {switching && <div className="space-y-2">
      <button type="button" className={link} disabled={book.isFetching} onClick={() => book.refetch()}>刷新地址簿</button>
      {rows.map(row => <button type="button" key={row.id} aria-pressed={selected?.id === row.id}
        className="block w-full rounded border border-border bg-white p-3 text-left hover:border-gold aria-pressed:border-gold"
        onClick={() => { choose({ address_id: row.id, updated_at: row.updated_at }); setSwitching(false); }}>
        <AddressCard value={row} isDefault={row.is_default} copy={false} />
      </button>)}
    </div>}
    {manual ? <>
      {shipping.guestChanged && <p role="alert" className="text-accent">散客姓名已更改，请核对地址或清空。
        <button type="button" className={link} onClick={() => choose(manual)}>确认沿用</button>
      </p>}
      <AddressFields value={manual} onChange={choose} />
      {customerId && <div className="flex flex-wrap gap-x-4 gap-y-2 py-1">
        <label className="flex items-center gap-2"><input type="checkbox" checked={!!manual.save_to_book}
          onChange={e => choose({ ...manual, save_to_book: e.target.checked, is_default: false })} />保存到客户地址簿</label>
        {manual.save_to_book && (rows.length || !book.isSuccess ? <label className="flex items-center gap-2"><input type="checkbox" checked={!!manual.is_default}
          onChange={e => choose({ ...manual, is_default: e.target.checked })} />同时设为默认地址</label>
          : <span className="text-muted">首条地址自动设为默认</span>)}
      </div>}
    </> : !pending && !stale && <AddressCard value={selected} isDefault={selected?.is_default} copy={false} />}
  </fieldset>;
}

export function OrderShipping({ order, onSaved }: { order: SalesOrder; onSaved: (order: SalesOrder) => void }) {
  const [editing, setEditing] = useState<SalesOrder>();
  return <section>
    <div className="mb-2 flex items-center justify-between">
      <h3 className="text-xs font-bold tracking-wide">收货地址</h3>
      {order.can_edit_shipping_address && <button type="button" className={link + ' text-accent'} onClick={() => setEditing(order)}>
        {order.shipping_address ? '修改地址' : '添加地址'}
      </button>}
    </div>
    <div className="rounded border border-border bg-[#FFFDFA] p-3"><AddressCard value={order.shipping_address} /></div>
    {editing && <ShippingDialog order={editing} onClose={() => setEditing(undefined)} onSaved={onSaved} />}
  </section>;
}

function ShippingDialog({ order, onClose, onSaved }: { order: SalesOrder; onClose: () => void; onSaved: (order: SalesOrder) => void }) {
  const shipping = useShipping(order.customer?.deleted_at ? null : order.customer_id, order.shipping_address ?? null);
  const revision = order.fulfillment_status === 'draft' ? order.draft_revision : order.price_revision;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit() {
    if (revision == null || busy || shipping.blocked) return;
    setBusy(true);
    setError('');
    try {
      const saved = await changeShippingAddress(order.id, shipping.value ?? null, revision, moscowBusinessDate());
      shipping.afterSave();
      onSaved(saved);
      onClose();
    } catch (e) {
      setError(apiErrorMessage(e, '地址保存失败'));
    } finally {
      setBusy(false);
    }
  }
  return <PaymentDialog title="修改收货地址" width="xl" onClose={onClose} busy={busy}>
    <form className="space-y-4 p-5" onSubmit={e => { e.preventDefault(); void submit(); }}>
      <h3 className="font-display text-lg font-semibold">修改收货地址</h3>
      <p className="text-xs text-muted">{order.order_number} · {order.customer_name || '散客'} · 首次出库后地址锁定</p>
      <ShippingPicker shipping={shipping} busy={busy} />
      {error && <p role="alert" className="text-xs text-accent">{error}</p>}
      <div className="flex justify-end gap-3">
        <button type="button" disabled={busy} onClick={onClose} className={link}>取消</button>
        <button disabled={busy || shipping.blocked || revision == null} className="rounded bg-accent px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">保存地址</button>
      </div>
    </form>
  </PaymentDialog>;
}
