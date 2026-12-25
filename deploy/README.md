# cigardomtabaka.com 部署指南

[项目首页](../README.md) · [文档索引](../docs/README.md) · [CI](../.github/workflows/ci.yml) · [商城运维](../docs/storefront-operations.md)

Agent 执行前遵守[部署授权边界](../AGENTS.md#安全边界)。推送到 `main` 会在 CI 成功后触发生产部署。

| 环境 | 配置 |
| --- | --- |
| 服务器 | 103.110.65.50 (Ubuntu 24.04 LTS) |
| 用户 | jason (sudo) / root |

## 价格采集机需要单独验收

GitHub Deploy 更新 VPS 上的接收端。两条 Hermes 采集任务在本地运行，发布后另核对入口、运行环境和源码。先查 CI、Deploy 的成功提交，再从 VPS 只读取得实际版本。以下检查不会修改任务、访问商家或推送数据。

```bash
sha=$(ssh -o BatchMode=yes jason@103.110.65.50 'cd /opt/cigardomtabaka && git diff --quiet HEAD && git rev-parse HEAD')
python3 deploy/check_price_workers.py "$sha"
python3 deploy/check_price_workers.py "$sha" --require-pinned
```

第一项从两个实际启动脚本解析目录，对照本地 Git 中该提交的采集代码和 Django 模块，检查 Playwright、开发库和共享锁。严格检查额外要求两个任务共用以完整 SHA 命名的发布目录，里面的 `.price-release` 只有一行完整 SHA，且不依赖开发工作树。两个命令都需要本地已有该提交对象。检查通过只说明所检查的文件和路径一致，不保证商家可访问或全部依赖已正确配置。

严格检查失败时先核对差异。获得切换授权后，在采集机准备相同 SHA 的独立发布目录，保留虚拟环境、开发库、接收端配置和原锁。整点任务还需能读取仅属主可读写的 `tools/.price_tracker.env` 常规文件，不能使用软链接。保留原有时间和上一版入口。定时脚本用 `cd -P` 进入发布目录，分别调用 `exec /bin/bash tools/run_price_pipeline.sh hourly` 和 `exec /bin/bash tools/run_price_pipeline.sh nyon`。切换后再核对运行日志里的版本、接收确认数和两项任务各自的结果。未切换前不能仅凭 VPS 部署成功判定采集端已更新。

## 一、已完成的服务器配置

- ✅ UFW 防火墙：22/80/443 开放
- ✅ Fail2ban：SSH 防爆破
- ✅ Nginx + Gunicorn (systemd)
- ✅ HTTPS (Let's Encrypt, 自动续期)
- ✅ GitHub Actions CI/CD（push main 后，只有 CI 全绿才自动部署）

自动部署链路：

```text
push main → CI 全绿 → Deploy production → /opt/cigardomtabaka
```

CI 并行运行普通后端测试、两组迁移测试和前端检查；各后端组内部保持单进程。
前端 job 检查 TypeScript、ESLint、Vitest 并构建 production 产物。任意一组失败都会阻止 production 部署。
原有 `test` required check 保留为三个后端分组的汇总门禁。

Deploy 仅接受本仓库 `push/main` 的成功 CI，固定使用该 run 的提交 SHA 和前端 artifact；
如果 `main` 已前进，则跳过旧 CI 的部署。
前端完整目录（含 `.vite/manifest.json`）打包为 `frontend.tar.gz`，随附 commit 和 SHA-256 元数据，
artifact 名为 `frontend-<commit SHA>`，保留 7 天。Deploy 按触发 CI 的 run ID 下载，
在 runner 和 VPS 上校验提交、摘要、manifest 与引用资源，校验失败会在修改生产代码或数据库前退出。
VPS 使用独立 run/attempt 暂存目录，安装时先验证并解包到同文件系统，替换失败恢复旧目录；
安装成功后仍执行 `collectstatic`，不再在 VPS 上运行 `npm ci` 或前端构建。

商城制品还必须包含 SSR 直接引用的启动脚本、favicon 与品牌图片，不能仅凭 manifest
完整判断资源齐全。获准启用商城后，用独立只读验收核对公开响应：

```bash
python3 deploy/verify_storefront_http.py https://cigardomtabaka.com \
  --www-origin https://www.cigardomtabaka.com
```

可用重复的 `--path` 参数补充实际品牌、商品和分页样例。检查返回非零时核查 JSON 报告，
不要把旧 SPA 的 200 响应视作 SEO 上线成功。此工具不启用商城、不重启服务、不写生产数据。
它也拒绝 sitemap 中的管理、私密、筛选或非规范地址，并检查 robots 的通用私密路径限制、
资源抓取规则和可抓取登录页的 noindex；robots 不再公布内部业务路径。

部署在替换代码前以 `www-data` 只读运行 `deploy/check_database_integrity.py cigars.db`，
检查 SQLite 外键完整性（包含已提交 WAL）。发现孤儿、数据库不可读或检查失败时停止；
不会再自动删除历史图片或价格记录。异常数据须单独诊断和获准修复，不能绕过门禁。
迁移和 collectstatic 显式使用 `DJANGO_DEBUG=False`，避免落入默认开发环境。

对于已经 enabled 或 active 的商城 worker，Deploy 会在替换代码前暂停它，
安装代码和制品后同步渲染，并用 `check_storefront_cache` 核对全部当前页面的实际内容、
构建哈希和稳定刷新版本；随后用 `check_storefront_sitemap` 对比实时 sitemap 与当前
可索引页面集合（含新发布商品），通过后才重启 Web、恢复 worker。缺失 URL、额外 URL、
重复 URL、非规范 URL 或 XML 异常都会阻止发布完成。命令只读取当前资格和真实 sitemap，
不会写入或伪造 XML；缺少必需翻译的商品仍为 noindex 并排除在 sitemap 外。
disabled 且 inactive 的 worker 不会被自动启用。失败报告具体阶段，不盲目启动新 worker；
需核实代码、迁移和缓存状态后处理，不把重启当作回滚。SSH 部署超时为 20 分钟。
预渲染期间旧 Web 继续服务；不兼容的缓存更新与 Web 重启间仍可能短暂返回 503。

工作流完成代表安装、适用的缓存门禁与服务重启成功。商城首次启用还必须完成
[商城发布验收](../docs/storefront-operations.md#发布验收门禁)，包括缓存代次、HTTPS www、HTTP 结果和回退准备。
单独核对刚发布商品时，可在已更新代码和数据库的环境运行
`manage.py check_storefront_sitemap --require-path /cigar/<id>/<slug>`；重复传入参数可核对多条路径。
该参数要求商品当前已发布、可索引且已进入实时 sitemap，缺翻译或仍为 noindex 时会失败。
发布门禁只保证本地 sitemap 与当前公开页面资格一致，不保证搜索引擎已抓取、收录或排名。
当前工作流不会安装 Nginx 模板、创建 worker 服务或自动启用商城。
`deploy/nginx-https.conf` 是按现有生产证书路径准备的 HTTPS 配置，包含 www 规范跳转；
仅在核对实际证书覆盖两个域名、备份现有配置并通过 `nginx -t` 后安装。


### 配件版本切换

首次升级至 0051 时，部署在切换代码前校验并提取已通过 CI 的配件迁移，在旧代码下执行。原有商品行继续使用雪茄外键，新增配件外键可空。失败时中止，避免新进程提前读取缺失的列。发布成功后才能另行按授权建档和创建采购草稿。

### 收货地址版本切换

首次从 0049 升级时，部署先从已验证的提交单独提取 0050，在旧代码下新增可空字段和地址表。迁移失败会在停止商城 worker 和替换代码前中止。重试时已有的迁移文件必须与该提交一致。历史订单不会回填。

更新时先保留原有 SPA 入口和样式，商城使用新构建进行预渲染。完成静态文件收集、商城检查和服务重启后，经 Gunicorn 本地就绪检查再原子切换到 CI 原始 manifest。若停在 `activate-spa`，先核对服务状态、静态资源和 `.vite/manifest.next.json`，通过同一已验证版本的 Deploy 重试。

## 二、GitHub Secrets

在仓库 Settings → Secrets and variables → Actions 添加：

| Secret | 值 |
|--------|-----|
| `SSH_HOST` | 103.110.65.50 |
| `SSH_PORT` | 22 |
| `SSH_USER` | root |
| `SSH_PRIVATE_KEY` | VPS deploy key 私钥 |

Deploy key 已添加到服务器 `~/.ssh/authorized_keys`。

## 三、服务管理

```bash
# 重启 Django
sudo systemctl restart gunicorn

# 重载 Nginx
sudo systemctl reload nginx

# 查看日志
journalctl -u gunicorn -f
tail -f /var/log/gunicorn/error.log
tail -f /var/log/nginx/access.log
```

## 四、手动部署

### SQLite 运行时权限

生产数据库及其 WAL/SHM 文件统一使用 `www-data` 组，并保持组可读写。
数据库所在目录 `/opt/cigardomtabaka` 设置 setgid（当前标准权限为 `2775`），
使维护用户创建的新文件继承 `www-data` 组。`jason` 已在该组中，但仅加入组
不会改变其新建文件的默认所属组。SQLite 创建 WAL/SHM 时沿用数据库文件的
权限，因此必须同时保证 `cigars.db` 组可读写；部署流程会维护这些条件。
不要递归修改整个仓库或 `.env` 的权限。

生产数据库的排查、备份脚本和 Django 数据库管理命令统一以 `www-data` 执行；
例如已获授权的迁移使用 `sudo -u www-data env DJANGO_DEBUG=False venv/bin/python manage.py migrate`。
只读排查使用 SQLite URI `file:/opt/cigardomtabaka/cigars.db?mode=ro`，
不要使用 `immutable=1` 绕过 WAL，否则可能读到过期状态。

权限修复后，用服务用户执行 `BEGIN IMMEDIATE; ROLLBACK;` 验证写锁，
不通过真实付款验证，也不删除 WAL/SHM 文件。权限修复不需要重启应用。

### 发布流程

优先在 GitHub Actions 中重新运行对应成功 CI 的 Deploy workflow，继续使用该 run 的准确 SHA 与 artifact。
若 artifact 已过期，重新运行该提交的完整 CI 以产生新的已验证 artifact；不回退到服务器临时构建。
旧提交不是当前 `main` 时仍会被过期检查拒绝；回滚应通过新的回滚提交并重新通过 CI。
手动生产操作仍需明确授权，不能用 `git pull main` 替代准确 SHA 的验证门禁。

## 五、环境变量

`.env` 文件位于 `/opt/cigardomtabaka/.env`：

```
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=<生产密钥>
LCDH_DL_PASSWORD=<刮刀密码>
TELEGRAM_BOT_TOKEN=<BotFather Token>
TELEGRAM_COMMANDS_ENABLED=False
PRIVNOTE_BASE_URL=https://cigardomtabaka.com
TELEGRAM_BUSINESS_CHAT_ID=-1003900174592
TELEGRAM_ERROR_CHAT_ID=8206776258
INTERNAL_SITE_URL=https://cigardomtabaka.com
```

主动通知仍只发往固定目标。负责人需要先主动私聊 Bot
一次，Bot 才能向该私聊发送故障告警。两个 Chat ID 已在 Django settings 中作为固定
默认值，服务器 `.env` 可覆盖；真实 Token 只保存在服务器 `.env` 或 CI secret 中。

### Telegram 员工助手（按需启用）

命令开关默认关闭，主动通知由 `TELEGRAM_NOTIFICATIONS_ENABLED` 独立控制。
经发布授权后，先发布支持现货报价的前后端，确认 Bot 没有 webhook 和其他 getUpdates 消费者。
核对内部群数字 ID、网站及 Privnote 公开网址，员工账号须启用、具备 staff 权限并绑定本人 Telegram 数字 ID。

在服务器 .env 设置 `TELEGRAM_COMMANDS_ENABLED=True`，按现有部署方式安装
[telegram-bot.service](telegram-bot.service)，重新加载 systemd 并启用该单实例服务。
Gunicorn 读取同一开关，重启后新通知才带「查看订单」。后续发布同时重启员工助手以加载新代码。
服务启动会注册私聊和指定群的命令，核验群内临时命令支持，发现 webhook 时退出并保留 webhook。服务为私聊设置默认命令菜单，设置失败会记录告警并继续接收命令。员工首次私聊发送 `/menu` 或 `/start` 时会单独设置该会话的菜单按钮。
确保机器人为群管理员，具备置顶权限。先在私聊检查 /menu，再用两名员工确认群内菜单只向点击人显示。
经授权并确认群里尚无入口时，执行一次 `venv/bin/python manage.py telegram_bot --publish-menu`，向指定内部群静默发送入口并置顶。记录命令输出的消息 ID。已有入口或置顶失败时，使用 `venv/bin/python manage.py telegram_bot --pin-menu 消息ID` 置顶原卡，重复发布会产生新卡片。两条命令均不会取消其他置顶，执行后直接退出。正常启动和重启不会发卡。
重新置顶保留原卡的按钮。旧卡可通过「打开工作菜单」进入新版工作台查看库存，新发布的卡片另有「查看库存」快捷按钮。
回退时停止并禁用该服务，将开关改回 False 后重启网站。命令菜单可能在客户端保留，已发出的现货链接仍依赖对应的前后端支持。
详见[命令、权限与通知范围](../docs/telegram-notifications-design.md)。
