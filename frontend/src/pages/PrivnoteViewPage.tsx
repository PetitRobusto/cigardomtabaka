import { AccessoryPhoto } from '../components/AccessoryPicker';
import type { QuoteDocument } from '../components/privnote/documentItems';
import { Fragment, useState, useEffect } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Flame,
  AlertTriangle,
  Cigarette,
  Package,
  MessageSquare,
} from "lucide-react";
import { fetchPrivnote, verifyPrivnotePassword } from "../api";
import { LoadingState } from "../components/shared/LoadingState";
import { usePageMeta } from "../hooks/usePageMeta";
import type {
  InventoryViewData,
  PaymentData,
  MessageData,
  QuoteData,
  QuoteViewMode,
  PrivnoteResponse,
} from "../types";

import { trackAccessAction } from "../api/privnoteAccess";
import StoreHeader from "../components/privnote/StoreHeader";
import QuoteViewToggle from "../components/privnote/QuoteViewToggle";
import QuoteBrandLogo from "../components/privnote/QuoteBrandLogo";
import QuoteStockBadge from "../components/privnote/QuoteStockBadge";
import SimpleQuoteTable from "../components/privnote/SimpleQuoteTable";
import PaymentView from "../components/privnote/PaymentView";
import { brandLogoUrl } from '../utils/brandAssets';
import { formatDisplayPrice, formatQuoteBoxPrice } from '../utils/formatDisplayPrice';

export default function PrivnoteViewPage() {
  const { token } = useParams<{ token: string }>();
  return <PrivnoteDocument key={token} token={token} />;
}

