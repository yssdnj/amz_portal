# 跨境运营中台需求与现有资产汇总

> 本文档仅记录已确认的业务需求、现有项目与数据源客观事实，以及外部参考链接。

---

## 一、核心目标与运行环境事实

| 项目 | 客观情况 |
|---|---|
| **业务目标** | 在一个统一后台中查看所有平台的业务运营数据与广告数据，替代在各官方后台之间频繁切换。 |
| **团队规模** | 共 3 人使用（管理员 + 运营同事）；另有受限账号 `howgo05`（仅可访问选品开发与 TikTok / 市场数据）。 |
| **业务范围** | 当前为 **Amazon** 与 **TikTok**；后续可扩展 **Shopify**、**Instagram** 等跨境相关平台。 |
| **现有入口** | `amz_portal`（FastAPI，端口 5000），运行在 MWL Windows 电脑，各业务项目位于同级目录，共用 8443 HTTPS 网关（`/amazon/*`）。 |

---

## 二、现有数据源与业务项目清单

### 1. 店铺授权数据（私域经营数据 + 官方类目行业数据）
经过卖家后台授权，涉及自家店铺订单、库存、广告花费与利润数据。

| 平台 | 名称 | 项目目录 / 端口 | 接入形式 | 数据说明 |
|---|---|---|---|---|
| **Amazon** | **Amazon SP API** | `amazon_sp_api` (`:5007`) | Web 服务 + API + MCP (`sp-api-workflow`) | 亚马逊官方卖家伙伴数据接口，覆盖除广告外几乎所有官方业务与类目数据。 |
| **Amazon** | **Amazon Ads API** | `amazon_ads_api` (`:5008`) | Web 服务 + API | 亚马逊官方广告数据接口（SP / SB / SD 广告报表、投放与授权）。 |
| **Amazon** | **领星 ERP** | `lingxing_api`（无 Web 端口） | Python 客户端（API）+ MCP (`lingxing-mcp`) | 卖家后台授权给领星的第三方聚合数据源，底层源自亚马逊官方，聚合卖家与广告数据。 |
| **TikTok** | **TikTok Shop OpenAPI** | `tiktok-dev-api` (`:5009`) | Web 服务 + API | TikTok 官方卖家授权接口，同时支持店铺数据（`/tiktok/`）与市场/类目数据（`/market/`）。 |

### 2. 第三方公共数据（无店铺隐私，市场 / 关键词 / 竞品 / 供应链行情）
不涉及自家卖家店铺或买家订单数据，主要为服务商提供的公开市场与行业数据。

| 服务商 | 项目目录 / 端口 | 覆盖平台 | 接入形式 | 数据说明 |
|---|---|---|---|---|
| **西柚（xydc）** | `xiyou_api` (`:5004`) | Amazon | Web 服务 + API + MCP (`xydc-mcp`) | 第三方亚马逊服务商，关键词、流量、竞品与类目数据。 |
| **Sorftime** | `sorftime_api` (`:5005`) | 7 平台（Amazon / TikTok / 1688 / 社媒 Reddit & Quora / Shopee / Walmart / Temu） | Web 服务 + 标准 API（158 个接口）+ 4 个 MCP（`sorftime_amazon`、`sorftime_tiktok`、`sorftime_1688`、`sorftime_social`） | 7 个平台共用同一套 `SORFTIME_ACCOUNT_SK` 与积分池；`CoinQuery` 可查询剩余积分。 |
| **SIF** | — | Amazon | MCP (`sif-mcp`) | 第三方亚马逊服务商，广告结构、关键词流量、竞品信号。 |
| **卖家精灵（SellerSprite）** | — | Amazon | MCP (`ss_mcp`) | 第三方亚马逊服务商，选品、ABA 趋势、销量预估。 |

### 3. 自研业务工具（消费上述数据的独立应用）

| 名称 | 项目目录 / 端口 | 底层数据来源 | 当前状态 |
|---|---|---|---|
| **广告漏斗分析** | `ads_dashboard` (`:5001`) | `Amazon Ads API` | 正常运行。 |
| **选品开发** | `selection_platform` (`:5006`) | `Sorftime Amazon` + `Sorftime 1688 MCP`（以图搜货） | 正常运行（v1.2）。 |
| **产品列表** | `product_catalog` (`:5003`) | 老项目独立数据 | 计划基于 `Amazon SP API` 与 `领星 API` 重新开发。 |

*(同级其他目录：`amazon_toolkit` 运营工具箱忽略、不纳入中台考虑；`mysql_sync` 用于 MySQL 数据导出，`db_backups` 存放数据库备份，`ceo agent` 运行在 `:8010` `/ainative`。)*

---

## 三、API 与 MCP 的接入定位

- **API**：适合大批量、定时、分页同步并写入 MySQL 的场景（如 `Amazon SP API`、`Amazon Ads API`、`领星 ERP` 批量同步、`TikTok Shop OpenAPI`、以及 `Sorftime / 西柚` 批量类目抓取）。
- **MCP**：适合按需查询、积分额度查询、轻量调用（如 1688 以图搜货）及 AI/Agent 实时分析（如 `sif-mcp`、`ss_mcp`、`xydc-mcp`、`sorftime_*`、`lingxing-mcp`、`sp-api-workflow`）。中台后端可通过协议直接调用 MCP。

---

## 四、现有权限与安全边界

- **账号**：管理员主账号 + 附加普通账号（`.env` 中 `PORTAL_EXTRA_USERS`）+ 受限账号 `howgo05`（`PORTAL_HOWGO05_PASSWORD`）。
- **身份校验**：下游项目通过 `http://127.0.0.1:5000/api/auth/user` 获取 `user_id`；网关通过 `/api/auth/check` 与 `/api/auth/check-projects` 校验会话。
- **密钥隔离**：各项目凭据保存在各自的 `.env` / 本地配置中，不进入前端、日志或版本库。

---

## 五、参考链接（仅作参考）

1. Bruce Jay《实战分享 跨境电商Agent架构如何搭建》
   https://www.douyin.com/search/brucejay?aid=2cbf9a21-3e6c-4724-a005-f3baae344a86&modal_id=7716105440374967562&type=general
2. Simon林《一家电商店铺的 AI 闭环，拆开给你看》
   https://www.douyin.com/user/MS4wLjABAAAACsVvwoWhwaNZkd4kOY7bu6UhcfCiYmd_k_wcUnN9bYo8jOANJ1iyts7MXQB8nsZ0?from_tab_name=main&is_search=0&list_name=follow&modal_id=7699679823538572582&nt=1
3. Simon林《电商AI Native的闭环详解》
   https://www.douyin.com/user/MS4wLjABAAAACsVvwoWhwaNZkd4kOY7bu6UhcfCiYmd_k_wcUnN9bYo8jOANJ1iyts7MXQB8nsZ0?from_tab_name=main&is_search=0&list_name=follow&modal_id=7701736531123244314&nt=1
