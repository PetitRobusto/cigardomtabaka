// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import InventoryWorkbenchPage from './InventoryWorkbenchPage';

const mocks = vi.hoisted(() => ({ fetchInventory: vi.fn(), fetchAccessories: vi.fn(), setMeta: vi.fn() }));
vi.mock('../api', () => ({ ...mocks, fetchInventoryAudit: vi.fn(), reverseInventoryAdjustment: vi.fn() }));
vi.mock('../hooks/usePageMeta', () => ({ usePageMeta: () => ({ setMeta: mocks.setMeta }) }));
vi.mock('../features/accessories/catalog', async importOriginal => ({
  ...await importOriginal<typeof import('../features/accessories/catalog')>(),
  fetchAccessories: mocks.fetchAccessories,
}));
beforeEach(() => mocks.fetchAccessories.mockReset().mockResolvedValue([]));
afterEach(cleanup);

it('全数预购仍显示在库、零可售、待出库和完整账面成本', async () => {
  mocks.fetchInventory.mockResolvedValue({ cigars: [{ id: 1, name: '已预购商品', english_name: 'Reserved', brand: 'Test', brand_name: '测试', total_stock: 0, on_hand_quantity: 250, reserved_quantity: 250, preorder_waiting_quantity: 175, preorder_prepared_quantity: 75, total_cost: 10000, avg_cost: 40, latest_date: '2026-10-21' }], brands: ['Test'], brand_options: [], stats: { brand_count: 1, cigar_count: 1, total_qty: 0, total_cost: 10000 } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><InventoryWorkbenchPage /></MemoryRouter></QueryClientProvider>);
  expect(await screen.findByText('可售 0 支')).toBeTruthy();
  expect(screen.getAllByText('在库 250 支 · 已预留 250 支').length).toBeGreaterThan(0);
  expect(screen.getAllByText('已预购 250 支 · 待出库').length).toBeGreaterThan(0);
  expect(screen.getAllByText('¥ 10,000').length).toBeGreaterThan(0);
});

it('默认先显示雪茄再按类别显示配件，合计成本并支持俄文货号搜索和放大图片', async () => {
  mocks.fetchInventory.mockImplementation(async ({ q }: { q: string }) => ({
    cigars: q ? [] : [{ id: 1, name: '库存雪茄', english_name: 'Cigar', brand: 'Test', brand_name: '测试',
      total_stock: 10, on_hand_quantity: 10, reserved_quantity: 0, total_cost: 500, avg_cost: 50 }],
    brands: ['Test'], stats: { brand_count: 1, cigar_count: q ? 0 : 1, total_qty: 10, total_cost: 500 },
  }));
  mocks.fetchAccessories.mockResolvedValue([
    { id: 1, category: 'cutter', name: '库存雪茄剪', name_ru: 'Гильотина', sku: 'CUT-1', article: 'X-38', unit: '把',
      on_hand_quantity: 2, reserved_quantity: 2, total_stock: 0, total_cost: 123,
      thumb_url: '/media/cutter-thumb.webp', image_url: '/media/cutter.webp' },
  ]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><InventoryWorkbenchPage /></MemoryRouter></QueryClientProvider>);
  expect(await screen.findByText('¥ 623')).toBeTruthy();
  const [cigar] = screen.getAllByText('库存雪茄');
  const accessory = screen.getByText('库存雪茄剪');
  expect(cigar.compareDocumentPosition(accessory) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByRole('heading', { name: '雪茄剪' })).toBeTruthy();
  expect(screen.getByText('可售 0 把')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '放大查看库存雪茄剪' }));
  expect(screen.getByRole('dialog', { name: '库存雪茄剪' }).querySelector('img')?.getAttribute('src')).toBe('/media/cutter.webp');
  fireEvent.click(screen.getByRole('button', { name: '关闭图片' }));

  fireEvent.click(screen.getByRole('button', { name: '雪茄' }));
  expect(screen.queryByText('库存雪茄剪')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '配件' }));
  const search = screen.getByRole('textbox', { name: '搜索库存' });
  fireEvent.change(search, { target: { value: 'гильотина' } });
  expect(screen.getByText('库存雪茄剪')).toBeTruthy();
  fireEvent.change(search, { target: { value: 'x-38' } });
  expect(screen.getByText('库存雪茄剪')).toBeTruthy();
  fireEvent.change(search, { target: { value: 'missing' } });
  expect(screen.queryByText('库存雪茄剪')).toBeNull();
});
