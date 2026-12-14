import { createContext, useContext } from 'react';

export type Reference = { wholesale: number | null; retail: number | null; cost: number | null; transit: boolean };
export type PriceBook = Record<number, Record<number, Reference>>;
export const PriceBookContext = createContext<PriceBook>({});
export const usePriceBook = () => useContext(PriceBookContext);

export function boxDefault(book: PriceBook, id: number, unit: string, size?: number | null) {
  return unit === 'box' && size ? String(book[id]?.[size]?.wholesale ?? '') : '';
}
