# Portal — Amazon 运营工具整合入口

## 项目定位
统一入口门户（FastAPI，端口 5000），汇聚 Amazon / TikTok 运营工具，提供登录、项目启停、计划任务统计和数据补齐入口。

## 运行环境：MWL 电脑（不是本机）
- **线上运行在 MWL 这台 Windows 电脑上**，项目目录为 `D:\python\amz_portal`，各业务项目位于同级目录 `D:\python\<项目>`。
- 本机 `G:\Other computers\DESKTOP-MWL\amz_portal` 只是同步副本：在这里改代码，但不要在本机启动 nginx、业务服务或读取计划任务来判断线上状态。
- 反向代理、`.env` 账号配置、运行中的服务和 Windows 计划任务都以 MWL 为准。需要线上实际状态时，写出具体问题，请用户转给 MWL 上的 Codex，不要猜；不要让对方回传密码或会话密钥。
- 登录时由 `windows_startup.ps1` 启动门户和共享 nginx 网关。

## 反向代理（MWL 共享 HTTPS 网关，端口 8443）
- 网关根目录：`D:\Personal\investment\stock\stock-portal`（与股票门户共用）。主配置在 `server` 块内 `include conf.d/*.conf`。
- 本项目的 `amazon.conf` 复制到网关 `nginx/conf.d/`，只含 `location`，不要加 `http`/`server`/`listen`；依赖网关已有的 `snippets/proxy-common.conf`。
- 所有入口在 `/amazon/` 前缀下；`/_amazon_session` 通过 `auth_request` 调用门户 `/api/auth/check`。页面未登录跳 `/amazon/login`，API 保持 `401`。
- `nginx.conf`（8080、`server_name 47.84.113.76`）是旧的独立 Linux 服务器示例，不是线上配置；入口不带 `/amazon`。`deploy.sh` 同样针对 Linux 方案。

| 服务 ID | 名称 | 本机端口 | 网关入口 |
|---|---|---|---|
| — | 门户 | 5000 | `/amazon/` |
| `ads` | 广告漏斗分析 | 5001 | `/amazon/ads/` |
| `toolkit` | 运营工具箱 | 5002 | `/amazon/toolkit/` |
| `products` | 产品列表 | 5003 | `/amazon/products/` |
| `xiyou` | 西柚关键词 | 5004 | `/amazon/3rd/xiyou/` |
| `sorftime` | Sorftime API | 5005 | `/amazon/3rd/sorftime/` |
| `selection` | 选品开发 | 5006 | `/amazon/selection/` |
| `amazon_official_sp` | 亚马逊官方 SP API | 5007 | `/amazon/official-sp/` |
| `amazon_official_ads` | 亚马逊官方广告 API | 5008 | `/amazon/official-ads/` |
| `tiktok` | TikTok Shop / 市场数据 | 5009 | `/amazon/tiktok/`、`/amazon/market/` |

项目目录与启动入口见 `registry/projects.json`（`service_control.py` 的 `PROJECT_CONFIG` 与 `portal.py` 的 `SERVICES` 均由此加载）。

## 用户与配置
- `.env`（不进 Git，MWL 上的值与本机不同）：`PORTAL_LOGIN_USERNAME`、`PORTAL_LOGIN_PASSWORD`、`PORTAL_SESSION_SECRET`、`PORTAL_COOKIE_SECURE`、`PORTAL_EXTRA_USERS`（JSON 附加账号）、`PORTAL_HOWGO05_PASSWORD`（可选）。缺少必填项时门户拒绝启动。
- 可选覆盖：`PORTAL_PROJECTS_ROOT`、`PORTAL_<服务ID大写>_DIR`、`PORTAL_<服务ID大写>_UNIT`、`PORTAL_SCHEDULER_POWERSHELL`。
- 下游项目通过 `GET http://127.0.0.1:5000/api/auth/user`（转发原 Cookie）获取 `user_id`。
- TikTok 专属受限账号 `howgo05`：密码来自 `PORTAL_HOWGO05_PASSWORD`（未配置则不启用），不能同时作为主账号或附加账号；只能访问 TikTok 和市场数据。设计见 `docs/superpowers/specs/2026-11-23-tiktok-only-account-design.md`。
- 不要读取、输出或提交 `.env` 中的真实值。

## 文件说明
| 文件 | 说明 |
|---|---|
| `registry/` | 统一项目注册中心（`projects.json` 与校验加载器，单一配置源） |
| `console/` | 插件式管理控制台（`/console/` 页面、概览接口、SQLite 审计日志 `audit.py`） |
| `portal.py` | FastAPI 主应用，登录、状态、启停、计划任务 API 与各插件挂载 |
| `login_page.py` / `portal_theme.py` | 登录页、明暗主题 |
| `service_control.py` | 项目启动/暂停/重启（重启仅 Linux） |
| `scheduled_tasks.py` / `.ps1` / `schedule_panel.py` | 只读采集并展示 Windows 计划任务 |
| `backfill/`、`backfill_panel.py` | Ads SP/SB、SP-API 数据补齐入口（检查 → 确认 → 串行执行） |
| `third_party_page.py` | 西柚 / Sorftime 共用的第三方数据源页面 |
| `amazon.conf` | **线上**网关路由（MWL 8443） |
| `nginx.conf` | 旧的独立服务器示例 |
| `docs/superpowers/` | 各功能的设计、计划、验证记录 |

## 本地验证
```bash
python -m pip install -r requirements.txt
python -m pytest tests -q --basetemp .test-runs/pytest-local -p no:cacheprovider
```
门户需单 worker 运行。本机测试通过不代表 MWL 线上已启用；上线需在 MWL 更新代码、复制 `amazon.conf` 到网关并 reload。

## 关键设计说明
- `proxy_pass http://127.0.0.1:<port>/`（带尾斜杠）剥离 location 前缀；子项目前端需使用相对路径。
- 无尾斜杠入口 308 重定向到带斜杠版本，防止相对 URL 解析错位。
- 长任务和 SSE 依赖关闭缓冲和 3600s 超时：线上由网关的 `snippets/proxy-common.conf` 统一设置（本地测试副本在 `.test-runs/snippets/`），`amazon.conf` 中不再单独设置；`nginx.conf` 示例在 toolkit location 中设置。

## 前端响应式规范（PC + Mobile 双端兼容）
- **双端一等公民**：所有现有页面及后续新增/修改页面必须同时兼容 PC 端与移动端（以 `≤900px` 平板抽屉导航、`≤640px` 手机小屏、`390px` 窄屏为基准），不得只做 PC 端。
- **零整页横向溢出**：禁止页面根容器出现横向滚动条；宽数据表与宽 SVG/柱状图必须包裹独立横向滚动容器（`overflow-x: auto; -webkit-overflow-scrolling: touch;`）。
- **工具栏与筛选区**：顶部操作栏、筛选栏、按钮组与标签条必须支持 `flex-wrap: wrap`，在 `≤640px` 下取消固定 `min-width`（改为 `min-width: 0`）并允许搜索框撑满整行。
- **布局降维**：`≤640px` 下，环形图 + 图例由左右并排改为上下堆叠，KPI 卡片网格收敛为 2 列（`repeat(2, minmax(0, 1fr))`），多列卡片/诊断卡/表单网格收敛为单列（`1fr`）。
- **浮层与弹窗**：弹窗、抽屉、浮条、提示框在 `≤640px` 下宽度不得超过 `calc(100vw - 20px)`。
