# 跨境运营中台架构蓝图与阶段 1 设计说明

## 一、定位与原则
- **定位**：在 `amz_portal` 基础上演进为**轻量插件式跨境运营中台**，不推倒重开，不重写正常运转的业务工具。
- **团队与范围**：3 人团队（管理员 + 运营）；覆盖 Amazon（含领星 ERP、SIF、西柚、Sorftime、卖家精灵）、TikTok（官方 OpenAPI + Sorftime TikTok）、1688 供应链与社媒洞察，预留 Shopify 与 Instagram。
- **核心模式**：**薄核心 + 两类轻量插件**
  1. **跨进程/跨协议数据源与业务插件**：通过 `registry/projects.json` 声明平台、分层、类型（`web` / `client` / `mcp` / `job`）、接入方式（`API` / `MCP` / `Web`）与数据血缘。
  2. **进程内能力插件**：中台管理功能以 `register(app, ...)` / `install_*_routes(app, ...)` 形式挂载到 FastAPI 壳子上（如 `backfill/`、`console/`）。

## 二、业务分层模型（按「私域授权 vs 公域公共」划分）

1. **01 店铺授权数据（高敏私域 + 官方类目）**
   - `Amazon SP API`（Web + API + MCP）：除广告外几乎所有官方业务与类目数据；
   - `Amazon Ads API`（Web + API）：官方广告数据；
   - `领星 ERP`（Client + API + MCP）：卖家后台授权给领星的聚合数据；
   - `TikTok Shop OpenAPI`（Web + API）：官方卖家授权店铺与市场数据。
2. **02 第三方公共数据（无店铺隐私，重点管额度）**
   - `西柚 xydc`（Web + API + MCP）、`Sorftime API`（Web + API + 4 个 MCP：`sorftime_amazon` / `sorftime_tiktok` / `sorftime_1688` / `sorftime_social`，覆盖 7 平台共用积分池）、`SIF`（MCP）、`卖家精灵`（MCP）。
3. **03 自研业务工具**
   - `广告漏斗分析`（底层源自 Amazon Ads API）；
   - `选品开发`（底层源自 Sorftime Amazon + Sorftime 1688 MCP）；
   - `产品列表`（**待重构**：计划基于 Amazon SP API + 领星 API 重建为 SKU 主数据中心）；
   - `运营工具箱`（**暂保留**：后续按需迁移高频功能入中台）。
4. **04 Harness 与 Agent（规划中）**
   - Harness 底座：Skill 库（`.agents/skills`）、MCP 额度监控、任务记录与操作审计；
   - Agent 层：只读巡检 → 草稿提案 → 经营写入（人工确认 + 回读 + 可回滚）。

## 三、API 与 MCP 分工原则
- **大批量定时同步落 MySQL → 用 API**：稳定、分页可控、不截断（如 SP API、Ads API、领星财务/利润同步、TikTok 订单与市场采集、Sorftime 批量扫类目）。
- **AI 分析 / 临时查数 / 查额度 / 轻量按需调用 → 用 MCP**：免写签名鉴权、人与 AI 共用（如 SIF、卖家精灵、1688 以图搜货、Reddit/Quora 痛点挖掘、领星临时单品诊断）。

## 四、三级权限与五阶段路线图
- **权限**：只读（全员，`howgo05` 仅限选品与 TikTok）｜常规写（启停/补数/跑任务，管理员+`howgo04`，记审计）｜高危写（重载网关/改计划任务/Agent 写入，仅管理员二次确认）。
- **路线图**：
  1. **阶段 1（已完成）**：`registry/` 统一注册中心 + `console/audit.py` SQLite 审计 + `/console/` 分层控制台 v1。
  2. **阶段 2**：单机可靠性与数据层治理（`/healthz`、Windows 重启与自拉起、数据新鲜度热力图、MCP/第三方额度监控、飞书告警）。
  3. **阶段 3**：核心主数据重构（基于 SP API + 领星 API 重构「产品列表 / SKU 主数据中心」+ 统一核心指标口径）。
  4. **阶段 4**：Harness 底座与动态接入（Skill 库面板、通用任务中心、可视化网关生成 + `nginx -t` 校验）。
  5. **阶段 5**：Agent 层（先单个只读巡检 Agent，再按三级授权逐步演进）。
