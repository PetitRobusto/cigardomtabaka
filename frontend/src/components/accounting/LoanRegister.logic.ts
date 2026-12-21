import type { ExchangeReceivable, OperatingLoan } from '../../types';
import { dividendCents } from './DividendRoundsAction.logic';

type Entry = OperatingLoan | ExchangeReceivable;
export const cents = (value: string) => dividendCents(value) ?? 0n;
const settled = (row: Entry) => 'counterparty' in row
  ? cents(row.outstanding_rub) === 0n
  : cents(row.outstanding) === 0n && cents(row.advanced) === 0n;

// 仅按原名称分组展示。不同写法不猜测为同一人，所有操作仍使用单笔记录。
export function groupByCreditor(loans: OperatingLoan[], receivables: ExchangeReceivable[], handler: number) {
  const groups = new Map<string, Entry[]>();
  for (const row of [...loans, ...receivables]) {
    if (handler && row.handler_id !== handler) continue;
    const name = ('counterparty' in row ? row.counterparty : row.creditor).trim();
    const rows = groups.get(name) ?? [];
    rows.push(row);
    groups.set(name, rows);
  }
  return Array.from(groups, ([name, rows]) => {
    let payable = 0n, advanced = 0n, rubDue = 0n;
    const handlers = new Map<number, string>();
    for (const row of rows) {
      handlers.set(row.handler_id, row.handler);
      if ('counterparty' in row) rubDue += cents(row.outstanding_rub);
      else {
        payable += cents(row.outstanding);
        advanced += cents(row.advanced);
      }
    }
    const closed = rows.filter(settled).length;
    rows.sort((a, b) => Number(settled(a)) - Number(settled(b)));
    return { name, rows, handlers: [...handlers.values()], payable, advanced, rubDue, closed, allClosed: closed === rows.length };
  }).sort((a, b) => Number(a.allClosed) - Number(b.allClosed));
}
