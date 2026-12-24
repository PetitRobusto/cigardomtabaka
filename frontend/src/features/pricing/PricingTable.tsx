import AccessoryCatalog from '../accessories/AccessoryCatalog';
import { useRef, useState } from 'react';
import { ChevronRight, History, Plus, Search, X, Boxes, PackageSearch, Tags, CirclePause, Sheet, ReceiptText } from 'lucide-react';
import PaymentDialog from '../../components/privnote/PaymentDialog';
import { Amount, BrandLogo, BrandSearch, Margin } from './Fields';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { apiErrorMessage, fetchPricingHistory, savePricing } from '../../api';
import DraftNavigationGuard from '../../components/sales/DraftNavigationGuard';
import type { ReactNode } from 'react';
import { boxLabel, freightStorage, readFreight, historyLines, type Directory, display, fields, fmt, keys, normalize, parseFreightFen, pasteRows, prices, type Price, type Spec } from './pricing';

const stateIcons = [Boxes, PackageSearch, Tags, CirclePause];

const action = 'inline-flex items-center justify-center gap-1 rounded bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent-hover';
const secondary = 'rounded border border-border bg-white px-3 py-2 text-sm hover:border-gold disabled:opacity-40';
const control = 'w-full rounded border border-border bg-white px-3 py-2 text-sm outline-none focus:border-gold';
const states = [
  { name: '全部规格', hint: '按型号和盒规区分', match: () => true },
  { name: '现货未定价', hint: '有现货，缺批发价', match: (s: Spec) => s.stock > 0 && !s.wholesale },
  { name: '缺零售价', hint: '未设置人民币零售价', match: (s: Spec) => !s.retail },
  { name: '已停用', hint: '不对外报价', match: (s: Spec) => !s.active },
];
type Dialog = { kind: 'review' | 'save' | 'new' } | { kind: 'history' | 'cost'; spec: Spec };

type Demo = (items: Spec[], freightFen: number | null, tab: number, started: boolean) => ReactNode;

