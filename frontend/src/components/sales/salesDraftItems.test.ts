import { expect, it } from 'vitest';
import type { SalesOrder, SearchCigarResult } from '../../types';
import { catalogProduct, canEditDraft, confirmedItems, draftGoodsCents, draftItemsPayload, draftProducts, moneyCents, type DraftProduct } from './salesDraftItems';

const order = { id: 1, draft_revision: 42, fulfillment_status: 'draft', payment_status: 'unpaid', locked: false,
  transport_payer: 'customer', customer_transport_fee_cny: 3,
  items: [{ id: 2, cigar_id: 3, cigar_name: '预售雪茄', sale_unit: 'box', sale_quantity: 2, quantity: 50, box_size: 25,
    unit_price: 100.01, fulfillment_type: 'preorder', source_purchase_order_id: 9, allocations: [] }] } as unknown as SalesOrder;

it('round-trips box prices and preorder source with a narrow guarded items payload', () => {
  expect(draftItemsPayload(order, draftProducts(order))).toEqual({ items_only: true, expected_revision: 42,
    items: [{ cigar_id: 3, sale_unit: 'box', sale_quantity: 2, quantity: 50, box_size: 25, unit_price: '100.01', fulfillment_type: 'preorder', source_purchase_order_id: 9 }] });
  expect(draftGoodsCents(draftProducts(order))).toBe(20002);
});

it('rejects invalid quantities, packaging, prices, empty carts and missing revision', () => {
  const rows = draftProducts(order);
  for (const patch of [{ quantity: '1.5' }, { quantity: '0' }, { boxSize: '0' }, { unitPrice: '' }, { unitPrice: '-1' }, { unitPrice: '1.001' }]) {
    expect(() => draftItemsPayload(order, [{ ...rows[0], ...patch }])).toThrow();
  }
  expect(() => draftItemsPayload(order, [])).toThrow('至少保留一个商品');
  expect(() => draftItemsPayload({ ...order, draft_revision: undefined }, rows)).toThrow('重新打开');
  expect(moneyCents('0.29')).toBe(29);
  expect(moneyCents('1e2')).toBeNull();
});

it('keeps source-less legacy preorders and distinguishes stock from preorder items', () => {
  const rows = draftProducts(order);
  const legacy = { ...rows[0], sourceId: undefined };
  expect(draftItemsPayload(order, [legacy]).items[0].fulfillment_type).toBe('preorder');
  const stock = { ...rows[0], fulfillmentType: 'in_stock' as const, saleUnit: 'stick' as const, quantity: '3' };
  expect(draftItemsPayload(order, [stock]).items[0]).toMatchObject({ quantity: 3, source_purchase_order_id: undefined, box_size: undefined });
});

it('does not allow confirmed, paid, locked or allocated orders', () => {
  for (const patch of [{ fulfillment_status: 'confirmed' }, { payment_status: 'paid' }, { locked: true }, { items: [{ ...order.items[0], allocations: [{ id: 5 }] }] }]) {
    expect(canEditDraft({ ...order, ...patch } as SalesOrder)).toBe(false);
  }
});


it('uses loose stock directly without inventing a box from catalog packaging', () => {
  const product = catalogProduct({ id: 1, name: 'D 4', brand: 'Partagás', brand_cn: '帕特加斯',
    box_options: [], packaging_sizes: [25], available_sticks: 3 } as unknown as SearchCigarResult);
  expect(product).toMatchObject({ saleUnit: 'stick', boxSize: '', packagingOptions: [{ saleUnit: 'stick', boxSize: '' }] });
});

const row: DraftProduct = { cigarId: 1, name: '商品', saleUnit: 'stick', quantity: '1',
  boxSize: '', fulfillmentType: 'in_stock', unitPrice: '5000000000' };

it('限制单行、累计、含运费的总额和盒装支数，接受刚好达到上限的草稿', () => {
  expect(draftGoodsCents([{ ...row, quantity: '2' }])).toBeNull();
  expect(() => draftItemsPayload(order, [row, row])).toThrow('范围');
  expect(() => draftItemsPayload(order, [{ ...row, unitPrice: '9999999997' }])).toThrow('范围');
  expect(() => draftItemsPayload(order, [{ ...row, saleUnit: 'box', quantity: '100000000', boxSize: '25', unitPrice: '0' }])).toThrow('数量');
  const payload = draftItemsPayload(order, [{ ...row, unitPrice: '9999999996.99' }]);
  expect(payload.items[0].unit_price).toBe('9999999996.99');
});

it('编辑配件仍保留原采购来源，并按件修改已确认商品的数量', () => {
  const mixedOrder = { ...order, items: [
    ...order.items, { ...order.items[0], id: 7, cigar_id: null, accessory_id: 3, cigar_name: '保湿盒',
      sale_unit: 'piece', sale_quantity: 2, box_size: null, quantity: 2, unit_price: 220,
      unit_label: '个', thumb_url: '/media/humidor.webp' },
  ] };
  const rows = draftProducts(mixedOrder);
  expect(rows[1]).toMatchObject({ name: '保湿盒', unitLabel: '个', thumb_url: '/media/humidor.webp' });
  rows[1].quantity = '3';
  expect(draftItemsPayload(mixedOrder, rows).items[1]).toEqual({
    accessory_id: 3, sale_unit: 'piece', sale_quantity: 3, quantity: 3, unit_price: '220.00',
    fulfillment_type: 'preorder', source_purchase_order_id: 9,
  });
  expect(confirmedItems(mixedOrder, rows)[1]).toEqual({ id: 7, sale_quantity: 3 });
});
