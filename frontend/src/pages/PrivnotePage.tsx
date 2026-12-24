import { useState, useEffect, useRef, useCallback, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Search,
  Plus,
  X,
  Upload,
  ImageIcon,
  ClipboardList,
  Wallet,
  Send,
  Package,
} from "lucide-react";
import {
  fetchPaymentMethods,
  createPrivnote,
  fetchQuoteProducts,
  fetchEligiblePaymentOrders,
  uploadPrivnoteImage,
} from "../api";
import { useAuthStore } from "../store/authStore";
import { usePageMeta } from "../hooks/usePageMeta";
import type { PaymentMethod, QuoteProduct, QuoteViewMode, PaymentOrder } from "../types";
import QuoteAccessoryOptions, { type AccessoryQuoteMode } from "../components/privnote/QuoteAccessoryOptions";
import { documentUnit } from "../components/privnote/documentItems";
import { accessoriesKey, fetchAccessories } from "../features/accessories/catalog";
import QuoteViewToggle from "../components/privnote/QuoteViewToggle";
import {
  canSubmitPayment,
  eligiblePaymentOrders,
  paymentOrderSummary,
} from "./privnotePayment";
import { BoxPrices } from "../features/pricing/StaffPrices";
import { selectedIdsOnCustomEntry, type QuoteMode } from "./privnoteQuote";
import AccessRecords from "../components/privnote/AccessRecords";
import PrivnoteResult from "../components/privnote/PrivnoteResult";
import PaymentMethodManager from "../components/privnote/PaymentMethodManager";
import { formatDisplayPrice } from "../utils/formatDisplayPrice";

const DURATIONS = [
  { value: "1", label: "1 小时" },
  { value: "6", label: "6 小时" },
  { value: "24", label: "24 小时" },
  { value: "72", label: "3 天" },
  { value: "168", label: "7 天" },
  { value: "720", label: "30 天" },
];

const TABS = [
  { key: "inventory" as const, label: "库存展示", icon: Package },
  { key: "quote" as const, label: "报价单", icon: ClipboardList },
  { key: "payment" as const, label: "收款单", icon: Wallet },
  { key: "message" as const, label: "消息", icon: Send },
];

type TabKey = (typeof TABS)[number]["key"];
/* ─── Image Upload Hook ─── */
function useImageUpload() {
  const [images, setImages] = useState<{ url: string; name: string }[]>([]);
  const [uploading, setUploading] = useState(false);

  const onFileSelect = useCallback(async (files: FileList | null) => {
    if (!files) return;
    setUploading(true);
    const newImages: { url: string; name: string }[] = [];
    for (const file of Array.from(files)) {
      try {
        const res = await uploadPrivnoteImage(file);
        if (res.url)
          newImages.push({ url: res.url, name: res.name || file.name });
      } catch {
        // ignore upload errors
      }
    }
    setImages((prev) => [...prev, ...newImages]);
    setUploading(false);
  }, []);

  const onRemove = useCallback((idx: number) => {
    setImages((prev) => prev.filter((_, i) => i !== idx));
  }, []);

  return { images, setImages, uploading, onFileSelect, onRemove };
}

