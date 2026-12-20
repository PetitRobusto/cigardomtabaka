import type { DisplayQuoteProduct } from '../../types';

export default function QuoteStockBadge({ item }: { item: DisplayQuoteProduct }) {
  if ('available_sticks' in item && item.available_sticks > 0) {
    return <span className="text-xs font-semibold text-emerald-800">现货 {item.available_sticks} 支</span>;
  }
  const boxes = item.available_boxes;
  if (boxes == null ? !item.in_stock : boxes <= 0) return null;

  return (
    <span className="inline-block shrink-0 whitespace-nowrap rounded-full bg-emerald-50 px-1.5 text-[10px] font-semibold leading-4 text-emerald-800">
      {boxes == null ? '现货' : `现货 ${boxes} 盒`}
    </span>
  );
}
