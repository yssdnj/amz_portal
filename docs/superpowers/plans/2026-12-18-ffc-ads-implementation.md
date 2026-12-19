# 全流域广告 FFC 实施计划

1. **v1 报表字段核验**：完成 `converted_products` 报表字段探测，确认字段集合无 400 报错。
2. **MySQL 表结构落盘 (`D:\python\amazon_ads_api\sql\022_ffc_local_sync.sql`)**：创建 11 张 `ffc_*` 表（活动/素材/投放快照、3 张按天报表、任务与同步审计表）。
3. **FFC 同步模块与 CLI (`D:\python\amazon_ads_api`)**：
   - 新增 `amazon_ads_api/api/report/ffc/{__init__.py,specs.py,repository.py}`。
   - 新增 `amazon_ads_api/business/ffc_sync.py` 与 `scripts/ffc_local_sync.py`（支持 `schema`, `snapshots`, `reports`, `date`, `range`, `refresh`）。
   - 新增 `scripts/run_daily_ffc_sync_windows.ps1` 与 `scripts/install_daily_ffc_sync_windows.ps1`（暂不注册计划任务）。
   - 新增并运行 `tests/test_ffc_local_sync.py`。
4. **一次性历史补数 (`2026-10-01` 至 `2026-12-17`)**：
   - 执行 `schema` 初始化建表、`snapshots` 同步当前活动/商品/素材/否定投放、`range` 分片回补全部按天报表并核验 MySQL 行数与汇总金额。
5. **Portal 后端 (`d:\python\amz_portal\ffc\`)**：
   - 实现 `schema.sql`, `store.py` (双引擎 MySQL/SQLite + `CatalogStore` 父体 ASIN/产品线关联), `routes.py`（只读 `/api/ffc/*`）。
   - 在 `portal.py` 注册路由，在 `tests/conftest.py` 增加隔离 fixture。
6. **Portal 前端 (`console/static/`)**：
   - 更新 `index.html`, `console.js`, `ads.js`, `console/page.py` 接入「全流域广告FFC」子菜单。
   - 新增 `ffc.css` 与 `ffc.js`（列表页、4 指标 SVG 趋势图、父体 ASIN 分组视图、自定义列弹窗、导出、活动详情页与推广/转化商品完整明细）。
7. **全量测试与验收**：
   - 编写 `d:\python\amz_portal\tests\test_ffc.py`，执行 `pytest` 覆盖 `test_ffc.py`, `test_ads.py`, `test_console.py`，执行 `node --check` 校验 JS 语法，并用真实 MySQL 数据核验 API 返回。
