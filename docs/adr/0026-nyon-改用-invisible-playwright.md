# 0026 — Nyon 改用 invisible-playwright 直连

**状态：** 已采纳
**日期：** 2026-12-25
**决策者：** 板儿面
**取代：** [0001](0001-nyon-独立-chromium-绕过-cloudflare.md)

## 背景

LCDH Nyon 迁站后，共用 CDP Chrome 9222 和独立 Chromium + playwright-stealth 访问分类页均返回 Cloudflare 403 验证页。本机没有 IPv6，普通 Chrome 会卡在 `Just a moment...`；代理节点也被 Cloudflare 直接拦截。

## 决策

- Nyon 分类采集改用 `invisible-playwright==77.66.0`（补丁 Firefox，内置指纹伪装）。
- 使用 `InvisiblePlaywright(headless=True)` 启动私有虚拟显示，直连不挂代理；cron 环境不需要额外设置 `DISPLAY`。
- 首次导航遇到 `cf-mitigated: challenge` 时等待验证后的 200 主文档响应，最长约 60 秒；持续挑战、403、429 或非法跳转仍然停止本轮，不导入或推送。
- 保持每页 12 秒节奏、逐页摘要和断点校验不变。分类目录仍由 `tools/collect_nyon.py --tracker` 产出，再交给现有 Nyon v2 批量导入与推送。

## 后果

- 采集机虚拟环境需要安装 `invisible-playwright`；首次使用会下载补丁 Firefox 和 GeoIP 数据到用户缓存。依赖版本已写入 `requirements.txt`，价格采集预检会核验导入。
- 该库为独立浏览器进程，实测完整 29 页约 666 秒；采集时限调整为 770 秒，总预算仍低于调度上限 900 秒。
- 旧的 `LCDHNyonScraper.scrape_catalog` CDP 路径不属于正式定时任务；正式入口始终使用分类目录导出。

## 参考

- `tools/collect_nyon.py` — `public_browser()`、`read_page()`
- `price_tracker/nyon_catalog.py` — 核验与批量入库
