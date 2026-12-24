import { Link } from 'react-router-dom';
import type { MonthlyBusinessComparisonMetric, MonthlyBusinessReport, MonthlyReportPostingGroup } from '../../types';
import { formatCny, formatSignedCny } from '../sales/salesState';
import { formatCostCny, formatSalesUnits } from './monthlyReportFormat';

interface Props {
  report?: MonthlyBusinessReport;
  error?: string;
  month: string;
  onRetry?: () => void;
}

function signed(value?: string | number) {
  return formatSignedCny(Number(value) || 0);
}

function impact(value: number) {
  return value > 0 ? `+${signed(value)}` : signed(value);
}

function comparisonText(metric: MonthlyBusinessComparisonMetric): string {
  if (metric.status === 'new') return '较上月新增';
  if (metric.status === 'not_available' || metric.change_rate == null) return '上月无可比基数';
  const percent = Number(metric.change_rate) * 100;
  const delta = Number(metric.delta_cny);
  if (delta === 0) return '与上月持平';
  if (percent === 0) return delta > 0 ? '较上月小幅增长' : '较上月小幅下降';
  return `较上月 ${percent > 0 ? '+' : ''}${percent.toFixed(1)}%`;
}

function comparisonTone(metric: MonthlyBusinessComparisonMetric): string {
  if (metric.status !== 'available') return 'text-muted';
  return Number(metric.delta_cny) >= 0 ? 'text-success' : 'text-accent';
}

