# CigarDomTabaka

莫斯科烟草之家。公开商城展示三语商品与门店信息，员工工作台管理目录、外部价格、采购库存、销售履约、公司资金和客户临时文档。

[文档索引](docs/README.md) · [业务词典](CONTEXT.md) · [Agent 约定](AGENTS.md) · [架构决策](docs/adr/README.md) · [部署](deploy/README.md)

| 我要做什么 | 从这里开始 |
| --- | --- |
| 查利润、回款、待收或已售商品的采购时间 | [财务查询 Skill](.agents/skills/cigar-finance/SKILL.md) |
| 让 Agent 下单、收款、入库 | [Agent API 操作指南](docs/agent-api-inventory-guide.md) |
| 修改页面、找业务路由 | [前端开发](frontend/README.md) · [后端路由](cigardomtabaka_backend/urls.py) |
| 维护商城和搜索收录 | [商城运维](docs/storefront-operations.md) · [SEO 计划](docs/seo-roadmap.md) |

## 本地启动

从仓库根目录运行。与 [CI](.github/workflows/ci.yml) 一致，使用 Python 3.12 和 Node.js 20。后端为 Django 和 SQLite，前端为 React、TypeScript 和 Vite。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
(cd frontend && npm ci)
test -e .env || cp .env.example .env
```

在本机 `.env` 中设置独立的 `DJANGO_SECRET_KEY` 和 `DJANGO_DEBUG=True`。**运行迁移前确认开启 DEBUG**，开发库是 `cigars_dev.db`，关闭 DEBUG 会使用 `cigars.db`。不要提交密钥、数据库、媒体或构建产物。

```bash
export DJANGO_DEBUG=True
python manage.py migrate
(cd frontend && npm run build)
python manage.py runserver
```

打开 <http://127.0.0.1:8000/>。需要热更新时按[前端说明](frontend/README.md#本地开发)另起 Vite。

## 本地验证

优先运行受影响的测试。以下命令覆盖后端全量检查，前端命令见[前端验证](frontend/README.md#验证)。

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test cigars privnote accounting cigardomtabaka_backend storefront \
  --settings=cigardomtabaka_backend.settings_test --parallel=1
python -m pytest -q price_tracker/tests --nomigrations
```

CI 将 Django 测试拆为普通组和两组迁移测试。新增迁移测试同时标记 `migration` 和 `migration-inventory` 或 `migration-other` 中的一项。`CiPartitionTests` 检查每项测试恰好运行一次。只有价格采集行为测试跳过迁移。

## 发布

PR 和推送到 `main` 都触发 CI。**推送到 main 会在 CI 通过后触发生产部署**。Agent 默认不推送，授权和验证要求见 [AGENTS.md](AGENTS.md)。部署流程、准确提交 SHA 和制品核验见[部署指南](deploy/README.md)。
