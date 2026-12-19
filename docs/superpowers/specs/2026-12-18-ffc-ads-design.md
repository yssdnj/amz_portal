# 全流域广告 FFC (Full-Funnel Campaigns) 设计规格

## 1. 背景与目标
在 `amz_portal`「广告管理」菜单下新增只读子菜单 **「全流域广告FFC」**，基于本地 MySQL `amazon_ads_db`（与 SP/SB 同库，由 `D:\python\amazon_ads_api` 经 Amazon Ads API v1 同步落库）展示全流域广告活动、趋势图、推广的商品、达成转化的商品以及按**父体 ASIN (`parent_asin`)** 与**产品线 (`product_line`)** 分组汇总的效果报表。

- **第一版范围**：纯只读查看、筛选、分组、排序、导出；不包含创建、编辑、暂停、调预算等写操作。
- **站点范围**：当前 Amazon 仅开放 **US**（`profile_id: 411773750468707`，`ads_account_id: amzn1.ads-account.g.1paidlt9ionlm0gole6ryafb6`），本次先补齐 US 历史数据（`2026-10-01` 至昨日 `2026-12-17`）；数据库与前后端均预留 `country_code` / `profile_id` / `marketplace_code` / `currency_code` 字段与站点筛选入口，便于后续扩展 UK (`1933207301971003`) 与 DE (`2660206361553636`)。

## 2. 数据架构与 MySQL 库表设计 (`amazon_ads_db`)
在 `D:\python\amazon_ads_api\sql\022_ffc_local_sync.sql` 中新增 11 张 `ffc_*` 表：

1. `ffc_campaign_settings`：活动快照表（`country_code`, `profile_id`, `ads_account_id`, `campaign_id`, `campaign_name`, `ad_product`, `state`, `delivery_status`, `budget_amount`, `budget_type`, `budget_currency`, `start_date`, `end_date`, `goal`, `bidding_strategy`, `raw_json`, `synced_at`）。
2. `ffc_campaign_product_assets`：活动当前在投商品与绑定素材快照（`campaign_id`, `asin`, `marketplace_code`, `asset_id`, `asset_version`, `raw_json`）。
3. `ffc_creative_assets`：Creative Assets API 素材详情快照（`asset_id`, `asset_version`, `asset_name`, `asset_sub_types_json`, `asset_status`, `file_url`, `width`, `height`, `raw_json`）。
4. `ffc_targeting_settings`：否定投放/定向快照（`target_id`, `campaign_id`, `ad_group_id`, `target_level`, `negative`, `expression_type`, `match_type`, `target_value`, `state`, `raw_json`）。
5. `ffc_daily_campaign_reports`：按天活动效果报表（`report_date`, `country_code`, `profile_id`, `campaign_id`, `campaign_name`, `budget_currency`, `impressions`, `viewable_impressions`, `clicks`, `total_cost`, `sales`, `long_term_sales`, `purchases`, `units_sold`, `detail_page_views`, `add_to_cart`, `branded_searches`, `brand_store_page_views`, `new_to_brand_purchases`, `new_to_brand_sales`, `new_to_brand_add_to_cart`, `new_to_brand_branded_searches`, `new_to_brand_detail_page_views`, `row_identity_key`, `raw_json`）。
6. `ffc_daily_advertised_product_reports`：按天推广商品效果报表，保留 `advertised_asin = ''` 且 `is_brand_or_multi = 1` 的品牌/多产品行（`—`）。
7. `ffc_daily_converted_product_reports`：按天达成转化商品效果报表（含 `converted_asin`, `product_relevance` 等指标）。
8. `ffc_report_jobs`：v1 异步报表任务幂等表（`report_type`, `country_code`, `date_from`, `date_to`, `report_id`, `status`, `download_url`, `row_count`）。
9. `ffc_report_job_attempts`：报表拉取重试审计表。
10. `ffc_daily_sync_runs`：每日同步批次表（`sync_mode`, `target_date`, `window_days`, `status`）。
11. `ffc_daily_sync_stage_runs`：各阶段耗时与状态审计表。

