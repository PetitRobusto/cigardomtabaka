import { useRef, useState } from 'react';
import { ChevronDown, X } from 'lucide-react';
import { BRAND_LOGO_LOCAL } from '../../utils/priceData';
import { fmt, grossMargin, marginBand, normalize, parsePrice, type Price, type Spec } from './pricing';

const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', minimumFractionDigits: 2, maximumFractionDigits: 2 });

const marginColors = { low: 'text-red-700', normal: 'text-fg', healthy: 'text-success', unknown: 'text-muted' };

export function Margin({ spec, price, rate = 1, freightFen, compact = false }: {
  spec: Pick<Spec, 'boxQty'> & { latest: { cost: number; transit: boolean } | null }; price: number | null; rate?: number; freightFen: number | null; compact?: boolean;
}) {
  const cost = spec.latest;
  const margin = grossMargin(price, cost?.cost, rate, freightFen, spec.boxQty);
  const band = marginBand(margin);
  const estimate = cost?.transit && margin != null;
  const hint = freightFen == null ? '请在定价表填写有效运费' :
    '（每盒售价 − 最新每盒成本 − 每盒运费 ¥' + fmt(freightFen * spec.boxQty / 100) + '）÷ 每盒售价';
  return <span className="block text-xs text-muted" title={hint}>
    <span className={compact ? 'md:hidden' : ''}>毛利率 </span>
    <strong className={'break-all font-mono ' + marginColors[band]}>{margin == null ? '—' : (estimate ? '≈' : '') + percent.format(margin)}</strong>
    {band === 'low' && <span className={'ml-1 text-[11px] text-red-700 ' + (compact ? 'md:block' : '')}>偏低</span>}
  </span>;
}

export function BrandLogo({ name }: { name: string }) {
  const url = BRAND_LOGO_LOCAL[name];
  return url && <img src={url} alt="" className="h-9 w-9 shrink-0 rounded-sm object-contain" onError={e => { e.currentTarget.hidden = true; }} />;
}

export function BrandSearch({ brands, value, change }: { brands: Record<string, string>; value: string; change: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(-1);
  const names = Object.keys(brands).filter(name => normalize(name + brands[name]).includes(normalize(value)));
  if (!value) names.unshift('');
  function select(name: string) {
    change(name);
    setOpen(false);
    setIndex(-1);
  }
  return <div className="relative">
    <input aria-label="筛选品牌" role="combobox" autoComplete="off" placeholder="全部品牌" aria-expanded={open}
      aria-controls="brand-options" aria-autocomplete="list" aria-activedescendant={open && index >= 0 ? 'opt-' + index : undefined}
      value={value} onFocus={() => setOpen(true)} onClick={() => setOpen(true)} onBlur={() => { setIndex(-1); setOpen(false); }}
      onChange={e => { change(e.target.value); setOpen(true); setIndex(-1); }}
      onKeyDown={e => {
        if (e.nativeEvent.isComposing) return;
        if (e.key === 'Escape') { setOpen(false); setIndex(-1); return; }
        if (!names.length || !['Enter', 'ArrowDown', 'ArrowUp'].includes(e.key)) return;
        e.preventDefault();
        if (e.key === 'Enter') return select(names[Math.max(0, index)]);
        const next = e.key === 'ArrowDown' ? (index + 1) % names.length : index <= 0 ? names.length - 1 : index - 1;
        setOpen(true);
        setIndex(next);
        requestAnimationFrame(() => document.getElementById('opt-' + next)?.scrollIntoView({ block: 'nearest' }));
      }} className="w-full rounded border border-border bg-white py-2 pl-3 pr-9 text-sm outline-none focus:border-gold" />
    {value ? <button aria-label="清除品牌筛选" className="absolute right-2 top-2.5 text-muted" onClick={() => select('')}><X size={17} /></button>
      : <ChevronDown className="pointer-events-none absolute right-3 top-3 h-4 w-4 text-muted" />}
    {open && <div id="brand-options" role="listbox" aria-label="匹配品牌" className="absolute left-0 z-30 mt-1 max-h-64 w-64 overflow-y-auto overscroll-contain rounded border border-border bg-white shadow-lg">
      {names.map((name, i) => <button key={name} role="option" id={'opt-' + i} aria-selected={index === i}
        onMouseDown={e => e.preventDefault()} onClick={() => select(name)}
        className={'flex w-full items-center gap-3 border-b border-border px-3 py-2 text-left text-sm last:border-0 hover:bg-cream ' + (index === i ? 'bg-cream' : '')}>
        {name && <BrandLogo name={brands[name]} />}
        <span>{name || '全部品牌'}<small className="block text-xs text-muted">{brands[name]}</small></span>
      </button>)}
      {!names.length && <p className="p-3 text-xs text-muted">没有匹配的品牌</p>}
    </div>}
  </div>;
}

type AmountProps = {
  field: Price | 'ord'; label: string; value: number | null; changed: boolean; selected: boolean;
  change: (n: number | null) => void; paste: (field: Price, text: string) => void; error: (message: string) => void;
};
export function Amount({ field, label, value, changed, selected, change, paste, error }: AmountProps) {
  const [raw, setRaw] = useState<string | null>(null);
  const original = useRef(value);
  const [invalid, setInvalid] = useState(false);
  return <input inputMode={field === 'rub' ? 'decimal' : 'numeric'} aria-label={label} data-field={field}
    value={raw ?? value?.toLocaleString('zh-CN') ?? ''} placeholder="未定价"
    className={'w-full min-w-0 rounded border aria-invalid:border-red-700 aria-invalid:text-red-700 px-2 py-1.5 text-right font-mono text-sm outline-none focus:border-gold focus:ring-2 focus:ring-gold/10 ' +
      (changed ? 'border-gold bg-[#FFFAF3]' : 'border-border bg-white') + (selected ? ' font-semibold text-accent' : ' text-fg')}
    aria-invalid={invalid}
    onFocus={e => {
      original.current = value;
      e.currentTarget.select();
    }}
    onChange={e => {
      const text = e.target.value;
      setRaw(text);
      try {
        const n = parsePrice(field, text);
        setInvalid(false);
        if (n != null || field !== 'ord') change(n);
      } catch {
        setInvalid(true);
        change(original.current);
      }
    }}
    onBlur={() => {
      if (invalid) error('金额格式有误，已恢复编辑前的值');
      setInvalid(false);
      setRaw(null);
    }}
    onPaste={e => {
      if (field === 'ord') return;
      e.preventDefault();
      setRaw(null);
      setInvalid(false);
      paste(field, e.clipboardData.getData('text/plain'));
    }}
    onKeyDown={e => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const cells = Array.from(document.querySelectorAll<HTMLInputElement>('[data-field="' + field + '"]')).filter(el => el.offsetWidth);
      const next = cells[cells.indexOf(e.currentTarget) + (e.shiftKey ? -1 : 1)];
      if (next) next.focus(); else e.currentTarget.blur();
    }} />;
}
