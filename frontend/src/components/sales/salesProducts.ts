import type { AccessoryOrderLine } from '../../types';

type SaleProduct = AccessoryOrderLine & { cigar_name: string; sale_unit: string };

export function saleProductName(item: SaleProduct): string {
  return item.accessory_id != null ? item.name || item.cigar_name : item.cigar_name;
}

export function saleUnit(item: Pick<SaleProduct, 'sale_unit' | 'unit_label'>): string {
  if (item.sale_unit === 'piece') return item.unit_label || '件';
  return item.sale_unit === 'box' ? '盒' : '支';
}

export function inventoryUnit(item: Pick<SaleProduct, 'sale_unit' | 'unit_label'>): string {
  return item.sale_unit === 'piece' ? saleUnit(item) : '支';
}

export interface AccessoryReferencePrices {
  wholesale_price?: number | string | null;
  retail_price?: number | string | null;
}

export function accessoryDefaultPrice(item: AccessoryReferencePrices): string {
  return String(item.wholesale_price ?? '');
}
