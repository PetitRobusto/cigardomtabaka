import type { AccessoryReferencePrices } from './salesProducts';

export default function AccessoryPrices({ item, onChange }: {
  item: AccessoryReferencePrices;
  onChange: (price: string) => void;
}) {
  const prices = [['批发', item.wholesale_price], ['零售', item.retail_price]] as const;
  if (item.wholesale_price == null && item.retail_price == null) return null;
  return <div className="mt-1 flex flex-wrap gap-1">
    {prices.map(([label, price]) => price != null && <button key={label} type="button" onClick={() => onChange(String(price))}
      className="rounded border border-border px-1.5 py-1 text-[10px] text-muted hover:border-gold hover:text-fg">
      {label} ¥{price}
    </button>)}
  </div>;
}