function PrivnoteDocument({ token }: { token?: string }) {
  const [password, setPassword] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [verifiedData, setVerifiedData] = useState<PrivnoteResponse | null>(
    null,
  );
  const [zoomedImage, setZoomedImage] = useState<string | null>(null);
  const { setMeta } = usePageMeta();

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["privnote", token],
    queryFn: () => fetchPrivnote(token!),
    enabled: !!token,
    retry: false,
  });

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setPasswordError("");
    try {
      const res = await verifyPrivnotePassword(token!, password);
      if (res.error) {
        setPasswordError(res.error);
      } else {
        setVerifiedData(res);
      }
    } catch {
      setPasswordError("验证失败");
    }
  };

  useEffect(() => {
    const displayData = verifiedData || data;
    if (displayData?.title) {
      setMeta({
        title: displayData.title,
        breadcrumbs: [{ label: "首页", to: "/" }, { label: displayData.title }],
      });
    }
  }, [data, verifiedData, setMeta]);

  if (isLoading) return <LoadingState text="加载中…" />;

  if (error || data?.error) {
    const reason = data?.reason || "expired";
    return (
      <div className="min-h-screen flex items-center justify-center bg-cream px-4">
        <div className="bg-white border border-border rounded-sm p-10 text-center w-full max-w-md">
          <div className="w-16 h-16 rounded-full bg-accent-light flex items-center justify-center mx-auto mb-6">
            <AlertTriangle className="w-8 h-8 text-accent" />
          </div>
          <h1 className="text-xl font-display font-semibold text-fg mb-3">
            {reason === "viewed"
              ? "内容已销毁"
              : reason === "closed"
                ? "收款单已关闭"
                : "链接已过期"}
          </h1>
          <p className="text-sm text-muted leading-relaxed">
            {reason === "viewed"
              ? "该内容已被查看并自动销毁。"
              : reason === "closed"
                ? "该订单已经完成收款或无法继续履约，此收款单已关闭。"
                : "该链接已超过有效期限。"}
          </p>
        </div>
      </div>
    );
  }

  const displayData = verifiedData || data;

  if (displayData?.requires_password && !verifiedData) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-cream px-4">
        <div className="bg-white border border-border rounded-sm p-10 text-center w-full max-w-md">
          <div className="flex items-center justify-center mx-auto mb-6 bg-accent-light">
            <img
              src={brandLogoUrl}
              alt="CigarDomTabaka"
              width="120"
              height="120"
              className="w-[120px] h-[120px] object-contain"
            />
          </div>
          <h1 className="text-xl font-display font-semibold text-fg mb-2">
            {displayData.title}
          </h1>
          <p className="text-sm text-muted mb-8">此内容受密码保护</p>
          <form onSubmit={handlePasswordSubmit} className="space-y-4">
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入密码"
              required
              className="w-full px-4 py-3 border border-border rounded-sm text-sm text-fg bg-white placeholder:text-border focus:outline-none focus:border-accent text-center tracking-widest"
            />
            {passwordError && (
              <div className="text-sm text-accent">{passwordError}</div>
            )}
            <button
              type="submit"
              className="w-full py-3 bg-accent text-white rounded-sm text-sm font-medium hover:bg-accent-hover transition-colors"
            >
              查看内容
            </button>
          </form>
          <p className="mt-5 text-xs text-muted">
            请向发送方获取查看密码，并在链接有效期内查看。
          </p>
        </div>
      </div>
    );
  }

  const noteData = displayData?.data;
  const mode = noteData?.mode;
  const formatDate = (iso?: string) => {
    if (!iso) return "";
    const d = new Date(iso);
    return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
  };

  return (
    <div className="min-h-screen bg-cream text-fg">
      {mode !== "payment" && mode !== "quote" && <div className="bg-white border-b border-border px-6 py-5 mb-6">
        <div className="max-w-5xl mx-auto flex items-center justify-between gap-4 flex-wrap">
          <div>
            <div className="flex items-center gap-2 mb-1">
              {mode === "inventory" && (
                <Package className="w-5 h-5 text-accent" />
              )}
              {mode === "message" && (
                <MessageSquare className="w-5 h-5 text-accent" />
              )}
              <h1 className="text-xl font-display font-semibold">
                {displayData?.title}
              </h1>
            </div>
            <div className="text-sm text-muted">
              来自 Moscow Cigar
              {displayData?.created_at
                ? ` · ${formatDate(displayData.created_at)}`
                : ""}
            </div>
          </div>
          <div className="flex items-center gap-3">
            {displayData?.burn_after_read && (
              <span className="inline-flex items-center gap-1 px-3 py-1.5 bg-accent text-white rounded-full text-xs font-medium">
                <Flame className="w-3 h-3" />
                阅后即焚
              </span>
            )}
          </div>
        </div>
      </div>}

      <div className={`${mode === "payment" ? "max-w-2xl pt-4" : "max-w-5xl"} mx-auto px-4 pb-10`}>
        {(mode === "payment" || mode === "inventory") && (
          <StoreHeader compact={mode === "payment"} />
        )}

        {/* INVENTORY VIEW */}
        {mode === "inventory" && noteData && (
          <InventoryView data={noteData as InventoryViewData} />
        )}

        {/* PAYMENT VIEW */}
        {mode === "payment" && noteData && (
          <PaymentView data={noteData as PaymentData} token={token!} onAccess={event => trackAccessAction(token!, displayData?.tracking_token, event)} onZoom={setZoomedImage} onSubmitted={() => { setVerifiedData(null); void refetch(); }} />
        )}

        {/* MESSAGE VIEW */}
        {mode === "message" && noteData && (
          <MessageView data={noteData as MessageData} onZoom={setZoomedImage} />
        )}

        {/* QUOTE VIEW */}
        {mode === "quote" && noteData && (
          <QuoteView
            data={noteData as QuoteData}
            title={displayData?.title || "批发报价单"}
            burnAfterRead={displayData?.burn_after_read}
            expiresAt={displayData?.expires_at}
            onZoom={setZoomedImage}
          />
        )}
      </div>

      {/* Image zoom overlay */}
      {zoomedImage && (
        <div
          className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4 cursor-pointer"
          onClick={() => setZoomedImage(null)}
        >
          <img
            src={zoomedImage}
            alt="图片预览"
            className="max-w-full max-h-[90vh] object-contain rounded-sm shadow-2xl"
          />
        </div>
      )}
    </div>
  );
}

