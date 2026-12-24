import { boxDefault, usePriceBook } from '../../features/pricing/references';
import { BoxPrices } from '../../features/pricing/StaffPrices';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { apiErrorMessage, changeSalesItems, updateSalesOrder } from '../../api';
import type { SalesOrder } from '../../types';
import AccessoryPicker, { AccessoryPhoto } from '../AccessoryPicker';
import AccessoryPrices from './AccessoryPrices';
import { saleUnit } from './salesProducts';
import { formatCny } from './salesState';
import DraftProductPicker from './DraftProductPicker';
import DraftNavigationGuard from './DraftNavigationGuard';
import { catalogAccessory, confirmedItems, draftAmounts, draftGoodsCents, draftItemsPayload, draftProducts, type DraftProduct } from './salesDraftItems';

export default function SalesDraftItemsEditor({ order, onSaved, onCancel, onStateChange }: {
  order: SalesOrder; onSaved: (order: SalesOrder) => void; onCancel: () => void;
  onStateChange: (state: { dirty: boolean; busy: boolean }) => void;
}) {
  const book = usePriceBook();
  const [original] = useState(() => draftProducts(order));
  const [rows, setRows] = useState(original);
  const [picker, setPicker] = useState<number | 'add' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const errorRef = useRef<HTMLParagraphElement>(null);
  const inFlight = useRef(false);
  const dirty = JSON.stringify(rows) !== JSON.stringify(original);
  const { goods, transport, total } = draftAmounts(order, rows);
  const confirmed = order.fulfillment_status === 'confirmed';
  const received = order.received_amount_cny ?? 0;
  const remaining = total === null ? null : (total - Math.round(received * 100)) / 100;
  const issue = !confirmed || total === null || !rows.length ? ''
    : remaining !== null && remaining < 0 ? '修改后订单金额不能低于已收款。'
    : order.payment_review?.status === 'pending' && total !== Math.round(order.amount_due_cny * 100)
      ? '有待核实的付款凭证，请先处理凭证再修改订单总额。' : '';
  useEffect(() => { onStateChange({ dirty, busy }); }, [dirty, busy, onStateChange]);
  useEffect(() => { if (error) errorRef.current?.focus(); }, [error]);
  const update = (index: number, patch: Partial<DraftProduct>) => setRows(current => current.map((row, i) => i === index ? { ...row, ...patch } : row));
  const selectProduct = (product: DraftProduct) => {
    const row = product.cigarId === null ? product
      : { ...product, unitPrice: boxDefault(book, product.cigarId, product.saleUnit, Number(product.boxSize)) };
    setRows(current => picker === 'add' ? [...current, row] : current.map((item, index) => index === picker ? row : item));
    setPicker(null);
  };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (inFlight.current || picker !== null || issue || !dirty) return;
    setError('');
    try {
      inFlight.current = true; setBusy(true);
      if (confirmed && !order.price_revision) throw new Error('请刷新订单后重新编辑');
      const saved = confirmed
        ? await changeSalesItems(order.id, order.price_revision!, confirmedItems(order, rows))
        : await updateSalesOrder(order.id, draftItemsPayload(order, rows));
      onSaved(saved);
    } catch (failure) { setError(apiErrorMessage(failure, '商品保存失败，请重试')); }
    finally { inFlight.current = false; setBusy(false); }
  };
  const inputClass = 'mt-1 w-full min-w-0 rounded border border-border bg-white px-2 py-2 text-sm text-fg outline-none focus:border-gold';
  return <form onSubmit={save} noValidate aria-label={confirmed ? '编辑已确认订单商品' : '编辑草稿商品'} className="space-y-3">
    <DraftNavigationGuard dirty={dirty} busy={busy} />
    <p className="text-xs leading-relaxed text-muted">{confirmed
      ? '保存后立即调整库存预留和预售额度，已收款保持不变。'
      : '修改后仍是草稿，不占库存和预售额度；确认订单时才校验并预留。预售数量合计超过来源剩余额度时将无法确认。'}</p>
    {error && <p ref={errorRef} role="alert" tabIndex={-1} className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
    <fieldset disabled={busy} className="min-w-0 space-y-3">
      {rows.map((row, index) => {
        const line = draftGoodsCents([row]);
        const unit = saleUnit({ sale_unit: row.saleUnit, unit_label: row.unitLabel });
        return <section key={index} aria-label={`商品 ${index + 1}`} className="grid grid-cols-2 gap-3 rounded border border-border p-3 xl:grid-cols-[minmax(160px,2fr)_minmax(120px,1fr)_80px_100px_90px]">
          <div className="col-span-2 min-w-0 xl:col-span-1">
            <div className="flex items-center gap-2">
              {row.accessoryId != null && <AccessoryPhoto item={row} />}
              <div><strong className="block break-words text-sm">{row.name}</strong>
                {row.accessoryId != null && <span className="text-xs text-muted">{row.article || row.sku}</span>}
              </div>
            </div>
            <p className="mt-1 text-xs text-muted">{row.fulfillmentType === 'preorder' ? `预售 · ${row.sourceNumber || (row.sourceId ? `采购单 #${row.sourceId}` : '历史预售 · 未关联采购来源')}` : '现货'}</p>
            <div className="mt-2 flex gap-4 text-xs">{!confirmed && <button type="button" onClick={() => setPicker(index)} className="text-accent underline">替换商品</button>}<button type="button" onClick={() => { setRows(current => current.filter((_, i) => i !== index)); setPicker(null); }} className="text-muted">移除</button></div>
          </div>
          <div className="min-w-0 text-xs text-muted">{row.saleUnit === 'piece' ? '单位' : '包装'}
            {(row.packagingOptions?.length ?? 0) > 1 ? <select aria-label="选择库存规格" value={`${row.saleUnit}:${row.boxSize}`} onChange={event => {
              const packaging = row.packagingOptions?.find(option => `${option.saleUnit}:${option.boxSize}` === event.target.value);
              if (packaging && row.cigarId != null) update(index, {
                ...packaging, quantity: '1',
                unitPrice: boxDefault(book, row.cigarId, packaging.saleUnit, Number(packaging.boxSize)),
              });
            }} className={inputClass}>{row.packagingOptions?.map(option => <option key={`${option.saleUnit}:${option.boxSize}`} value={`${option.saleUnit}:${option.boxSize}`}>{option.saleUnit === 'box' ? `${option.boxSize} 支/盒` : '散支'}</option>)}</select> : <strong className="mt-2 block font-normal text-fg">{row.saleUnit === 'box' ? `${row.boxSize} 支/盒` : row.saleUnit === 'piece' ? unit : '散支'}</strong>}
            {!confirmed && row.saleUnit !== 'piece' && <span className="mt-1 block">{(row.packagingOptions?.length ?? 0) > 1 ? '按现有库存规格选择' : '换包装请点「替换商品」'}</span>}
          </div>
          <label className="block min-w-0 text-xs text-muted">数量（{unit}）<input inputMode="numeric" value={row.quantity} onChange={event => update(index, { quantity: event.target.value })} className={inputClass} /></label>
          {confirmed && row.itemId
            ? <div className="text-xs text-muted">单价（元/{unit}）<strong className="mt-3 block font-mono text-fg">{formatCny(Number(row.unitPrice))}</strong></div>
            : <div><label className="block min-w-0 text-xs text-muted">单价（元/{unit}）<input inputMode="decimal" value={row.unitPrice} placeholder="填写售价" onChange={event => update(index, { unitPrice: event.target.value })} className={inputClass} /></label>
            {row.saleUnit === 'box' && row.cigarId != null && <BoxPrices id={row.cigarId} size={Number(row.boxSize)} price={row.unitPrice}
              change={unitPrice => update(index, { unitPrice })} />}
            {row.saleUnit === 'piece' && <AccessoryPrices item={row} onChange={unitPrice => update(index, { unitPrice })} />}
          </div>}
          <div className="min-w-0 text-xs text-muted">小计<strong className="mt-3 block break-all font-mono text-sm text-fg">{line === null ? '待填写' : formatCny(line / 100)}</strong></div>
        </section>;
      })}
      {!rows.length && <p className="rounded border border-dashed border-border p-4 text-sm text-muted">至少添加一款商品后才能保存。</p>}
      {picker !== null ? <DraftProductPicker confirmed={confirmed} key={picker} initial={picker === 'add' ? undefined : rows[picker]} disabled={busy} onSelect={selectProduct} onClose={() => setPicker(null)} /> : <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => setPicker('add')} className="rounded border border-border px-3 py-2 text-sm">＋ 添加商品</button>
        <AccessoryPicker purpose="sale" disabled={busy} onSelect={item => setRows(current => [...current, catalogAccessory(item)])} />
      </div>}
    </fieldset>
    <footer className="sticky bottom-0 z-10 flex flex-wrap items-end justify-between gap-3 rounded border border-border bg-[#FFFDFA] p-3">
      <div className="space-y-1 text-xs"><p>商品金额 <strong className="font-mono">{goods === null ? '待填写' : formatCny(goods / 100)}</strong> · 客户人肉费 {formatCny((transport ?? 0) / 100)}</p><p>订单合计 <strong className="font-mono text-base">{total === null ? '待填写' : formatCny(total / 100)}</strong> <span role="status" className="text-muted">{dirty ? '未保存' : '未修改'}</span></p></div>
      {confirmed && <div className="text-xs">已收 {formatCny(received)} · 待收 {remaining === null || remaining < 0 ? '—' : formatCny(remaining)}
        {issue && <p role="alert" className="mt-1 text-red-700">{issue}</p>}
      </div>}
      <div className="flex gap-2"><button type="button" disabled={busy} onClick={onCancel} className="rounded border border-border px-3 py-2 text-sm disabled:opacity-50">放弃修改</button><button disabled={busy || !dirty || !rows.length || picker !== null || !!issue} className="rounded bg-accent px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">{busy ? '保存中…' : confirmed ? '保存修改' : '保存草稿'}</button></div>
    </footer>
  </form>;
}
