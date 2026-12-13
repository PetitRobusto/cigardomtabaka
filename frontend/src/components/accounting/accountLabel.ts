import type { FundAccount } from '../../types';
import { formatDecimalAmount } from '../../utils/decimalDisplay';

export function accountOption(account: FundAccount) {
  const balance = account.original_balance;
  return account.name + ' · ' + (balance ? formatDecimalAmount(balance, account.currency) + ' ' : '') + account.currency;
}