export default function PricingTable({ data, demo }: { data: Directory; demo?: Demo }) {
  const navigate = useNavigate();
  const client = useQueryClient();
  const tabs = ['商品定价', demo ? '模拟开单' : '销售开单', '客户报价'];
  const specs = data.rows;
  const brands = Object.fromEntries(data.catalog.map(c => [c.brandCn, c.brand]));
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [catalogQuery, setCatalogQuery] = useState('');

  const [tab, setTab] = useState(0);
  const [started, setStarted] = useState(false);
  const [saved, setSaved] = useState(specs);
  const [rows, setRows] = useState(specs);
  const [history, setHistory] = useState<Record<string, string[]>>({});
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const matches = dialog?.kind === 'new' ? data.catalog.filter(c =>
    normalize(c.cn + c.brand + c.en + c.cigarId).includes(normalize(catalogQuery))) : [];
  const [query, setQuery] = useState('');
  const [name, setName] = useState('');
  const [size, setSize] = useState('');
  const [filter, setFilter] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [stock, setStock] = useState(false);
  const [basis, setBasis] = useState<Price>('wholesale');
  const [rate, setRate] = useState('');
  const [freight, setFreight] = useState(() => demo ? '0' : readFreight());
  const freightFen = parseFreightFen(freight);
  const rubPerCny = basis === 'rub' ? Number(rate) : 1;
  const [message, setMessage] = useState('');
  const [addError, setAddError] = useState('');
  const timer = useRef<number>(0);
  function notify(text: string) {
    window.clearTimeout(timer.current);
    setMessage(text);
    timer.current = window.setTimeout(() => setMessage(''), 3200);
  }
  const original = new Map(saved.map(s => [s.id, s]));
  const changes = rows.flatMap(s => {
    const prev = original.get(s.id);
    const baseline = prev ?? { ...s, wholesale: null, retail: null, rub: null, active: true, presale: false, ord: rows.indexOf(s) + 1 };
    const updates = keys.filter(key => s[key] !== baseline[key]);
    if (!prev && !updates.includes('wholesale')) updates.unshift('wholesale');
    return !updates.length ? [] : [{ s, prev, lines: updates.map(key =>
      fields[key] + ' ' + (prev ? display(prev, key) : '新增') + ' → ' + display(s, key)) }];
  });
  const count = changes.reduce((n, c) => n + c.lines.length, 0);
  const targets = new Set(changes.map(c => c.s.id));
  const shown = rows.filter(s => states[filter].match(original.get(s.id) ?? s)
    && normalize(s.brandCn + s.brand).includes(normalize(name))
    && normalize(s.cn + s.brand + s.en + s.cigarId).includes(normalize(query))
    && (!size || s.boxQty === Number(size)) && (!dirty || targets.has(s.id)) && (!stock || s.stock));
  const hidden = changes.filter(c => !shown.includes(c.s)).length;
  const enabled = saved.filter(s => s.active);
  const summary = changes.length + ' 个规格 · ' + count + ' 项变更';

  function reset() {
    setQuery(''); setName(''); setSize(''); setDirty(false); setStock(false); setFilter(0);
  }
  async function commit() {
    if (busy) return;
    setBusy(true);
    setFailure('');
    try {
      if (!demo) {
        const result = await savePricing(changes.map(c => c.s));
        const updated = rows.map(s => {
          const change = result.changes[s.id];
          return change ? { ...s, ...change.after, version: change.version } : s;
        }).sort((a, b) => a.ord - b.ord);
        setSaved(updated); setRows(updated); setDialog(null); setDirty(false);
        for (const key of ['quote-products', 'price-book', 'pricing-history']) {
          void client.invalidateQueries({ queryKey: [key] });
        }
        notify('已保存 ' + summary);
        return;
      }
      const next = { ...history };
      for (const { s, lines } of changes) next[s.id] = [...lines, ...(history[s.id] ?? [])];
      const sorted = [...rows].sort((a, b) => a.ord - b.ord);
      setSaved(sorted); setRows(sorted); setHistory(next); setDialog(null); setDirty(false);
      notify('已保存示例变更，刷新后重置');
    } catch (error) {
      setFailure(apiErrorMessage(error, '保存失败，请重试'));
    } finally { setBusy(false); }
  }
  function go(i: number) {
    if (i === tab) return;
    if (count) return notify('请先保存或放弃调价草稿');
    if (!demo) { navigate(i === 1 ? '/sales' : '/privnote'); return; }
    if (i === 1) setStarted(true);
    setTab(i);
  }

  return <>
    {!demo && <DraftNavigationGuard dirty={count > 0} busy={busy} />}
    <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-3">
        <h1 className="font-display text-3xl font-semibold tracking-tight sm:text-4xl">{tabs[tab]}</h1>
        {demo && <span className="hidden rounded-full bg-[#F5EFE8] px-2.5 py-1 text-xs text-[#78532B] sm:block">示例数据 · 刷新重置</span>}
      </div>
      <nav aria-label="价格子导航" className="order-3 flex w-full rounded-md border border-border bg-white p-1 shadow-sm sm:order-none sm:ml-auto sm:w-fit">
        {tabs.map((title, i) => <button key={title} aria-current={tab === i ? 'page' : undefined} onClick={() => go(i)}
          className={'flex-1 whitespace-nowrap rounded px-3 py-2 text-xs font-semibold transition-colors sm:px-4 ' + (tab === i ? 'bg-accent text-white' : 'text-muted hover:bg-[#F5EFE8] hover:text-fg')}>{i ? title : '定价表'}</button>)}
      </nav>
      {tab === 0 && <button className={action} onClick={() => { setCatalogQuery(''); setAddError(''); setDialog({ kind: 'new' }); }}><Plus size={16} />新增规格</button>}
    </header>
    {!demo && <AccessoryCatalog />}
    {demo?.(enabled, freightFen, tab, started)}
    {tab === 0 && <>
      <section aria-label="规格统计" className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-4 md:gap-4">
        {states.map((item, i) => {
          const Icon = stateIcons[i];
          return <button key={item.name} aria-pressed={i === filter} onClick={() => setFilter(i)}
            className={'flex items-center gap-2 rounded-lg border bg-white p-3 text-left shadow-sm transition hover:border-gold md:gap-3 lg:p-4 ' +
              (i === filter ? 'border-accent bg-accent-light/30 text-accent' : 'border-border')}>
            <span className="hidden h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-light text-accent md:flex"><Icon size={18} /></span>
            <span className="min-w-0"><b className="block text-xs font-semibold lg:text-sm">{item.name}</b>
              <span className="mt-0.5 hidden text-[11px] text-muted lg:block">{item.hint}</span>
            </span>
            <strong className="ml-auto font-mono text-lg font-semibold md:text-2xl">{rows.filter(s => item.match(original.get(s.id) ?? s)).length}</strong>
          </button>;
        })}
      </section>
      <section className="min-w-0 rounded-md border border-border bg-white shadow-sm">
        <div className="grid grid-cols-2 items-center gap-2 rounded-t-md bg-white p-3 lg:grid-cols-[200px_minmax(180px,1fr)_130px_auto_auto_auto]">
          <BrandSearch brands={brands} value={name} change={setName} />
          <label className="relative col-span-2 row-start-1 lg:col-span-1 lg:row-auto">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted" />
            <input type="search" aria-label="搜索型号" value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索中英文型号或商品编号" className={control + ' pl-9'} />
          </label>
          <select className={control} aria-label="盒规" value={size} onChange={e => setSize(e.target.value)}>
            <option value="">全部盒规</option>
            {Array.from(new Set(rows.map(s => s.boxQty))).sort((a,b) => a-b).map(n => <option value={n} key={n}>{n} 支/盒</option>)}
          </select>
          <label className="flex items-center gap-2 text-xs lg:px-2"><input type="checkbox" className="accent-accent" checked={stock} onChange={e => setStock(e.target.checked)} />仅看现货</label>
          <label className="flex items-center gap-2 text-xs lg:px-2"><input type="checkbox" className="accent-accent" checked={dirty} onChange={e => setDirty(e.target.checked)} />仅看修改</label>
          <button className={secondary + ' col-span-2 lg:col-span-1 ' + (!filter && !query && !name && !size && !stock && !dirty ? 'hidden lg:block' : '')} onClick={reset} disabled={!filter && !query && !name && !size && !stock && !dirty}>清除筛选</button>
        </div>
        <div className="flex flex-wrap items-center gap-2 border-t border-border px-3 py-2 text-xs text-muted sm:gap-4">
          <div role="group" aria-label="毛利率计算依据" className="flex items-center gap-2">
            <b className="font-medium text-fg">毛利率按</b>
            <div className="flex rounded border border-border p-0.5">
              {prices.map(k => <button key={k} aria-pressed={basis === k} onClick={() => setBasis(k)}
                className={'rounded px-2 py-1 font-semibold sm:px-3 ' + (basis === k ? 'bg-accent text-white' : 'hover:bg-cream hover:text-fg')}>
                {fields[k]}
              </button>)}
            </div>
          </div>
          <label className="flex items-center gap-2 text-fg">
            运费
            <span className="flex items-center gap-1 rounded border border-border px-2 py-1 text-muted focus-within:border-gold">
              ¥<input aria-label="每支运费（人民币）" inputMode="decimal" value={freight} aria-invalid={freightFen == null}
                onFocus={e => e.currentTarget.select()} onBlur={() => { if (!freight.trim()) setFreight('0'); }}
                onChange={e => {
                  const value = e.target.value;
                  setFreight(value);
                  if (!demo) {
                    try { sessionStorage.setItem(freightStorage, value); } catch { notify('浏览器未允许记住试算运费'); }
                  }
                }}
                className="w-16 text-right font-mono text-fg outline-none aria-invalid:text-red-700" /> / 支
            </span>
          </label>
          {freightFen == null && <span role="alert" className="text-red-700">运费请填非负金额，最多两位小数</span>}
          {basis === 'rub' && <label className="flex items-center gap-2">
            试算汇率 ¥1 =
            <input type="number" step="any" min="0" inputMode="decimal" aria-label="每元人民币对应卢布" value={rate}
              onChange={e => setRate(e.target.value)} placeholder="请填汇率"
              className="w-24 rounded border border-border px-2 py-1 text-right font-mono text-fg outline-none focus:border-gold" /> ₽
            {rate && !(rubPerCny > 0) && <span className="text-red-700">请填正数</span>}
          </label>}
          <span className="hidden items-center gap-1.5 md:inline-flex"><ReceiptText size={14} />点成本查看最近付款的订货单</span>
          <span className="hidden items-center gap-1.5 xl:inline-flex"><Sheet size={14} />可从 Excel 粘贴多行盒价</span>
          <span className="ml-auto">{shown.length} / {rows.length} 项</span>
        </div>
        <div className="overflow-x-auto">
          <div className="md:min-w-[1180px]">
            <div className={'hidden bg-[#F5EFE8] text-right text-xs font-medium text-[#6E6353] md:grid ' + columns}>
              <span className="text-left">品牌与款式</span><span>盒规 / 现货</span><span>最新成本 ¥/盒</span>
              {prices.map(k => <span key={k} className={basis === k ? 'font-bold text-accent' : ''}>{fields[k]} {k === 'rub' ? '₽' : '¥'}/盒</span>)}
              <span className="font-bold text-accent">{fields[basis].slice(0, 2)}毛利率</span>
              <span>折算单支</span><span className="text-center">预购&emsp;启用</span><span>排序</span><span>历史</span>
            </div>
            <div className="divide-y divide-border">
              {shown.map((s, i) => {
                const cost = s.latest;
                const selected = s[basis];
                const prev = original.get(s.id);
                const update = (patch: Partial<Spec>) => setRows(rows.map(r => r === s ? { ...s, ...patch } : r));
                return <article key={s.id} data-spec={s.id} className={'grid grid-cols-2 hover:bg-[#FFFAF6] ' + columns + (targets.has(s.id) ? ' bg-[#FFFAF3]' : '')}>
                  <div className="col-span-2 flex min-w-0 items-center gap-3 md:col-span-1">
                    <BrandLogo name={s.brand} />
                    <div className="min-w-0"><p className="text-sm font-semibold">{s.cn}{!s.active && <span className="ml-1 text-xs text-muted">已停用</span>}</p>
                      <p className="mt-0.5 truncate text-[11px] text-muted" title={s.en}>{s.en} · #{s.cigarId}</p></div>
                  </div>
                  <div className="text-xs md:text-right">{s.boxQty} 支/盒<p className="mt-1 text-[11px] text-muted">{s.stock ? '现货 ' + s.stock + ' 支' : '无现货'}</p></div>
                  {cost ? <button className="text-right text-xs hover:text-accent hover:underline" onClick={() => setDialog({ kind: 'cost', spec: s })}>
                    <span className="mr-1 text-muted md:hidden">成本</span>
                    <b className="font-mono text-sm">¥{fmt(cost.cost)}</b>
                    <span className="mt-1 block text-[11px] text-muted">{cost.order.date.slice(5)} <span className={cost.transit ? 'rounded-full bg-[#F9EEE6] px-1.5 py-0.5 text-[#8A4A1F]' : 'rounded-full bg-[#E9F1EB] px-1.5 py-0.5 text-success'}>{cost.transit ? '在途估算' : '已入库'}</span></span>
                  </button> : <span className="text-right text-xs text-muted">暂无成本记录</span>}
                  {[...prices, 'ord' as const].map(k => <label key={k} className={'min-w-0 text-xs text-muted ' + (k === 'ord' ? 'md:col-start-10 md:row-start-1' : '')}>
                    <span className="mb-1 block md:hidden">{fields[k]} {k === 'ord' ? '' : k === 'rub' ? '₽/盒' : '¥/盒'}</span>
                    <Amount field={k} selected={k === basis} label={boxLabel(s) + ' ' + fields[k]} value={s[k]} changed={prev ? prev[k] !== s[k] : k === 'wholesale'}
                      change={n => update({ [k]: n })} error={notify} paste={(field, text) => {
                        try {
                          const batch = pasteRows(shown.slice(i), field, text);
                          setRows(rows.map(r => batch.updates.get(r.id) ?? r));
                          notify('已粘贴 ' + batch.count + ' 个价格，请核对');
                        } catch (err) { notify((err as Error).message + '，未粘贴'); }
                      }} />
                  </label>)}
                  <div className="md:text-right"><Margin spec={s} price={selected} rate={rubPerCny} freightFen={freightFen} compact /></div>
                  <span className="text-right text-xs text-muted"><span className="md:hidden">折算单支 </span>
                    <span className="font-mono">{selected ? (basis === 'rub' ? '₽' : '¥') + fmt(selected / s.boxQty) : '—'}</span></span>
                  <div className="flex gap-3 md:justify-center">
                    {(['presale', 'active'] as const).map(k => <label key={k} className="flex cursor-pointer items-center gap-1 text-xs">
                      <input aria-label={boxLabel(s) + ' ' + fields[k]} className="peer sr-only" type="checkbox" checked={s[k]} onChange={() => update({ [k]: !s[k] })} />
                      <span className="relative h-4 w-7 rounded-full bg-border after:absolute after:left-0.5 after:top-0.5 after:h-3 after:w-3 after:rounded-full after:bg-white after:shadow-sm after:transition-transform peer-checked:bg-success peer-checked:after:translate-x-3 peer-focus-visible:ring-2 peer-focus-visible:ring-gold" />
                      <span className="md:hidden">{fields[k]}</span>
                    </label>)}
                  </div>
                  <button title="价格历史" aria-label={boxLabel(s) + ' 价格历史'} className="flex items-center justify-end gap-1 text-xs text-accent"
                    onClick={() => setDialog({ kind: 'history', spec: s })}><History size={16} /><span className="md:hidden">价格历史</span></button>
                </article>;
              })}
            </div>
          </div>
          {!shown.length && <p className="py-10 text-center text-sm text-muted">没有符合筛选条件的规格</p>}
        </div>
      </section>
      {count > 0 && <div className="sticky bottom-[calc(56px+env(safe-area-inset-bottom))] z-20 flex items-center justify-between gap-2 rounded-md border border-border bg-white p-3 shadow-lg md:bottom-4 md:mt-4">
        <strong className="text-xs text-accent sm:text-sm">{summary}</strong>
        <div className="flex shrink-0 gap-2"><button className={secondary} onClick={() => { setRows(saved); reset(); }}>放弃</button>
          <button className={action} onClick={() => {
            if (changes.some(c => !c.s.wholesale)) return notify('请填写批发价后再保存');
            setFailure(''); setDialog({ kind: 'review' });
          }}>核对变更</button></div>
      </div>}
    </>}
    {message && <p role="status" className="fixed bottom-36 left-1/2 z-40 w-max max-w-[90vw] -translate-x-1/2 rounded border border-border bg-white px-4 py-3 text-sm shadow-lg">{message}</p>}
    {dialog && <PaymentDialog busy={busy} key={dialog.kind} width={dialog.kind === 'review' ? 'xl' : 'md'} title={titles[dialog.kind]} onClose={() => setDialog(null)}>
      <div className="flex items-center justify-between border-b border-border px-5 py-4">
        <h2 className="font-display text-lg font-semibold">{titles[dialog.kind]}</h2>
        <button aria-label="关闭" disabled={busy} onClick={() => setDialog(null)}><X size={18} /></button>
      </div>
      <div className="space-y-4 p-5 text-sm">
        {dialog.kind === 'new' && <form className="space-y-4" onSubmit={e => {
          e.preventDefault();
          const data = new FormData(e.currentTarget);
          const item = matches.find(c => c.cigarId === Number(data.get('cigarId')));
          if (!item) return setAddError('请选择商品');
          const boxQty = Number(data.get('box'));
          if (rows.some(s => s.cigarId === item.cigarId && s.boxQty === boxQty)) return setAddError('此规格已存在，请在表格中直接修改');
          const added: Spec = { ...item, id: item.cigarId + ':' + boxQty, boxQty, wholesale: Number(data.get('price')),
            retail: null, rub: null, stock: 0, presale: false, active: true, ord: rows.length + 1, version: null, latest: null };
          reset(); setRows([...rows, added]); setQuery(item.cn); setDialog(null);
        }}>
          <label className="block">搜索商品<input className={control} value={catalogQuery} onChange={e => setCatalogQuery(e.target.value)} placeholder="品牌、型号或商品编号" /></label>
          <label className="block">商品<select key={catalogQuery} required defaultValue={matches.length === 1 ? matches[0].cigarId : ''} className={control} name="cigarId">
            <option value="">{matches.length ? '请选择商品' : '未找到商品'}</option>
            {matches.map(c => <option key={c.cigarId} value={c.cigarId}>{c.cn} · {c.en} #{c.cigarId}</option>)}
          </select></label>
          <label className="block">盒规（支/盒）<input className={control} type="number" name="box" required min="1" max="1000" /></label>
          <label className="block">批发价（¥/盒）<input className={control} type="number" name="price" required min="1" max="999999999" /></label>
          {addError && <p role="alert" className="text-accent">{addError}</p>}
          <button className={action}>加入待保存清单</button>
        </form>}
        {dialog.kind === 'history' && <><strong>{boxLabel(dialog.spec)}</strong>
          {demo ? (history[dialog.spec.id] ?? ['暂无历史']).map((line, i) => <p className="font-mono text-xs" key={i}>{line}</p>)
            : <PriceHistory id={dialog.spec.id} />}</>}
        {dialog.kind === 'cost' && <CostDetails spec={dialog.spec} freightFen={freightFen} />}
        {dialog.kind === 'review' && <>
          <p>{summary}{hidden > 0 && '，其中 ' + hidden + ' 个规格被筛选隐藏'}</p>
          <div className="max-h-[48vh] space-y-3 overflow-auto">{changes.map(c => <div key={c.s.id} className="rounded border border-border p-3">
            <b>{boxLabel(c.s)} #{c.s.cigarId}{!c.prev && ' · 新增'}{!shown.includes(c.s) && ' · 筛选隐藏'}</b>
            {c.lines.map(line => <p className="mt-2 font-mono text-xs" key={line}>{line}</p>)}
          </div>)}</div>
          <div className="flex justify-end gap-2"><button className={secondary} onClick={() => setDialog(null)}>返回修改</button>
            <button className={action} onClick={() => setDialog({ kind: 'save' })}>确认明细 <ChevronRight size={16} /></button></div>
        </>}
        {dialog.kind === 'save' && <>
          <strong>{summary}</strong>
          <p>调价后，新开单和未固定的报价使用最新价格。已开单和手改的报价保留原价。</p>
          <p className="text-xs text-muted">{demo ? '本页只保存示例数据，刷新后重置。' : '启用、预购与商城价格也会随本次保存生效。试算运费不写入单据。'}</p>
          {failure && <p role="alert" className="text-red-700">{failure}</p>}
          <div className="flex justify-end gap-2"><button disabled={busy} className={secondary} onClick={() => setDialog(null)}>取消</button>
            <button disabled={busy} className={action} onClick={commit}>{busy ? '保存中…' : '确认保存'}</button></div>
        </>}
      </div>
    </PaymentDialog>}
  </>;
}

const columns = 'items-center gap-3 px-4 py-3 md:py-2.5 md:grid-cols-[minmax(190px,2fr)_82px_124px_repeat(3,minmax(96px,1fr))_88px_82px_80px_56px_32px]';
const titles = { new: '新增规格', history: '价格历史', cost: '最新订货成本', review: '核对变更 · 1/2', save: '确认保存 · 2/2' };
function CostDetails({ spec, freightFen }: { spec: Spec; freightFen: number | null }) {
  const t = spec.latest!;
  const freight = freightFen == null ? null : freightFen * spec.boxQty / 100;
  return <>
    <b>{boxLabel(spec)}</b>
    {[
      ['最新成本（每盒）', '¥ ' + fmt(t.cost)], ['订货单', 'PO-' + String(t.order.id).padStart(6, '0')],
      ['付款日期', t.order.date], ['状态', t.transit ? '在途估算' : '已入库'], ['采购数量', t.boxes + ' 盒'],
      ['卢布采购价', '₽ ' + fmt(t.rub / t.boxes) + ' /盒'], ['本规格分摊', '¥ ' + fmt(t.fen / 100)],
      ...(freight ? [
        ['试算运费（' + spec.boxQty + ' 支）', '¥ ' + fmt(freight)],
        ['含运费成本（每盒）', '¥ ' + fmt(t.cost + freight)],
      ] : []),
    ].map(([key, value]) => <div key={key} className="flex justify-between"><span className="text-muted">{key}</span><strong className="font-mono">{value}</strong></div>)}
    <p className="text-xs leading-5 text-muted">{t.transit ? '按本规格占整单卢布货款的比例分摊已付人民币成本，再除以盒数。入库后以实际分摊为准。' : '实际分摊人民币成本除以本规格采购盒数。'}成本仅供内部定价参考。</p>
  </>;
}

function PriceHistory({ id }: { id: string }) {
  const history = useQuery({ queryKey: ['pricing-history', id], queryFn: () => fetchPricingHistory(id) });
  if (history.isLoading) return <p>加载中…</p>;
  if (history.error) return <p role="alert">调价历史加载失败</p>;
  return <div className="max-h-[48vh] space-y-2 overflow-auto">
    {history.data?.length ? history.data.flatMap(historyLines).map((line, i) =>
      <p className="font-mono text-xs" key={i}>{line}</p>) : '暂无定价表变更记录'}
  </div>;
}
