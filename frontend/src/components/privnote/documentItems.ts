import type { PaymentData, QuoteData } from '../../types';

type AccessoryDocumentFields = {
  unit_label?: string;
  image_url?: string | null;
};

export type PaymentDocumentItem = PaymentData['items'][number] & AccessoryDocumentFields;

export type QuoteDocument = QuoteData & {
  accessories?: (Required<AccessoryDocumentFields> & {
    name: string;
    thumb_url: string | null;
    wholesale_price: number;
  })[];
};

export function documentUnit(item: { sale_unit?: string; unit_label?: string }) {
  return item.unit_label || (item.sale_unit === 'box' ? '盒' : item.sale_unit === 'piece' ? '件' : '支');
}
