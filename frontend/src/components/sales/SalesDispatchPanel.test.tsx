// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor, within } from '@testing-library/react';
import type { SalesOrder } from '../../types';
import { changeSalesCharge, dispatchSalesItems, payDispatchCost } from '../../api';
import SalesDispatchPanel from './SalesDispatchPanel';

vi.mock('../../api', () => ({ dispatchSalesItems: vi.fn().mockResolvedValue({}), changeSalesCharge: vi.fn().mockResolvedValue({}), payDispatchCost: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

function open(action = '出库', extra: Partial<SalesOrder> = {}) {
  const item = { sale_unit: 'box', sale_quantity: 3, box_size: 25, quantity: 75, unit_price: 200,
    cigar_name: '甲', cigar_brand_cn: '品牌一', specification: '130 mm · 50 环径 · 25 支/盒', id: 1, allocations: [{ status: 'fulfilled', quantity: 25 }] };
  const order = {
    id: 11, goods_amount_cny: 1200, price_revision: '24:0.00', customer_transport_fee_cny: 0, transport_payer: 'company',
    available_actions: ['ship'], fulfillment_status: 'confirmed', dispatches: [],
    items: [item, { ...item, id: 2, cigar_name: '乙', allocations: [] },
      { ...item, id: 3, cigar_name: '已发完', allocations: [{ status: 'fulfilled', quantity: 75 }] },
      { ...item, id: 4, cigar_name: '预售', dispatch_ready: false, allocations: [] }],
    ...extra,
  } as unknown as SalesOrder;
  const view = render(<SalesDispatchPanel order={order} accounts={[]} onChanged={vi.fn()} />);
  fireEvent.click(view.getByRole('button', { name: action }));
  return within(view.getByRole('dialog'));
}

it('全选、清空、重选单行都使用剩余整盒数，已发完和未到货不参与', async () => {
  const modal = open();
  const a = modal.getByLabelText('甲出库数量') as HTMLInputElement;
  const b = modal.getByLabelText('乙出库数量') as HTMLInputElement;
  expect([a.value, b.value]).toEqual(['2', '3']);
  expect(modal.queryByText('已发完')).toBeNull();
  expect((modal.getByRole('checkbox', { name: /预售/ }) as HTMLInputElement).disabled).toBe(true);
  fireEvent.change(a, { target: { value: '1' } });
  fireEvent.click(modal.getByText('全选'));
  expect(a.value).toBe('2');
  fireEvent.click(modal.getByText('清空'));
  const submit = modal.getByRole('button', { name: '确认出库' }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.click(modal.getByRole('checkbox', { name: /乙/ }));
  expect(b.value).toBe('3');
  fireEvent.change(b, { target: { value: '1.5' } });
  expect(submit.disabled).toBe(true);
  fireEvent.change(b, { target: { value: '4' } });
  expect(submit.disabled).toBe(true);
  fireEvent.change(b, { target: { value: '1' } });
  fireEvent.click(submit);
  await waitFor(() => expect(dispatchSalesItems).toHaveBeenCalledWith(11, {
    business_date: expect.any(String), expected_revision: '24:0.00', items: [{ id: 2, quantity: 1 }],
  }));
});

it('出库不提示支付或补录公司支出，客户收费仍可单独设置', async () => {
  const modal = open();
  expect(modal.getByText('品牌一 甲')).toBeTruthy();
  expect(modal.getAllByText('130 mm · 50 环径 · 25 支/盒').length).toBeGreaterThan(0);
  expect(modal.getByRole('button', { name: '公司承担' }).getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(modal.getByText('向客户收费'));
  const submit = modal.getByRole('button', { name: '确认出库' }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.change(modal.getByLabelText('向客户收取的整单人肉费（元）'), { target: { value: '90' } });
  expect(modal.getByText(/整单应收.*1,290/)).toBeTruthy();
  expect(modal.queryByText(/带货人|补录|付款账户|登记支出/)).toBeNull();
  fireEvent.click(modal.getByText('公司承担'));
  expect(modal.getByText(/整单应收.*1,200/)).toBeTruthy();
  fireEvent.click(modal.getByText('向客户收费'));
  fireEvent.click(submit);
  await waitFor(() => expect(dispatchSalesItems).toHaveBeenCalledWith(11, {
    business_date: expect.any(String), expected_revision: '24:0.00', charge: { payer: 'customer', fee: '90' },
    items: [{ id: 1, quantity: 2 }, { id: 2, quantity: 3 }],
  }));
});

it.each([
  ['draft', 8],
  ['confirmed', '24:0.00'],
] as const)('在 %s 订单单独保存整单收费，不出库也不付费', async (status, revision) => {
  const modal = open('修改客户人肉费', { fulfillment_status: status, draft_revision: 8 });
  const submit = modal.getByRole('button', { name: '保存客户人肉费' }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  expect(modal.queryByRole('checkbox')).toBeNull();
  fireEvent.click(modal.getByText('向客户收费'));
  fireEvent.change(modal.getByLabelText('向客户收取的整单人肉费（元）'), { target: { value: '120' } });
  expect(modal.getByText(/整单应收.*1,320/)).toBeTruthy();
  fireEvent.click(submit);
  await waitFor(() => expect(changeSalesCharge).toHaveBeenCalledWith(11, {
    business_date: expect.any(String), expected_revision: revision, charge: { payer: 'customer', fee: '120' },
  }));
  expect(dispatchSalesItems).not.toHaveBeenCalled();
  expect(payDispatchCost).not.toHaveBeenCalled();
});

it('仅主动选择单批登记时提示集中结算不要重复入账', () => {
  const modal = open('单独登记本批支出', {
    dispatches: [{ id: 21, lines: [], at: '2026-08-13T11:00:00Z', goods: '25', fee: '0' }] as unknown as SalesOrder['dispatches'],
  });
  expect(modal.getByText(/集中结算.*请勿重复登记/)).toBeTruthy();
  expect(modal.getByLabelText('付给带货人的金额（元）')).toBeTruthy();
  expect(modal.getByRole('combobox')).toBeTruthy();
  expect(payDispatchCost).not.toHaveBeenCalled();
});

it('配件按剩余件数出库，已出库件数从待出中扣除', async () => {
  const modal = open('出库', { items: [{
    id: 9, cigar_id: null, accessory_id: 3, name: '防风打火机', cigar_name: '防风打火机',
    sale_unit: 'piece', sale_quantity: 5, box_size: null, quantity: 5, unit_label: '个',
    unit_price: 180, thumb_url: '/media/lighter.webp', allocations: [{ status: 'fulfilled', quantity: 2 }],
  }] as SalesOrder['items'] });
  const quantity = modal.getByLabelText('防风打火机出库数量') as HTMLInputElement;
  expect(quantity.value).toBe('3');
  expect(modal.getByText('已出 2 · 剩余 3 个')).toBeTruthy();
  expect(modal.getByRole('img', { name: '防风打火机' }).getAttribute('src')).toBe('/media/lighter.webp');
  fireEvent.change(quantity, { target: { value: '2' } });
  fireEvent.click(modal.getByRole('button', { name: '确认出库' }));

  await waitFor(() => expect(dispatchSalesItems).toHaveBeenCalledWith(11, {
    business_date: expect.any(String), expected_revision: '24:0.00', items: [{ id: 9, quantity: 2 }],
  }));
});
