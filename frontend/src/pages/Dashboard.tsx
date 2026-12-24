import { needsStockCheck } from '../utils/offerPricing';
import { useMemo, useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useSources } from '../hooks/useSources';
import { useLatestPrices } from '../hooks/useLatestPrices';
import { useRecentChanges } from '../hooks/useRecentChanges';
import { useUIStore } from '../store/uiStore';
import { StatsBar } from '../components/dashboard/StatsBar';
import { BrandTabs } from '../components/dashboard/BrandTabs';
import { PriceCardGrid } from '../components/dashboard/PriceCardGrid';
import { RecentChangesCarousel } from '../components/dashboard/RecentChangesCarousel';
import { LoadingState } from '../components/shared/LoadingState';
import { EmptyState } from '../components/shared/EmptyState';
import { ErrorState } from '../components/shared/ErrorState';
import { usePageMeta } from '../hooks/usePageMeta';
import { generateCigarSlugFromParts } from '../utils/slug';
import type { CigarListItem, BrandInfo } from '../types';

function extractBrands(cigars: CigarListItem[]): BrandInfo[] {
  const seen = new Set<string>();
  const result: BrandInfo[] = [];
  cigars.forEach((c) => {
    const name = c.cigar_brand_cn || c.cigar_brand;
    if (seen.has(name)) return;
    seen.add(name);
    result.push({
      name,
      nameEn: c.cigar_brand,
      logoUrl: '',
    });
  });
  const BRANDS_ORDER = [
    '高希霸', '蒙特', '罗密欧与朱丽叶', '帕特加斯',
    '好友', '乌普曼',
  ];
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

export default function Dashboard() {
  const navigate = useNavigate();
  const { activeBrand, setActiveBrand } = useUIStore();
  const [params, setParams] = useSearchParams();
  const source = params.get('source') || '';
  const { data: sources = [] } = useSources();
  const { data: cigars = [], isLoading, error, refetch } = useLatestPrices(source);
  const { data: changesData } = useRecentChanges(!source);
  const { setMeta } = usePageMeta();
  const [query, setQuery] = useState('');
  const status = params.get('status') || 'all';
  function updateFilter(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key === 'source') setActiveBrand('');
    setParams(next);
  }

  useEffect(() => {
    setMeta({
      title: '价格追踪',
      breadcrumbs: [
        { label: '首页', to: '/' },
        { label: '价格追踪' },
      ],
    });
  }, [setMeta]);

  const brands = useMemo(() => extractBrands(cigars), [cigars]);
  const filtered = useMemo(
    () => cigars.filter((g) => {
      if (activeBrand && (g.cigar_brand_cn || g.cigar_brand) !== activeBrand) return false;
      const haystack = `${g.cigar_name} ${g.cigar_name_en} ${g.cigar_brand} ${g.cigar_brand_cn}`.toLowerCase();
      if (query.trim() && !haystack.includes(query.trim().toLowerCase())) return false;
      if (status === 'in' && !g.in_stock) return false;
      if (status === 'out' && (g.in_stock || needsStockCheck(g.sources))) return false;
      if (status === 'unverified' && (g.in_stock || !needsStockCheck(g.sources))) return false;
      if (status === 'delisted' && !g.sources.some((s) => s.delisted)) return false;
      if (status === 'invalid' && g.avg_per_stick_cny != null) return false;
      return true;
    }),
    [cigars, activeBrand, query, status]
  );

  const manage = <div className="mb-4 flex items-center justify-between">
    <h1 className="font-display text-2xl font-semibold">价格追踪</h1>
    <button className="rounded bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent-hover" onClick={() => navigate('/prices/manage')}>商品定价</button>
  </div>;
  if (isLoading) return <>{manage}<LoadingState text="加载价格数据…" /></>;
  if (error) return <>{manage}<ErrorState message="数据加载失败，请刷新重试" onRetry={() => refetch()} /></>;

  return (
    <div data-guide="prices-dashboard">
        {manage}
        <StatsBar
          snapshotCount={cigars.reduce((sum, c) => sum + c.sources.length, 0)}
          cigarCount={cigars.length}
          brandCount={brands.length}
          sourceCount={[...new Set(cigars.flatMap(c => c.sources.map(s => s.source_slug)))].length}
        />
        {!source && changesData && (
          <RecentChangesCarousel
            priceChanges={changesData.price_changes}
            restocks={changesData.restocks}
            onItemClick={(id) => navigate(`/prices/cigar/${id}`)}
          />
        )}
        <div className="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-border bg-white p-3 shadow-sm">
          <select aria-label="价格来源" value={source} onChange={event => updateFilter('source', event.target.value)}
            className="max-w-full rounded-lg border border-border bg-white px-3 py-2 text-sm font-semibold text-accent">
            <option value="">全部来源</option>
            {source && !sources.some(s => s.slug === source) && <option value={source}>{source}</option>}
            {sources.map(s => <option key={s.slug} value={s.slug}>{s.short_name || s.name}</option>)}
          </select>
          <input
            aria-label="搜索雪茄、品牌或品型"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索款式 / 品牌 / 品型"
            className="min-w-[140px] flex-1 md:min-w-[220px] rounded-lg border border-border bg-cream px-3 py-2 text-sm outline-none focus:border-gold"
          />
          {([['all', '全部'], ['in', '在售'], ['out', '缺货'], ['unverified', '待核实'], ['delisted', '含已下架'], ['invalid', '无有效价格']] as const).map(([value, label]) => (
            <button
              key={value}
              type="button"
              onClick={() => updateFilter('status', value === 'all' ? '' : value)}
              className={`rounded-full border px-3 py-1.5 text-xs font-semibold transition ${status === value ? 'border-fg bg-fg text-white' : 'border-border bg-white text-muted hover:border-gold hover:text-fg'}`}
            >
              {label}
            </button>
          ))}
          <span className="w-full text-xs text-muted md:ml-auto md:w-auto">筛选结果 {filtered.length} 款</span>
        </div>
        <BrandTabs brands={brands} activeBrand={activeBrand} onSelect={setActiveBrand} />
        {!filtered.length && <EmptyState title="暂无匹配的报价" description="请调整来源、品牌、状态或搜索词" />}
        <PriceCardGrid
          cigars={filtered}
          onCardClick={(cigar) => {
            const slug = generateCigarSlugFromParts(cigar.cigar_brand, cigar.cigar_name_en || cigar.cigar_name);
            navigate({ pathname: `/prices/cigar/${cigar.cigar_id}/${slug}`, search: params.toString() });
          }}
        />
    </div>
  );
}
