import type { ConfirmedOrderItemInput, PreorderSource, SalesOrder, SalesOrderPayload, SearchCigarResult } from '../../types';
import type { Accessory } from '../AccessoryPicker';
import { accessoryDefaultPrice, saleProductName, type AccessoryReferencePrices } from './salesProducts';
import { cigarSearchDisplayName } from '../../utils/cigarSearchDisplay';

export interface DraftProduct extends AccessoryReferencePrices {
  itemId?: number;
  cigarId: number | null;
  accessoryId?: number;
  unitLabel?: string;
  article?: string;
  sku?: string;
  thumb_url?: string | null;
  image_url?: string | null;
  name: string;
  saleUnit: 'box' | 'stick' | 'piece';
  boxSize: string;
  quantity: string;
  unitPrice: string;
  fulfillmentType: 'in_stock' | 'preorder';
  packagingOptions?: { saleUnit: 'box' | 'stick'; boxSize: string }[];
  sourceId?: number;
  sourceNumber?: string;
}

export function canEditDraft(order: SalesOrder): boolean {
  return order.fulfillment_status === 'draft' && order.payment_status === 'unpaid'
    && !order.locked && !order.items.some(item => item.allocations.length > 0);
}

export function canEditItems(order: SalesOrder): boolean {
  return canEditDraft(order) || (order.fulfillment_status === 'confirmed' && !order.sales_shipment
    && !!order.price_revision && ['unpaid', 'partial', 'paid'].includes(order.payment_status));
}

export function draftProducts(order: SalesOrder): DraftProduct[] {
  return order.items.map(item => ({
    itemId: item.id,
    cigarId: item.cigar_id,
    accessoryId: item.accessory_id ?? undefined,
    unitLabel: item.unit_label,
    article: item.article,
    sku: item.sku,
    thumb_url: item.thumb_url,
    image_url: item.image_url,
    name: item.accessory_id != null ? saleProductName(item) : cigarSearchDisplayName({ name: item.cigar_name, brand: item.cigar_brand ?? '', brand_cn: item.cigar_brand_cn }),
    saleUnit: item.accessory_id != null ? 'piece' : item.sale_unit === 'box' ? 'box' : 'stick',
    boxSize: String(item.box_size ?? ''),
    quantity: String(item.sale_unit === 'box' ? item.sale_quantity : item.quantity),
    unitPrice: String(item.unit_price),
    fulfillmentType: item.fulfillment_type === 'preorder' ? 'preorder' : 'in_stock',
    sourceId: item.source_purchase_order_id ?? undefined,
    sourceNumber: item.source_purchase_order_number ?? undefined,
  }));
}

export function catalogProduct(cigar: SearchCigarResult): DraftProduct {
  const packagingOptions: NonNullable<DraftProduct['packagingOptions']> = cigar.box_options
    .filter(option => option.box_size > 0 && option.available_boxes > 0)
    .map(option => ({ saleUnit: 'box', boxSize: String(option.box_size) }));
  if (cigar.available_sticks > 0) packagingOptions.push({ saleUnit: 'stick', boxSize: '' });
  const packaging = packagingOptions[0] ?? { saleUnit: 'stick' as const, boxSize: '' };
  return { cigarId: cigar.id, name: cigarSearchDisplayName(cigar), ...packaging, packagingOptions,
    quantity: '1', unitPrice: '', fulfillmentType: 'in_stock' };
}

export function catalogAccessory(item: Accessory): DraftProduct {
  return {
    cigarId: null, accessoryId: item.id, name: item.name, unitLabel: item.unit || '件',
    article: item.article, sku: item.sku, thumb_url: item.thumb_url, image_url: item.image_url,
    saleUnit: 'piece', boxSize: '', quantity: '1', unitPrice: accessoryDefaultPrice(item),
    wholesale_price: item.wholesale_price, retail_price: item.retail_price, fulfillmentType: 'in_stock',
  };
}

