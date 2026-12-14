import type { Spec } from '../../features/pricing/pricing';
export * from '../../features/pricing/pricing';
// 只用于调价试用页，所有型号、库存和订货单金额均为示例。
export const brands: Record<string, string> = {
  '高希霸':'Cohiba', '帕特加斯':'Partagás', '蒙特':'Montecristo',
  '罗密欧':'Romeo y Julieta', '乌普曼':'H. Upmann', '好友':'Hoyo de Monterrey',
  '特立尼达':'Trinidad', '玻利瓦尔':'Bolívar'
};

const examples = [
  { id:'s1', cn:'高希霸 · 世纪六', en:'Cohiba Siglo VI', boxQty:25, stock:150, wholesale:18600, retail:22000, rub:249500, presale:false, active:true, ord:1 },
  { id:'s2', cn:'帕特加斯 · D4', en:'Partagás Serie D No.4', boxQty:25, stock:200, wholesale:9800, retail:11500, rub:130000, presale:false, active:true, ord:2 },
  { id:'s3', cn:'蒙特 · 2 号', en:'Montecristo No.2', boxQty:25, stock:125, wholesale:8200, retail:9625, rub:109000, presale:false, active:true, ord:3 },
  { id:'s4', cn:'罗密欧 · 短丘吉尔', en:'Romeo y Julieta Short Churchill', boxQty:10, stock:30, wholesale:4700, retail:5600, rub:63000, presale:false, active:true, ord:4 },
  { id:'s5', cn:'乌普曼 · 玛瑙 46', en:'H. Upmann Magnum 46', boxQty:25, stock:0, wholesale:5500, retail:6500, rub:73500, presale:true, active:true, ord:5 },
  { id:'s6', cn:'好友逍遥 2 号', en:'Hoyo de Monterrey Epicure No.2', boxQty:25, stock:100, wholesale:6400, retail:null, rub:null, presale:false, active:true, ord:6 },
  { id:'s7', cn:'特立尼达 · 暗礁', en:'Trinidad Vigía', boxQty:12, stock:24, wholesale:4100, retail:4740, rub:53760, presale:false, active:true, ord:7 },
  { id:'s8', cn:'玻利瓦尔 · 皇家皇冠', en:'Bolívar Royal Coronas', boxQty:25, stock:150, wholesale:null, retail:null, rub:null, presale:false, active:true, ord:8 },
  { id:'s9', cn:'高希霸 · 导师', en:'Cohiba Espléndidos', boxQty:25, stock:0, wholesale:18600, retail:22000, rub:249500, presale:false, active:false, ord:9 }
];
examples.splice(1, 0, {...examples[0], id:'s10', boxQty:10, stock:30, wholesale:7800, retail:9100, rub:111000});
examples.forEach((s, i) => { s.ord = i + 1; });

type Purchase = {
  id: number; date: string; status: 'received' | 'in_transit' | 'draft' | 'cancelled';
  deleted?: boolean; paidFen?: number;
  lines: { spec: string; boxes: number; rub: number; actualFen?: number }[];
};

const purchases: Purchase[] = [
  {id:201, date:'2026-10-18', status:'received', lines:[
    {spec:'s1', boxes:5, rub:160000, actualFen:6914000},
    {spec:'s5', boxes:2, rub:48900, actualFen:845253},
    {spec:'s9', boxes:1, rub:155500, actualFen:1343889}
  ]},
  {id:206, date:'2026-11-06', status:'received', lines:[
    {spec:'s2', boxes:8, rub:88100, actualFen:6012400},
    {spec:'s3', boxes:4, rub:75600, actualFen:2579631},
    {spec:'s6', boxes:4, rub:57450, actualFen:1960519}
  ]},
  {id:213, date:'2026-12-02', status:'received', lines:[
    {spec:'s1', boxes:6, rub:166500, actualFen:8737242},
    {spec:'s10', boxes:3, rub:71100, actualFen:1865525},
    {spec:'s4', boxes:3, rub:42000, actualFen:1102018},
    {spec:'s8', boxes:6, rub:53400, actualFen:2802239}
  ]},
  {id:218, date:'2026-12-11', status:'in_transit', paidFen:3537550, lines:[
    {spec:'s2', boxes:3, rub:90000},
    {spec:'s3', boxes:2, rub:73800}
  ]},
  {id:220, date:'2026-12-13', status:'draft', lines:[{spec:'s1', boxes:1, rub:173000}]}
];

type Cost = { order: Purchase; transit: boolean; rub: number; boxes: number; fen: number };
export function latestCosts(orders: Purchase[]) {
  const result = new Map<string, Cost & { cost: number }>();
  const paid = orders.filter(o => o.date && !o.deleted && ['received', 'in_transit'].includes(o.status))
    .sort((a, b) => b.date.localeCompare(a.date) || b.id - a.id);
  for (const order of paid) {
    const transit = order.status === 'in_transit';
    const rubTotal = order.lines.reduce((total, l) => total + l.rub * l.boxes, 0);
    if (transit && (!order.paidFen || !rubTotal)) continue;
    const totals = new Map<string, Cost>();
    for (const line of order.lines) {
      if (!line.spec || !line.boxes) continue;
      const t = totals.get(line.spec) ?? { order, transit, rub: 0, boxes: 0, fen: 0 };
      t.boxes += line.boxes;
      t.rub += line.rub * line.boxes;
      if (!transit) t.fen += line.actualFen ?? NaN;
      totals.set(line.spec, t);
    }
    for (const [id, t] of totals) {
      if (result.has(id)) continue;
      if (transit) t.fen = Math.round(order.paidFen! * t.rub / rubTotal);
      if (!Number.isSafeInteger(t.fen) || t.fen < 0) continue;
      result.set(id, { ...t, cost: Math.round(t.fen / t.boxes) / 100 });
    }
  }
  return result;
}
export const costs = latestCosts(purchases);


export const specs: Spec[] = examples.map(s => {
  const brandCn = Object.keys(brands).find(name => s.en.startsWith(brands[name] + ' '))!;
  return { ...s, cigarId: Number(s.id === 's10' ? 1 : s.id.slice(1)), brandCn, brand: brands[brandCn],
    latest: costs.get(s.id) ?? null, version: null };
});
export const brand = (s: Spec) => s.brandCn;
