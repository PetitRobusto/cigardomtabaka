import { useState } from 'react';
import { Check, Settings } from 'lucide-react';
import type { DashboardMonthSnapshot } from '../../types';
import { formatCny } from '../sales/salesState';
import AccountDialog from './AccountDialog';

const options = [
  { rate: '100', label: '全额计入' },
  { rate: '30', label: '按成本的 30% 计入' },
  { rate: '0', label: '不计入' },
] as const;
type Rate = typeof options[number]['rate'];

function savedRate(key: string): Rate {
  try {
    const saved = localStorage.getItem(key);
    if (saved === '30' || saved === '0') return saved;
  } catch { /* 无法读取浏览器偏好时使用原值。 */ }
  return '100';
}

export default function OperatingAssetsCard({ username, stats }: {
  username?: string;
  stats?: Pick<NonNullable<DashboardMonthSnapshot['stats']>, 'operating_assets_cny' | 'accessory_valuation'> | null;
}) {
  const key = 'accounting.accessoryRate.' + username;
  const [rate, setRate] = useState<Rate>(() => savedRate(key));
  const [open, setOpen] = useState(false);
  const valuation = stats?.accessory_valuation;
  const amounts = {
    '100': stats?.operating_assets_cny,
    '30': valuation?.at_30_percent_cny,
    '0': valuation?.excluded_cny,
  };
  const displayedRate = valuation ? rate : '100';
  const amount = amounts[displayedRate];
  function choose(value: Rate) {
    setRate(value);
    try { localStorage.setItem(key, value); } catch { /* 本次浏览仍可切换。 */ }
    setOpen(false);
  }

  return <div className="finance-stat">
    <div>
      <span>经营资产</span>
      <strong>{amount == null ? '—' : formatCny(amount)}</strong>
      {displayedRate !== '100' && <small className="text-xs text-accent">{displayedRate === '30' ? '配件按 30% 计入' : '不含配件'}</small>}
      {rate !== '100' && !valuation && amount != null && <small className="text-xs text-muted">配件估值不可用，显示全额</small>}
    </div>
    <button type="button" className="finance-info grid size-10 place-items-center text-muted hover:text-accent"
      title="经营资产显示设置" aria-label="经营资产显示设置" aria-haspopup="dialog"
      disabled={stats?.operating_assets_cny == null} onClick={() => setOpen(true)}>
      <Settings size={15} aria-hidden="true" />
    </button>
    {open && <AccountDialog title="经营资产显示设置" busy={false} onClose={() => setOpen(false)}>
      {valuation ? <p className="text-sm">配件成本（在库及已付在途）<b className="ml-2">{formatCny(valuation.cost_cny)}</b></p>
        : <p className="text-sm text-accent">本月配件成本无法核实，暂时显示全额经营资产。</p>}
      <div className="mt-5 flex justify-between text-xs text-muted"><span>配件计入比例</span><span>经营资产</span></div>
      <div className="my-2 grid gap-2" role="group" aria-label="配件计入比例">
        {options.map(option => {
          const value = amounts[option.rate];
          return <button key={option.rate} type="button" aria-pressed={displayedRate === option.rate}
            disabled={value == null} onClick={() => choose(option.rate)}
            className="flex flex-wrap items-center gap-2 rounded-md border border-border px-3 py-3 text-sm hover:bg-[#fffcf7] aria-pressed:border-accent aria-pressed:text-accent disabled:opacity-50">
            <Check size={15} aria-hidden="true" className={displayedRate === option.rate ? '' : 'invisible'} />
            {option.label}
            <b className="ml-auto tabular-nums">{value == null ? '—' : formatCny(value)}</b>
          </button>;
        })}
      </div>
      <p className="mb-4 text-xs text-muted">仅调整经营资产卡片的显示，库存成本、利润和分红不变。此浏览器会记住你的选择。</p>
      <p className="border-t border-border pt-3 text-xs text-muted">全额经营资产 = 资金账面成本 + 库存 + 已付在途采购 + 换汇应收 + 会计应收 − 客户预收。分红实际支付后扣减。</p>
    </AccountDialog>}
  </div>;
}
