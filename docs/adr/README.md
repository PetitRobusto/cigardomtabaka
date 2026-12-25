# 架构决策索引

[文档索引](../README.md) · [业务词典](../../CONTEXT.md) · [Agent 操作指南](../agent-api-inventory-guide.md)

按主题查决策缘由。原文保留当时的范围，以下标明后续变更。查今天能做什么还要核对对应命令和测试。

## 销售与履约

- [0012 销售明细与库存分配](0012-sales-order-item-stock-allocation.md)
- [0013 现货与预售](0013-preorder-vs-in-stock-sale.md)
- [0014 混合订单](0014-mixed-sales-order-fulfillment.md)　一次收款的假设已由 0021 取代
- [0015 单一订单状态](0015-simple-sales-order-status.md)　已由 0021 取代
- [0021 分次收款与独立履约](0021-sales-partial-receipts.md)　按有效实收和剩余金额跟进
- [0022 采购来源预售](0022-purchase-preorder-fulfillment.md)　保留来源与实际分配的区别。部分出库看[分次出库](../sales-shipment-workbench.md)

## 库存与 Agent 命令

- [0025 雪茄与配件共用库存和订单](0025-accessories.md)

- [0010 库存流水事实来源](0010-stock-movement-source-of-truth.md)
- [0011 Agent 使用业务命令](0011-agent-command-api.md)
- [0016 订单事件](0016-order-event-log.md)
- [0017 写命令幂等](0017-agent-command-idempotency.md)
- [0018 采购整单入库](0018-agent-purchase-receiving-command.md)　初版草稿和付款流程已变化，操作看[采购与库存](../agent-api-inventory-guide.md#采购与库存)

## 资金与分红

- [0019 已付分红登记](0019-paid-dividend-records.md)　个人领取和补领见 0020
- [0020 按个人实领登记分红](0020-dividend-individual-receipts.md)
- [0024 其他收入原币收款与人民币核算](0024-other-income.md)

## 页面与环境

- [0005 Privnote 单表与类型](0005-privnote-单表设计.md)
- [0006 React SPA 与 Django 入口](0006-django-react-混合架构.md)　公开商城入口由 0023 修订
- [0023 三语商城预渲染](0023-storefront-prerender.md)　首访预渲染，站内增强跳转
- [0007 开发与生产数据库隔离](0007-开发生产双数据库.md)

## 价格采集

- [0001 Nyon 独立浏览器](0001-nyon-独立-chromium-绕过-cloudflare.md)　已被 0026 取代
- [0002 共用 CDP 浏览器](0002-cdp-浏览器共用.md)
- [0003 价格去重容差](0003-去重容差统一.md)
- [0004 名称匹配](0004-rapidfuzz-雪茄名匹配.md)
- [0008 抓取并行与串行推送](0008-并行策略-2worker.md)
- [0009 统一价格写入](0009-price-snapshot-ingestion.md)
- [0026 Nyon 改用 invisible-playwright 直连](0026-nyon-改用-invisible-playwright.md)　补丁 Firefox 绕过 Cloudflare 验证
- [原币存储规范](../adr-price-storage-currency.md)　早期未编号的价格决策。
