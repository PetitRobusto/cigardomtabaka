import { useQuery } from '@tanstack/react-query';
import { fetchPriceHistory } from '../api';
import type { PriceHistoryResponse, HistoryRange } from '../types';

export function usePriceHistory(cigarId: string | undefined, days: HistoryRange, source = '') {
  return useQuery<PriceHistoryResponse>({
    queryKey: ['prices', 'history', cigarId, days, source],
    queryFn: () => fetchPriceHistory(cigarId!, days, source),
    enabled: !!cigarId && cigarId !== 'undefined',
    staleTime: 5 * 60 * 1000,
  });
}
