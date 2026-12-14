import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { fetchPricing } from '../api';
import { usePageMeta } from '../hooks/usePageMeta';
import PricingTable from '../features/pricing/PricingTable';
import { ErrorState } from '../components/shared/ErrorState';
import { LoadingState } from '../components/shared/LoadingState';

export default function PricingPage() {
  const { setMeta } = usePageMeta();
  useEffect(() => {
    setMeta({ title: '商品定价', breadcrumbs: [
      { label: '首页', to: '/' }, { label: '价格', to: '/prices' }, { label: '商品定价' },
    ] });
  }, [setMeta]);
  const query = useQuery({ queryKey: ['pricing-directory'], queryFn: fetchPricing,
    gcTime: 0, refetchOnWindowFocus: false, refetchOnReconnect: false });
  if (query.error) return <ErrorState message="定价表加载失败" onRetry={() => query.refetch()} />;
  return query.data ? <PricingTable data={query.data} /> : <LoadingState text="加载定价表…" />;
}