export default function MonthlyBusinessReportPanel({ report, error, month, onRetry }: Props) {
  if (error) {
    return (
      <section className="rounded-md border border-red-200 bg-white px-5 py-12 text-center shadow-sm" role="alert">
        <p className="text-sm text-red-700">{error}</p>
        {onRetry && <button type="button" onClick={onRetry} className="mt-4 rounded bg-accent px-4 py-2 text-sm font-semibold text-white">重新加载</button>}
      </section>
    );
  }
  if (!report) return <MonthlyReportSkeleton />;

  const { profit, dividends, posting_groups: groups } = report;
  const costs = [
    { label: '商品成本', value: Number(profit.product_cost_cny), color: 'bg-gold' },
    { label: '人肉履约成本', value: Number(profit.human_cost_cny), color: 'bg-[#90685D]' },
    { label: '经营费用', value: Number(profit.operating_expenses_cny), color: 'bg-[#506A60]' },
  ];
  const totalCost = costs.reduce((sum, row) => sum + row.value, 0);
  const showCostShares = totalCost > 0 && costs.every(row => row.value >= 0);
  const rankedGroups = [
    { key: 'brands', label: '品牌', rows: report.rankings.brands },
    { key: 'products', label: '商品', rows: report.rankings.products },
    { key: 'customers', label: '客户', rows: report.rankings.customers },
  ].map(group => ({
    ...group,
    rows: [...group.rows]
      .sort((left, right) => Number(right.sales_profit_cny) - Number(left.sales_profit_cny))
      .slice(0, 3),
  }));

  return (
    <section data-guide="accounting-profit" className="space-y-7">
      <div className="grid grid-cols-2 overflow-hidden rounded-md border border-border bg-white shadow-sm md:grid-cols-[1.2fr_1fr_1fr]">
        <HeadlineMetric label="经营净利润" value={signed(profit.net_operating_profit_cny)}
          comparison={report.comparison.metrics.net_operating_profit_cny} emphasized />
        <HeadlineMetric label="净销售收入" value={signed(profit.sales_revenue_cny)}
          comparison={report.comparison.metrics.sales_revenue_cny}
          note={`履约 ${report.sales.fulfillment_order_count} 单 · 退货 ${report.sales.return_order_count} 单`} />
        <HeadlineMetric label="销售利润" value={signed(profit.sales_profit_cny)}
          comparison={report.comparison.metrics.sales_profit_cny}
          note={`销售利润率 ${profit.sales_profit_rate == null ? '—' : (Number(profit.sales_profit_rate) * 100).toFixed(1) + '%'}`} />
      </div>

      <ReportSection title="利润核算" meta="各项金额按对利润的影响显示">
        <ReportCard>
          <dl className="divide-y divide-border">
            <MetricLine label="销售利润" value={signed(profit.sales_profit_cny)} />
            <MetricLine label="经营费用" value={impact(-Number(profit.operating_expenses_cny))} />
            <MetricLine label="其他收入" value={impact(Number(profit.other_income_cny ?? 0))} />
            <MetricLine label="库存调整" value={impact(Number(profit.inventory_adjustment_cny))} />
            <MetricLine label="对账调整" value={impact(Number(profit.reconciliation_adjustment_cny))} />
            <MetricLine label="经营净利润" value={signed(profit.net_operating_profit_cny)} total />
          </dl>
        </ReportCard>
      </ReportSection>

      <details className="rounded-md border border-border bg-white px-4 text-sm">
        <summary className="cursor-pointer py-3 font-display font-semibold">经营结论</summary>
        <ul className="list-inside list-disc space-y-1.5 border-t border-border py-3 text-sm">
          {report.conclusions.map(item => <li key={item.code}>{item.text}</li>)}
        </ul>
      </details>

      <div className="grid items-start gap-6 lg:grid-cols-[1.2fr_1fr]">
        <ReportSection title="成本结构" meta="按支出净额">
          <ReportCard>
            {showCostShares && (
              <div className="mb-2 flex h-2 overflow-hidden rounded-full" aria-hidden="true">
                {costs.map(row => <span key={row.label} className={row.color} style={{ width: `${row.value / totalCost * 100}%` }} />)}
              </div>
            )}
            <dl className="divide-y divide-border">
              {costs.map(row => <MetricLine key={row.label} label={row.label}
                share={showCostShares ? `${(row.value / totalCost * 100).toFixed(1)}%` : undefined}
                value={signed(row.value)} />)}
              <MetricLine label="成本合计" value={signed(totalCost)} total />
            </dl>
            <p className="mt-1 text-xs text-muted">人肉履约成本含订单人肉费和运输结算费。</p>
            <PostingDetails title="经营费用明细" groups={groups?.expenses} />
          </ReportCard>
        </ReportSection>

        <ReportSection title="其他收入" meta="计入经营净利润">
          <ReportCard>
            <dl><MetricLine total label="本月净额" value={signed(profit.other_income_cny)} /></dl>
            <PostingDetails title="收入明细" groups={groups?.other_income} />
          </ReportCard>
        </ReportSection>
      </div>

      <ReportSection title="合伙人分红" meta="从累计未分配利润中分配">
        {dividends ? (
          <div className="grid overflow-hidden rounded-md border border-border bg-white shadow-sm sm:grid-cols-3">
            <DividendMetric label="本月确认分配" amount={dividends.allocated_cny} note="按分配日期" />
            <DividendMetric label="本月已领" amount={dividends.settled_cny}
              note={Number(dividends.income_offset_cny) ? `含代收抵扣 ${signed(dividends.income_offset_cny)}` : '按领取日期，含往期补领'} />
            <DividendMetric label="期末累计待领" amount={dividends.outstanding_cny}
              note={`全部轮次，截至 ${report.period.business_date_cutoff}`} />
          </div>
        ) : <ReportCard>分红汇总暂未加载。</ReportCard>}
      </ReportSection>

      <ReportSection title="回款与占款">
        <MetricStrip columns="five">
          <StripMetric label="客户收款" value={formatCny(report.cash.sales_receipts_cny)} />
          <StripMetric label="退款" value={formatCostCny(report.cash.refunds_cny)} />
          <StripMetric label="收款净额" value={formatSignedCny(report.cash.net_receipts_cny)} />
          <StripMetric label="期末应收款" value={formatCny(report.cash.accounts_receivable_cny)} />
          <StripMetric label="客户预收款" value={formatCny(report.cash.customer_prepayments_cny)} />
        </MetricStrip>
      </ReportSection>

      <ReportSection title="库存经营分析" meta="按人民币库存成本计价">
        <ReportCard>
          <MetricStrip columns="six" flat>
            <StripMetric label="月初库存" value={formatCny(report.inventory.opening_cost_cny)} />
            <StripMetric label="本月入库" value={formatCny(report.inventory.received_cost_cny)} />
            <StripMetric label="商品消耗" value={formatCostCny(report.inventory.product_cost_consumed_cny)} />
            <StripMetric label="库存调整" value={formatSignedCny(report.inventory.adjustment_net_cny)} />
            <StripMetric label="月末库存" value={formatCny(report.inventory.closing_cost_cny)} />
            <StripMetric label="月度周转" value={report.inventory.monthly_turnover_rate == null ? '—' : `${Number(report.inventory.monthly_turnover_rate).toFixed(2)} 次`} />
          </MetricStrip>
          <InventoryWarnings report={report} />
        </ReportCard>
      </ReportSection>

      <ReportSection title="客户结构" meta="新客与复购客户可能重叠，不作加总">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <CustomerMetric label="履约客户" value={`${report.customers.fulfilled_customer_count} 位`} note="本月有履约订单" />
          <CustomerMetric label="新客" value={`${report.customers.new_customer_count} 位`} note={report.customers.new_customer_rate == null ? '本月首次履约' : `占履约客户 ${(Number(report.customers.new_customer_rate) * 100).toFixed(1)}%`} />
          <CustomerMetric label="复购客户" value={`${report.customers.repeat_customer_count} 位`} note={report.customers.repeat_customer_rate == null ? '暂无复购覆盖率' : `覆盖履约客户 ${(Number(report.customers.repeat_customer_rate) * 100).toFixed(1)}%`} />
          <CustomerMetric label="履约订单" value={`${report.customers.fulfilled_order_count} 单`} note={`平均每位客户 ${report.customers.fulfilled_customer_count ? (report.customers.fulfilled_order_count / report.customers.fulfilled_customer_count).toFixed(1) : '—'} 单`} />
          <CustomerMetric label="平均订单金额" value={report.customers.average_order_revenue_cny == null ? '—' : formatCny(report.customers.average_order_revenue_cny)} note="履约销售额 ÷ 履约订单" />
          <CustomerMetric label="已识别客户销售额" value={formatSignedCny(report.customers.identified_customer_revenue_cny)} note={report.customers.guest_orders_excluded ? '客户分析不含散客订单' : '包含全部客户订单'} />
        </div>
        <div className="mt-4"><ReportCard title="客户贡献前三名">
          <CustomerContribution rows={rankedGroups.find(group => group.key === 'customers')?.rows ?? []} />
        </ReportCard></div>
      </ReportSection>

      <ReportSection title="经营贡献排行" meta="按销售利润 · 品牌、商品、客户各前三名">
        <div className="grid gap-4 xl:grid-cols-3">
          {rankedGroups.map(group => (
            <RankingPreviewCard key={group.key} label={group.label} rows={group.rows} totalCount={report.rankings[group.key as keyof Pick<MonthlyBusinessReport['rankings'], 'brands' | 'products' | 'customers'>].length} />
          ))}
        </div>
        <div className="mt-3 text-right"><Link className="text-sm font-semibold text-accent hover:underline" to={`/accounting/reports/contributions?month=${month}`}>查看完整经营贡献排行 →</Link></div>
      </ReportSection>
    </section>
  );
}

