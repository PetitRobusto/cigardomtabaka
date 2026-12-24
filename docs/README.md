# 项目文档索引

[项目首页](../README.md) · [Agent 工作约定](../AGENTS.md) · [业务词典](../CONTEXT.md) · [架构决策](adr/README.md)

## 按任务查

| 任务 | 操作和验证 | 业务口径 |
| --- | --- | --- |
| 本月赚了多少、利润为何变化 | [财务查询 Skill](../.agents/skills/cigar-finance/SKILL.md) · [查询接口](../.agents/skills/cigar-finance/references/api.md) | [利润与月报](context/reports.md) |
| 追欠款、核对发货和收款 | [分次出库](sales-shipment-workbench.md) · [Agent 销售命令](agent-api-inventory-guide.md#销售) | [销售](context/sales.md) |
| 追采购批次、入库、查库存 | [采购与库存命令](agent-api-inventory-guide.md#采购与库存) | [采购与库存](context/inventory.md) |
| 查汇率、成本、借款、费用和分红 | [资金决策](adr/README.md#资金与分红) | [资金与会计](context/accounting.md) |
| 查价、定价、排查采集 | [定价](product-pricing.md) · [价格详情 API](price-detail-api.md) · [采集运维](price-tracker-reliability.md) | [商品与价格](context/catalog.md) |
| 客户报价、收款链接 | [前端页面](../frontend/README.md) · [收款流程设计](payment-workflow-design.md) | [Privnote](context/privnote.md) |
| 维护公开商城 | [应用整合](storefront-integration.md) · [页面跳转](storefront-spa-contract.md) · [图片](storefront-images.md) · [商城运维](storefront-operations.md) | [公开范围与预渲染](adr/0023-storefront-prerender.md) |
| 搜索、收录与排名 | 从 [SEO 计划](seo-roadmap.md)按任务编号查研究、验证和上线记录 | [公开商品范围](seo-14-public-catalog.md) |
| 开发、测试与发布 | [本地启动](../README.md#本地启动) · [前端验证](../frontend/README.md#验证) · [CI](../.github/workflows/ci.yml) · [部署](../deploy/README.md) | [授权边界](../AGENTS.md#安全边界) |

## 代码导航

| 改动 | 从这里找 |
| --- | --- |
| 站点入口与页面 | [Django 路由](../cigardomtabaka_backend/urls.py) · [React 路由](../frontend/src/App.tsx) · [员工路由常量](../frontend/src/pages/businessRoutes.ts) |
| 目录、认证、销售、采购、库存 | [cigars](../cigars/) · [Agent 命令](../cigars/agent_api.py) · [业务服务](../cigars/services.py) |
| 资金、Day 1、报表 | [accounting](../accounting/) · [工作台](../accounting/selectors.py) · [月报](../accounting/monthly_reports.py) |
| 价格、临时文档、商城 | [price_tracker](../price_tracker/) · [privnote](../privnote/) · [storefront](../storefront/) · [商城前端](../frontend/src/storefront/) |

## 历史设计与验收

这些文件解释当时的方案和验收范围。判断当前行为要核对实现和测试，判断线上状态要查部署与实测记录。计划本身不授予操作权限。

- **销售与采购**　[采购预售](purchase-preorder-fulfillment-plan.md) · [到货预留](preorder-arrival-reservation-plan.md) · [直接出库](preorder-direct-shipment-plan.md) · [分次收款](sales-partial-receipts-plan.md) · [撤回收款](sales-receipt-withdrawal-design.md)
- **会计与通知**　[净资产](accounting-net-assets-plan.md) · [其他收入](other-income-plan.md) · [临时文档访问](privnote-access-design.md) · [Telegram 通知](telegram-notifications-design.md)
- **商城**　[加载动画](loading-animation-brief.md) · [商城验收](storefront-review.md) · [Cohiba 试点](cohiba-seo-pilot.md) · [推广](cohiba-seo-rollout.md) · [进展](cohiba-plan-status.md)
- **发布记录**　[首页效果](releases/home-hero-effects-20261029.md) · [销售草稿](releases/sales-draft-items-20261103.md) · [SEO 阶段发布](seo-milestones-release-2026-10-29.md)

## 文档维护

业务定义只在 [CONTEXT.md](../CONTEXT.md) 和对应分册维护。Agent 工作流程放在 [AGENTS.md](../AGENTS.md)，业务写命令放在[操作指南](agent-api-inventory-guide.md)，财务只读字段放在 [Skill 参考页](../.agents/skills/cigar-finance/references/api.md)。新增决策登记到[决策索引](adr/README.md)并标明替代关系。新增专题从本页或对应专题入口链接，历史记录保留原地址。
