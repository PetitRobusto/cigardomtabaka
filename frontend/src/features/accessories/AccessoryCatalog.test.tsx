// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import AccessoryCatalog from './AccessoryCatalog';
import type { Accessory } from '../../components/AccessoryPicker';

const mocks = vi.hoisted(() => ({
  fetchAccessories: vi.fn(),
  fetchAccessory: vi.fn(),
  saveAccessory: vi.fn(),
}));
vi.mock('./catalog', async importOriginal => ({
  ...await importOriginal<typeof import('./catalog')>(),
  ...mocks,
}));
afterEach(cleanup);

it('在原页面展开档案、上传图片建档，再读成本毛利和库存流水', async () => {
  const product: Accessory = {
    id: 7, name: '雪茄剪', name_ru: 'Гильотина', article: 'CUT-12', sku: 'ACC-7',
    category: 'cutter', category_name: '雪茄剪', unit: '把', thumb_url: '/media/cutter.png', image_url: '/media/cutter.png',
    wholesale_price: 45.5, retail_price: null, reference_price_rub: null, is_active: true, can_preorder: false,
    on_hand_quantity: 2, reserved_quantity: 1, total_stock: 1, total_cost: 43.5, profit: 20, note: '',
  };
  mocks.fetchAccessories.mockResolvedValueOnce([]).mockResolvedValue([product]);
  mocks.saveAccessory.mockResolvedValue(product);
  mocks.fetchAccessory.mockResolvedValue({ item: product, movements: [
    { date: '2026-12-24T00:00:00+00:00', type: '入库', quantity: 2, batch_id: 6 },
  ] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><AccessoryCatalog /></QueryClientProvider>);
  expect(mocks.fetchAccessories).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '配件档案' }));
  await screen.findByText('暂无配件档案');
  fireEvent.click(screen.getByRole('button', { name: '新增配件' }));
  fireEvent.change(screen.getByLabelText('中文名'), { target: { value: product.name } });
  fireEvent.change(screen.getByLabelText('批发价（CNY）'), { target: { value: '45.50' } });
  fireEvent.click(screen.getByLabelText('启用商品'));
  const file = new File(['png'], 'cutter.png', { type: 'image/png' });
  const fileInput = screen.getByLabelText('商品图片') as HTMLInputElement;
  // The browser serializes the file input through FormData at submit time.
  const RealFormData = FormData;
  vi.stubGlobal('FormData', class extends RealFormData {
    constructor(form?: HTMLFormElement) {
      super(form);
      if (form === fileInput.form) this.set('image', file);
    }
  });
  try {
    fireEvent.click(screen.getByRole('button', { name: '保存配件' }));
    await waitFor(() => expect(mocks.saveAccessory).toHaveBeenCalledTimes(1));
    const [payload, id] = mocks.saveAccessory.mock.calls[0] as [FormData, number | undefined];
    expect(id).toBeUndefined();
    expect(payload.get('image')).toBe(file);
    expect(payload.get('wholesale_price')).toBe('45.50');
    expect(payload.get('is_active')).toBe('true');
    expect(payload.get('can_preorder')).toBe('false');
  } finally {
    vi.unstubAllGlobals();
  }
  fireEvent.click(await screen.findByRole('button', { name: '查看雪茄剪成本、毛利与流水' }));
  expect(await screen.findByText('¥43.50')).toBeTruthy();
  expect(screen.getByText('¥20.00')).toBeTruthy();
  expect(screen.getByText('入库 2 把')).toBeTruthy();
});