function HeadlineMetric({ label, value, comparison, note, emphasized = false }: {
  label: string; value: string; comparison: MonthlyBusinessComparisonMetric; note?: string; emphasized?: boolean;
}) {
  return (
    <div className={`min-w-0 px-4 py-3 md:py-4 ${emphasized
      ? 'col-span-2 border-b border-accent/20 bg-accent/5 md:col-span-1 md:border-b-0'
      : 'border-border last:border-l md:border-l'}`}>
      <p className="text-xs font-semibold text-muted">{label}</p>
      <p className={`mt-1 break-words font-mono font-semibold tracking-tight ${emphasized ? 'text-3xl text-accent' : 'text-lg sm:text-2xl'}`}>{value}</p>
      <p className={`mt-1 text-xs ${comparisonTone(comparison)}`}>{comparisonText(comparison)}</p>
      {note && <p className="mt-1 text-[11px] text-muted">{note}</p>}
    </div>
  );
}

function PostingDetails({ title, groups }: { title: string; groups?: MonthlyReportPostingGroup[] }) {
  const count = groups?.reduce((n, group) => n + group.entries.length, 0);
  return (
    <details className="mt-2 border-t border-border">
      <summary className="cursor-pointer py-3 text-sm font-semibold">
        <span>{title}</span>{count != null && <span className="ml-2 text-xs font-normal text-muted">{count} 笔</span>}
      </summary>
      {groups?.length ? groups.map(group => (
        <details key={group.label} className="border-t border-dashed border-border">
          <summary className="cursor-pointer py-2.5 text-sm">
            <span className="inline-flex w-[calc(100%-1.5rem)] items-baseline justify-between gap-2 align-top">
              <span>{group.label}</span><span className="shrink-0 font-mono">{signed(group.total_cny)}</span>
            </span>
          </summary>
          <ul className="divide-y divide-border bg-cream px-3">
            {group.entries.map(entry => (
              <li key={entry.posting_id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 py-2 text-xs">
                <div className="flex flex-wrap gap-x-2 font-mono text-muted">
                  <time dateTime={entry.business_date}>{entry.business_date}</time><span>凭证 #{entry.transaction_id}</span>
                </div>
                <span className="text-right font-mono">{signed(entry.amount_cny)}</span>
                {entry.note && <p className="col-span-2 whitespace-pre-wrap break-words leading-5">{entry.note}</p>}
              </li>
            ))}
          </ul>
        </details>
      )) : <p className="pb-3 text-sm text-muted">{groups ? '本期没有已入账记录。' : '明细暂未加载。'}</p>}
    </details>
  );
}

function DividendMetric({ label, amount, note }: { label: string; amount: string; note: string }) {
  return <div className="border-b border-border p-4 last:border-0 sm:border-b-0 sm:border-r">
    <p className="text-xs text-muted">{label}</p><p className="mt-1 font-mono text-lg font-semibold">{signed(amount)}</p>
    <p className="mt-1 text-xs text-muted">{note}</p>
  </div>;
}

function ReportSection({ title, meta, children }: { title: string; meta?: string; children: React.ReactNode }) {
  return <section><div className="mb-3 flex flex-wrap items-baseline justify-between gap-2"><h2 className="font-display text-xl font-semibold">{title}</h2>{meta && <p className="text-[11px] text-muted">{meta}</p>}</div>{children}</section>;
}

function ReportCard({ title, children }: { title?: string; children: React.ReactNode }) {
  return <div className="rounded-md border border-border bg-white p-4 shadow-sm">{title && <h3 className="mb-4 font-display text-base font-semibold">{title}</h3>}{children}</div>;
}

function MetricLine({ label, value, share, total }: { label: string; value: string; share?: string; total?: boolean }) {
  return (
    <div className={`flex items-baseline justify-between gap-3 py-1.5 text-sm ${total ? 'font-semibold' : ''}`}>
      <dt>{label}</dt>
      <dd className="text-right font-mono">{share && <span className="mr-3 text-xs font-normal text-muted">{share}</span>}{value}</dd>
    </div>
  );
}

function MetricStrip({ columns, flat = false, children }: { columns: 'five' | 'six'; flat?: boolean; children: React.ReactNode }) {
  return <div className={`grid overflow-hidden ${flat ? '' : 'rounded-md border border-border bg-white shadow-sm'} grid-cols-2 ${columns === 'five' ? 'lg:grid-cols-5' : 'lg:grid-cols-6'}`}>{children}</div>;
}

function StripMetric({ label, value }: { label: string; value: string }) {
  return <div className="border-b border-r border-border p-4 last:border-r-0 lg:border-b-0"><p className="text-[11px] text-muted">{label}</p><p className="mt-1.5 font-mono text-base font-semibold">{value}</p></div>;
}

function CustomerMetric({ label, value, note }: { label: string; value: string; note: string }) {
  return <div className="rounded-md border border-border bg-white p-4 shadow-sm"><p className="text-xs text-muted">{label}</p><p className="mt-2 font-mono text-2xl font-semibold">{value}</p><p className="mt-1 text-[11px] text-muted">{note}</p></div>;
}

function CustomerContribution({ rows }: { rows: MonthlyBusinessReport['rankings']['customers'] }) {
  if (!rows.length) return <p className="py-3 text-center text-sm text-muted">本月没有可识别客户的贡献数据。</p>;
  return <div className="overflow-x-auto"><table className="w-full min-w-[560px] text-xs"><thead className="text-muted"><tr><th className="pb-2 text-left font-medium">客户</th><th className="pb-2 text-right font-medium">净销售收入</th><th className="pb-2 text-right font-medium">销售利润</th><th className="pb-2 text-right font-medium">利润率</th></tr></thead><tbody>{rows.map(row => <tr key={String(row.key)} className="border-t border-dashed border-border"><td className="py-2.5 font-medium">{row.name}</td><td className="py-2.5 text-right font-mono">{formatSignedCny(row.net_sales_revenue_cny)}</td><td className="py-2.5 text-right font-mono font-semibold">{formatSignedCny(row.sales_profit_cny)}</td><td className="py-2.5 text-right font-mono">{row.sales_profit_rate == null ? '—' : `${(Number(row.sales_profit_rate) * 100).toFixed(1)}%`}</td></tr>)}</tbody></table></div>;
}

function RankingPreviewCard({ label, rows, totalCount }: { label: string; rows: MonthlyBusinessReport['rankings']['brands']; totalCount: number }) {
  return <ReportCard><div className="mb-3 flex items-baseline justify-between gap-2"><h3 className="font-display text-base font-semibold">{label}贡献</h3><span className="text-[11px] text-muted">共 {totalCount} 项</span></div>{rows.length ? <div className="divide-y divide-dashed divide-border">{rows.map((row, index) => <div key={String(row.key)} className="grid grid-cols-[24px_minmax(0,1fr)_auto] items-center gap-2 py-3 first:pt-0 last:pb-0"><span className="font-mono text-xs text-gold">{String(index + 1).padStart(2, '0')}</span><div className="min-w-0"><p className="truncate text-sm font-medium">{row.name}</p><p className="mt-0.5 text-[10px] text-muted">收入 {formatSignedCny(row.net_sales_revenue_cny)} · {formatSalesUnits(row)}</p></div><div className="text-right"><p className="font-mono text-sm font-semibold">{formatSignedCny(row.sales_profit_cny)}</p><p className="mt-0.5 font-mono text-[10px] text-muted">{row.sales_profit_rate == null ? '—' : `${(Number(row.sales_profit_rate) * 100).toFixed(1)}%`}</p></div></div>)}</div> : <p className="py-6 text-center text-sm text-muted">暂无{label}贡献数据。</p>}</ReportCard>;
}

function InventoryWarnings({ report }: { report: MonthlyBusinessReport }) {
  const warnings = report.inventory.warnings;
  if (warnings.status === 'unavailable') return <p className="mt-4 border-t border-dashed border-border pt-3 text-[11px] text-muted">库存预警：{warnings.reason}</p>;
  if (!warnings.items.length) return <p className="mt-4 border-t border-dashed border-border pt-3 text-[11px] text-success">近 90 天未发现高成本无动销或库存偏高商品。</p>;
  return <div className="mt-4 border-t border-dashed border-border pt-3"><h3 className="mb-2 text-xs font-semibold text-muted">库存预警</h3><div className="space-y-1.5">{warnings.items.map(item => <div key={item.cigar_id ?? 'accessory:' + item.accessory_id} className="flex flex-wrap justify-between gap-2 rounded bg-orange-50 px-3 py-2 text-xs text-orange-800"><span>{item.name} · {item.warning_type === 'no_movement_90d' ? '90 天无动销' : '预计库存超过 180 天'}</span><span className="font-mono">占用 {formatCostCny(item.inventory_cost_cny)}</span></div>)}</div></div>;
}

function MonthlyReportSkeleton() {
  return <div aria-label="月报加载中" className="space-y-4"><div className="grid gap-3 lg:grid-cols-3">{[0, 1, 2].map(item => <div key={item} className="h-32 animate-pulse rounded-md bg-[#EDE6DC]" />)}</div><div className="grid gap-4 xl:grid-cols-2"><div className="h-64 animate-pulse rounded-md bg-[#EDE6DC]" /><div className="h-64 animate-pulse rounded-md bg-[#EDE6DC]" /></div></div>;
}
