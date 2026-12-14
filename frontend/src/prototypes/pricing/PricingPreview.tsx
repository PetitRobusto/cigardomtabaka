import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import PricingTable from '../../features/pricing/PricingTable';
import { specs } from './example';
import { Quote, Sale } from './Trade';

const client = new QueryClient();
const catalog = Array.from(new Map(specs.map(s => [s.cigarId, s])).values());
export default function PricingPreview() {
  return <QueryClientProvider client={client}>
    <PricingTable data={{ catalog, rows: specs }} demo={(items, freightFen, tab, started) => <>
      {started && <div hidden={tab !== 1}><Sale items={items} freightFen={freightFen} /></div>}
      <div hidden={tab !== 2}><Quote items={items} freightFen={freightFen} /></div>
    </>} />
  </QueryClientProvider>;
}
