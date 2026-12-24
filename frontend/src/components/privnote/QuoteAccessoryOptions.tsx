import { useState } from 'react';
import { AccessoryPhoto, type Accessory } from '../AccessoryPicker';
import { matchesAccessory } from '../../features/accessories/catalog';
import { formatDisplayPrice } from '../../utils/formatDisplayPrice';

const modes = { off: '不展示', all: '全部配件', custom: '选择配件' };
export type AccessoryQuoteMode = keyof typeof modes;

export default function QuoteAccessoryOptions({
  mode, setMode, items, selectedIds, setSelectedIds, loading, failed, onRetry,
}: {
  mode: AccessoryQuoteMode;
  setMode: (mode: AccessoryQuoteMode) => void;
  items: Accessory[];
  selectedIds: number[];
  setSelectedIds: (ids: number[]) => void;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  const [search, setSearch] = useState('');
  const visible = items.filter(item => matchesAccessory(item, search));
  return <section className="rounded-sm border border-border bg-white p-4 sm:p-5">
    <fieldset>
      <legend className="mb-3 text-sm font-semibold">配件报价</legend>
      <div className="flex flex-wrap gap-3 text-sm">
        {(Object.entries(modes) as [AccessoryQuoteMode, string][]).map(([value, label]) =>
          <label key={value} className="flex items-center gap-1.5">
            <input type="radio" name="accessory_quote" value={value} checked={mode === value} onChange={() => setMode(value)} className="accent-accent" />
            {label}
          </label>)}
      </div>
    </fieldset>
    {mode !== 'off' && loading && <p className="mt-3 text-sm text-muted">正在读取配件…</p>}
    {mode !== 'off' && failed && <button type="button" className="mt-3 text-sm text-accent underline" onClick={onRetry}>配件加载失败，重试</button>}
    {mode !== 'off' && !loading && !failed && <>
      {items.length > 0 && <p className="mt-3 text-xs text-muted">配件单价随人民币批发价更新。</p>}
      {mode === 'all' && items.length > 0 && <p className="mt-1 text-sm">将展示 {items.length} 款配件</p>}
      {mode === 'custom' && items.length > 0 && <>
        <input type="search" aria-label="搜索报价配件" placeholder="搜索中文名、俄文名或货号" value={search} onChange={event => setSearch(event.target.value)} className="mt-3 w-full rounded border border-border px-3 py-2 text-sm" />
        <ul className="mt-2 max-h-72 divide-y divide-border overflow-auto">
          {visible.map(item => <li key={item.id} className="flex items-center gap-2 px-1 py-2 text-sm">
            <AccessoryPhoto item={item} />
            <label className="flex min-w-0 flex-1 items-center gap-2">
              <input type="checkbox" checked={selectedIds.includes(item.id)} onChange={event => setSelectedIds(
                event.target.checked ? [...selectedIds, item.id] : selectedIds.filter(id => id !== item.id),
              )} className="accent-accent" />
              <span className="min-w-0 flex-1 break-words">{item.name}</span>
              <span className="shrink-0 text-xs text-muted">{formatDisplayPrice(item.wholesale_price)} / {item.unit}</span>
            </label>
          </li>)}
        </ul>
        {visible.length === 0 && <p className="mt-2 text-sm text-muted">没有匹配的配件</p>}
      </>}
      {items.length === 0 && <p className="mt-2 text-sm text-muted">暂无可报价配件</p>}
    </>}
  </section>;
}
