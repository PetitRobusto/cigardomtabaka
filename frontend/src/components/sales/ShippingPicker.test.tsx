// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import { addCustomerAddress, changeShippingAddress, editCustomerAddress, fetchCustomerAddresses } from '../../api';
import type { CustomerAddress, SalesOrder } from '../../types';
import { OrderShipping, ShippingPicker } from './ShippingPicker';
import { useDraftCustomer } from './useShipping';
import CustomerAddressBook from './CustomerAddressBook';

vi.mock('../../api', async original => ({
  ...await original<typeof import('../../api')>(),
  fetchCustomerAddresses: vi.fn(), changeShippingAddress: vi.fn(), addCustomerAddress: vi.fn(), editCustomerAddress: vi.fn(),
}));
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); });

const fields = { recipient_name: '甲', phone: '+7 000', address: '示例街 1 号' };
const home = { ...fields, id: 1, is_default: true, updated_at: 'v1' };
const office = { ...home, id: 2, is_default: false, address: '示例街 2 号' };
const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
function Draft() {
  const { selectCustomer, shipping } = useDraftCustomer();
  return <>
    {[1, 2, null].map(id => <button key={id ?? 0} onClick={() => selectCustomer({ customerId: id, name: String(id) })}>客户{id ?? '散客'}</button>)}
    <button onClick={() => selectCustomer({ customerId: null, name: '另一位' })}>替换散客</button>
    <ShippingPicker key={shipping.customerId ?? 0} shipping={shipping} busy={false} />
    <output>{shipping.blocked ? '等待' : JSON.stringify(shipping.value) ?? '自动'}</output>
  </>;
}

function draft() {
  render(<QueryClientProvider client={client()}><Draft /></QueryClientProvider>);
  fireEvent.click(screen.getByText('客户1'));
}

it('选择默认地址、切换、单独修改及清空，勾选保存才影响地址簿', async () => {
  vi.mocked(fetchCustomerAddresses).mockResolvedValue([home, office]);
  draft();
  await screen.findByText(home.address);
  expect(screen.getByRole('status').textContent).toBe('{"address_id":1,"updated_at":"v1"}');
  fireEvent.click(screen.getByText('切换地址'));
  fireEvent.click(screen.getByText(office.address));
  expect(screen.getByRole('status').textContent).toBe('{"address_id":2,"updated_at":"v1"}');
  fireEvent.click(screen.getByText('修改'));
  fireEvent.change(screen.getByLabelText('详细地址'), { target: { value: '临时地点' } });
  const payload = () => JSON.parse(screen.getByRole('status').textContent!);
  expect(payload()).toEqual({ ...fields, address: '临时地点' });
  fireEvent.click(screen.getByLabelText('保存到客户地址簿'));
  fireEvent.click(screen.getByLabelText('同时设为默认地址'));
  expect(payload()).toMatchObject({ save_to_book: true, is_default: true });
  fireEvent.click(screen.getByText('清空'));
  expect(payload()).toBeNull();
  expect(addCustomerAddress).not.toHaveBeenCalled();
});

it('旧客户请求晚到不污染新客户，改散客时不沿用地址', async () => {
  let resolve!: (value: CustomerAddress[]) => void;
  vi.mocked(fetchCustomerAddresses).mockImplementationOnce(() => new Promise(done => { resolve = done; }))
    .mockResolvedValue([{ ...office, is_default: true }]);
  draft();
  expect(screen.getByRole('status').textContent).toBe('等待');
  fireEvent.click(screen.getByText('客户2'));
  await screen.findByText(office.address);
  await act(async () => resolve([home]));
  expect(screen.queryByText(home.address)).toBeNull();
  fireEvent.click(screen.getByText('客户散客'));
  expect(screen.queryByText(office.address)).toBeNull();
  fireEvent.click(screen.getByText('手动填写'));
  expect(screen.queryByLabelText('保存到客户地址簿')).toBeNull();
});

it('尚无默认时由后端建单时取默认，明确留空后传 null', async () => {
  vi.mocked(fetchCustomerAddresses).mockResolvedValue([]);
  draft();
  await screen.findByText('本单留空');
  expect(screen.getByRole('status').textContent).toBe('自动');
  fireEvent.click(screen.getByText('本单留空'));
  expect(screen.getByRole('status').textContent).toBe('null');
});

