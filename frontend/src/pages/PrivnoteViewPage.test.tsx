// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { fetchPrivnote, submitPaymentEvidence, verifyPrivnotePassword } from '../api';
import type { QuoteData } from '../types';
import PrivnoteViewPage from './PrivnoteViewPage';

const { setMeta } = vi.hoisted(() => ({ setMeta: vi.fn() }));
vi.mock('../hooks/usePageMeta', () => ({ usePageMeta: () => ({ setMeta }) }));
vi.mock('../api', () => ({ fetchPrivnote: vi.fn(), verifyPrivnotePassword: vi.fn(), submitPaymentEvidence: vi.fn() }));
afterEach(cleanup);

const quote: QuoteData = {
  mode: 'quote', total_items: 2, customer_name: '报价客户',
  shipping_included: true, shipping_fee_per_stick: 20,
  brand_groups: [{
    brand: 'Brand', brand_cn: '品牌', logo_url: '/brand.png',
    items: [10, 25].map(box_size => ({
      cigar_id: 7, brand: 'Brand', brand_cn: '品牌', name: '品牌 小王子',
      english_name: 'Brand El Principe', vitola: 'Robusto', box_size,
      wholesale_price: box_size * 120, per_stick_price: 120,
      thumb_url: '/product.png', in_stock: box_size === 10, available_boxes: box_size === 10 ? 3 : 0, can_preorder: true,
    })),
  }],
};

