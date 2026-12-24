# CigarDomTabaka 前端

[项目首页](../README.md) · [文档索引](../docs/README.md) · [Agent 约定](../AGENTS.md)

## 找到页面

| 页面 | 路由 | 入口 |
| --- | --- | --- |
| 公开商城 | `/`、`/catalog`、`/brand/:slug`、`/cigar/:id/:slug?` | [商城客户端](src/storefront/client.tsx) · [首屏与跳转约定](../docs/storefront-spa-contract.md) |
| 员工目录与定价 | `/library`、`/prices`、`/prices/manage`、`/prices/alerts` | [应用路由](src/App.tsx) |
| 采购与销售 | `/inventory`、`/inventory/purchases`、`/sales`、`/sales/customers` | [业务路由](src/pages/businessRoutes.ts) |
| 会计与月报 | `/accounting`、`/accounting/day1`、`/accounting/reports/monthly`、`/accounting/reports/contributions` | [业务路由](src/pages/businessRoutes.ts) |
| 创建和查看临时文档 | `/privnote`、`/p/:token` | [应用路由](src/App.tsx) · [业务规则](../docs/context/privnote.md) |

员工工作台走 [React SPA](src/main.tsx)。公开商城首访返回预渲染 HTML，随后由 React 接管交互。改动商城时同时检查直达、站内跳转、语言切换和真实 404，详见 [ADR 0023](../docs/adr/0023-storefront-prerender.md)。改全局导航要同时检查桌面导航和移动底栏。

## 本地开发

按[根目录说明](../README.md#本地启动)安装依赖并启动 Django。在另一个终端从仓库根目录运行以下命令，访问 Vite 输出的本地地址。

```bash
source .venv/bin/activate
cd frontend
npm run dev
```

[Vite 配置](vite.config.js)将 `/api`、`/media`、`/privnote` 和 `/p` 代理到 `127.0.0.1:8000`。检查 Django 实际加载的资源时先构建，再从 8000 端口访问。

## 验证

在 `frontend/` 内按改动选择命令。

```bash
npm run typecheck
npm run lint
npm run test:run
npm run build
```

[构建脚本](package.json)先生成响应式图片，再检查类型、构建浏览器资源和[商城渲染器](storefront.ssr.config.ts)，并生成错误页。输出在 `static/frontend/`，不要手改或提交。
