// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PriceBookContext } from "../features/pricing/references";
import PrivnotePage from "./PrivnotePage";

const mocks = vi.hoisted(() => ({
  createPrivnote: vi.fn(),
  fetchPaymentMethods: vi.fn(),
  fetchQuoteProducts: vi.fn(),
  fetchAccessories: vi.fn(),
  fetchEligiblePaymentOrders: vi.fn(),
  uploadPrivnoteImage: vi.fn(),
  createPrivnoteQrImage: vi.fn(),
  setMeta: vi.fn(),
}));

vi.mock("../features/accessories/catalog", async importOriginal => ({
  ...await importOriginal<typeof import("../features/accessories/catalog")>(),
  fetchAccessories: mocks.fetchAccessories,
}));
vi.mock("../api", () => ({
  createPrivnote: mocks.createPrivnote,
  fetchPaymentMethods: mocks.fetchPaymentMethods,
  fetchQuoteProducts: mocks.fetchQuoteProducts,
  fetchEligiblePaymentOrders: mocks.fetchEligiblePaymentOrders,
  uploadPrivnoteImage: mocks.uploadPrivnoteImage,
}));
vi.mock("../store/authStore", () => ({
  useAuthStore: () => ({ user: { is_staff: true } }),
}));
vi.mock("../hooks/usePageMeta", () => ({
  usePageMeta: () => ({ setMeta: mocks.setMeta }),
}));
vi.mock("../components/privnote/AccessRecords", () => ({ default: () => null }));
vi.mock("../components/privnote/PaymentMethodManager", () => ({ default: () => null }));
vi.mock("../lib/privnoteQr", () => ({
  createPrivnoteQrImage: mocks.createPrivnoteQrImage,
}));

const created = {
  url: "https://example.test/p/test-token",
  token: "test-token",
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <PriceBookContext.Provider value={{ 7: { 10: { wholesale: 300, retail: 400, cost: 250, transit: false } } }}>
        <PrivnotePage />
      </PriceBookContext.Provider>
    </QueryClientProvider>,
  );
}

