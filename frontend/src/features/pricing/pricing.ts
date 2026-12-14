export type CatalogItem = {
  cigarId: number; cn: string; en: string; brand: string; brandCn: string;
};
export type LatestCost = {
  order: { id: number; date: string }; cost: number; transit: boolean; boxes: number; rub: number; fen: number;
};
export type Spec = CatalogItem & {
  id: string; boxQty: number; stock: number; latest: LatestCost | null; version: string | null;
  wholesale: number | null; retail: number | null; rub: number | null;
  presale: boolean; active: boolean; ord: number;
};
export type Directory = { catalog: CatalogItem[]; rows: Spec[] };

export function parseFreightFen(text: string) {
  const value = text.trim();
  if (!value) return 0;
  if (!/^(?:\d{1,9}(?:\.\d{0,2})?|\.\d{1,2})$/.test(value)) return null;
  return Math.round(Number(value) * 100);
}

export function marginBand(margin: number | null) {
  if (margin == null) return 'unknown';
  return margin < 0.2 ? 'low' : margin > 0.35 ? 'healthy' : 'normal';
}

// 只换算售价。运费按每支人民币分计入，不改动原订货成本。
export function grossMargin(price: number | null, cost: number | undefined, rubPerCny = 1,
  freightFen: number | null = 0, boxQty = 1) {
  if (price == null || cost == null || cost < 0 || !(rubPerCny > 0)) return null;
  if (freightFen == null || !Number.isSafeInteger(freightFen) || freightFen < 0 ||
    !Number.isSafeInteger(boxQty) || boxQty <= 0) return null;
  const saleFen = Math.round(price * 100 / rubPerCny);
  const costFen = Math.round(cost * 100) + freightFen * boxQty;
  if (!Number.isSafeInteger(saleFen) || saleFen <= 0 || !Number.isSafeInteger(costFen) || costFen < 0) return null;
  return (saleFen - costFen) / saleFen;
}

export const normalize = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/[\s.]/g, '');
export const boxLabel = (s: Spec) => s.cn + ' · ' + s.boxQty + ' 支/盒';
export const fmt = (n: number) => n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const money = (n: number | null) => n == null ? '—' : '¥ ' + n.toLocaleString('zh-CN');
export const prices = ['wholesale', 'retail', 'rub'] as const;
export type Price = typeof prices[number];
export const fields = { wholesale: '批发价', retail: '零售价', rub: '商城价', presale: '预购', active: '启用', ord: '排序' };
export type Field = keyof typeof fields;
export const keys = Object.keys(fields) as Field[];
export const display = (s: Pick<Spec, Field>, key: Field) => {
  const v = s[key];
  if (v == null) return '未定价';
  if (typeof v === 'boolean') return v ? '开' : '关';
  if (key === 'ord') return String(v);
  return (key === 'rub' ? '₽ ' : '¥ ') + v.toLocaleString('zh-CN');
};

export function parsePrice(key: Price | 'ord', text: string) {
  let raw = text.trim();
  if (!raw) return null;
  if (key !== 'ord') raw = raw.replace(key === 'rub' ? /^₽\s*|\s*₽$/g : /^[¥￥]\s*|\s*[¥￥]$/g, '');
  // 只移除规范的千位分隔符，不能把小数逗号或任意空白吞掉。
  raw = raw.replace(/，/g, ',').replace(/[\u00a0\u202f]/g, ' ');
  if (/^\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?$/.test(raw)) raw = raw.replace(/,/g, '');
  if (/^\d{1,3}(?: \d{3})+(?:[.,]\d{1,2})?$/.test(raw)) raw = raw.replace(/ /g, '');
  if (key === 'rub' && /^\d+,\d{1,2}$/.test(raw)) raw = raw.replace(',', '.');
  if (!(key === 'rub' ? /^\d{1,10}(?:\.\d{0,2})?$/ : /^\d{1,9}$/).test(raw) || (key !== 'ord' && Number(raw) <= 0)) {
    throw Error(key === 'rub' ? '卢布请填正数，最多两位小数' : '请填正整数');
  }
  return Number(raw);
}

export function pasteRows(rows: Spec[], start: Price, text: string) {
  const updates = new Map<string, Spec>();
  const lines = text.replace(/\r/g, '').replace(/\n+$/, '').split('\n');
  let count = 0;
  lines.forEach((line, i) => {
    const row = { ...rows[i] };
    line.split('\t').forEach((cell, j) => {
      if (!cell.trim()) return;
      const field = prices[prices.indexOf(start) + j];
      if (!rows[i] || !field) throw Error('超出可粘贴的行或列');
      try {
        const amount = parsePrice(field, cell);
        if (!amount) throw Error('缺少金额');
        row[field] = amount;
      } catch {
        throw Error('第 ' + (i + 1) + ' 行第 ' + (j + 1) + ' 列金额有误');
      }
      updates.set(row.id, row);
      count++;
    });
  });
  return { updates, count };
}

export type Change = { before: Pick<Spec, Field> | null; after: Pick<Spec, Field>; version: string };
export type Batch = { date: string; operator: string; changes: Record<string, Change> };
export type HistoryEntry = Change & Pick<Batch, 'date' | 'operator'>;
export function historyLines({ date, operator, before, after }: HistoryEntry) {
  return keys.filter(k => before ? before[k] !== after[k] : after[k] != null).map(k =>
    date + ' ' + operator + ' ' + fields[k] + ' ' + (before ? display(before, k) : '新增') + ' → ' + display(after, k));
}

export const freightStorage = 'pricing.freightCnyPerStick';
export function readFreight() {
  try { return sessionStorage.getItem(freightStorage) ?? '0'; } catch { return '0'; }
}
