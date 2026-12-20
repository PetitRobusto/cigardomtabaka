import type { FundAccount } from '../../types';
import { formatDecimalRatio, formatDecimalAmount } from '../../utils/decimalDisplay';
import { dividendCents, dividendMoney } from './DividendRoundsAction.logic';

export type Settlement = 'full' | 'payable' | 'receivable';

export function displaySettlementRate(value: string) {
  const rounded = formatDecimalRatio(value, '1', 4);
  return rounded && rounded !== '0.0000' ? rounded.replace(/\.?0+$/, '') : value;
}

export function partialAmounts(cny: string, rub: string, mode: Settlement, actual: string) {
  const totalCny = dividendCents(cny);
  const totalRub = dividendCents(rub);
  if (!totalCny || !totalRub || totalCny >= 100000000000000n || totalRub >= 100000000000000n)
    return { error: '请填写有效的人民币和卢布总额，最多两位小数' };
  if (mode === 'full') return { rate: formatDecimalRatio(rub, cny) ?? undefined };
  const rawRate = formatDecimalRatio(rub, cny, 6)?.replace(/,/g, '');
  if (!rawRate || rawRate === '0.000000' || rawRate.split('.')[0].length > 10)
    return { error: '请核对两项换汇总额' };
  const rate = displaySettlementRate(rawRate);
  const receive = mode === 'receivable';
  const total = receive ? totalRub : totalCny;
  const amount = dividendCents(actual);
  if (amount === null || amount >= total || (!receive && !amount)) return { rate, error: receive
    ? '实收卢布须从零起且小于卢布总额' : '实付人民币须大于零且小于人民币总额' };
  const currency = receive ? 'RUB' : 'CNY';
  return { rate, due: (receive ? '₽' : '¥') + formatDecimalAmount(dividendMoney(total - amount), currency) };
}

// 只从 active 账户中选择候选值，外部刷新后自动回退到首个可用账户。
export function selectActiveAccountId(accounts: FundAccount[], candidate?: number | '' | null): number | '' {
  const selected = accounts.find(account => account.is_active && account.id === candidate);
  return selected?.id ?? accounts.find(account => account.is_active)?.id ?? '';
}
