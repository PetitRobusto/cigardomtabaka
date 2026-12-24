# 财务查询接口

[返回查询流程](../SKILL.md) · [待收与回款](#待收与回款) · [分批出库](#分批出库怎么拆) · [利润](#利润和变动原因) · [采购批次](#已售商品何时采购)

只用授权的 GET 查询。日期按莫斯科业务日，金额按人民币元，示例为虚构数据。

## 待收与回款

- 工作台用 `GET /api/accounting/reports/dashboard-stats/?month=YYYY-MM`。读取 `as_of`、`stats.pending_collection_cny`、`stats.pending_collection_order_count`。当月截至今天，历史月份截至月末，均含往期未收。空值表示无法确定，保留未知。
- 当前明细用 `GET /api/sales/orders/?payment_status=pending_collection&page=1&limit=100`。全量汇总读一次 `pending_collection.amount_cny` 和 `pending_collection.order_count`。逐单核对时读完 `pages`，按 `results[].id` 去重，合计 `remaining_amount_cny`。勿加建单日期、最近订单或单一履约状态过滤。历史月末不能用今天的列表代替。
- 总待收包括已确认和已出库订单的未收余额，含部分收款、未发货及分批余货。排除草稿、取消、退货、已收清、待退款及无需收款订单。`amount_due_cny` 是整单金额，`received_amount_cny` 已扣撤回和差额退款。待核实凭证不算到账。
- 问“已经发出去还有多少没收”时，查已履约部分。月报 `cash.accounts_receivable_cny` 是截至期末的带符号会计应收，可能含退货负应收。逐单追款时分列欠款和待退款，不能直接用总待收减会计应收推算未发货余额。
- 问“这个月收了多少”时，读月报 `cash.sales_receipts_cny`、`cash.refunds_cny` 和 `cash.net_receipts_cny`。按到账、冲正和退款业务日归月，含往期回款和预收。不要用本月销售额减本月收款推算欠款。

## 分批出库怎么拆

用 `GET /api/sales/orders/{id}/` 取 `sales_order`。部分发货后仍可能是 `confirmed`。核对 `dispatches`、整单 `sales_shipment` 和已入账凭证，同一出库只计一次。逐笔查看 `sales_receipts`，仅看最后一笔 `sales_receipt` 会漏掉分次收款。

对当前有效的待收单，用已确认的累计履约收入（含客户运费和调价）减有效净收款，最低为零，得到已发未收。整单剩余待收减已发未收，得到未发待收。跨月批次若缺少回款归属依据，列出该单未分配余额，勿全部归到最近一次发货。检查逐单合计和同日工作台是否一致。有差异时说明范围、缺失记录或时间差，不强行补齐。

例如旧单已发欠 300 元，另一单 1,000 元已发 600 元、已收 200 元。总待收 1,100 元，共 2 单，其中已发未收 700 元、未发待收 400 元。若第二单已收 800 元，则总待收 500 元，其中已发未收 300 元、未发待收 200 元。

## 利润和变动原因

用 `GET /api/accounting/reports/monthly-business/?month=YYYY-MM`，核对 `period.business_date_cutoff`。经营净利润取 `profit.net_operating_profit_cny`，与同日工作台 `stats.month_net_profit_cny` 交叉核对。基础报表的贡献利润不能替代经营净利润。

- 按月报复算。净销售收入减商品成本、人肉成本和经营费用，加其他收入、库存及对账调整。按报表符号处理退货和退款，集中登记的人肉费只扣一次。未见某笔费用只能提示核实。
- 追查变动时用 `GET /api/accounting/transactions/?business_date_from=YYYY-MM-DD&business_date_to=YYYY-MM-DD&page=1`，沿 `next_page` 读完。覆盖整月，按凭证、业务日和关联单号核对出库、调价、退货、费用退回及调整。业务日决定归属，补录时间需另有证据。缺少旧快照或入账时间时，只报告能证实的变化。
- 旧单出库也会产生利润。单纯收回应收增加资金、减少应收，利润不变。未发部分预收不确认销售利润。区分账面净利、现金变动和可分红金额。

## 已售商品何时采购

按出库业务日选中目标批次，核对库存出库流水与 `items[].allocations` 的批次、支数和成本，排除预留、释放和其他月份的发货，退货单独核对。沿 `batch_id` 查实际采购明细和采购单。预售来源和现存库存列表不能代替历史出库分配。

1. 用 `GET /api/inventory/purchases/?status=received&q=商品名&limit=100` 从 `results[].items[].batches[]` 找到同一批次。最多返回 100 单，日期筛选按草稿业务日。结果满额时缩小范围分段核对，不能断定未返回的记录不存在。
2. 用 `GET /api/inventory/purchases/{id}/` 确认 `purchase_order.items[].batches[].batch_id` 与出库批次一致。路径用采购单 ID，不能填批次 ID。
3. 采购单的 `business_date` 是草稿业务日。核对采购付款和到货凭证的 `source_type`、`source_id`、`business_date`，时间范围要覆盖早于本月的采购。不能只凭建单时间认定付款或入库。

默认按采购付款业务日汇总，并区分采购单业务日、付款日和实际到货日。问“旧库存占多少”时按到货日划分。期初库存、调整批次或缺少关联凭证的货单列为日期未知。若只能查到批次号，说明还缺采购记录。分组支数、成本与出库流水及月报核对后再报占比。
