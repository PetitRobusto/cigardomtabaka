import { describe, expect, it } from 'vitest';
import { brand, brands, costs, grossMargin, latestCosts, marginBand, normalize, parseFreightFen, pasteRows, specs } from './example';

describe('定价试用页', () => {
  it('中文名去掉分隔点后仍按品牌匹配', () => {
    const hoyo = specs.find(s => s.id === 's6')!;
    expect(hoyo.cn).toBe('好友逍遥 2 号');
    expect(brand(hoyo)).toBe('好友');
    for (const spec of specs) expect(brands[brand(spec)]).toBeTruthy();
  });

  it('每支运费按人民币分乘盒规，汇率只换算售价', () => {
    const fee = parseFreightFen('1.25');
    expect(fee).toBe(125);
    expect(grossMargin(100, 60, 1, fee, 10)).toBe(0.275);
    expect(grossMargin(100, 60, 1, fee, 25)).toBe(0.0875);
    expect(grossMargin(1250, 60, 12.5, fee, 25)).toBe(0.0875);
    expect(grossMargin(100, 60, 1, parseFreightFen(''), 25)).toBe(0.4);
    expect(grossMargin(100, 60, 1, 1, 0)).toBeNull();
    for (const raw of ['-1', '1.234', '1e2', 'abc', '.']) {
      expect(parseFreightFen(raw)).toBeNull();
      expect(grossMargin(100, 60, 1, parseFreightFen(raw), 10)).toBeNull();
    }
  });

  it('20% 和 35% 均为中性，缺失时不预警', () => {
    expect([null, -0.1, 0, 0.1999, 0.2, 0.35, 0.3501].map(marginBand))
      .toEqual(['unknown', 'low', 'low', 'low', 'normal', 'normal', 'healthy']);
  });

  it('按售价计算毛利率，支持保本、亏损和商城价试算', () => {
    expect(grossMargin(100, 80)).toBe(0.2);
    expect(grossMargin(80, 80)).toBe(0);
    expect(grossMargin(64, 80)).toBe(-0.25);
    expect(grossMargin(1250, 80, 12.5)).toBe(0.2);
    expect(grossMargin(110.23, 110.23)).toBe(0);
  });

  it('缺少售价、成本或有效汇率时不显示毛利率', () => {
    expect(grossMargin(null, 80)).toBeNull();
    expect(grossMargin(100, undefined)).toBeNull();
    expect(grossMargin(0, 80)).toBeNull();
    for (const rate of [0, -1, NaN, Infinity]) expect(grossMargin(100, 80, rate)).toBeNull();
  });

  it('按型号和盒规取最近实付成本，忽略草稿', () => {
    expect(costs.get('s1')).toMatchObject({ cost: 14562.07, order: { id: 213 } });
    expect(costs.get('s10')?.cost).toBe(6218.42);
    expect(costs.has('s7')).toBe(false);
    expect(costs.get('s2')).toMatchObject({ transit: true, cost: 7624.03 });
  });

  it('同日取最新有效单，同单多行按盒数加权', () => {
    const line = { spec: 'a', boxes: 2, rub: 2100, actualFen: 30000 };
    const order = { id: 1, date: '2026-11-18', status: 'received' as const, lines: [line] };
    expect(latestCosts([
      { ...order, id: 3, deleted: true }, order,
      { ...order, id: 2, lines: [line, { ...line, boxes: 1 }] },
      { ...order, id: 4, status: 'cancelled' },
      { ...order, id: 5, status: 'in_transit' }
    ]).get('a')?.cost).toBe(200);
  });

  it('品牌匹配忽略重音、空格、点和大小写', () => {
    expect(normalize('Partagás')).toBe('partagas');
    expect(normalize('H. Upmann')).toBe('hupmann');
  });

  it('Excel 不拼接小数逗号、错币种或错误分组', () => {
    expect(pasteRows(specs, 'rub', '1 200,50 ₽\n12,50').updates.get('s1')?.rub).toBe(1200.5);
    expect(pasteRows(specs, 'rub', '12,50').updates.get('s1')?.rub).toBe(12.5);
    for (const raw of ['12,50', '12 35', '₽1500', '1,,000']) {
      expect(() => pasteRows(specs, 'wholesale', raw)).toThrow();
    }
    expect(() => pasteRows(specs, 'rub', '¥1500')).toThrow();
  });

  it('按当前行序粘贴，跳过空单元格，出错不改原价', () => {
    const { updates, count } = pasteRows(specs, 'retail', '12,000\t20000.75\r\n\t50000');
    expect(count).toBe(3);
    expect(updates.get('s10')).toMatchObject({ retail: 9100, rub: 50000 });
    expect(() => pasteRows(specs, 'wholesale', '10000\n1.99')).toThrow();
    expect(() => pasteRows(specs, 'rub', '1\t2')).toThrow();
    expect(() => pasteRows(specs.slice(-1), 'wholesale', '2\n3')).toThrow();
    expect(specs[0].wholesale).toBe(18600);
  });
});
