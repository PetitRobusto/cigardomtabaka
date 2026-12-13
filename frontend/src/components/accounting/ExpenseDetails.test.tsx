import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import ExpenseDetails from './ExpenseDetails';

describe('费用明细列表', () => {
  it('显示分类、明细、金额、账户和备注', () => {
    const html = renderToStaticMarkup(<ExpenseDetails month="2026-08" expenses={[{
      id: 1, category: 'other', category_label: '其他', subcategory: 'transport_taxi',
      subcategory_label: '交通 / 物流 · 打车', fund_account_id: 2, fund_account_name: '人民币账户',
      currency: 'CNY', original_amount: '25.00', amount_cny: '25.00', business_date: '2026-08-25',
      operator_id: 1, status: 'posted', note: '去仓库取货', reversed: false, reversal_transaction_id: null, reversal_business_date: null,
    }]} />);
    expect(html).toContain('费用明细');
    expect(html).toContain('交通 / 物流 · 打车');
    expect(html).toContain('人民币账户');
    expect(html).toContain('去仓库取货');
    expect(html).toContain('¥25.00');
    expect(html).not.toContain('expense-row-original');
    expect(html).toContain('2026-08-25');
  });

  it('外币行同时保留原币和账面金额，加载失败时不展示零支出', () => {
    const html = renderToStaticMarkup(<ExpenseDetails month="2026-08" expenses={[{
      id: 2, category: 'other', category_label: '其他', subcategory: 'transport_taxi',
      subcategory_label: '交通 / 物流 · 打车', fund_account_id: 3, fund_account_name: '卢布账户',
      currency: 'RUB', original_amount: '300.00', amount_cny: '25.00', business_date: '2026-08-25',
      operator_id: 1, status: 'posted', note: '', reversed: false, reversal_transaction_id: null, reversal_business_date: null,
    }]} />);
    expect(html).toContain('300.00 RUB');
    expect(html).toContain('¥25.00');
    expect(renderToStaticMarkup(<ExpenseDetails month="2026-08" error="无法加载" />)).not.toContain('¥0.00');
  });

  it('只有借款利息时显示凭证、付款方及利息，不提供普通费用的退回入口', () => {
    const html = renderToStaticMarkup(<ExpenseDetails month="2026-11" loanInterest={[
      { ledger_id: 71, date: '2026-11-20', amount: '1.25', creditor: '示例债权人', payer: '甲垫还' },
    ]} />);
    for (const text of ['借款利息 · 示例债权人', '凭证 #71', '甲垫还', '¥1.25']) expect(html).toContain(text);
    expect(html).not.toContain('本月还没有');
    expect(html).not.toContain('登记退回');
  });

  it('空列表显示月份提示', () => {
    const html = renderToStaticMarkup(<ExpenseDetails month="2026-08" expenses={[]} />);
    expect(html).toContain('本月还没有已入账费用');
  });
});