it.each([true, false])('替换散客姓名后需要核对手填地址，先填姓名为 %s', nameFirst => {
  render(<QueryClientProvider client={client()}><Draft /></QueryClientProvider>);
  if (nameFirst) fireEvent.click(screen.getByText('客户散客'));
  fireEvent.click(screen.getByText('手动填写'));
  fireEvent.change(screen.getByLabelText('详细地址'), { target: { value: '甲的住址' } });
  if (!nameFirst) {
    fireEvent.click(screen.getByText('客户散客'));
    expect(screen.getByRole('status').textContent).toBe('等待');
    fireEvent.click(screen.getByText('确认沿用'));
  }
  fireEvent.click(screen.getByText('替换散客'));
  expect(screen.getByRole('status').textContent).toBe('等待');
  fireEvent.click(screen.getByText('确认沿用'));
  expect(screen.getByRole('status').textContent).toContain('甲的住址');
});

it('加载失败不偷偷带入地址，可明确留空', async () => {
  vi.mocked(fetchCustomerAddresses).mockRejectedValue(new Error('offline'));
  draft();
  await screen.findByRole('alert');
  expect(screen.getByRole('status').textContent).toBe('等待');
  fireEvent.click(screen.getByText('清空'));
  expect(screen.getByRole('status').textContent).toBe('null');
});

it('编辑已确认订单沿用订单快照，使用打开时版本，清空后提交 null，已出库只读', async () => {
  const order = { id: 8, customer_id: 1, fulfillment_status: 'confirmed', price_revision: '9:0.00',
    can_edit_shipping_address: true, shipping_address: { ...fields, address: '历史地点' } } as SalesOrder;
  const saved = vi.fn();
  vi.mocked(fetchCustomerAddresses).mockResolvedValue([home]);
  vi.mocked(changeShippingAddress).mockResolvedValue({ ...order, shipping_address: null });
  const cache = client();
  const view = (current: SalesOrder) => <QueryClientProvider client={cache}><OrderShipping order={current} onSaved={saved} /></QueryClientProvider>;
  const screen = render(view(order));
  fireEvent.click(screen.getByText('修改地址'));
  const dialog = within(screen.getByRole('dialog'));
  await dialog.findByText('切换地址');
  expect((dialog.getByLabelText('详细地址') as HTMLTextAreaElement).value).toBe('历史地点');
  screen.rerender(view({ ...order, price_revision: '10:0.00' }));
  fireEvent.click(dialog.getByText('清空'));
  fireEvent.click(dialog.getByText('保存地址'));
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(changeShippingAddress).toHaveBeenCalledWith(8, null, '9:0.00', expect.any(String));
  screen.rerender(view({ ...order, can_edit_shipping_address: false }));
  expect(screen.queryByText('修改地址')).toBeNull();
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('isSecureContext', true);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  fireEvent.click(screen.getByText('复制地址'));
  await screen.findByText('已复制');
  expect(writeText).toHaveBeenCalledWith('甲\n+7 000\n历史地点');
});

it('在客户资料中新增首条默认地址并切换默认', async () => {
  vi.mocked(fetchCustomerAddresses).mockResolvedValueOnce([]).mockResolvedValue([home, office]);
  render(<QueryClientProvider client={client()}><CustomerAddressBook customerId={7} /></QueryClientProvider>);
  await screen.findByText('暂无收货地址');
  fireEvent.click(screen.getByText(/新增地址/));
  for (const [label, value] of [['收件人', fields.recipient_name], ['联系电话', fields.phone], ['详细地址', fields.address]]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByText('保存地址'));
  const makeDefault = await screen.findByRole<HTMLButtonElement>('button', { name: '设为默认' });
  await waitFor(() => expect(makeDefault.disabled).toBe(false));
  expect(screen.getByText(home.address)).toBeTruthy();
  expect(addCustomerAddress).toHaveBeenCalledWith(7, { ...fields, is_default: true });
  fireEvent.click(makeDefault);
  await waitFor(() => expect(editCustomerAddress).toHaveBeenCalledWith(7, office, { is_default: true }));
});