function InventoryView({ data }: { data: InventoryViewData }) {
  if (data.empty) {
    return <div className="text-center py-12 text-muted">暂无库存数据</div>;
  }

  return (
    <div className="space-y-5">
      {data.brand_groups.map((group) => (
        <div
          key={group.brand}
          className="bg-white border border-border rounded-sm overflow-hidden"
        >
          <div className="px-5 py-4 border-b border-border flex items-center justify-between">
            <span className="text-xs text-muted uppercase tracking-wider font-medium">
              {group.name}
            </span>
            <span className="text-sm text-muted">{group.items.length} 款</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="bg-accent-light">
                  <th className="px-4 py-3 text-left text-xs text-muted uppercase tracking-wider font-medium">
                    雪茄
                  </th>
                  <th className="px-4 py-3 text-left text-xs text-muted uppercase tracking-wider font-medium">
                    型号
                  </th>
                  <th className="px-4 py-3 text-right text-xs text-muted uppercase tracking-wider font-medium">
                    盒装
                  </th>
                  <th className="px-4 py-3 text-right text-xs text-muted uppercase tracking-wider font-medium">
                    散支
                  </th>
                  <th className="px-4 py-3 text-right text-xs text-muted uppercase tracking-wider font-medium">
                    盒价
                  </th>
                  <th className="px-4 py-3 text-right text-xs text-muted uppercase tracking-wider font-medium">
                    支价
                  </th>
                </tr>
              </thead>
              <tbody>
                {group.items.map((item) => (
                  <tr
                    key={item.english_name}
                    className="border-b border-border hover:bg-accent-light/30"
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 rounded-sm bg-accent-light flex items-center justify-center shrink-0 overflow-hidden">
                          {item.thumb_url ? (
                            <img
                              src={item.thumb_url}
                              alt={item.name}
                              className="w-full h-full object-contain p-0.5"
                            />
                          ) : (
                            <Cigarette className="w-4 h-4 text-border" />
                          )}
                        </div>
                        <span className="font-medium">{item.name}</span>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-muted">{item.vitola}</td>
                    <td className="px-4 py-3 text-right font-mono">
                      {item.full_boxes}
                    </td>
                    <td className="px-4 py-3 text-right font-mono">
                      {item.loose}
                    </td>
                    <td className="px-4 py-3 text-right font-mono">
                      {formatDisplayPrice(item.box_price)}
                    </td>
                    <td className="px-4 py-3 text-right font-mono">
                      {formatDisplayPrice(item.stick_price)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      <div className="text-center py-6 text-muted text-xs">
        共 {data.brand_groups.length} 个品牌 · {data.total_items} 款雪茄 ·
        数据更新于实时库存
      </div>
    </div>
  );
}

function QuoteView({
  data,
  title,
  burnAfterRead,
  expiresAt,
  onZoom,
}: {
  data: QuoteDocument;
  title: string;
  burnAfterRead?: boolean;
  expiresAt?: string;
  onZoom: (url: string) => void;
}) {
  const [view, setView] = useState<QuoteViewMode>(data.quote_view === "detailed" ? "detailed" : "simple");
  const accessories = data.accessories ?? [];
  const includesAccessories = accessories.length > 0;
  const expires = expiresAt && new Date(expiresAt).toLocaleString("zh-CN", {
    year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });

  return (
    <div className="space-y-3 pt-3">
      <div className="flex items-center justify-between gap-2">
        <StoreHeader inline />
        {burnAfterRead && (
          <span className="inline-flex items-center gap-1 rounded-full bg-accent px-2 py-1 text-xs text-white">
            <Flame className="h-3 w-3" />阅后即焚
          </span>
        )}
      </div>
      <section className="rounded-lg border border-border bg-white shadow-sm">
        <header className="border-b border-border px-3 py-3 sm:px-5">
          <div className="flex items-center justify-between gap-2">
            <h1 className="font-display text-lg font-semibold leading-tight [text-wrap:balance] sm:text-xl">{title}</h1>
            <QuoteViewToggle label="报价显示方式" value={view} onChange={setView} />
          </div>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-fg/75">
            {data.customer_name && <strong className="[overflow-wrap:anywhere]">客户：{data.customer_name}</strong>}
            <span>人民币 ¥</span>
            {data.shipping_included && data.total_items > 0
              ? <span>{includesAccessories ? '雪茄已含运费' : '已含运费'}{data.shipping_fee_per_stick ? `（每支 ¥${data.shipping_fee_per_stick}）` : ''}</span>
              : <span>运费另计</span>}
            {data.shipping_included && data.total_items > 0 && includesAccessories && <span>配件运费另计</span>}
            {expires && <span>有效期至 {expires}</span>}
          </div>
        </header>
        {data.total_items > 0 && view === "simple" && <SimpleQuoteTable data={data} />}
        {data.total_items === 0 && !includesAccessories &&
          <p className="p-5 text-center text-sm text-muted">暂无报价商品</p>}
      </section>
      {view === "detailed" && data.total_items > 0 && <DetailedQuote data={data} onZoom={onZoom} />}
      {!!includesAccessories && <section className="overflow-hidden rounded-lg border border-border bg-white shadow-sm">
        <h2 className="border-b border-border px-3 py-3 font-display text-base font-semibold sm:px-5">配件</h2>
        <ul className="divide-y divide-border">
          {accessories.map((item, index) => <li key={index} className="flex items-center gap-3 px-3 py-2 text-sm sm:px-5">
            <AccessoryPhoto item={item} />
            <span className="min-w-0 flex-1 break-words">{item.name}</span>
            <span className="shrink-0 font-mono">{formatDisplayPrice(item.wholesale_price)} / {item.unit_label}</span>
          </li>)}
        </ul>
      </section>}
      <div className="space-y-1 text-xs leading-5 text-fg/70">
        <p>{data.total_items > 0 && `共 ${data.total_items} 个规格 · `}{data.price_type === 'retail' ? '零售' : '批发'}价可能随市场调整，请以下单时价格为准。</p>
        {!data.shipping_included && <p>运费按订单金额和目的地另计，请联系确认。</p>}
        <p>可通过 Telegram、WhatsApp 或微信咨询下单。</p>
        <p>Москва, Молодёжная ул. 3 · <span className="inline-block">+7 929 638-48-78</span> · <span className="inline-block">微信 cigardomtabaka</span></p>
      </div>
    </div>
  );
}

function DetailedQuote({ data, onZoom }: { data: QuoteData; onZoom: (url: string) => void }) {
  return (
    <>
      {/* Quote Table — Desktop */}
      <div className="bg-white border border-border rounded-sm overflow-hidden hidden md:block">
        <div className="px-5 py-4 border-b border-border flex items-center justify-between">
          <span className="text-xs text-muted uppercase tracking-wider font-medium">
            全部产品报价
          </span>
          <span className="text-sm text-muted">单位：人民币 ¥</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="bg-accent-light">
                <th className="px-4 py-3 text-left text-xs text-muted uppercase tracking-wider font-medium w-[36%]">
                  款式
                </th>
                <th className="px-4 py-3 text-left text-xs text-muted uppercase tracking-wider font-medium w-[24%]">
                  中文名
                </th>
                <th className="px-4 py-3 text-center text-xs text-muted uppercase tracking-wider font-medium w-[10%]">
                  支数/盒
                </th>
                <th className="px-4 py-3 text-right text-xs text-muted uppercase tracking-wider font-medium w-[15%]">
                  {data.price_type === 'retail' ? '零售' : '批发'}价/盒
                </th>
                <th className="px-4 py-3 text-right text-xs text-muted uppercase tracking-wider font-medium w-[15%]">
                  折算单价/支
                </th>
              </tr>
            </thead>
            <tbody>
              {data.brand_groups.map((group) => (
                <Fragment key={group.brand}>
                  <tr className="bg-accent-light/60">
                    <td colSpan={5} className="px-4 py-2">
                      <div className="flex items-center gap-2">
                        <QuoteBrandLogo group={group} />
                        <span className="text-sm font-semibold text-fg">
                          {group.brand_cn || group.brand}
                        </span>
                      </div>
                    </td>
                  </tr>
                  {group.items.map((item) => (
                    <tr
                      key={`${item.cigar_id}-${item.box_size}`}
                      className="border-b border-border hover:bg-accent-light/30"
                    >
                      <td className="px-4 py-3">
                        <div className="space-y-2">
                          <div className="flex items-center gap-2">
                            <span className="font-medium">
                              {item.english_name}
                            </span>
                            <QuoteStockBadge item={item} />
                          </div>
                          <div className="text-xs text-muted font-display italic">
                            {item.vitola}
                          </div>
                          <div
                            className="rounded-sm bg-accent-light inline-block shrink-0 cursor-pointer hover:opacity-80 transition-opacity"
                            onClick={() =>
                              item.thumb_url && onZoom?.(item.thumb_url)
                            }
                          >
                            {item.thumb_url ? (
                              <img
                                src={item.thumb_url}
                                alt={item.name}
                                className="h-12 inline-block w-auto object-contain p-1"
                              />
                            ) : (
                              <div className="h-12 flex items-center px-3">
                                <Cigarette className="w-5 h-5 text-border" />
                              </div>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3">{item.name}</td>
                      <td className="px-4 py-3 text-center font-mono">
                        {item.box_size ?? "散支"}
                      </td>
                      <td className="px-4 py-3 text-right font-mono font-medium">
                        {formatQuoteBoxPrice(item)}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-gold">
                        {formatDisplayPrice(item.per_stick_price, { unavailable: '—' })}
                      </td>
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Quote Cards — Mobile */}
      <div className="md:hidden space-y-4">
        {data.brand_groups.map((group) => (
          <div
            key={group.brand}
            className="bg-white border border-border rounded-sm overflow-hidden"
          >
            <div className="px-4 py-3 bg-accent-light border-b border-border">
              <div className="flex items-center gap-2">
                <QuoteBrandLogo group={group} />
                <span className="font-semibold text-fg">
                  {group.brand_cn || group.brand}
                </span>
              </div>
              <div className="text-xs text-muted mt-0.5">{group.brand}</div>
            </div>
            <div>
              {group.items.map((item) => (
                <div
                  key={`${item.cigar_id}-${item.box_size}`}
                  className="border-b border-border last:border-0 py-3 px-4"
                >
                  <div className="flex justify-between items-start gap-2">
                    <span className="font-medium break-words max-w-[70%]">
                      {item.name}
                    </span>
                    <QuoteStockBadge item={item} />
                  </div>
                  <div className="text-xs text-muted mt-0.5">
                    {item.english_name} · {item.vitola}
                  </div>
                  <div className="flex justify-between items-baseline mt-2">
                    <span className="text-xs text-muted">
                      {item.box_size == null ? '散支' : String(item.box_size) + '支/盒'}
                    </span>
                    <div className="text-right">
                      <span className="text-lg font-mono text-accent">
                        {formatQuoteBoxPrice(item)}
                      </span>
                      <span className="text-xs text-gold ml-1.5">
                        {formatDisplayPrice(item.per_stick_price, { prefix: '~¥', suffix: '/支', unavailable: '' })}
                      </span>
                    </div>
                  </div>
                  {/* Cigar Image */}
                  <div
                    className="mt-2 rounded-sm bg-accent-light cursor-pointer hover:opacity-80 transition-opacity inline-block"
                    onClick={() => item.thumb_url && onZoom?.(item.thumb_url)}
                  >
                    {item.thumb_url ? (
                      <img
                        src={item.thumb_url}
                        alt={item.name}
                        className="!h-12 !inline-block w-auto object-contain p-1"
                      />
                    ) : (
                      <div className="h-20 flex items-center px-3">
                        <Cigarette className="w-6 h-6 text-border" />
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>

    </>
  );
}

function MessageView({
  data,
  onZoom,
}: {
  data: MessageData;
  onZoom: (url: string) => void;
}) {
  return (
    <div className="max-w-3xl mx-auto space-y-5">
      <div className="bg-white border border-border rounded-sm p-8 text-[15px] leading-relaxed whitespace-pre-wrap">
        {data.text}
      </div>

      {data.attachments.length > 0 && (
        <div className="bg-white border border-border rounded-sm p-5">
          <div className="text-xs text-muted uppercase tracking-wider font-medium mb-3">
            附件
          </div>
          <div className="space-y-2">
            {data.attachments.map((att, idx) => (
              <a
                key={idx}
                href={att.url}
                target="_blank"
                rel="noreferrer"
                className="block px-4 py-3 border border-border rounded-sm text-sm text-accent hover:bg-accent-light transition-colors"
              >
                {att.name}
              </a>
            ))}
          </div>
        </div>
      )}

      {Array.isArray(data.images) && data.images.length > 0 && (
        <div>
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs text-muted uppercase tracking-wider font-medium">
              附件图片
            </span>
            <span className="text-xs text-muted">{data.images.length} 张</span>
          </div>
          <div className="grid grid-cols-4 gap-3">
            {data.images.map((img, idx) => (
              <div
                key={idx}
                className="aspect-square rounded-sm overflow-hidden cursor-pointer border border-border bg-accent-light hover:opacity-80 transition-opacity"
                onClick={() => onZoom(img.url)}
              >
                <img
                  src={img.url}
                  alt={img.name}
                  className="w-full h-full object-cover"
                />
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="text-center py-6 text-muted text-xs border-t border-border">
        请向发送方获取查看密码，并在链接有效期内查看。
      </div>
    </div>
  );
}
