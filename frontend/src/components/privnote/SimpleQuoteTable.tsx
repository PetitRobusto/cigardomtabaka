import type { QuoteData, DisplayQuoteProduct } from '../../types';
import { formatDisplayPrice, formatQuoteBoxPrice } from '../../utils/formatDisplayPrice';
import QuoteBrandLogo from './QuoteBrandLogo';
import QuoteStockBadge from './QuoteStockBadge';

function productName(item: DisplayQuoteProduct) {
  const name = item.name || item.english_name;
  for (const brand of [item.brand_cn, item.brand]) {
    if (brand && name.startsWith(brand + ' ')) return name.slice(brand.length).trim() || name;
  }
  return name;
}

function quoteRows(items: DisplayQuoteProduct[]) {
  const idsByName = new Map<string, Set<number>>();
  const rows = items.map(item => {
    const name = productName(item);
    const ids = idsByName.get(name) ?? new Set<number>();
    ids.add(item.cigar_id);
    idsByName.set(name, ids);
    return { item, name };
  });
  return rows.map(({ item, name }) => ({
    item, name,
    showEnglish: (idsByName.get(name)?.size ?? 0) > 1 && item.english_name !== name,
  }));
}

export default function SimpleQuoteTable({ data }: { data: QuoteData }) {
  return (
    <table aria-label="简约报价" className="w-full border-collapse text-right text-xs sm:text-sm">
      <thead className="whitespace-nowrap border-b border-border text-[11px] text-fg/70 sm:text-xs">
        <tr>
          <th scope="col" className="py-2 pl-2 text-left sm:pl-5">款式</th>
          <th scope="col" className="px-1 sm:px-4">支/盒</th>
          <th scope="col" className="px-1 sm:px-4">盒价</th>
          <th scope="col" className="pl-1 pr-2 sm:px-5">折算/支</th>
        </tr>
      </thead>
      {data.brand_groups.map(group => (
        <tbody key={group.brand}>
          <tr className="bg-cream">
            <th scope="rowgroup" colSpan={4} className="px-2 py-1.5 text-left font-display text-sm font-semibold [overflow-wrap:anywhere] sm:px-5">
              <QuoteBrandLogo group={group} compact />
              {group.brand_cn || group.brand}
              {group.brand_cn && group.brand_cn !== group.brand && (
                <span className="ml-2 font-sans text-xs font-normal text-fg/60">{group.brand}</span>
              )}
            </th>
          </tr>
          {quoteRows(group.items).map(({ item, name, showEnglish }) => (
            <tr key={`${item.cigar_id}-${item.box_size}`} className="border-b border-border/60 hover:bg-cream/50">
              <th scope="row" className="py-2 pl-2 text-left font-medium [overflow-wrap:anywhere] sm:pl-5">
                <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  <span>{name}</span>
                  <QuoteStockBadge item={item} />
                </span>
                {showEnglish && <span className="block text-xs font-normal text-fg/70">{item.english_name}</span>}
              </th>
              <td className="px-1 font-mono text-fg/70 sm:px-4">{item.box_size ?? '散支'}</td>
              <td className="whitespace-nowrap px-1 font-mono font-semibold sm:px-4">{formatQuoteBoxPrice(item)}</td>
              <td className="whitespace-nowrap pl-1 pr-2 font-mono text-fg/70 sm:px-5">{formatDisplayPrice(item.per_stick_price, { unavailable: '—' })}</td>
            </tr>
          ))}
        </tbody>
      ))}
    </table>
  );
}
