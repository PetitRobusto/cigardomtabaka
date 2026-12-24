# Agent API 业务操作指南

[文档索引](README.md) · [业务词典](../CONTEXT.md) · [路由](../cigardomtabaka_backend/urls.py) · [命令实现](../cigars/agent_api.py)

**只查账时停在查询流程。** 问利润、总待收、回款、采购时间，调用 [`$cigar-finance`](../.agents/skills/cigar-finance/SKILL.md)。未加载 Skill 时直接读[只读接口和核对示例](../.agents/skills/cigar-finance/references/api.md)。复制到其他 Agent 时保留完整的 `cigar-finance/` 目录。

## 先查再操作

仅用已有授权的在职员工会话。Telegram ID 不能登录网站。写生产数据前核对[授权](../AGENTS.md#安全边界)、责任人、业务日期和当前可执行动作。只调正式命令，不直接改模型、库存、余额或状态。

| 查询 | 用途 |
| --- | --- |
| `GET /api/agent/orders/?q=SO-000001` | 按单号、数字 ID 或客户名找单。可用 `fulfillment_status` 和 `payment_status` 筛选。默认 30 条，最多 100 条，不能用它汇总全部待收 |
| `GET /api/agent/orders/{id}/` | 核对履约、收款、分配、版本和可执行动作 |
| `GET /api/agent/search/?q=Robustos` · `GET /api/agent/stock/?q=Robustos` | 查商品、库存和批次 |
| `GET /api/agent/suppliers/?q=Habanos` · `GET /api/inventory/purchases/{id}/` | 查已登记供应商和采购单详情 |
| `GET /api/agent/stock/audit/` | 只读检查库存差异，不自动修复 |
| `GET /api/agent/reports/basic/` | 累计履约、贡献利润、收退款、库存和事件概览。月度经营净利润另查月报 |

## 写命令与重试

`/api/agent/` 写命令用 POST 和 JSON。每个动作独立取键，`operator_id` 填真实责任人，`agent.agent_name` 标明执行者。明确提供实际业务日期，销售命令必填。下例只演示一次部分收款，数字均为虚构。

```json
{
  "operator_id": 1,
  "business_date": "2026-08-16",
  "agent": {"agent_name": "codex", "agent_run_id": "run_01", "agent_request_id": "req_01"},
  "idempotency_key": "run_01:receive:01",
  "sales_order_id": 1001,
  "amount_cny": "200.00",
  "fund_account_id": 3
}
```

超时先查结果。需要重试时保持同一命令、键和完整请求体，包括 Agent 标识。已记录的失败也会重放。同键换请求会冲突，出现 409 时检查错误码、版本和原请求，不盲目换键重做。成功后复查单据和相应流水，报告单号与实际结果。

## 销售

除创建外，表中命令均带 `sales_order_id` 和上述公共字段。履约与收款独立，按实际发生顺序执行。

| 命令 | 业务字段和前提 |
| --- | --- |
| `POST /api/agent/orders/create/` | 客户 `customer_id` 或散客 `customer_name`、完整 `items`、`transport_payer` 和 `customer_transport_fee_cny`。公司承担用 `company` 和零元。草稿不占库存 |
| `POST /api/agent/orders/update/` | 只改可编辑草稿。提交完整快照，地址变更另带版本 |
| `POST /api/agent/orders/confirm/` | 确认后按 FIFO 预留现货，库存不足则回滚。预售校验来源额度，到货后自动预留 |
| `POST /api/agent/orders/ship/` | 整单出库，确认收入与批次成本。核实来源、批次到货及预留日期，无需另做备货 |
| `POST /api/agent/orders/receive/` | 每笔实际到账传正数 `amount_cny`，精确到分，及启用的人民币 `fund_account_id`。可分次、跨账户，单笔不超过当前剩余待收。待核实截图不能当到账 |
| `POST /api/agent/orders/cancel/` | 取消已确认且未出库订单，释放预留。已有实收时另办退款 |
| `POST /api/agent/orders/return/` | 符合整单退货条件时带 `reason`，按原分配恢复库存。分批单不能走此路径 |
| `POST /api/agent/orders/refund/` | 取消或退货后处于 `refund_pending` 时，按原账户和科目一次退清有效实收。差额退款另走余货流程 |
| `POST /api/agent/orders/transport-cost/` | 出库后的实际支出传 `actual_cost_cny`、人民币 `fund_account_id`。已按批或集中登记的支出不得再记 |

**商品行**　盒装示例为 `{"cigar_id":12,"sale_unit":"box","sale_quantity":1,"box_size":25,"unit_price":"6500.00","fulfillment_type":"in_stock"}`。单价按人民币每销售单位填写。预售改为 `preorder` 并提供 `source_purchase_order_id`。用 `GET /api/sales/preorder-sources/{id}/` 查额度，数量按支计，包装须匹配。

**分批出库**　员工工作台使用 `POST /api/sales/orders/{id}/dispatch/`，按[分次出库规则](sales-shipment-workbench.md)核对 `expected_revision`、`items` 和实际日期。部分出库后状态仍可能是 `confirmed`，后续只处理余货。不能再调整单出库。

### 收货地址

创建时省略 `shipping_address` 会使用关联客户的默认地址。没有默认地址时留空。原客户的草稿更新省略该字段时保留原快照，更换客户时重新取默认地址。草稿显式更新地址时必须传入 `expected_revision`，值取自上次读取的 `draft_revision`。

- 传 `null` 明确清空地址，传 `{"address_id": 12}` 选择该客户的有效地址。
- 手填示例为 `{"recipient_name": "张先生", "phone": "+7 000 000 0000", "address": "示例街 1 号"}`。仅在客户明确需要时，在对象中加 `save_to_book: true` 保存到地址簿，可同时加 `is_default: true` 设为默认。
- 收货信息仅用于内部履约，不写入可能向客户展示的订单备注。首次出库后收货地址锁定。

## 采购与库存

**正式进货按草稿、付款、到货三步核实。** 采购价按卢布和实际包装填写，人民币成本取付款时的账面成本。供应商或单价不明时先核实，不用库存调整代替采购。

| 步骤 | 接口和字段 |
| --- | --- |
| 建草稿 | `POST /api/agent/purchase-orders/create/` 带 `supplier_id`、`items` 和公共字段。此时不增加库存 |
| 改或取消草稿 | `POST /api/agent/purchase-orders/update/` 或 `POST /api/agent/purchase-orders/cancel/`。传 `purchase_order_id`、从 `version` 取得的 `expected_version`，更新时附完整 `items` |
| 已实际付款 | 员工会计接口 `POST /api/accounting/purchases/{id}/pay/`，传 `rub_account_id` 和付款 `business_date`，确认进入在途 |
| 已实际到货 | 员工会计接口 `POST /api/accounting/purchases/{id}/receive/`，传到货 `business_date`。只对已付款在途单整单入库，核对批次、流水和预售预留 |
| 撤回到货 | `POST /api/agent/purchase-orders/reverse-receive/` 传 `purchase_order_id` 和 `reason`。仅限符合撤回条件的未使用整单，原付款保留 |

采购明细示例，整盒填每盒价格，散支填每支价格。

```json
[
  {"cigar_id":12,"box_size":25,"box_quantity":1,"unit_price_rub_per_box":"25000.00"},
  {"cigar_id":33,"purchase_unit":"stick","quantity":3,"unit_price_rub_per_stick":"900.00"}
]
```

[会计接口](../accounting/views.py)使用登录操作人和请求头 `Idempotency-Key`，付款和到货各用独立键。员工工作台权限和审计要求单独核实，不能直接套用 Agent 请求体或冒用员工身份。

**兼容入口的日期限制**　`POST /api/agent/purchase-orders/receive/` 传 `purchase_order_id`。该入口未转发请求中的 `business_date`，[服务](../cigars/services.py)会取草稿业务日，缺失时取莫斯科当天。与实际到货日不符时勿用。

### 盘点调整

- `POST /api/agent/stock/adjust/` 传 `cigar_id`、非零支数 `quantity_delta` 和 `reason`。注明数量、原因和成本依据。盘盈核对每支 `unit_cost_cny`，盘亏核对 `batch_id` 和可用数量，不得形成负库存。
- `POST /api/agent/stock/adjust/reverse/` 传原调整的 `adjustment_id` 和 `reason`，不能用批次 ID 猜测原动作。

## 同单添加配件

员工在 `GET /api/accessories/` 读取档案、价格和可用量。按货号或内部编码核对原图后，将配件行加入现有采购草稿或销售草稿的 `items`。以下 ID 仅作示例。

采购行的单价为含税卢布。

```json
{"accessory_id": 42, "purchase_unit": "piece", "quantity": 2, "unit_price_rub_per_piece": "3200.00"}
```

销售行的单价为每件人民币成交价。

```json
{"accessory_id": 42, "sale_unit": "piece", "quantity": 2, "unit_price": "420.00"}
```

配件行不传雪茄 ID、盒规或支数。预售行另传 `fulfillment_type=preorder` 与 `source_purchase_order_id`。单据沿用原有操作人、幂等键、业务日期和审计要求。首次导入见[发票核对与试跑](unified-accessories.md)。
