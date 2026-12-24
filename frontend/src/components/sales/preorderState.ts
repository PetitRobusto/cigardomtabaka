import type { PreorderSource, SalesOrder, SalesOrderPayload } from '../../types';
import { saleProductName, saleUnit } from './salesProducts';
import { validateMoneyInput } from './salesState';

export interface PreorderSelection {
  selected: boolean;
  quantity: string;
  unitPrice: string;
}

export function preorderProductName(item: PreorderSource['items'][number]) {
  if (item.accessory_id != null) return saleProductName(item);
  const brand = item.cigar_brand_cn || item.cigar_brand;
  return brand && !item.cigar_name.startsWith(brand) ? `${brand} ${item.cigar_name}` : item.cigar_name;
}

/** 类型标签只表达预售身份，履约进度交给状态标签。 */
export function salesPreorderLabel(order: SalesOrder): string | null {
  const items = order.items || [];
  const preorders = items.filter(item => item.fulfillment_type === 'preorder');
  if (!preorders.length) return null;
  return preorders.length === items.length ? '预售单' : '含预售';
}

export function salesPreorderStage(order: SalesOrder): string | null {
  const preorders = (order.items || []).filter(item => item.fulfillment_type === 'preorder');
  if (!preorders.length || order.fulfillment_status !== 'confirmed' || order.status === 'completed') return null;
  return preorders.every(item => item.preorder_reserved || item.preorder_prepared) ? '待出库'
      : preorders.some(item => item.preorder_reserved || item.preorder_prepared) ? '部分预留'
        : preorders.every(item => item.source_purchase_order_id) ? '待到货' : '待预留';
}

export function preorderUnitQuantity(item: PreorderSource['items'][number], sticks: number) {
  return item.sale_unit === 'box' ? Math.floor(sticks / (item.box_size || 1)) : sticks;
}

export function preorderPackaging(item: PreorderSource['items'][number]): string {
  if (item.sale_unit === 'piece') return saleUnit(item);
  return item.sale_unit === 'box' ? `${item.box_size} 支/盒` : '散支';
}

/** The API receives stick counts for cigars and piece counts for accessories. */
export function preorderItems(source: PreorderSource, selections: PreorderSelection[]): SalesOrderPayload['items'] {
  if (!source.can_create) throw new Error('这张采购单当前不能创建预售单');
  const items = source.items.flatMap((item, index): SalesOrderPayload['items'] => {
    const selection = selections[index];
    if (!selection?.selected) return [];
    const quantity = Number(selection.quantity);
    if (!Number.isSafeInteger(quantity) || quantity <= 0 || quantity > preorderUnitQuantity(item, item.remaining_quantity)) {
      throw new Error(`${preorderProductName(item)}：数量须为正整数，且不能超过剩余预售额度`);
    }
    if (!validateMoneyInput(selection.unitPrice)) throw new Error(`${preorderProductName(item)}：请填写非负、最多两位小数的人民币单价`);
    const data = {
      fulfillment_type: 'preorder' as const, source_purchase_order_id: source.purchase_order_id,
      sale_quantity: quantity, unit_price: selection.unitPrice,
    };
    if (item.accessory_id != null) return [{ ...data, accessory_id: item.accessory_id, sale_unit: 'piece', quantity }];
    if (item.cigar_id == null || item.sale_unit === 'piece') throw new Error('请重新选择预售商品');
    return [{
      ...data, cigar_id: item.cigar_id, sale_unit: item.sale_unit,
      quantity: quantity * (item.sale_unit === 'box' ? item.box_size! : 1),
      box_size: item.sale_unit === 'box' ? item.box_size! : undefined,
    }];
  });
  if (!items.length) throw new Error('请至少选择一款预售商品');
  return items;
}
