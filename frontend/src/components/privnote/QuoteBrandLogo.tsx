import { useState } from 'react';
import type { QuoteBrandGroup } from '../../types';
import { BRAND_LOGO_LOCAL } from '../../utils/priceData';

export default function QuoteBrandLogo({ group, compact = false }: { group: QuoteBrandGroup; compact?: boolean }) {
  const [failed, setFailed] = useState<string[]>([]);
  const src = [group.logo_url, BRAND_LOGO_LOCAL[group.brand]].find(url => url && !failed.includes(url));
  if (!src) return null;

  return (
    <img
      src={src}
      alt={group.brand}
      className={compact ? 'mr-2 inline-block h-6 w-6 object-contain align-middle' : 'h-7 w-7 object-contain'}
      onError={() => setFailed(previous => [...previous, src])}
    />
  );
}
