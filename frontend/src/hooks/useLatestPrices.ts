import { useQuery } from '@tanstack/react-query';
import { fetchAggregatedPrices } from '../api';
import type { CigarListItem } from '../types';

export function useLatestPrices(source = '') {
  return useQuery<CigarListItem[]>({
    queryKey: ['prices', 'list', source],
    queryFn: () => fetchAggregatedPrices(source ? { source } : {}),
    staleTime: 5 * 60 * 1000,
  });
}
