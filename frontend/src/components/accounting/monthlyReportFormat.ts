import { formatCny } from '../sales/salesState';

export function formatCostCny(value: string | number): string {
  return formatCny(Math.abs(Number(value)) || 0);
}

export function formatSalesUnits({ quantity, piece_quantity }: { quantity: number; piece_quantity?: number }) {
  if (piece_quantity == null || (quantity && !piece_quantity)) return quantity + ' 支';
  return (quantity ? quantity + ' 支 · ' : '') + piece_quantity + ' 件';
}
