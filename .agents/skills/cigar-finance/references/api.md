# 财务查询接口

[返回查询流程](../SKILL.md) · [待收与回款](#待收与回款) · [分批出库](#分批出库怎么拆) · [经营资产](#经营资产和库存) · [利润](#利润和变动原因) · [采购批次](#已售商品何时采购) · [资金流水](#资金流水与换汇) · [借款与分红](#借款与分红)

只用授权的 GET 查询。日期按莫斯科业务日，资金按账户原币核对，账面成本和利润按人民币元。示例为虚构数据。

## 待收与回款

- 工作台用 `GET /api/accounting/reports/dashboard-stats/?month=YYYY-MM`。读取 `as_of`、`stats.pending_collection_cny`、`stats.pending_collection_order_count`。当月截至今天，历史月份截至月末，均含往期未收。空值表示无法确定，保留未知。
- 当前明细用 `GET /api/sales/orders/?payment_status=pending_collection&page=1&limit=100`。全量汇总读一次 `pending_collection.amount_cny` 和 `pending_collection.order_count`。逐单核对时读完 `pages`，按 `results[].id` 去重，合计 `remaining_amount_cny`。勿加建单日期、最近订单或单一履约状态过滤。历史月末不能用今天的列表代替。
- 总待收包括已确认和已出库订单的未收余额，含部分收款、未发货及分批余货。排除草稿、取消、退货、已收清、待退款及无需收款订单。`amount_due_cny` 是整单金额，`received_amount_cny` 已扣撤回和差额退款。待核实凭证不算到账。
- 问“已经发出去还有多少没收”时，查已履约部分。月报 `cash.accounts_receivable_cny` 是截至期末的带符号会计应收，可能含退货负应收。逐单追款时分列欠款和待退款，不能直接用总待收减会计应收推算未发货余额。
- 问“这个月收了多少”时，月报 `cash.sales_receipts_cny` 已减当月收款冲正，可能为负。再减 `cash.refunds_cny` 得 `cash.net_receipts_cny`。按到账、冲正和退款各自业务日归月，含往期回款和预收。若要原始到账总额，逐凭证拆开到账与冲正。

## 分批出库怎么拆

用 `GET /api/sales/orders/{id}/` 取 `sales_order`。部分发货后仍可能是 `confirmed`。核对 `dispatches`、整单 `sales_shipment` 和已入账凭证，同一出库只计一次。逐笔查看 `sales_receipts`，仅看最后一笔 `sales_receipt` 会漏掉分次收款。

对当前有效的待收单，用已确认的累计履约收入（含客户运费和调价）减有效净收款，最低为零，得到已发未收。整单剩余待收减已发未收，得到未发待收。跨月批次若缺少回款归属依据，列出该单未分配余额，勿全部归到最近一次发货。检查逐单合计和同日工作台是否一致。有差异时说明范围、缺失记录或时间差，不强行补齐。

例如旧单已发欠 300 元，另一单 1,000 元已发 600 元、已收 200 元。总待收 1,100 元，共 2 单，其中已发未收 700 元、未发待收 400 元。若第二单已收 800 元，则总待收 500 元，其中已发未收 300 元、未发待收 200 元。

## 经营资产和库存

选月看 `GET /api/accounting/reports/dashboard-stats/?month=YYYY-MM` 的 `stats.operating_assets_cny`，当前工作台看 `GET /api/accounting/dashboard/`。先核对截止日及期初是否已完成。经营资产按全部账户人民币账面成本（含停用账户）加库存成本、已付在途采购、带符号会计应收、换汇应收账面价值，再减客户预收。退货已形成负应收的部分不再扣一次。用[资金流水](#资金流水与换汇)复算时，客户预收科目已带符号，直接相加。

- `stats.cny_funds_total` 只看人民币，`dashboard/` 仅计启用账户，`reports/dashboard-stats/` 含停用账户。当前工作台 `total_funds_cny` 还包含库存等非现金资产，`net_assets_cny` 在经营资产上再减待付分红、未偿本金和应付垫款。先收到全部卢布但欠部分人民币时，经营资产与负债同步增加，净资产和利润不变。
- 用户问能收回多少钱，先列待收，再列实物、已预留和可售库存。预留货可能已计入订单，不能把全部库存与待收相加。库存账面成本用 `inventory_book_cost_cny`。另问可售货值才用可售数量和对应盒规的批发价估算，未定价和散支单列，同一批支数不跨盒规重复计价。

## 利润和变动原因

用 `GET /api/accounting/reports/monthly-business/?month=YYYY-MM`，核对 `period.business_date_cutoff`。经营净利润取 `profit.net_operating_profit_cny`，与同日工作台 `stats.month_net_profit_cny` 交叉核对。基础报表的贡献利润不能替代经营净利润。

- 月报按履约业务日归月，分批出库逐批计入。出库后成交价更正追到原出库日，退货在退货日冲减。仅问建单量时才按创建日筛单。净销售收入减商品成本和实际人肉成本得 `profit.sales_profit_cny`，再减经营费用得核心经营利润，加其他收入、库存及对账调整得经营净利润。集中登记的人肉费只扣一次，费用退回按实际退回月份冲减。
- 逐单检查 `items[].sale_quantity × unit_price`，盒价乘盒数。`quantity` 为支数。`amount_due_cny` 已含客户运费。核成本先看 `allocations[].status`，`cost_cny` 可能是按批次单价推算的金额。只把已履约且与出库凭证核对的成本计入实绩。未发部分可逐批估算，另列未知成本，不能用估算填月报。
- 追查变动时用 `GET /api/accounting/transactions/?business_date_from=YYYY-MM-DD&business_date_to=YYYY-MM-DD&page=1`，沿 `next_page` 读完。覆盖整月，按凭证、业务日和关联单号核对出库、调价、退货、费用退回及调整。业务日决定归属，补录时间需另有证据。缺少旧快照或入账时间时，只报告能证实的变化。
- 旧单出库也会产生利润。单纯收回应收增加资金、减少应收，利润不变。未发部分预收不确认销售利润。区分账面净利、现金变动和可分红金额。

## 已售商品何时采购

按出库业务日确定已发支数，核对 `items[].allocations` 的已履约批次、支数和成本，退货单列。沿 `batch_id` 查实际采购明细。预售来源和现存库存列表不能代替历史出库分配。

同一行跨月分批时，分配记录没有出库日，`dispatches[].lines` 没有采购批次编号。无法唯一对应时，把无法归属的支数和采购日期列为待核实，注明还需授权提供的库存出库流水。不能把整单的已履约批次都算进目标月。

1. 用 `GET /api/inventory/purchases/?status=received&q=商品名&limit=100` 从 `results[].items[].batches[]` 找到同一批次。最多返回 100 单，日期筛选按草稿业务日。结果满额时缩小范围分段核对，不能断定未返回的记录不存在。
2. 用 `GET /api/inventory/purchases/{id}/` 确认 `purchase_order.items[].batches[].batch_id` 与出库批次一致。路径用采购单 ID，不能填批次 ID。
3. 采购单的 `business_date` 是草稿业务日。核对采购付款和到货凭证的 `source_type`、`source_id`、`business_date`，时间范围要覆盖早于本月的采购。不能只凭建单时间认定付款或入库。

默认按采购付款业务日汇总，并区分采购单业务日、付款日和实际到货日。问“旧库存占多少”时按到货日划分。期初库存、调整批次或缺少关联凭证的货单列为日期未知。若只能查到批次号，说明还缺采购记录。分组支数、成本与出库流水及月报核对后再报占比。

## 资金流水与换汇

- `GET /api/accounting/accounts/` 查账户 ID、币种、保管人和停用状态。`GET /api/accounting/overview/` 只列启用账户的原币余额 `original_balance` 和人民币账面成本 `cny_book_cost`，汇总全部已入账流水，不限业务日期。指定截止日余额从已核实的期初及后续流水复算。
- `GET /api/accounting/transactions/?activity=1&business_date_from=YYYY-MM-DD&business_date_to=YYYY-MM-DD&page=1` 沿 `next_page` 读完 `transactions`。按凭证 `id` 去重，再按 `business_date`、`effective_sequence`、`id` 正序。追资金来源时保留全部交易类型，单筛 `exchange` 会遗漏还款和补收。
- 只累计 `status=posted` 中目标 `postings[].account_id` 的带符号 `amount` 和 `cny_amount`，分别算原币和成本。原凭证与冲正按各自业务日入账，不能因原凭证已有 `reversed_by_id` 就删掉其历史影响。判断是否仍有效时核对 `reversal_business_date` 和截止日。
- 用 `partial_payment.principal` 查换汇时新增的人民币欠款，用 `partial_receipt.total_rub`、`due_rub` 查约定及当时未收的卢布。当前余额需再查台账。参见[分次结算案例](reconciliation.md#一笔转账里有两笔钱)。

## 借款与分红

- `GET /api/accounting/loans/` 的 `loans[]` 按 `id` 识别借款。`origin` 区分换汇和经营借款，`handler_id` 为经手人，`creditor` 为债权人。`borrowed` 是累计借入，`outstanding` 是未还本金，`advanced` 是仍应付给经手人的垫款。`receivables[]` 的 `counterparty` 和 `outstanding_rub` 单列换汇方尚欠的卢布。
- 按 `events[].ledger_id` 对应流水 `id`，结合 `date`、`label`、`note` 核对本金 `principal`、利息 `interest` 或卢布 `rub_amount`。已有到账关联看 `original_ledger_id`。台账给当前余额，历史日须按当时有效事件和流水复算，已撤回的换汇可能只在流水里。
- 当前待领查 `GET /api/accounting/dividend-rounds/?page=1` 的 `summary.pending_cny` 和 `summary.partners[].pending_cny`。只查某月发生的分配或领取时才加 `month=YYYY-MM`。该筛选会漏掉当月无动作的旧轮次，汇总仍跨全部月份。
- 历史月末待领取月报 `dividends.outstanding_cny`。分人复算时不加月份，沿 `next_page` 读完，用截止日内 `status=posted` 的轮次按人累加 `partners[].allocated_cny`，减去截至当日该人已领金额。按 `payouts[]` 的 `recipient_id`、`business_date`、`amount_cny`、`income_reference` 和 `ledger_transaction_id` 核对补领和抵扣。旧 A/B 记录不推断人员。