function renderQuote() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/p/quote']}>
        <Routes><Route path="/p/:token" element={<PrivnoteViewPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

it('历史报价默认简约，阅后即焚链接同页切换不重复读取，切换前后保留盒规和价格', async () => {
  vi.mocked(fetchPrivnote).mockClear().mockResolvedValue({ title: '批发报价单', burn_after_read: true, data: quote });
  const view = renderQuote();
  await view.findByRole('button', { name: '简约', pressed: true });
  const table = within(view.getByRole('table'));
  expect(table.getAllByText(/现货/)).toHaveLength(1);
  expect(table.getByText('现货 3 盒')).toBeTruthy();
  expect(table.getAllByRole('img')).toHaveLength(1);
  expect(table.getByAltText('Brand').getAttribute('src')).toBe('/brand.png');
  expect(view.queryByAltText('品牌 小王子')).toBeNull();
  expect(table.queryByText('Brand El Principe')).toBeNull();
  expect(view.queryByText('Robusto')).toBeNull();
  expect(view.getByText(/报价客户/)).toBeTruthy();
  expect(view.getByText(/阅后即焚/)).toBeTruthy();
  for (const size of [10, 25]) {
    const row = within(table.getByText(String(size)).closest('tr')!);
    expect(row.getByText(/小王子/)).toBeTruthy();
    expect(row.getByText('¥' + (size * 120).toLocaleString())).toBeTruthy();
    expect(row.getByText('¥120')).toBeTruthy();
  }
  fireEvent.click(view.getByRole('button', { name: '图文' }));
  expect(view.getAllByText('现货 3 盒')).toHaveLength(2);
  expect(view.queryByText('现货 0 盒')).toBeNull();
  expect(view.getAllByText('¥' + (1200).toLocaleString()).length).toBeGreaterThan(0);
  fireEvent.click(view.getAllByAltText('品牌 小王子')[0]);
  fireEvent.click(view.getByAltText('图片预览'));
  fireEvent.click(view.getByRole('button', { name: '简约' }));
  expect(view.queryByAltText('品牌 小王子')).toBeNull();
  expect(fetchPrivnote).toHaveBeenCalledTimes(1);
});

it('品牌 Logo 缺失或加载失败时使用本地映射，图片都不可用时保留品牌名', async () => {
  const group = quote.brand_groups[0];
  vi.mocked(fetchPrivnote).mockResolvedValue({
    title: '批发报价单',
    data: { ...quote, brand_groups: [
      { ...group, brand: 'Partagás' },
      { ...group, brand: 'San Cristóbal', logo_url: null },
    ] },
  });
  const view = renderQuote();
  const table = within(await view.findByRole('table'));
  expect(table.getByAltText('San Cristóbal').getAttribute('src')).toBe('/media/brand_logos/san-crist%C3%B3bal-de-la-habana.jpg');
  expect(table.getByAltText('Partagás').getAttribute('src')).toBe('/brand.png');
  fireEvent.error(table.getByAltText('Partagás'));
  expect(table.getByAltText('Partagás').getAttribute('src')).toBe('/media/brand_logos/partag%C3%A1s.jpg');
  fireEvent.error(table.getByAltText('Partagás'));
  expect(table.queryByAltText('Partagás')).toBeNull();
  expect(table.getByText('Partagás')).toBeTruthy();
});

it('同品牌不同型号重名时用英文区分，未含运费时保留计算说明', async () => {
  const group = quote.brand_groups[0];
  const first = group.items[0];
  const second = { ...first, cigar_id: 8, english_name: 'Brand Prince', wholesale_price: 1500 };
  vi.mocked(fetchPrivnote).mockResolvedValue({
    title: '批发报价单',
    data: { ...quote, shipping_included: false, brand_groups: [{ ...group, logo_url: null, items: [first, second] }] },
  });
  const view = renderQuote();
  const table = within(await view.findByRole('table'));
  expect(table.queryByRole('img')).toBeNull();
  expect(table.getByText('Brand El Principe')).toBeTruthy();
  expect(table.getByText('Brand Prince')).toBeTruthy();
  expect(view.getByText(/运费按订单金额和目的地另计/)).toBeTruthy();
});

it('密码验证后按创建者设置打开图文，可直接切回简约', async () => {
  vi.mocked(fetchPrivnote).mockResolvedValue({ title: '报价', requires_password: true });
  vi.mocked(verifyPrivnotePassword).mockResolvedValue({ title: '报价', data: { ...quote, quote_view: 'detailed' } });
  const view = renderQuote();
  fireEvent.change(await view.findByPlaceholderText('输入密码'), { target: { value: 'abc' } });
  fireEvent.click(view.getByRole('button', { name: '查看内容' }));
  await view.findByRole('button', { name: '图文', pressed: true });
  expect(view.getAllByAltText('品牌 小王子').length).toBeGreaterThan(0);
  fireEvent.click(view.getByRole('button', { name: '简约' }));
  expect(view.queryByAltText('品牌 小王子')).toBeNull();
  expect(verifyPrivnotePassword).toHaveBeenCalledTimes(1);
});

it('现货清单的空价显示未报价，并保留同页库存、已有价格和零值', async () => {
  const product = { name: '商品 A', english_name: 'A', vitola: 'Robusto', box_size: 25, full_boxes: 3, loose: 2, total_sticks: 77, thumb_url: '' };
  vi.mocked(fetchPrivnote).mockResolvedValue({
    title: '现货清单',
    data: {
      mode: 'inventory', empty: false, total_items: 2, total_boxes: 6, total_loose: 4,
      brand_groups: [{ brand: 'Brand', name: '品牌', logo_url: null, items: [
        { ...product, box_price: null, stick_price: null },
        { ...product, name: '商品 B', english_name: 'B', box_price: 1500, stick_price: 0 },
      ] }],
    },
  });
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/p/inventory']}>
        <Routes><Route path="/p/:token" element={<PrivnoteViewPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const unpriced = within(await view.findByRole('row', { name: /商品 A/ }));
  expect(unpriced.getAllByText('未报价')).toHaveLength(2);
  expect(unpriced.getByRole('cell', { name: '3' })).toBeTruthy();
  const priced = within(view.getByRole('row', { name: /商品 B/ }));
  expect(priced.getByText(`¥${(1500).toLocaleString()}`)).toBeTruthy();
  expect(priced.getByText('¥0')).toBeTruthy();
});

it('切换收款链接清空上一订单的截图，不能把旧凭证提交到新订单', async () => {
  vi.mocked(fetchPrivnote).mockImplementation(async token => ({
    title: token,
    data: {
      mode: 'payment', items: [], total: 100, extra_fees: [], extra_total: 0,
      grand_total: 100, customer_name: token, payment_methods: [], remark: '',
      payment_flow: { status: 'active', review_note: '', submitted_at: null },
    },
  }));
  const screen = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/p/order-a']}>
        <Link to="/p/order-b">切换订单 B</Link>
        <Routes><Route path="/p/:token" element={<PrivnoteViewPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByText('order-a')).toBeTruthy());
  const file = new File(['image'], '订单A截图.png', { type: 'image/png' });
  fireEvent.change(screen.getByLabelText('付款凭证图片'), { target: { files: [file] } });
  expect(screen.getByRole('button', { name: '移除 订单A截图.png' })).toBeTruthy();
  fireEvent.click(screen.getByRole('link', { name: '切换订单 B' }));
  await waitFor(() => expect(screen.getByText('order-b')).toBeTruthy());
  expect(screen.queryByRole('button', { name: '移除 订单A截图.png' })).toBeNull();
  expect(screen.getByRole('button', { name: '提交凭证，等待核实' }).hasAttribute('disabled')).toBe(true);
  expect(submitPaymentEvidence).not.toHaveBeenCalled();
});

it('现货零售报价支持询价和散支，简约和图文均不显示批发价', async () => {
  const group = quote.brand_groups[0];
  const items = [10, 25, null].map(box_size => ({
    cigar_id: 8, name: '品牌 小王子', brand: 'Brand', brand_cn: '品牌',
    english_name: 'Brand Prince', box_size, box_price: box_size === 10 ? 1350 : null,
    per_stick_price: box_size === 10 ? 135 : null, thumb_url: null, vitola: 'Prince',
    in_stock: true, can_preorder: false, available_boxes: box_size ? 2 : 0,
    available_sticks: box_size ? 0 : 12,
  }));
  vi.mocked(fetchPrivnote).mockResolvedValue({
    title: '现货零售报价单', burn_after_read: false,
    data: { ...quote, price_type: 'retail', total_items: 3, brand_groups: [{ ...group, items }] },
  });
  const view = renderQuote();
  await view.findByText('现货 12 支');
  for (const name of ['简约', '图文']) {
    fireEvent.click(view.getByRole('button', { name }));
    expect(view.getAllByText('询价').length).toBeGreaterThan(0);
    expect(view.getAllByText('¥1,350').length).toBeGreaterThan(0);
    expect(view.getAllByText('散支').length).toBeGreaterThan(0);
    expect(view.queryByText(/批发/)).toBeNull();
  }
});

it('仅含配件的报价在两种视图中展示商品图、计量单位和批发价', async () => {
  const data = { ...quote, total_items: 0, brand_groups: [], accessories: [
    { name: '雪茄剪', unit_label: '把', wholesale_price: 70.50, thumb_url: '/cutter-thumb.webp', image_url: '/cutter.webp' },
    { name: '烟灰缸', unit_label: '个', wholesale_price: 90, thumb_url: null, image_url: null },
    { name: '配件套装', unit_label: '套', wholesale_price: 125, thumb_url: null, image_url: null },
  ] };
  vi.mocked(fetchPrivnote).mockResolvedValue({ title: '配件报价', data });
  const view = renderQuote();
  expect(await view.findByText('雪茄剪')).toBeTruthy();
  for (const price of ['¥70.5 / 把', '¥90 / 个', '¥125 / 套']) expect(view.getByText(price)).toBeTruthy();
  expect(view.queryByText('暂无报价商品')).toBeNull();
  fireEvent.click(view.getByRole('button', { name: '图文' }));
  expect(view.getByText('雪茄剪')).toBeTruthy();
  fireEvent.click(view.getByRole('button', { name: '放大查看雪茄剪' }));
  expect(within(view.getByRole('dialog', { name: '雪茄剪' })).getByRole('img').getAttribute('src')).toBe('/cutter.webp');
});
