import { useState } from 'react';
import { boxLabel, fmt, money, type Spec } from './example';
import { Margin } from '../../features/pricing/Fields';

const input = 'mt-1 w-full min-w-0 rounded border border-border bg-white px-2 py-2 text-sm text-fg outline-none focus:border-gold';
const button = 'rounded border border-border bg-white px-3 py-2 text-xs font-semibold hover:border-gold disabled:opacity-40';
const panel = 'divide-y divide-border rounded-md border border-border bg-white shadow-sm text-sm';
const row = 'grid grid-cols-2 items-center gap-3 p-4 lg:grid-cols-[2fr_1fr_1fr_1.2fr_2fr_auto]';
const newLine = (s: Spec) => ({ id: s.id, stick: false, qty: '1', price: String(s.wholesale ?? ''), source: '批发' });

type TradeProps = { items: Spec[]; freightFen: number | null };
function freightNote(fen: number | null) {
  if (fen == null) return '请在定价表修正运费。';
  return fen ? '毛利率已扣除运费 ¥' + fmt(fen / 100) + '/支。' : '';
}

export function Sale({ items, freightFen }: TradeProps) {
  const [lines, setLines] = useState(() => items.length ? [newLine(items[0])] : []);
  const amount = (line: typeof lines[number]) => /^\d+(\.\d{1,2})?$/.test(line.price) && /^[1-9]\d*$/.test(line.qty)
    ? Math.round(Number(line.price) * 100) * Number(line.qty) : NaN;
  const total = lines.reduce((sum, line) => sum + amount(line), 0);
  return <div className={panel}>
    <div className="flex items-center justify-between gap-3 p-4">
      <p className="text-muted">现货和预售整盒默认批发价，手改只影响本单。散支请手填。{freightNote(freightFen)}</p>
      <button className={button + ' shrink-0'} disabled={!items.length} onClick={() => setLines([...lines, newLine(items[0])])}>＋ 添加商品</button>
    </div>
    {lines.map((line, i) => {
      const product = items.find(s => s.id === line.id);
      const update = (patch: Partial<typeof line>) => setLines(lines.map((l, j) => i === j ? { ...l, ...patch } : l));
      const change = (id: string, stick: boolean) => {
        if (line.source === '手填' && !confirm('切换后清除手填单价，继续吗？')) return;
        const s = items.find(item => item.id === id);
        if (s) update({ ...newLine(s), stick, price: stick ? '' : String(s.wholesale ?? '') });
      };
      return <div key={i} className={row}>
        <label className="col-span-2 lg:col-span-1">商品规格<select value={line.id} className={input} onChange={e => change(e.target.value, line.stick)}>
          {!product && <option value={line.id}>规格已停用</option>}
          {items.map(s => <option key={s.id} value={s.id}>{boxLabel(s)}</option>)}
        </select></label>
        <label>单位<select className={input} value={line.stick ? 'stick' : 'box'} onChange={e => change(line.id, e.target.value === 'stick')}>
          <option value="box">整盒</option><option value="stick">散支</option>
        </select></label>
        <label>数量<input type="number" min="1" className={input} value={line.qty} onChange={e => update({ qty: e.target.value })} /></label>
        <label>单价（¥）<input type="number" min="0" step="0.01" className={input} placeholder="请手填" value={line.price} onChange={e => update({ price: e.target.value, source: '手填' })} /></label>
        <div className="flex flex-wrap gap-1">
          {line.stick ? '散支手填' : (['wholesale', 'retail'] as const).map(k => {
            const label = k === 'wholesale' ? '批发' : '零售';
            return <button key={k} disabled={!product?.[k]} className={button + (line.source === label ? ' text-accent bg-accent-light' : '')}
              onClick={() => update({ price: String(product?.[k]), source: label })}>{label} {money(product?.[k] ?? null)}</button>;
          })}
        </div>
        <div className="text-right"><b className="font-mono">{isFinite(amount(line)) ? money(amount(line) / 100) : '待填写'}</b>
          <button className="ml-3 text-xs text-accent" onClick={() => setLines(lines.filter(l => l !== line))}>移除</button>
          {!line.stick && product && <Margin spec={product} freightFen={freightFen} price={isFinite(amount(line)) ? Number(line.price) : null} />}
        </div>
      </div>;
    })}
    <p className="p-4 text-right">商品合计 <strong className="font-mono text-xl">{isFinite(total) ? money(total / 100) : '待填写'}</strong></p>
  </div>;
}

export function Quote({ items, freightFen }: TradeProps) {
  const [fixed, setFixed] = useState<Record<string, string>>({});
  const [customer, setCustomer] = useState(false);
  const shown = items.filter(s => s.wholesale && (s.stock || s.presale));
  const invalid = shown.some(s => fixed[s.id] != null && !/^[1-9]\d{0,8}$/.test(fixed[s.id]));
  return <div className={panel}>
    <div className="flex items-center justify-between gap-3 p-4">
      <p className="text-muted">{customer ? '人民币报价 · 每盒' : invalid ? '手填报价必须是正整数' : '默认跟随批发价，选零售或手改后固定。' + freightNote(freightFen)}</p>
      <button disabled={invalid} className={button + ' shrink-0'} onClick={() => setCustomer(!customer)}>{customer ? '返回编辑' : '预览客户报价'}</button>
    </div>
    {shown.map(s => {
      const override = fixed[s.id];
      const set = (value: string) => setFixed({ ...fixed, [s.id]: value });
      const price = override ?? String(s.wholesale);
      return <div className={customer ? 'flex items-center justify-between gap-2 p-4' : row} key={s.id}>
        <div className="col-span-2 lg:col-span-1"><b>{boxLabel(s)}</b><p className="text-xs text-muted">{s.en}</p></div>
        {customer ? <b className="font-mono">{money(Number(price))} /盒</b> : <>
          <span>批发 {money(s.wholesale)}</span>
          <input type="number" min="1" aria-label={boxLabel(s) + ' 本次报价'} className={input} value={price} onChange={e => set(e.target.value)} />
          <div className="space-y-1 text-xs text-muted">{override != null ? '已固定' : '随批发价更新'}
            <Margin spec={s} freightFen={freightFen} price={/^[1-9]\d{0,8}$/.test(price) ? Number(price) : null} />
          </div>
          <button className={button} disabled={!s.retail} onClick={() => set(String(s.retail))}>使用零售 {money(s.retail)}</button>
          <button disabled={override == null} className="text-xs text-accent disabled:opacity-40" onClick={() => {
            const next = { ...fixed }; delete next[s.id]; setFixed(next);
          }}>恢复默认</button>
        </>}
      </div>;
    })}
  </div>;
}