## 3. 同步与补数机制 (`D:\python\amazon_ads_api`)
- 统一经由 `AmazonAdsClient` 调用：
  - `/adsApi/v1/query/campaigns`（`adProductFilter: {"include": ["FULL_FUNNEL"]}`）
  - `/adsApi/v1/query/targets`（`adProductFilter: ["FULL_FUNNEL"]`）
  - `GET /assets?assetId=...&version=...`（`CreativeAssetsAPI`）
  - `/adsApi/v1/create/reports` + `/adsApi/v1/retrieve/reports`（带 `adProduct.value = FULL_FUNNEL` 过滤与 429 指数退避，以及流式 S3 CSV 下载）。
- **分片补数**：支持 `range --start-date 2026-10-01 --end-date 2026-12-17`，按最多 31 天分片提交并轮询入库。
- **D-8 归因期刷新**：支持 `refresh` 模式重拉最近 8 天报表并幂等 upsert。
- **定时脚本**：编写 `run_daily_ffc_sync_windows.ps1` 与 `install_daily_ffc_sync_windows.ps1`，第一阶段暂不注册 Windows 计划任务，待验收后启用。

## 4. `amz_portal` 后端接口设计 (`ffc/`)
- `FfcStore` 同时支持 MySQL (`amazon_ads_db`) 与 SQLite（用于单元测试隔离）。
- 关联 `CatalogStore` (`sku_master_sp` + `sku_manual_meta` + 最长前缀规则) 补全 `parent_asin`、`product_line`、SKU/品名；对于空 `advertised_asin` 行统一归入 `parent_asin = "__BRAND_OR_MULTI__"`（前端显示 `— 品牌/多产品广告`）。
- 只读 API 路由（受 `require_full_access` 保护）：
  - `GET /api/ffc/summary`：列表页顶部总览与日级趋势序列（支持 `country_code`, `start_date`, `end_date`, `search`, `state`, `product_line`, `parent_asin`）。
  - `GET /api/ffc/campaigns`：活动列表及衍生指标（CTR, CPC, CPA, ROAS, VCPM, VTR, NTB 占比等）。
  - `GET /api/ffc/parent-asins`：按 `parent_asin` 分组汇总，支持展开下属 child ASIN / SKU 表现与关联活动明细。
  - `GET /api/ffc/campaigns/{campaign_id}`：单个活动详情（元数据、7 项概览卡 + sparklines、趋势序列、推广商品 Top 预览、转化商品 Top 预览、当前素材快照、否定投放）。
  - `GET /api/ffc/campaigns/{campaign_id}/advertised-products`：活动推广商品完整明细（含 `—` 行）。
  - `GET /api/ffc/campaigns/{campaign_id}/converted-products`：活动达成转化商品完整明细。
  - `GET /api/ffc/export`：CSV 导出（支持活动列表与父体 ASIN 分组视图）。

## 5. 前端 UI 设计 (`console/static/ffc.js` & `ffc.css`)
- 侧边栏「广告管理」下保留「广告漏斗分析」，新增「全流域广告FFC」（`data-subtab="ffc"`），切换到 `ffc` 时隐藏 `#ads-open-new-tab`。
- **列表页**：
  - 顶部站点预留选择器（默认 US，预留 UK/DE 禁用提示或空数据占位）、日期范围选择器（9 个快捷预设 + 自定义起止日期）、筛选条（状态、产品线、父体 ASIN、名称搜索）。
  - **可切换 4 指标多 Y 轴纯 SVG 趋势图**（参考亚马逊后台，默认 总成本 / 销售额 / 购买量 / ROAS，可下拉切换任意指标并展示 hover tooltip）。
  - **视图切换**：「按活动查看」与「按父体 ASIN 分组查看」（支持展开查看下属子 ASIN/SKU 与活动分布）。
  - **自定义列弹窗**（按指标分类 Tab + 搜索 + 已选列拖拽/置顶/移除）与 **CSV 导出**。
- **活动详情页**（点击活动名称进入）：
  - 面包屑返回、活动元信息条、7 项概览卡（含 sparkline）、4 指标趋势图、并排「推广的商品」与「达成转化的商品」卡片，以及「显示详情」进入完整商品明细视图（含官方提示横幅与 `—` 品牌/多产品行）。