function getByGuide(name: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-guide="${name}"]`);
  if (!element) throw new Error(`Missing element with data-guide="${name}"`);
  return element;
}

async function createAndExpectLink() {
  await waitFor(() => expect((screen.getByRole("button", { name: "创建私密链接" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "创建私密链接" }));
  expect(await screen.findByText(created.url)).toBeTruthy();
  await waitFor(() => expect(mocks.createPrivnote).toHaveBeenCalledTimes(1));
  const form = mocks.createPrivnote.mock.calls[0][0] as FormData;
  return form.get("note_type");
}

beforeEach(() => {
  mocks.createPrivnote.mockReset().mockResolvedValue(created);
  mocks.fetchPaymentMethods.mockReset().mockResolvedValue([
    { id: 4, method_type: "bank_card", label: "人民币账户" },
  ]);
  mocks.fetchEligiblePaymentOrders.mockReset().mockResolvedValue([
    {
      id: 12,
      order_number: "SO-12",
      status: "confirmed",
      display_status: "已确认",
      fulfillment_status: "confirmed",
      payment_status: "unpaid",
      customer_name: "测试客户",
      amount_due_cny: 500,
      remaining_amount_cny: 500,
      items: [],
    },
  ]);
  mocks.fetchQuoteProducts.mockReset().mockResolvedValue([]);
  mocks.fetchAccessories.mockReset().mockResolvedValue([]);
  mocks.uploadPrivnoteImage.mockReset();
  mocks.createPrivnoteQrImage.mockReset().mockResolvedValue("data:image/png;base64,qr");
});

afterEach(cleanup);

describe("Privnote link creation result", () => {
  it.each([
    ["库存展示", "inventory"],
    ["报价单", "quote"],
    ["消息", "message"],
  ])("creates a %s link once and shows its URL", async (label, noteType) => {
    renderPage();
    if (label !== "报价单") {
      fireEvent.click(screen.getByRole("button", { name: label }));
    }
    if (noteType === "message") {
      fireEvent.change(getByGuide("privnote-message"), {
        target: { value: "客户消息" },
      });
    }

    expect(await createAndExpectLink()).toBe(noteType);
    expect(mocks.createPrivnote.mock.calls[0][0].get('quote_view')).toBe(noteType === 'quote' ? 'simple' : null);
    expect(await screen.findByAltText("链接二维码")).toBeTruthy();
    expect(mocks.createPrivnote).toHaveBeenCalledTimes(1);
  });

  it("单独设置默认显示，创建下一张报价单时恢复简约", async () => {
    renderPage();
    expect(screen.getByRole('button', { name: '简约', pressed: true })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '图文' }));
    await createAndExpectLink();
    const form = mocks.createPrivnote.mock.calls[0][0] as FormData;
    expect(form.get('quote_mode')).toBe('full');
    expect(form.get('quote_view')).toBe('detailed');
    fireEvent.click(screen.getByRole('button', { name: '创建新的链接' }));
    expect(screen.getByRole('button', { name: '简约', pressed: true })).toBeTruthy();
  });

  it("creates a payment link from a valid existing order and payment method", async () => {
    renderPage();
    fireEvent.click(screen.getByRole("button", { name: "收款单" }));

    await waitFor(() => expect(getByGuide("privnote-payment-order")).toBeTruthy());
    const orderSelect = getByGuide("privnote-payment-order");
    await screen.findByRole("option", { name: /SO-12/ });
    await screen.findByRole("option", { name: /人民币账户/ });
    fireEvent.change(orderSelect, { target: { value: "12" } });
    fireEvent.change(getByGuide("privnote-payment-method"), {
      target: { value: "4" },
    });

    expect(await createAndExpectLink()).toBe("payment");
    expect(mocks.createPrivnote).toHaveBeenCalledTimes(1);
  });

  it("does not render a QR code when link creation fails", async () => {
    mocks.createPrivnote.mockRejectedValueOnce(new Error("创建失败"));
    renderPage();

    await waitFor(() => expect((screen.getByRole("button", { name: "创建私密链接" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "创建私密链接" }));

    expect(await screen.findByText("创建失败")).toBeTruthy();
    expect(screen.queryByAltText("链接二维码")).toBeNull();
    expect(mocks.createPrivnoteQrImage).not.toHaveBeenCalled();
    expect(mocks.createPrivnote).toHaveBeenCalledTimes(1);
  });

  it("retries QR generation without creating a second link", async () => {
    mocks.createPrivnoteQrImage
      .mockRejectedValueOnce(new Error("二维码生成失败"))
      .mockResolvedValueOnce("data:image/png;base64,retried");
    renderPage();
    expect(await createAndExpectLink()).toBe("quote");

    expect(await screen.findByText("二维码生成失败，链接仍可使用。")).toBeTruthy();
    expect(screen.getByText(created.url)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重试二维码" }));

    expect(await screen.findByAltText("链接二维码")).toBeTruthy();
    expect(mocks.createPrivnoteQrImage).toHaveBeenCalledTimes(2);
    expect(mocks.createPrivnote).toHaveBeenCalledTimes(1);
  });
});

it.each(['full', 'custom'])('按盒规固定零售价，恢复默认后不提交覆盖值 %s', async mode => {
  const product = { cigar_id: 7, name: '雪茄', brand: 'Test', english_name: 'Test Cigar', can_preorder: true, wholesale_price: 300 };
  mocks.fetchQuoteProducts.mockResolvedValue([{ ...product, box_size: 10 }, { ...product, box_size: 25 }]);
  renderPage();
  if (mode === 'custom') fireEvent.click(getByGuide('privnote-quote-mode-custom'));
  const field = await screen.findByLabelText('雪茄 10 支报价') as HTMLInputElement;
  expect(field.value).toBe('300');
  fireEvent.click(screen.getByRole('button', { name: '零售 ¥400' }));
  expect(field.value).toBe('400');
  expect(screen.getByText('37.50%')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '已固定 · 恢复批发' }));
  expect(field.value).toBe('300');
  fireEvent.change(screen.getByLabelText('雪茄 25 支报价'), { target: { value: '750' } });
  fireEvent.click(screen.getByRole('button', { name: '图文' }));
  await createAndExpectLink();
  const form = mocks.createPrivnote.mock.calls[0][0] as FormData;
  expect(form.get('quote_mode')).toBe(mode);
  expect(form.get('quote_view')).toBe('detailed');
  expect(form.get('custom_prices')).toBe('{"7:25":750}');
  expect(form.has('cost')).toBe(false);
});

it('获取商品失败后不生成报价，重试成功后可以继续', async () => {
  mocks.fetchQuoteProducts.mockRejectedValueOnce(new Error('offline'));
  renderPage();
  const retry = await screen.findByRole('button', { name: '重新加载' });
  const submit = screen.getByRole('button', { name: '创建私密链接' }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  expect(mocks.createPrivnote).not.toHaveBeenCalled();
  fireEvent.click(retry);
  await createAndExpectLink();
});

it('切回完整目录时不提交仅在定制报价中出现的盒规改价', async () => {
  const product = { cigar_id: 7, name: '雪茄', brand: 'Test', can_preorder: true, wholesale_price: 300 };
  mocks.fetchQuoteProducts.mockImplementation(async mode => mode === 'custom'
    ? [{ ...product, box_size: 10 }, { ...product, box_size: 25, can_preorder: false }]
    : [{ ...product, box_size: 10 }]);
  renderPage();
  fireEvent.click(getByGuide('privnote-quote-mode-custom'));
  fireEvent.change(await screen.findByLabelText('雪茄 25 支报价'), { target: { value: '700' } });
  fireEvent.click(screen.getByText('完整目录'));
  await screen.findByLabelText('雪茄 10 支报价');
  expect(screen.queryByLabelText('雪茄 25 支报价')).toBeNull();
  await createAndExpectLink();
  expect(mocks.createPrivnote.mock.calls[0][0].has('custom_prices')).toBe(false);
});

it('配件报价默认关闭，按配件独立编号选择后写入报价请求', async () => {
  mocks.fetchAccessories.mockResolvedValue([
    { id: 7, name: '雪茄剪', name_ru: 'Гильотина', sku: 'CUT-7', article: '77', unit: '把', wholesale_price: 45.50, is_active: true },
    { id: 8, name: '已停用打火机', unit: '件', wholesale_price: 40, is_active: false },
  ]);
  renderPage();
  expect((screen.getByRole('radio', { name: '不展示' }) as HTMLInputElement).checked).toBe(true);
  expect(mocks.fetchAccessories).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('radio', { name: '选择配件' }));
  fireEvent.click(await screen.findByRole('checkbox', { name: /雪茄剪/ }));
  expect(screen.queryByText('已停用打火机')).toBeNull();
  await createAndExpectLink();
  const form = mocks.createPrivnote.mock.calls[0][0] as FormData;
  expect(form.get('accessory_mode')).toBe('custom');
  expect(form.get('accessory_ids')).toBe('[7]');
  expect(form.get('selected_ids')).toBe('[]');
});
