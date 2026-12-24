// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PriceBookContext } from '../../features/pricing/references';
import { cleanup, fireEvent, render as renderView, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fetchAccessories } from '../../features/accessories/catalog';
import type { Accessory } from '../AccessoryPicker';
import { searchCigars } from '../../api';
import type { SearchCigarResult } from '../../types';
import SalesOrderForm from './SalesOrderForm';

vi.mock('../../api', async importOriginal => ({
  ...await importOriginal<typeof import('../../api')>(),
  searchCigars: vi.fn(),
}));

vi.mock('../../features/accessories/catalog', async importOriginal => ({
  ...await importOriginal<typeof import('../../features/accessories/catalog')>(),
  fetchAccessories: vi.fn(),
}));

const render = (view: React.ReactElement) => renderView(<QueryClientProvider client={new QueryClient()}>{view}</QueryClientProvider>);

const cigar: SearchCigarResult = {
  id: 281, name: '乌普曼 2 号', english_name: 'Upmann No.2', brand: 'H. Upmann',
  brand_cn: '乌普曼', release_type: '', release_type_cn: '', is_regular: true,
  vitola: '', length: null, ring_gauge: null, thumb_url: null, packaging_sizes: [25],
  stock_qty: 75, box_options: [{ box_size: 25, available_boxes: 3 }],
  available_sticks: 0, batches: [],
};

beforeEach(() => {
  vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: false }));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

async function selectCigar(result = cigar) {
  vi.mocked(searchCigars).mockResolvedValue([result]);
  fireEvent.focus(screen.getByPlaceholderText('输入品牌、中文名或英文名'));
  fireEvent.click(await screen.findByRole('button', { name: /Upmann No.2/ }));
}

it('整盒库存被选中后仍显示总可售和整盒数量，散支为零不代表缺货', async () => {
  const submit = vi.fn().mockResolvedValue(undefined);
  const { container } = render(<SalesOrderForm onSubmit={submit} />);
  await selectCigar();
  expect(screen.getByText('可售共 75 支')).toBeTruthy();
  expect(screen.getByText('整盒 25支×3盒 · 散支 0 支')).toBeTruthy();
  fireEvent.change(container.querySelector('[data-guide="sales-order-item-price"]')!, { target: { value: '6700' } });
  fireEvent.click(screen.getByRole('button', { name: '保存草稿' }));
  await waitFor(() => expect(submit).toHaveBeenCalledWith(expect.objectContaining({
    items: [{ cigar_id: 281, sale_unit: 'box', quantity: 25, sale_quantity: 1, box_size: 25, unit_price: '6700' }],
  })));
});

it('多盒规和散支分别保留库存，切换盒规不混用盒数', async () => {
  render(<SalesOrderForm onSubmit={vi.fn()} />);
  await selectCigar({ ...cigar, stock_qty: 88, available_sticks: 8,
    box_options: [{ box_size: 10, available_boxes: 3 }, { box_size: 25, available_boxes: 2 }] });
  expect(screen.getByText('可售共 88 支')).toBeTruthy();
  expect(screen.getByText('整盒 10支×3盒、25支×2盒 · 散支 8 支')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('选择包装支数'), { target: { value: '25' } });
  expect((screen.getByLabelText('选择包装支数') as HTMLSelectElement).value).toBe('25');
  expect(screen.getByText('整盒 10支×3盒、25支×2盒 · 散支 8 支')).toBeTruthy();
});

it('只有散支时显示真实散支库存，不虚构整盒', async () => {
  render(<SalesOrderForm onSubmit={vi.fn()} />);
  await selectCigar({ ...cigar, stock_qty: 8, available_sticks: 8, box_options: [] });
  expect(screen.getByText('可售共 8 支')).toBeTruthy();
  expect(screen.getByText('散支 8 支')).toBeTruthy();
  expect(screen.queryByLabelText('选择包装支数')).toBeNull();
  expect((screen.getByLabelText('销售单位') as HTMLSelectElement).value).toBe('stick');
});

it('新增整盒用对应批发价，可切零售或手改，换盒规重取，散支留空', async () => {
  const book = { 281: {
    10: { wholesale: 1800, retail: 2300, cost: 1400, transit: false },
    25: { wholesale: 4000, retail: null, cost: null, transit: false },
  } };
  const { container } = render(<PriceBookContext.Provider value={book}><SalesOrderForm onSubmit={vi.fn()} /></PriceBookContext.Provider>);
  await selectCigar({ ...cigar, box_options: [{ box_size: 10, available_boxes: 1 }, { box_size: 25, available_boxes: 2 }] });
  const price = container.querySelector<HTMLInputElement>('[data-guide="sales-order-item-price"]')!;
  expect(price.value).toBe('1800');
  fireEvent.click(screen.getByRole('button', { name: '零售 ¥2300' }));
  expect(price.value).toBe('2300');
  fireEvent.change(price, { target: { value: '2000' } });
  expect(screen.getByText('30.00%')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('选择包装支数'), { target: { value: '25' } });
  expect(price.value).toBe('4000');
  fireEvent.change(screen.getByLabelText('销售单位'), { target: { value: 'stick' } });
  expect(price.value).toBe('');
  expect(screen.queryByText('批发 ¥4000')).toBeNull();
});

it('同单保存同 ID 的雪茄和配件，配件按件计价且可切零售', async () => {
  vi.mocked(fetchAccessories).mockResolvedValue([{
    id: cigar.id, name: '雪茄剪', article: 'CUT-01', is_active: true, total_stock: 3, unit: '把',
    wholesale_price: 80, retail_price: 100, thumb_url: '/media/cutter.webp',
  } as Accessory]);
  const submit = vi.fn().mockResolvedValue(undefined);
  const { container } = render(<SalesOrderForm onSubmit={submit} />);
  await selectCigar();
  fireEvent.change(container.querySelector('[data-guide="sales-order-item-price"]')!, { target: { value: '6700' } });
  fireEvent.click(screen.getByRole('button', { name: '添加配件' }));
  fireEvent.click(await screen.findByRole('button', { name: /雪茄剪.*CUT-01/ }));
  expect(screen.getByRole('img', { name: '雪茄剪' }).getAttribute('src')).toBe('/media/cutter.webp');
  expect((screen.getByLabelText('雪茄剪 单价') as HTMLInputElement).value).toBe('80');
  fireEvent.click(screen.getByRole('button', { name: '零售 ¥100' }));
  fireEvent.change(screen.getByLabelText('雪茄剪 数量'), { target: { value: '2' } });

  fireEvent.click(screen.getByRole('button', { name: '保存草稿' }));

  await waitFor(() => expect(submit).toHaveBeenCalledWith(expect.objectContaining({
    items: [
      { cigar_id: cigar.id, sale_unit: 'box', quantity: 25, sale_quantity: 1, box_size: 25, unit_price: '6700' },
      { accessory_id: cigar.id, sale_unit: 'piece', quantity: 2, sale_quantity: 2, unit_price: '100', fulfillment_type: 'in_stock' },
    ],
  })));
});