export function sourceProduct(source: PreorderSource, item: PreorderSource['items'][number]): DraftProduct {
  return {
    cigarId: item.cigar_id, accessoryId: item.accessory_id ?? undefined, unitLabel: item.unit_label,
    article: item.article, sku: item.sku, thumb_url: item.thumb_url, image_url: item.image_url,
    name: item.accessory_id != null ? saleProductName(item) : cigarSearchDisplayName({ name: item.cigar_name, brand: item.cigar_brand ?? '', brand_cn: item.cigar_brand_cn }),
    saleUnit: item.sale_unit, boxSize: String(item.box_size ?? ''), quantity: '1',
    unitPrice: accessoryDefaultPrice(item), wholesale_price: item.wholesale_price, retail_price: item.retail_price,
    fulfillmentType: 'preorder', sourceId: source.purchase_order_id, sourceNumber: source.order_number,
  };
}

export function moneyCents(value: string): number | null {
  if (!/^\d+(\.\d{1,2})?$/.test(value)) return null;
  const [whole, fraction = ''] = value.split('.');
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  return Number.isSafeInteger(cents) ? cents : null;
}

const maxSalesCents = 999_999_999_999;

export function draftAmounts(order: SalesOrder, rows: DraftProduct[]) {
  const goods = draftGoodsCents(rows);
  const transport = order.transport_payer === 'company' ? 0 : moneyCents(String(order.customer_transport_fee_cny));
  const total = goods !== null && transport !== null && goods + transport <= maxSalesCents ? goods + transport : null;
  return { goods, transport, total };
}

function positiveInteger(value: string): number | null {
  const parsed = Number(value);
  return /^\d+$/.test(value) && Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function draftGoodsCents(rows: DraftProduct[]): number | null {
  let total = 0;
  for (const row of rows) {
    const price = moneyCents(row.unitPrice);
    const count = positiveInteger(row.quantity);
    if (price === null || count === null) return null;
    total += price * count;
    if (total > maxSalesCents) return null;
  }
  return total;
}

export function draftItemsPayload(order: SalesOrder, rows: DraftProduct[]): SalesOrderPayload {
  if (!canEditDraft(order)) throw new Error('当前订单不能编辑草稿');
  if (order.draft_revision == null) throw new Error('请重新打开草稿后编辑商品');
  if (!rows.length) throw new Error('至少保留一个商品');
  return { items: validatedItems(order, rows), items_only: true, expected_revision: order.draft_revision };
}

export function confirmedItems(order: SalesOrder, rows: DraftProduct[]): ConfirmedOrderItemInput[] {
  if (!rows.length) throw new Error('至少保留一个商品，清空请取消订单');
  return validatedItems(order, rows).map((row, index) => {
    const id = rows[index].itemId;
    return id ? { id, sale_quantity: row.sale_quantity ?? row.quantity } : row;
  });
}

function validatedItems(order: SalesOrder, rows: DraftProduct[]) {
  const items = rows.map((row, index): SalesOrderPayload['items'][number] => {
    const count = positiveInteger(row.quantity);
    const size = row.saleUnit === 'box' ? positiveInteger(row.boxSize) : 1;
    if (count === null || size === null) {
      throw new Error(`第 ${index + 1} 项：${row.saleUnit === 'box' ? '数量和盒规' : '数量'}必须是正整数`);
    }
    if (count * size > 2_147_483_647) throw new Error('商品数量超出可记录范围');
    const cents = moneyCents(row.unitPrice);
    if (cents === null) throw new Error(`第 ${index + 1} 项：请填写非负、最多两位小数的售价`);
    const data = {
      quantity: count * size,
      unit_price: (cents / 100).toFixed(2),
      fulfillment_type: row.fulfillmentType,
      source_purchase_order_id: row.fulfillmentType === 'preorder' ? row.sourceId : undefined,
    };
    if (row.accessoryId != null) {
      return { ...data, accessory_id: row.accessoryId, sale_unit: 'piece', sale_quantity: count };
    }
    if (row.cigarId == null || row.saleUnit === 'piece') throw new Error(`第 ${index + 1} 项：请重新选择商品`);
    return {
      ...data, cigar_id: row.cigarId, sale_unit: row.saleUnit,
      sale_quantity: row.saleUnit === 'box' ? count : undefined,
      box_size: row.saleUnit === 'box' ? size : undefined,
    };
  });
  if (draftAmounts(order, rows).total === null) throw new Error('订单金额超出可保存范围（含客户人肉费最高 9,999,999,999.99 元）');
  return items;
}
