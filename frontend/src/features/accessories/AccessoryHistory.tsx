import { useQuery } from '@tanstack/react-query';
import { formatCny } from '../../components/sales/salesState';
import { accessoriesKey, fetchAccessory } from './catalog';

const movementLabels: Record<string, string> = {
  receive: '入库',
  reserve: '预留',
  release_reservation: '释放预留',
  ship: '出库',
  adjustment: '库存修正',
  reverse_receive: '撤销入库',
  reverse_adjustment: '撤销库存调整',
  return: '销售退货',
};

export default function AccessoryHistory({ viewed, onClose }: { viewed: number; onClose: () => void }) {
  const detail = useQuery({
    queryKey: [...accessoriesKey, viewed],
    queryFn: () => fetchAccessory(viewed),
  });
  return <section aria-label="配件成本、毛利与流水" className="mt-3 rounded border border-border bg-cream p-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold">{detail.data?.item.name || '配件'} · 成本、毛利与流水</h3>
        <button type="button" className="rounded border border-border bg-white px-3 py-1.5 text-sm" onClick={onClose}>关闭</button>
      </div>
      {detail.isPending && <p className="mt-2 text-sm text-muted">正在读取库存流水…</p>}
      {detail.isError && <button type="button" className="mt-2 rounded border border-border bg-white px-3 py-1.5 text-sm" onClick={() => void detail.refetch()}>库存流水加载失败，重试</button>}
      {detail.data && <>
        <dl className="my-3 grid grid-cols-2 gap-3 text-sm">
          <div><dt className="text-muted">累计入库（扣除撤销）</dt><dd>{detail.data.item.received_quantity} {detail.data.item.unit}</dd></div>
          <div><dt className="text-muted">累计出库（扣除退货）</dt><dd>{detail.data.item.shipped_quantity} {detail.data.item.unit}</dd></div>
          <div><dt className="text-muted">库存账面成本</dt><dd>{formatCny(detail.data.item.total_cost)}</dd></div>
          <div><dt className="text-muted">已出库毛利</dt><dd>{formatCny(detail.data.item.profit)}</dd></div>
        </dl>
        {detail.data.movements.length === 0 ? <p className="text-sm text-muted">暂无库存流水</p> :
          <ul className="max-h-64 divide-y divide-border overflow-auto text-sm">
            {detail.data.movements.map((movement, index) => <li key={index} className="flex flex-wrap items-center justify-between gap-x-3 py-2">
              <time className="text-muted">{movement.date.slice(0, 10)}</time>
              <span>{movementLabels[movement.type] ?? movement.type} {movement.quantity} {detail.data.item.unit}</span>
              <span className="text-muted">{movement.batch_id ? `批次 #${movement.batch_id}` : ''}</span>
            </li>)}
          </ul>}
      </>}
    </section>;
}