/* ─── File Upload Component ─── */
function FileUploadArea({
  images,
  uploading,
  onFileSelect,
  onRemove,
}: {
  images: { url: string; name: string }[];
  uploading: boolean;
  onFileSelect: (files: FileList | null) => void;
  onRemove: (idx: number) => void;
}) {
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      onFileSelect(e.target.files);
      if (fileInputRef.current) fileInputRef.current.value = "";
    },
    [onFileSelect],
  );

  return (
    <div>
      <div
        onClick={handleClick}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          onFileSelect(e.dataTransfer.files);
        }}
        className={`border-2 border-dashed rounded-sm p-8 text-center cursor-pointer transition-colors ${
          dragOver
            ? "border-accent bg-accent-light/50"
            : "border-border hover:border-accent"
        }`}
      >
        <div className="text-sm text-muted mb-2 flex items-center justify-center gap-2">
          <Upload className="w-4 h-4" />
          {uploading ? "上传中…" : "点击或拖拽上传图片"}
        </div>
        <div className="text-xs text-border">支持 jpg / png / gif / webp</div>
        <input
          ref={fileInputRef}
          type="file"
          accept="image/*"
          multiple
          className="hidden"
          onChange={handleChange}
        />
      </div>
      {images.length > 0 && (
        <div className="flex gap-2 flex-wrap mt-3">
          {images.map((img, idx) => (
            <div
              key={idx}
              className="relative group inline-flex items-center gap-1.5 px-3 py-1.5 bg-accent-light rounded-full text-xs"
            >
              <ImageIcon className="w-3 h-3 text-muted" />
              <span className="max-w-[120px] truncate">{img.name}</span>
              <button
                type="button"
                onClick={() => onRemove(idx)}
                className="w-4 h-4 rounded-full bg-border/50 hover:bg-accent hover:text-white flex items-center justify-center transition-colors"
              >
                <X className="w-3 h-3" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function PrivnotePage() {
  const { user } = useAuthStore();
  const { setMeta } = usePageMeta();
  const [activeTab, setActiveTab] = useState<TabKey>("quote");
  const [pageMode, setPageMode] = useState<"create" | "methods" | "records">("create");

  const [recordToken, setRecordToken] = useState("");
  useEffect(() => {
    const title = pageMode === "records" ? "访问记录" : pageMode === "methods" ? "收款方式" : "创建链接";
    setMeta({ title, breadcrumbs: [{ label: "首页", to: "/" }, { label: title }] });
  }, [setMeta, pageMode]);

  // Common config
  const [duration, setDuration] = useState("24");
  const [password, setPassword] = useState("");
  const [burn, setBurn] = useState(true);
  const [maxViews, setMaxViews] = useState("0");

  // Result
  const [result, setResult] = useState<{ url: string; token: string } | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Payment tab state
  const [selectedPaymentOrderId, setSelectedPaymentOrderId] = useState("");
  const [paymentMethodId, setPaymentMethodId] = useState("");
  const [remark, setRemark] = useState("");
  const paymentImages = useImageUpload();

  const { data: paymentMethods } = useQuery({
    queryKey: ["payment-methods"],
    queryFn: fetchPaymentMethods,
    enabled: activeTab === "payment",
  });
  const { data: salesOrders = [], isLoading: ordersLoading } = useQuery({
    queryKey: ["privnote-payment-orders"],
    queryFn: fetchEligiblePaymentOrders,
    enabled: activeTab === "payment",
  });
  const eligibleOrders = eligiblePaymentOrders(salesOrders);
  const selectedPaymentOrder: PaymentOrder | null =
    eligibleOrders.find(
      (order) => String(order.id) === selectedPaymentOrderId,
    ) || null;

  // Message tab state
  const [messageText, setMessageText] = useState("");
  const [attachments, setAttachments] = useState<
    { name: string; url: string }[]
  >([]);
  const [attachName, setAttachName] = useState("");
  const [attachUrl, setAttachUrl] = useState("");
  const [showAttachments, setShowAttachments] = useState(false);
  const messageImages = useImageUpload();

  // Quote mode
  const [quoteMode, setQuoteMode] = useState<QuoteMode>("full");
  const [quoteView, setQuoteView] = useState<QuoteViewMode>("simple");
  const [shippingIncluded, setShippingIncluded] = useState(false);
  const [quoteSearchQ, setQuoteSearchQ] = useState("");
  const [selectedIds, setSelectedIds] = useState<number[] | null>([]);
  const [customPrices, setCustomPrices] = useState<Record<string, string>>({});
  const [quoteCustomerName, setQuoteCustomerName] = useState("");
  const [accessoryMode, setAccessoryMode] = useState<AccessoryQuoteMode>("off");
  const [selectedAccessoryIds, setSelectedAccessoryIds] = useState<number[]>([]);
  const accessoryQuery = useQuery({
    queryKey: accessoriesKey,
    queryFn: fetchAccessories,
    enabled: activeTab === "quote" && accessoryMode !== "off",
  });
  const quoteAccessories = (accessoryQuery.data ?? []).filter(item => item.is_active && (item.wholesale_price ?? 0) > 0);
  const eligibleAccessoryIds = quoteAccessories.filter(item => selectedAccessoryIds.includes(item.id)).map(item => item.id);
  const includedAccessoryCount = accessoryMode === "all" ? quoteAccessories.length
    : accessoryMode === "custom" ? eligibleAccessoryIds.length : 0;

  const { data: quoteProducts, isSuccess: quoteReady, isError: quoteFailed, refetch: retryQuote } = useQuery({
    queryKey: ["quote-products", quoteMode],
    staleTime: 0,
    queryFn: () => fetchQuoteProducts(quoteMode),
    enabled: activeTab === "quote",
  });

  // 定制模式默认选择全部可预售商品。
  const defaultSelectedIds = useMemo(
    () =>
      quoteProducts
        ? [
            ...new Set(
              quoteProducts
                .filter((p) => p.can_preorder)
                .map((p) => p.cigar_id),
            ),
          ]
        : [],
    [quoteProducts],
  );
  const visibleSelectedIds = selectedIds ?? defaultSelectedIds;
  const eligibleKeys = new Set((quoteProducts ?? [])
    .filter(p => quoteMode === 'full' || visibleSelectedIds.includes(p.cigar_id))
    .map(p => p.cigar_id + ':' + p.box_size));
  const priceOverrides = Object.entries(customPrices).filter(([key]) => eligibleKeys.has(key));
  const invalidOverride = priceOverrides.some(([, raw]) => !/^[1-9]\d{0,8}$/.test(raw));

  if (!user?.is_staff) {
    return (
      <div className="text-center py-20">
        <p className="text-muted">您没有权限访问此页面</p>
      </div>
    );
  }

  const addAttachment = () => {
    if (!attachName.trim() || !attachUrl.trim()) return;
    setAttachments((prev) => [
      ...prev,
      { name: attachName.trim(), url: attachUrl.trim() },
    ]);
    setAttachName("");
    setAttachUrl("");
  };

  const removeAttachment = (idx: number) => {
    setAttachments((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSubmit()) return;
    setError("");
    setLoading(true);
    const form = new FormData();

    form.append("note_type", activeTab);
    form.append("duration", duration);
    form.append("password", password);
    form.append("burn", burn ? "on" : "off");
    form.append("max_views", burn ? "1" : maxViews);

    if (activeTab === "payment") {
      form.append("sales_order_id", selectedPaymentOrderId);
      form.append("payment_method_id", paymentMethodId);
      form.append("remark", remark);
      form.append("images", JSON.stringify(paymentImages.images));
    } else if (activeTab === "message") {
      form.append("text", messageText);
      form.append("attachments", JSON.stringify(attachments));
      form.append("images", JSON.stringify(messageImages.images));
    } else if (activeTab === "quote") {
      form.append("quote_mode", quoteMode);
      form.append("quote_view", quoteView);
      form.append("selected_ids", JSON.stringify(visibleSelectedIds));
      if (accessoryMode !== "off") form.append("accessory_mode", accessoryMode);
      if (accessoryMode === "custom") form.append("accessory_ids", JSON.stringify(eligibleAccessoryIds));
      form.append("shipping_included", shippingIncluded ? "true" : "false");
      if (quoteCustomerName.trim()) {
        form.append("customer_name", quoteCustomerName.trim());
      }
      if (priceOverrides.length > 0) {
        form.append("custom_prices", JSON.stringify(Object.fromEntries(priceOverrides.map(([key, raw]) => [key, Number(raw)]))));
      }
    }

    try {
      const res = await createPrivnote(form);
      setResult(res);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "私密链接创建失败，请稍后重试",
      );
    } finally {
      setLoading(false);
    }
  };

  const resetAll = () => {
    setResult(null);
    setError("");
    setPassword("");
    setMaxViews("0");
    setSelectedPaymentOrderId("");
    setPaymentMethodId("");
    setMessageText("");
    setAttachments([]);
    setShowAttachments(false);
    setQuoteMode("full");
    setQuoteView("simple");
    setShippingIncluded(false);
    setQuoteSearchQ("");
    setSelectedIds([]);
    setCustomPrices({});
    setQuoteCustomerName("");
    setAccessoryMode("off");
    setSelectedAccessoryIds([]);
    paymentImages.setImages([]);
    messageImages.setImages([]);
    setRemark("");
    setActiveTab("quote");
  };

  const canSubmit = () => {
    if (activeTab === "inventory") return true;
    if (activeTab === "payment")
      return canSubmitPayment(selectedPaymentOrder, paymentMethodId);
    if (activeTab === "message")
      return (
        !!messageText.trim() ||
        attachments.length > 0 ||
        messageImages.images.length > 0
      );
    if (activeTab === "quote") {
      if (!quoteReady || invalidOverride) return false;
      if (accessoryMode !== "off" && !accessoryQuery.isSuccess) return false;
      if (accessoryMode === "custom" && includedAccessoryCount === 0) return false;
      return quoteMode === "full" || visibleSelectedIds.length > 0 || includedAccessoryCount > 0;
    }
    return false;
  };

  const actionHint = () => {
    if (activeTab === "inventory") return "将生成当前可售库存展示链接";
    if (activeTab === "quote") {
      if (!quoteReady) return quoteFailed ? '报价商品加载失败，请重试' : '正在读取报价商品…';
      if (invalidOverride) return "手填报价须为正整数，请检查已修改的单价";
      if (accessoryMode !== "off") {
        if (accessoryQuery.isError) return "配件加载失败，请重试";
        if (accessoryQuery.isPending) return "正在读取配件…";
        if (accessoryMode === "custom" && includedAccessoryCount === 0) return quoteAccessories.length > 0
          ? "请勾选要包含在报价单中的配件" : "暂无可报价配件";
      }
      const accessoryHint = includedAccessoryCount > 0 ? ` · ${includedAccessoryCount} 款配件` : "";
      if (quoteMode === "full") return `将生成包含全部 ${quoteProducts?.length ?? 0} 个规格的完整报价单${accessoryHint}`;
      return visibleSelectedIds.length > 0 || includedAccessoryCount > 0
        ? `已选 ${visibleSelectedIds.length} 项雪茄${accessoryHint}`
        : "请勾选要包含在报价单中的商品";
    }
    if (activeTab === "payment")
      return selectedPaymentOrder
        ? "已选择销售单，可创建收款单"
        : "选择待收款销售单和收款方式，创建付款链接";
    return "输入消息内容并上传附件";
  };

  return (
    <div
      data-guide="privnote-create"
      className="w-full max-w-[1520px] mx-auto pb-32"
    >
      {/* OpenDesign: 与销售/库存工作台同构的二级导航和页头 */}
      <div className="mb-5 inline-flex max-w-full items-center gap-1 rounded-lg border border-border bg-white p-1 shadow-sm">
        <button
          type="button"
          onClick={() => setPageMode("create")}
          className={`rounded-md px-4 py-2 text-xs font-semibold transition-colors ${pageMode === "create" ? "bg-accent text-white" : "text-muted hover:text-fg"}`}
        >
          创建链接
        </button>
        <button
          type="button"
          onClick={() => setPageMode("methods")}
          className={`rounded-md px-4 py-2 text-xs font-semibold transition-colors ${pageMode === "methods" ? "bg-accent text-white" : "text-muted hover:text-fg"}`}
        >
          收款方式
        </button>
        <button type="button" onClick={() => { setRecordToken(""); setPageMode("records"); }} className={`rounded-md px-4 py-2 text-xs font-semibold transition-colors ${pageMode === "records" ? "bg-accent text-white" : "text-muted hover:text-fg"}`}>访问记录</button>
      </div>
      <div className="mb-5">
        <p className="font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-accent">
          Privnote ·{" "}
          {pageMode === "records" ? "Access Records" : pageMode === "methods" ? "Payment Methods" : "Private Link"}
        </p>
        <h1 className="mt-1 font-display text-3xl font-semibold text-fg">
          {pageMode === "records" ? "访问记录" : pageMode === "methods" ? "收款方式管理" : "创建私密链接"}
        </h1>
        <p className="mt-1.5 max-w-3xl text-sm text-muted">
          {pageMode === "records" ? "访问明细保留 30 天，历史累计打开次数保留。回访由本站匿名 Cookie 估算。" : pageMode === "methods"
            ? "管理收款链接对客户展示的银行卡、微信和支付宝信息。"
            : "为客户生成一次性查看的库存清单、报价单、收款单或消息。"}
        </p>
      </div>

      {pageMode === "records" ? (
        <AccessRecords key={recordToken} initialToken={recordToken} />
      ) : pageMode === "methods" ? (
        <PaymentMethodManager />
      ) : result ? (
        <PrivnoteResult
          url={result.url}
          token={result.token}
          onCreateNew={resetAll}
          onViewRecords={() => { setRecordToken(result.token); setPageMode("records"); }}
        />
      ) : (
        <form onSubmit={handleCreate} className="space-y-5">
          {/* Note Config */}
          <div className="bg-white border border-border rounded-sm p-5 flex items-center gap-8 flex-wrap">
            <div className="w-full text-xs font-bold uppercase tracking-wider text-muted">
              链接设置
            </div>
            <div className="flex items-center gap-3">
              <span className="text-xs text-muted uppercase tracking-wider">
                有效期
              </span>
              <select
                data-guide="privnote-duration"
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
                className="px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent min-w-[120px]"
              >
                {DURATIONS.map((d) => (
                  <option key={d.value} value={d.value}>
                    {d.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-center gap-3">
              <span className="text-xs text-muted uppercase tracking-wider">
                密码
              </span>
              <input
                data-guide="privnote-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="可选，客户查看时输入"
                className="px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent min-w-[160px]"
              />
            </div>
            <div className="flex items-center gap-3">
              <span className="text-xs text-muted uppercase tracking-wider">
                最大查看次数
              </span>
              <select
                value={maxViews}
                onChange={(e) => setMaxViews(e.target.value)}
                disabled={burn}
                className="px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white disabled:bg-accent-light disabled:text-muted"
              >
                <option value="0">不限次数</option>
                <option value="1">1 次</option>
                <option value="3">3 次</option>
                <option value="5">5 次</option>
                <option value="10">10 次</option>
              </select>
            </div>
            <div className="flex items-center gap-3 ml-auto">
              <label className="flex items-center gap-3 cursor-pointer">
                <div className="relative">
                  <input
                    data-guide="privnote-burn"
                    type="checkbox"
                    className="sr-only"
                    checked={burn}
                    onChange={(e) => setBurn(e.target.checked)}
                  />
                  <span
                    className={`block w-10 h-[22px] rounded-full transition-colors ${burn ? "bg-accent" : "bg-border"}`}
                  >
                    <span
                      className={`absolute top-[2px] left-[2px] w-[18px] h-[18px] bg-white rounded-full shadow transition-transform ${burn ? "translate-x-[18px]" : "translate-x-0"}`}
                    />
                  </span>
                </div>
                <div>
                  <div className="text-sm font-medium text-fg">阅后即焚</div>
                  <div className="text-xs text-muted">首次查看后自动销毁</div>
                </div>
              </label>
            </div>
          </div>

          {/* Tabs */}
          <div className="flex border-b border-border overflow-x-auto">
            {TABS.map((tab) => {
              const Icon = tab.icon;
              return (
                <button
                  data-guide={tab.key === "quote" ? "privnote-type" : undefined}
                  key={tab.key}
                  type="button"
                  onClick={() => setActiveTab(tab.key)}
                  className={`px-6 py-3 text-sm font-medium whitespace-nowrap border-b-2 -mb-px transition-colors flex items-center gap-2 ${
                    activeTab === tab.key
                      ? "text-accent border-accent"
                      : "text-muted border-transparent hover:text-fg"
                  }`}
                >
                  <Icon className="w-4 h-4" />
                  {tab.label}
                </button>
              );
            })}
          </div>

          {/* Tab Content */}
          <div>
            {/* ── INVENTORY TAB ── */}
            {activeTab === "inventory" && (
              <div className="bg-white border border-border rounded-sm p-6">
                <h2 className="text-base font-semibold text-fg">库存展示</h2>
                <p className="mt-2 text-sm leading-relaxed text-muted">
                  生成当前库存快照，客户只能查看展示内容，不会创建订单、预留库存或改变库存数量。
                </p>
              </div>
            )}

            {/* ── QUOTE TAB ── */}
            {activeTab === "quote" && (
              <div className="space-y-4">
                <div className="bg-white border border-border rounded-sm overflow-hidden">
                  <div className="px-5 py-4 border-b border-border flex items-center justify-between gap-3 flex-wrap">
                    <span className="text-xs text-muted uppercase tracking-wider font-medium">
                      报价单模式
                    </span>
                    <div className="inline-flex bg-accent-light rounded-sm p-1 gap-1">
                      <button
                        data-guide="privnote-quote-mode-full"
                        type="button"
                        onClick={() => setQuoteMode("full")}
                        className={`px-4 py-2 text-xs font-medium rounded-sm transition-all ${
                          quoteMode === "full"
                            ? "bg-white text-fg shadow-sm"
                            : "text-muted hover:text-fg"
                        }`}
                      >
                        完整目录
                      </button>
                      <button
                        data-guide="privnote-quote-mode-custom"
                        type="button"
                        onClick={() => {
                          setSelectedIds((current) =>
                            selectedIdsOnCustomEntry(quoteMode, current),
                          );
                          setQuoteMode("custom");
                        }}
                        className={`px-4 py-2 text-xs font-medium rounded-sm transition-all ${
                          quoteMode === "custom"
                            ? "bg-white text-fg shadow-sm"
                            : "text-muted hover:text-fg"
                        }`}
                      >
                        定制选择
                      </button>
                    </div>
                  </div>
                  <div className="p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
                      <div>
                        <div className="text-sm font-medium text-fg">默认显示</div>
                        <div className="text-xs text-muted">客户打开后可随时切换简约和图文。</div>
                      </div>
                      <QuoteViewToggle label="默认显示" value={quoteView} onChange={setQuoteView} />
                    </div>
                    {/* Shipping toggle */}
                    <div className="flex items-center gap-3 pb-4 border-b border-border">
                      <label className="flex items-center gap-3 cursor-pointer">
                        <div className="relative">
                          <input
                            data-guide="privnote-shipping"
                            type="checkbox"
                            className="sr-only"
                            checked={shippingIncluded}
                            onChange={(e) =>
                              setShippingIncluded(e.target.checked)
                            }
                          />
                          <span
                            className={`block w-10 h-[22px] rounded-full transition-colors ${shippingIncluded ? "bg-accent" : "bg-border"}`}
                          >
                            <span
                              className={`absolute top-[2px] left-[2px] w-[18px] h-[18px] bg-white rounded-full shadow transition-transform ${shippingIncluded ? "translate-x-[18px]" : "translate-x-0"}`}
                            />
                          </span>
                        </div>
                        <div>
                          <div className="text-sm font-medium text-fg">
                            报价含运费
                          </div>
                          <div className="text-xs text-muted">
                            {shippingIncluded
                              ? "开启后客户每支加收 ¥20，独立于定价表试算运费"
                              : "关闭 — 运费另行计算"}
                          </div>
                        </div>
                      </label>
                    </div>

                    {/* Customer (optional) */}
                    <div className="pb-4 border-b border-border">
                      <label className="block text-xs text-muted uppercase tracking-wider mb-2">
                        客户名称（可选）
                      </label>
                      <input
                        data-guide="privnote-customer"
                        type="text"
                        value={quoteCustomerName}
                        onChange={(e) => setQuoteCustomerName(e.target.value)}
                        placeholder="输入客户名称，将显示在报价单头部"
                        className="w-full px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent"
                      />
                    </div>

                    {quoteFailed && <p role="alert" className="text-sm text-red-700">报价商品加载失败。
                      <button type="button" className="underline" onClick={() => retryQuote()}>重新加载</button></p>}
                    {quoteMode === "full" && (
                      <p className="text-sm text-fg leading-relaxed">
                        将生成包含全部{" "}
                        <strong className="text-accent">
                          {quoteProducts?.length ?? 0}
                        </strong>{" "}
                        款雪茄批发报价的完整目录链接。
                        <br />
                        <span className="text-muted">
                          客户打开后可查看所有品牌、款式、支数、批发价及折算单价。
                        </span>
                      </p>
                    )}

                    <div className="space-y-3">
                        <p className="text-xs text-muted">{quoteMode === 'custom' && '勾选型号将包含其全部启用盒规。'}默认跟随最新批发价。手填或选择零售后固定该盒规的价格，恢复批发后重新跟随。{burn && "需要客户反复查看时，请关闭阅后即焚。"}</p>
                        {invalidOverride && <p role="alert" className="text-xs text-red-700">手填报价须为 1 至 9 位正整数</p>}
                        <div className="relative">
                          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted" />
                          <input
                            data-guide="privnote-quote-search"
                            type="text"
                            value={quoteSearchQ}
                            onChange={(e) => setQuoteSearchQ(e.target.value)}
                            placeholder="搜索雪茄（品牌/品名/英文名）"
                            className="w-full pl-9 pr-4 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent"
                          />
                        </div>

                        {quoteProducts && quoteProducts.length > 0 && (
                          <div className="border border-border rounded-sm bg-white max-h-[480px] overflow-y-auto">
                            {(() => {
                              const filtered = (
                                quoteSearchQ.trim()
                                  ? quoteProducts.filter(
                                      (p) =>
                                        p.brand
                                          .toLowerCase()
                                          .includes(
                                            quoteSearchQ.toLowerCase(),
                                          ) ||
                                        p.name
                                          .toLowerCase()
                                          .includes(
                                            quoteSearchQ.toLowerCase(),
                                          ) ||
                                        p.english_name
                                          .toLowerCase()
                                          .includes(quoteSearchQ.toLowerCase()),
                                    )
                                  : quoteProducts
                              );
                              const byBrand: Record<string, QuoteProduct[]> =
                                {};
                              filtered.forEach((p) => {
                                if (!byBrand[p.brand]) byBrand[p.brand] = [];
                                byBrand[p.brand].push(p);
                              });
                              return Object.entries(byBrand).map(
                                ([brand, items]) => (
                                  <div
                                    key={brand}
                                    className="border-b border-border last:border-0"
                                  >
                                    <div className="px-3 py-2 bg-accent-light text-xs font-semibold text-fg sticky top-0 uppercase tracking-wider">
                                      {items[0]?.brand_cn || brand}
                                    </div>
                                    {items.map((p) => {
                                      const key = p.cigar_id + ':' + p.box_size;
                                      const price = customPrices[key] ?? String(p.wholesale_price);
                                      const change = (value: string) => setCustomPrices(prev => ({ ...prev, [key]: value }));
                                      const selected = quoteMode === 'full' || visibleSelectedIds.includes(p.cigar_id);
                                      const reset = () => setCustomPrices(prev => {
                                        const next = { ...prev };
                                        delete next[key];
                                        return next;
                                      });
                                      return <div key={key} className="flex items-start gap-3 border-b border-border px-3 py-3 last:border-0 hover:bg-cream">
                                        {quoteMode === 'custom' && <input data-guide="privnote-quote-product" type="checkbox"
                                          className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-accent"
                                          aria-label={'选择' + p.name} checked={selected}
                                          onChange={e => setSelectedIds(e.target.checked
                                            ? [...visibleSelectedIds, p.cigar_id]
                                            : visibleSelectedIds.filter(id => id !== p.cigar_id))} />}
                                        <div className="min-w-0 flex-1">
                                          <div className="flex items-center justify-between gap-2">
                                            <div className="min-w-0">
                                              <div className="text-sm font-medium">{p.name} · {p.box_size} 支/盒</div>
                                              <div className="truncate font-display text-xs italic text-muted">{p.english_name}</div>
                                            </div>
                                            <label className="shrink-0 text-right text-xs text-muted">¥
                                              <input inputMode="numeric" value={price} aria-label={p.name + ' ' + p.box_size + ' 支报价'}
                                                onChange={e => change(e.target.value)} disabled={!selected}
                                                className="ml-1 w-24 rounded-sm border border-border px-2 py-1 text-right font-mono text-sm text-fg focus:border-accent disabled:bg-cream" />
                                              {shippingIncluded && /^[1-9]\d{0,8}$/.test(price) &&
                                                <span className="mt-1 block">含运费 ¥{Number(price) + 20 * p.box_size}</span>}
                                            </label>
                                          </div>
                                          {selected && <BoxPrices id={p.cigar_id} size={p.box_size} price={price} change={change}
                                            fixed={customPrices[key] != null} reset={reset} surcharge={shippingIncluded ? p.box_size * 20 : 0} />}
                                        </div>
                                      </div>;
                                    })}
                                  </div>
                                ),
                              );
                            })()}
                          </div>
                        )}

                        {quoteMode === "custom" && <div className="flex items-center justify-between pt-3 border-t border-border">
                          <span className="text-sm text-muted">
                            已选 {visibleSelectedIds.length} 项
                          </span>
                          <div className="flex gap-3">
                            <button
                              type="button"
                              onClick={() => {
                                const preorderIds = [
                                  ...new Set(
                                    (quoteProducts || [])
                                      .map((p) => p.cigar_id),
                                  ),
                                ];
                                setSelectedIds(preorderIds);
                              }}
                              className="text-xs text-accent hover:underline"
                            >
                              全选
                            </button>
                            <button
                              type="button"
                              onClick={() => setSelectedIds([])}
                              className="text-xs text-accent hover:underline"
                            >
                              取消全选
                            </button>
                          </div>
                        </div>}
                      </div>
                  </div>
                </div>
                <QuoteAccessoryOptions
                  mode={accessoryMode}
                  setMode={setAccessoryMode}
                  items={quoteAccessories}
                  selectedIds={eligibleAccessoryIds}
                  setSelectedIds={setSelectedAccessoryIds}
                  loading={accessoryQuery.isPending}
                  failed={accessoryQuery.isError}
                  onRetry={() => void accessoryQuery.refetch()}
                />
              </div>
            )}

            {/* ── PAYMENT TAB ── */}
            {activeTab === "payment" && (
              <div className="space-y-4">
                <div className="bg-white border border-border rounded-sm overflow-hidden">
                  <div className="px-5 py-4 border-b border-border">
                    <span className="text-xs text-muted uppercase tracking-wider font-medium">
                      选择既有销售单
                    </span>
                  </div>
                  <div className="p-5 space-y-3">
                    <select
                      data-guide="privnote-payment-order"
                      value={selectedPaymentOrderId}
                      onChange={(e) =>
                        setSelectedPaymentOrderId(e.target.value)
                      }
                      disabled={ordersLoading}
                      className="w-full px-3 py-2.5 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent"
                    >
                      <option value="">
                        {ordersLoading ? "销售单加载中…" : "请选择待收款销售单"}
                      </option>
                      {eligibleOrders.map((order) => (
                        <option key={order.id} value={order.id}>
                          {order.order_number || `SO-${order.id}`} ·{" "}
                          {order.customer_name || "散客"} ·{" "}
                          {formatDisplayPrice(order.remaining_amount_cny ?? order.amount_due_cny, { unavailable: "—" })} ·{" "}
                          {order.display_status || order.status}
                        </option>
                      ))}
                    </select>
                    {!ordersLoading && eligibleOrders.length === 0 && (
                      <p className="text-xs text-muted">
                        暂无已确认/已出库且未收款的销售单。
                      </p>
                    )}
                  </div>
                </div>

                {selectedPaymentOrder && (
                  <div className="bg-white border border-border rounded-sm overflow-hidden">
                    <div className="px-5 py-4 border-b border-border">
                      <span className="text-xs text-muted uppercase tracking-wider font-medium">
                        订单摘要（只读）
                      </span>
                    </div>
                    <div className="p-5 space-y-3 text-sm">
                      {(() => {
                        const summary =
                          paymentOrderSummary(selectedPaymentOrder);
                        return (
                          <>
                            <div className="grid gap-2 sm:grid-cols-3">
                              <div>
                                <span className="text-xs text-muted">
                                  订单号
                                </span>
                                <p className="font-mono font-semibold">
                                  {summary.order_number}
                                </p>
                              </div>
                              <div>
                                <span className="text-xs text-muted">客户</span>
                                <p>{summary.customer_name}</p>
                              </div>
                              <div>
                                <span className="text-xs text-muted">
                                  剩余待收
                                </span>
                                <p className="font-mono font-semibold text-accent">
                                  {formatDisplayPrice(summary.remaining_amount_cny, { unavailable: "—" })}
                                </p>
                              </div>
                            </div>
                            <div className="rounded border border-border divide-y divide-border">
                              {summary.items.map((item, index) => (
                                <div
                                  key={index}
                                  className="flex items-center justify-between px-3 py-2 text-xs"
                                >
                                  <span>{item.name}</span>
                                  <span className="text-muted">
                                    {item.quantity}{" "}
                                    {documentUnit(item)} ·{" "}
                                    {formatDisplayPrice(item.unit_price, { unavailable: "—" })}
                                  </span>
                                </div>
                              ))}
                              {summary.items.length === 0 && (
                                <p className="px-3 py-3 text-xs text-muted">
                                  暂无商品明细
                                </p>
                              )}
                            </div>
                          </>
                        );
                      })()}
                    </div>
                  </div>
                )}

                <div className="bg-white border border-border rounded-sm overflow-hidden">
                  <div className="px-5 py-4 border-b border-border">
                    <span className="text-xs text-muted uppercase tracking-wider font-medium">
                      收款方式
                    </span>
                  </div>
                  <div className="p-5 space-y-4">
                    <select
                      data-guide="privnote-payment-method"
                      required
                      value={paymentMethodId}
                      onChange={(e) => setPaymentMethodId(e.target.value)}
                      className="w-full px-3 py-2.5 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent"
                    >
                      <option value="">请选择已绑定的 CNY 收款账户</option>
                      {paymentMethods?.map((pm: PaymentMethod) => (
                        <option key={pm.id} value={pm.id}>
                          {pm.label || "未命名收款方式"} ·{" "}
                          {pm.method_type === "bank_card"
                            ? "银行卡"
                            : pm.method_type === "wechat"
                              ? "微信"
                              : "支付宝"}
                          {pm.remark ? ` · ${pm.remark}` : ""}
                        </option>
                      ))}
                    </select>
                    <label className="block text-xs text-muted uppercase tracking-wider">
                      备注
                      <textarea
                        data-guide="privnote-payment-remark"
                        value={remark}
                        onChange={(e) => setRemark(e.target.value)}
                        rows={3}
                        placeholder="备注信息…"
                        className="mt-2 w-full px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent resize-none"
                      />
                    </label>
                    <div>
                      <label className="block text-xs text-muted uppercase tracking-wider mb-2">
                        备注图片
                      </label>
                      <FileUploadArea {...paymentImages} />
                    </div>
                  </div>
                </div>
              </div>
            )}
            {/* ── MESSAGE TAB ── */}
            {activeTab === "message" && (
              <div className="space-y-4">
                <div className="bg-white border border-border rounded-sm overflow-hidden">
                  <div className="px-5 py-4 border-b border-border">
                    <span className="text-xs text-muted uppercase tracking-wider font-medium">
                      消息内容
                    </span>
                  </div>
                  <div className="p-5">
                    <textarea
                      data-guide="privnote-message"
                      value={messageText}
                      onChange={(e) => setMessageText(e.target.value)}
                      rows={6}
                      placeholder="在此输入要发送的消息内容..."
                      className="w-full px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent resize-none leading-relaxed min-h-[120px]"
                    />
                  </div>
                </div>

                {/* Image upload — always visible */}
                <div className="bg-white border border-border rounded-sm overflow-hidden">
                  <div className="px-5 py-4 border-b border-border">
                    <span className="text-xs text-muted uppercase tracking-wider font-medium">
                      图片附件
                    </span>
                  </div>
                  <div className="p-5">
                    <FileUploadArea {...messageImages} />
                  </div>
                </div>

                {/* External link attachments — collapsible */}
                <div className="bg-white border border-border rounded-sm overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setShowAttachments((v) => !v)}
                    className="w-full px-5 py-4 flex items-center justify-between text-left hover:bg-accent-light/30 transition-colors"
                  >
                    <span className="text-xs text-muted uppercase tracking-wider font-medium">
                      外部链接附件
                    </span>
                    <span className="text-xs text-accent">
                      {showAttachments ? "收起" : "展开添加"}
                    </span>
                  </button>
                  {showAttachments && (
                    <div className="px-5 pb-5 space-y-4">
                      <p className="text-xs text-muted">
                        可添加外部资源链接（如网盘、文档、视频链接等），客户可在查看页直接打开
                      </p>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          value={attachName}
                          onChange={(e) => setAttachName(e.target.value)}
                          placeholder="附件名称"
                          className="flex-1 px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent"
                        />
                        <input
                          type="text"
                          value={attachUrl}
                          onChange={(e) => setAttachUrl(e.target.value)}
                          placeholder="URL"
                          className="flex-[2] px-3 py-2 border border-border rounded-sm text-sm text-fg bg-white focus:outline-none focus:border-accent"
                        />
                        <button
                          type="button"
                          onClick={addAttachment}
                          className="px-3 py-2 bg-accent text-white rounded-sm text-sm hover:bg-accent-hover transition-colors"
                        >
                          <Plus className="w-4 h-4" />
                        </button>
                      </div>
                      {attachments.length > 0 && (
                        <div className="space-y-1">
                          {attachments.map((att, idx) => (
                            <div
                              key={idx}
                              className="flex items-center justify-between bg-accent-light rounded-sm px-3 py-2"
                            >
                              <a
                                href={att.url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-sm text-accent hover:underline truncate"
                              >
                                {att.name}
                              </a>
                              <button
                                type="button"
                                onClick={() => removeAttachment(idx)}
                                className="p-1 text-muted hover:text-accent transition-colors"
                              >
                                <X className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Action Bar */}
          <div className="sticky bottom-0 bg-white border-t border-border px-6 py-4 flex items-center justify-between gap-4 z-50">
            <div className="min-w-0 text-sm text-muted">
              {error ? (
                <span className="text-red-700">{error}</span>
              ) : (
                actionHint()
              )}
            </div>
            <div className="flex gap-3">
              <button
                type="button"
                onClick={resetAll}
                className="px-5 py-2.5 border border-border rounded-sm text-sm font-medium text-fg hover:bg-accent-light transition-colors"
              >
                取消
              </button>
              <button
                data-guide="privnote-submit"
                type="submit"
                disabled={loading || !canSubmit()}
                className="px-5 py-2.5 bg-accent text-white rounded-sm text-sm font-medium hover:bg-accent-hover active:scale-[0.98] transition-all disabled:opacity-50"
              >
                {loading ? "生成中…" : "创建私密链接"}
              </button>
            </div>
          </div>
        </form>
      )}
    </div>
  );
}
