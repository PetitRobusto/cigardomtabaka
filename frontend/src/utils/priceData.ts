import type { PriceSnapshot, CigarGroup, Variant, HistoryPoint, BrandInfo } from '../types';

export const BRANDS_ORDER = [
  '高希霸', '蒙特', '罗密欧与朱丽叶', '帕特加斯',
  '好友', '乌普曼',
];

/** 品牌英文名 → 实际媒体文件 URL；重音保留在文件名中，不能用页面 slug 代替。 */
export const BRAND_LOGO_LOCAL: Record<string, string> = {
  'Cohiba': '/media/brand_logos/cohiba.jpg',
  'H. Upmann': '/media/brand_logos/h-upmann.jpg',
  'Hoyo de Monterrey': '/media/brand_logos/hoyo-de-monterrey.jpg',
  'Montecristo': '/media/brand_logos/montecristo.jpg',
  'Partagás': '/media/brand_logos/partag%C3%A1s.jpg',
  'Romeo y Julieta': '/media/brand_logos/romeo-y-julieta.jpg',
  'Bolívar': '/media/brand_logos/bol%C3%ADvar.jpg',
  'Punch': '/media/brand_logos/punch.jpg',
  'Ramón Allones': '/media/brand_logos/ram%C3%B3n-allones.jpg',
  'Trinidad': '/media/brand_logos/trinidad.jpg',
  'José L. Piedra': '/media/brand_logos/jos%C3%A9-l-piedra.jpg',
  'Quintero': '/media/brand_logos/quintero.jpg',
  "Quai d'Orsay": '/media/brand_logos/quai-dorsay.jpg',
  'Vegueros': '/media/brand_logos/vegueros.jpg',
  'Cuaba': '/media/brand_logos/cuaba.jpg',
  'Diplomáticos': '/media/brand_logos/diplom%C3%A1ticos.jpg',
  'El Rey del Mundo': '/media/brand_logos/el-rey-del-mundo.jpg',
  'Fonseca': '/media/brand_logos/fonseca.jpg',
  'Juan López': '/media/brand_logos/juan-l%C3%B3pez.jpg',
  'La Flor de Cano': '/media/brand_logos/la-flor-de-cano.jpg',
  'La Gloria Cubana': '/media/brand_logos/la-gloria-cubana.jpg',
  'Por Larrañaga': '/media/brand_logos/por-larra%C3%B1aga.jpg',
  'Rafael González': '/media/brand_logos/rafael-gonz%C3%A1lez.jpg',
  'Saint Luis Rey': '/media/brand_logos/saint-luis-rey.jpg',
  'San Cristóbal': '/media/brand_logos/san-crist%C3%B3bal-de-la-habana.jpg',
  'San Cristóbal de la Habana': '/media/brand_logos/san-crist%C3%B3bal-de-la-habana.jpg',
  'Sancho Panza': '/media/brand_logos/sancho-panza.jpg',
  'Vegas Robaina': '/media/brand_logos/vegas-robaina.jpg',
  'Belinda': '/media/brand_logos/belinda.jpg',
  'Guantanamera': '/media/brand_logos/guantanamera.jpg',
  'Small Cigars': '/media/brand_logos/small-cigars.jpg',
  'Troya': '/media/brand_logos/troya.jpg',
};

export function groupSnapshots(snapshots: PriceSnapshot[]): CigarGroup[] {
  const map: Record<string, CigarGroup> = {};
  snapshots.forEach((s) => {
    const cigarId = s.cigar;
    const brandCn = s.cigar_brand_cn || s.cigar_brand;
    const key = `${brandCn}|||${cigarId}`;
    if (!map[key]) {
      map[key] = {
        cigar_id: cigarId,
        brand: brandCn,
        brand_en: s.cigar_brand,
        brand_cn: s.cigar_brand_cn || undefined,
        name: s.cigar_name,
        name_en: s.cigar_english_name,
        image_url: s.cigar_image_url || undefined,
        prices: [],
      };
    }
    map[key].prices.push(s);
  });
  const list = Object.values(map);
  list.sort((a, b) => {
    const ai = BRANDS_ORDER.indexOf(a.brand);
    const bi = BRANDS_ORDER.indexOf(b.brand);
    if (ai !== -1 && bi !== -1) return ai - bi;
    if (ai !== -1) return -1;
    if (bi !== -1) return 1;
    return a.brand.localeCompare(b.brand, 'zh');
  });
  return list;
}

export function extractBrands(groups: CigarGroup[]): BrandInfo[] {
  const seen = new Set<string>();
  const result: BrandInfo[] = [];
  groups.forEach((g) => {
    if (seen.has(g.brand)) return;
    seen.add(g.brand);
    result.push({
      name: g.brand,
      nameEn: g.brand_en,
      logoUrl: BRAND_LOGO_LOCAL[g.brand_en || ''] || '',
    });
  });
  // 按 BRANDS_ORDER 排序
  result.sort((a, b) => {
    const ai = BRANDS_ORDER.indexOf(a.name);
    const bi = BRANDS_ORDER.indexOf(b.name);
    if (ai !== -1 && bi !== -1) return ai - bi;
    if (ai !== -1) return -1;
    if (bi !== -1) return 1;
    return a.name.localeCompare(b.name, 'zh');
  });
  return result;
}

export function extractSourceSlugs(snapshots: PriceSnapshot[]): string[] {
  const slugs = new Set<string>();
  snapshots.forEach((s) => {
    if (s.source_slug) slugs.add(s.source_slug);
  });
  return [...slugs];
}

/** 未知盒规或价格必须保持 null，不能伪造成一支装或零元。 */
export function cnyPerStick(
  priceCny: number | null | undefined,
  boxSize: number | null | undefined,
  fallback: number | null | undefined = null,
): number | null {
  if (priceCny == null || boxSize == null || boxSize <= 0) return fallback ?? null;
  return +(priceCny / boxSize).toFixed(2);
}

/** 为价格走势图构建数据
 * @param mode 'original' = 原币种 | 'cny_per_stick' = 单支人民币
 */
export function buildChartData(variants: Variant[], mode: 'original' | 'cny_per_stick' = 'cny_per_stick') {
  type ChartDatum = {
    date: string;
    [key: string]: number | string | null;
  };
  // null 表示来源没有可用价格，图表据此保留数据缺口。
  const dateMap: Record<string, ChartDatum> = {};
  variants.forEach((v) => {
    const currency = v.currency || 'USD';
    const label = mode === 'original'
      ? `${v.source_short_name || v.source_name} ${v.box_label} · ${currency}`
      : `${v.source_short_name || v.source_name} ${v.box_label} · ¥`;
    (v.points || []).forEach((p: HistoryPoint) => {
      const date = p.date?.split('T')[0] || p.date;
      if (!dateMap[date]) dateMap[date] = { date };
      if (mode === 'original') {
        dateMap[date][label] = p.price;
      } else {
        dateMap[date][label] = cnyPerStick(p.price_cny, v.box_size);
      }
    });
  });
  return Object.values(dateMap).sort((a, b) =>
    (a.date as string).localeCompare(b.date as string)
  );
}

export function variantLabel(v: Variant, mode: 'original' | 'cny_per_stick' = 'cny_per_stick'): string {
  const currency = v.currency || 'USD';
  const suffix = mode === 'original' ? ` · ${currency}` : ' · ¥';
  return `${v.source_short_name || v.source_name} ${v.box_label}${suffix}`;
}
