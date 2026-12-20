import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiErrorMessage, fetchAccountingActivity } from '../../api';
import type { FundAccount } from '../../types';
import { formatDecimalAmount } from '../../utils/decimalDisplay';

export default function AccountingActivity({ month, accounts, scope }: { month: string; accounts: FundAccount[]; scope?: { accountId: number; through: string } }) {
  const [page, setPage] = useState(1);
  const query = useQuery({ queryKey: ['accounting-activity', month, page, scope], queryFn: () => scope ? fetchAccountingActivity(month, page, scope) : fetchAccountingActivity(month, page) });
  return <section className="border-t border-border p-4 text-sm [overflow-wrap:anywhere]">
    <h2 className="expense-panel-title">{scope ? '截至 ' + scope.through + ' 的账户' : month + ' '}账务流水</h2>
    {query.isError ? <p role="alert">{apiErrorMessage(query.error, '流水加载失败')}</p> : !query.data ? <p>正在读取…</p> : <>
      {!query.data.transactions.length && <p>暂无流水。</p>}
      {query.data.transactions.map(t => {
        const cash = t.postings.filter(p => p.account_id !== null);
        const interest = t.postings.find(p => p.category === 'interest_expense');
        const offset = t.postings.find(p => p.category === 'dividend_payable');
        return <div key={t.id} className="mt-2 grid gap-1 border-t border-border pt-2 sm:grid-cols-[7rem_1fr_auto]">
          <span className="text-muted">{t.business_date}</span>
          <div><strong>{t.label}</strong> · #{t.id} {t.description}
            {t.reversed_by_id && ' · 已冲正'}{interest && <p>含利息 ¥{interest.cny_amount}</p>}
            {t.partial_payment && <p>换汇欠款 · {t.partial_payment.creditor} ¥{formatDecimalAmount(t.partial_payment.principal, 'CNY')} · 经手人 {t.partial_payment.handler}</p>}
            {t.partial_receipt && <p>换汇待收 · {t.partial_receipt.counterparty} ₽{formatDecimalAmount(t.partial_receipt.due_rub, 'RUB')} · 经手人 {t.partial_receipt.handler}</p>}
            {offset && !cash.length && <p>分红金额 ¥{formatDecimalAmount(offset.cny_amount, 'CNY', true)}</p>}</div>
          <div>{cash.length ? cash.map((p, i) => <p key={i}>{accounts.find(a => a.id === p.account_id)?.name || '账户 #' + p.account_id} · {Number(p.amount) > 0 ? '+' : ''}{formatDecimalAmount(p.amount, p.currency)} {p.currency}</p>) : <span className="text-muted">无公司资金收付</span>}</div>
        </div>;
      })}
      {(page > 1 || query.data.next_page) && <div className="mt-3 flex gap-2"><button className="expense-button" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>第 {page} 页<button className="expense-button" disabled={!query.data.next_page} onClick={() => setPage(page + 1)}>下一页</button></div>}
    </>}
  </section>;
}
