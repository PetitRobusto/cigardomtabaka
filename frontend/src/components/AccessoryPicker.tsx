import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { accessoriesKey, fetchAccessories, matchesAccessory } from '../features/accessories/catalog';
import { ImageIcon, Plus, X } from 'lucide-react';

export type Accessory = {
  id: number;
  sku: string;
  article: string;
  name: string;
  name_ru: string;
  category: string;
  category_name: string;
  unit: string;
  thumb_url: string | null;
  image_url: string | null;
  wholesale_price: number | null;
  retail_price: number | null;
  reference_price_rub: number | null;
  is_active: boolean;
  can_preorder: boolean;
  total_stock: number;
  reserved_quantity: number;
  received_quantity?: number;
  shipped_quantity?: number;
  on_hand_quantity: number;
  total_cost: number;
  profit: number;
  note: string;
};

type PhotoItem = { name?: string; thumb_url?: string | null; image_url?: string | null };

function Preview({ src, name, close }: { src: string; name: string; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog?.showModal) dialog.showModal();
    else if (dialog) dialog.open = true;
    return () => dialog?.close?.();
  }, []);
  return createPortal(
    <dialog ref={ref} aria-label={name} onCancel={close} onClick={event => {
      event.stopPropagation();
      if (event.target === ref.current) close();
    }} className="m-auto max-w-[94vw] rounded-lg bg-white p-4 shadow-xl backdrop:bg-black/60">
      <div className="mb-3 flex items-center justify-between gap-5 text-sm font-medium">
        {name}
        <button type="button" aria-label="关闭图片" onClick={close} className="rounded p-2 hover:bg-cream"><X size={18} /></button>
      </div>
      <img src={src} alt={name} className="max-h-[75vh] w-[min(72vw,34rem)] object-contain" />
    </dialog>, document.body,
  );
}

export function AccessoryPhoto({ item }: { item: PhotoItem }) {
  const [open, setOpen] = useState(false);
  const src = item.image_url || item.thumb_url;
  const name = item.name || '配件';
  if (!src) return <span className="grid h-12 w-12 shrink-0 place-items-center rounded bg-cream text-muted" aria-label="暂无图片"><ImageIcon size={18} /></span>;
  return <>
    <button type="button" onClick={event => { event.stopPropagation(); setOpen(true); }}
      aria-label={'放大查看' + name} className="h-12 w-12 shrink-0 cursor-zoom-in overflow-hidden rounded border border-border bg-white p-0.5">
      <img loading="lazy" alt={name} src={item.thumb_url || src} className="h-full w-full object-contain" />
    </button>
    {open && <Preview src={src} name={name} close={() => setOpen(false)} />}
  </>;
}

type Props = { purpose: 'purchase' | 'sale'; onSelect: (item: Accessory) => void; disabled?: boolean };

export default function AccessoryPicker({ purpose, onSelect, disabled }: Props) {
  const [open, setOpen] = useState(false);
  return <div className="min-w-0">
    <button type="button" disabled={disabled} aria-expanded={open} className="inline-flex items-center gap-1 py-2 text-xs font-medium text-muted hover:text-accent"
      onClick={() => setOpen(!open)}>{open ? <X size={14} /> : <Plus size={14} />}添加配件</button>
    {open && <PickerList purpose={purpose} disabled={disabled} onSelect={item => { onSelect(item); setOpen(false); }} />}
  </div>;
}

function PickerList({ purpose, onSelect, disabled }: Props) {
  const [query, setQuery] = useState('');
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: accessoriesKey, queryFn: fetchAccessories });
  const matches = data?.filter(item =>
    (purpose === 'purchase' || (item.is_active && item.wholesale_price != null && item.total_stock > 0)) &&
    matchesAccessory(item, query));
  return <section aria-label="选择配件" className="rounded-md border border-border bg-[#FCFAF6] p-3">
      <input type="search" aria-label="搜索配件" placeholder="输入货号、名称或分类" value={query} disabled={disabled}
        onChange={event => setQuery(event.target.value)} className="w-full rounded border border-border bg-white px-3 py-2 text-sm" />
      <div className="mt-2 max-h-72 divide-y divide-border overflow-y-auto">
        {isLoading && <p className="p-3 text-xs text-muted">正在加载配件…</p>}
        {isError && <button type="button" onClick={() => void refetch()}>加载失败，点击重试</button>}
        {matches?.length === 0 && <p className="p-3 text-xs text-muted">{purpose === 'sale' ? '暂无匹配的在售现货配件' : '未找到匹配的配件'}</p>}
        {matches?.map(item => <div className="flex items-center gap-3 py-2" key={item.id}>
          <AccessoryPhoto item={item} />
          <button type="button" disabled={disabled} onClick={() => onSelect(item)}
            className="min-w-0 flex-1 text-left text-sm hover:text-accent">
            <span className="block font-medium">{item.name}</span>
            <span className="text-xs text-muted">{item.article || item.sku} · 可售 {item.total_stock} {item.unit}
              {purpose === 'sale' && item.wholesale_price != null && ' · ¥' + item.wholesale_price}
            </span>
          </button>
        </div>)}
      </div>
    </section>;
}
