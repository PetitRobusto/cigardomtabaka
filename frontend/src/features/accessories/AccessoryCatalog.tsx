import { useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Plus } from 'lucide-react';
import { apiErrorMessage } from '../../api';
import { AccessoryPhoto, type Accessory } from '../../components/AccessoryPicker';
import AccessoryHistory from './AccessoryHistory';
import { formatCny } from '../../components/sales/salesState';
import { accessoryCategories, accessoriesKey, fetchAccessories, matchesAccessory, saveAccessory } from './catalog';

const control = 'w-full rounded border border-border bg-white px-3 py-2 text-sm text-fg';
const secondary = 'rounded border border-border bg-white px-3 py-1.5 text-sm text-fg hover:border-gold';
const primary = 'rounded bg-accent px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50';

export default function AccessoryCatalog() {
  const [open, setOpen] = useState(false);
  return <div className="mb-5">
    <button type="button" className={secondary + ' inline-flex items-center gap-2'} aria-expanded={open} onClick={() => setOpen(!open)}>
      配件档案 <ChevronDown size={14} className={open ? 'rotate-180' : ''} />
    </button>
    {open && <AccessoryDirectory />}
  </div>;
}

function AccessoryDirectory() {
  const [search, setSearch] = useState('');
  const [editing, setEditing] = useState<Accessory | 'new' | null>(null);
  const [viewed, setViewed] = useState<number | null>(null);
  const list = useQuery({ queryKey: accessoriesKey, queryFn: fetchAccessories });
  const items = (list.data ?? []).filter(item => matchesAccessory(item, search));
  return <section aria-label="配件档案" className="mt-3 rounded-md border border-border bg-white p-4 shadow-sm">
    <div className="flex flex-wrap items-center gap-2">
      <input className={control + ' min-w-0 flex-1'} type="search" aria-label="搜索配件档案" placeholder="搜索中文名、俄文名或货号" value={search} onChange={event => setSearch(event.target.value)} />
      <button type="button" className={primary + ' inline-flex items-center gap-1'} onClick={() => { setEditing('new'); setViewed(null); }}><Plus size={14} />新增配件</button>
    </div>
    {editing && <AccessoryForm key={editing === 'new' ? 'new' : editing.id} item={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    {viewed !== null && <AccessoryHistory viewed={viewed} onClose={() => setViewed(null)} />}
    {list.isPending && <p className="mt-3 text-sm text-muted">正在读取配件档案…</p>}
    {list.isError && <button type="button" className={secondary + ' mt-3'} onClick={() => void list.refetch()}>配件档案加载失败，重试</button>}
    {list.isSuccess && items.length === 0 && <p className="mt-3 text-sm text-muted">{search ? '没有匹配的配件' : '暂无配件档案'}</p>}
    <ul className="mt-3 max-h-[36rem] divide-y divide-border overflow-auto">
      {items.map(item => <li key={item.id} className="flex flex-wrap items-center gap-3 py-3">
        <AccessoryPhoto item={item} />
        <div className="min-w-28 flex-1">
          <p className="text-sm font-semibold">{item.name} {!item.is_active && <span className="text-xs font-normal text-muted">未启用</span>}</p>
          {item.name_ru && <p className="break-words text-xs text-muted">{item.name_ru}</p>}
          <p className="text-xs text-muted">{[item.category_name, item.article, item.sku].filter(Boolean).join(' · ')}</p>
        </div>
        <div className="text-xs text-muted">
          <p>批发 {item.wholesale_price == null ? "—" : formatCny(item.wholesale_price)} / {item.unit}</p>
          <p>零售 {item.retail_price == null ? "—" : formatCny(item.retail_price)} / {item.unit}</p>
        </div>
        <div className="flex gap-2">
          <button type="button" className={secondary} onClick={() => { setEditing(item); setViewed(null); }} aria-label={`编辑${item.name}`}>编辑</button>
          <button type="button" className={secondary} onClick={() => { setViewed(item.id); setEditing(null); }} aria-label={`查看${item.name}成本、毛利与流水`}>成本与流水</button>
        </div>
      </li>)}
    </ul>
  </section>;
}

function AccessoryForm({ item, onClose }: { item: Accessory | null; onClose: () => void }) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    for (const field of ['is_active', 'can_preorder']) {
      form.set(field, form.has(field) ? 'true' : 'false');
    }
    const image = form.get('image');
    if (image instanceof File && !image.name) form.delete('image');
    setBusy(true);
    setError('');
    try {
      await saveAccessory(form, item?.id);
      await client.invalidateQueries({ queryKey: accessoriesKey });
      onClose();
    } catch (error) {
      setError(apiErrorMessage(error, '保存配件失败，请重试'));
    } finally {
      setBusy(false);
    }
  }

  return <form onSubmit={submit} className="mt-3 rounded border border-border bg-cream p-3">
    <h3 className="mb-3 text-sm font-semibold">{item ? `编辑 ${item.name}` : '新增配件'}</h3>
    <fieldset disabled={busy} className="grid gap-3 text-xs text-muted sm:grid-cols-2 lg:grid-cols-3">
      <label>中文名<input className={control} name="name" required maxLength={200} defaultValue={item?.name} /></label>
      <label>俄文名<input className={control} name="name_ru" maxLength={500} defaultValue={item?.name_ru} /></label>
      <label>货号<input className={control} name="article" maxLength={80} defaultValue={item?.article} /></label>
      <label>内部编码<input className={control} name="sku" placeholder="留空自动生成" maxLength={80} defaultValue={item?.sku} /></label>
      <label>类别<select className={control} name="category" defaultValue={item?.category ?? 'other'}>
        {Object.entries(accessoryCategories).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </select></label>
      <label>单位<select className={control} name="unit" defaultValue={item?.unit ?? '件'}>
        {['件', '个', '把', '套'].map(unit => <option key={unit}>{unit}</option>)}
      </select></label>
      <label>供方参考价（RUB）<input className={control} name="reference_price_rub" type="number" min="0" step="0.01" defaultValue={item?.reference_price_rub ?? ''} /></label>
      <label>批发价（CNY）<input className={control} name="wholesale_price" type="number" min="0.01" step="0.01" defaultValue={item?.wholesale_price ?? ''} /></label>
      <label>零售价（CNY）<input className={control} name="retail_price" type="number" min="0.01" step="0.01" defaultValue={item?.retail_price ?? ''} /></label>
      <label className="sm:col-span-2">备注<textarea className={control} name="note" rows={2} defaultValue={item?.note} /></label>
      <label>商品图片<input className="block max-w-full py-2" name="image" type="file" accept="image/jpeg,image/png,image/webp" /></label>
      <label className="flex items-center gap-2"><input name="is_active" type="checkbox" defaultChecked={item?.is_active ?? false} />启用商品</label>
      <label className="flex items-center gap-2"><input name="can_preorder" type="checkbox" defaultChecked={item?.can_preorder ?? false} />允许预售</label>
    </fieldset>
    {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}</p>}
    <div className="mt-3 flex gap-2">
      <button type="submit" className={primary} disabled={busy}>{busy ? '保存中…' : '保存配件'}</button>
      <button type="button" className={secondary} onClick={onClose} disabled={busy}>取消</button>
    </div>
  </form>;
}
