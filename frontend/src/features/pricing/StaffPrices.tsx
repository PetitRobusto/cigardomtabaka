import { useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { fetchPriceBook } from '../../api';
import { Margin } from './Fields';
import { parseFreightFen, readFreight } from './pricing';
import { PriceBookContext, usePriceBook } from './references';

export function StaffPrices({ children, waitForPrices = true }: { children: ReactNode; waitForPrices?: boolean }) {
  const prices = useQuery({ queryKey: ['price-book'], queryFn: fetchPriceBook,
    staleTime: 0, refetchOnMount: 'always', refetchOnWindowFocus: true, retry: 1, gcTime: 0 });
  // 表单一旦显示，重连、重试都不能卸载它，否则会丢失未提交的草稿。
  const [opened, setOpened] = useState(!waitForPrices || !prices.isLoading);
  if (!opened) {
    if (prices.isLoading) return <p className="p-4 text-sm text-muted">正在读取商品定价…</p>;
    setOpened(true);
  }
  return <PriceBookContext.Provider value={prices.data ?? {}}>
    {prices.isError && <p role="alert" className="mb-3 text-sm text-red-700">商品定价加载失败，请核对单价。
      <button type="button" className="underline" onClick={() => prices.refetch()}>重试</button></p>}
    {children}
  </PriceBookContext.Provider>;
}

type Props = {
  id: number; size: number; price: string; change: (price: string) => void;
  reset?: () => void; fixed?: boolean; surcharge?: number;
};

export function BoxPrices({ id, size, price, change, reset, fixed, surcharge = 0 }: Props) {
  const ref = usePriceBook()[id]?.[size];
  const fee = parseFreightFen(readFreight());
  if (!size || (!ref && !reset)) return null;
  const latest = ref?.cost != null ? { cost: ref.cost, transit: ref.transit } : null;
  const sale = /^\d+(?:\.\d{1,2})?$/.test(price) ? Number(price) + surcharge : null;
  return <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
    {reset ? <button className="text-accent disabled:text-muted" type="button" disabled={!fixed} onClick={reset}>
      {fixed ? '已固定 · 恢复批发' : '随批发价更新'}</button>
      : ref?.wholesale && <button type="button" className="text-accent hover:underline" onClick={() => change(String(ref.wholesale))}>批发 ¥{ref.wholesale}</button>}
    {ref?.retail && <button type="button" className="text-accent hover:underline" onClick={() => change(String(ref.retail))}>零售 ¥{ref.retail}</button>}
    {latest && <Margin spec={{ boxQty: size, latest }} freightFen={fee} price={sale} />}
    {latest && fee !== 0 && <span>{fee == null ? '请检查试算运费' : '已扣运费 ¥' + fee / 100 + '/支'}</span>}
  </div>;
}
