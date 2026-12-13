# Amazon Task Backfill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为门户内 Amazon Ads API 和 Amazon SP API 的适用任务增加先检查、后确认的受控补齐流程。

**Architecture:** 分成门户基础流程、Ads 项目适配、SP API 项目适配三个可独立离线验收的子计划，按下述顺序集成。门户通过项目自身 Python 子进程交换版本化 JSON，不直接导入相邻项目依赖或持有其 API 凭据。原项目执行器保留 Report ID、原生锁、事务与导入验证。

**Tech Stack:** FastAPI、现有门户 HTML/CSS/JavaScript、Python 标准库 sqlite3/subprocess/zoneinfo、项目既有 PyMySQL/SQLAlchemy、pytest、Playwright；不新增业务依赖。

**Spec:** `D:\python\amz_portal\docs\superpowers\specs\2026-11-23-amazon-task-backfill-design.md`

## Global Constraints

- 第一阶段不接入 TikTok Shop、广告漏斗、其他项目或网页服务启动任务。
- 单次检查和选择最多 31 个日期；计划 15 分钟过期。
- 只有门户主账号可确认执行或取消后续批次；不改变现有服务开关权限。
- 受控批次不超过两个日期，整个队列串行，批次之间至少间隔 5 分钟。
- 原任务的启用状态、时间、失败重试设置全部保持不变，尤其不解除 UK 的暂停状态。
- 不依次运行 `date` 模式补历史；不自动追补 D-8 周期，不自动开启新报表代次。
- SP API 不补造历史快照，达人只处理 Amazon 分支。
- 计划只能确认一次，重复提交返回同一个 run；关闭弹窗不终止运行。
- 页面确认必须大小写完全一致为 `Confirm`。本次设计批准不授权开发者实际调用生产 API 或执行补数。
- 不修改 MySQL 设置/表结构，不安装或修改 Windows 任务，不自动提交或推送 Git。

## Review Focus

1. 确认请求重发、门户重启且原子进程未结束：返回原 run、阻塞重复执行，不重建报告。对应基础计划 Task 2、3。
2. 账户时区跨日、夏令时、二月和跨月区间：显示正确账户日期，不扩大日期集合。对应基础计划 Task 1、5。
3. 错误载荷或缺证据的零行：未知/需对账，不标成功；合法空数组加持久证据可完成。对应 Ads 计划 Task 6。
4. Amazon 已接收创建但本地未保存 ID：阻塞下一次创建，不以超时或重启猜测失败。对应 Ads Task 7、SP API Task 10。
5. 预览后定时同步完成、订单被修改/新增、跨北京时间午夜：只能缩小或重新检查，不能扩大授权或伪造快照。对应基础 Task 3、SP API Task 9、10。

## 执行顺序与交付边界

1. [门户基础流程](2026-11-23-amazon-task-backfill-core.md)：Task 1–5，先使用注入的假适配器，真实适配器缺失时显示不可用，不伪造业务状态。
2. [Ads 适配](2026-11-23-amazon-task-backfill-ads.md)：Task 6–8，接入 US/UK 的 SP/SB Reports、History；不更改定时入口的既有默认行为。
3. [SP API 适配](2026-11-23-amazon-task-backfill-sp-api.md)：Task 9–10，接入当前促销同步和 Amazon 达人空字段补齐。
4. Task 11 联合离线验收、用户许可后的门户重载、只读生产预览验收。

每项任务先红后绿；执行方式确认后再进入实现。任务的审阅与代码变更范围以所属文件列表为界，不覆盖已有脏工作区改动。

## 文件与接口总览

| 仓库 | 新增职责 | 既有文件改动 |
| --- | --- | --- |
| amz_portal | `backfill/`：契约、目录、状态库、桥接、worker、路由；`backfill_panel.py`：弹窗与日历 | `portal.py`、`schedule_panel.py`、`README.md` |
| amazon_ads_api | `business/portal_backfill/`：只读核查、执行保护、JSON 桥接；`scripts/portal_backfill.py` | `scripts/sp_local_sync.py`、`scripts/sb_local_sync.py`：显式公开执行边界与可选保护钩子 |
| amazon_sp_api | `backend/biz/portal_backfill/`：核查、受控执行、创建意图记录；`scripts/portal_backfill.py` | `scripts/sync_promotions.py`、`scripts/sync_influencer_orders.py`：可选依赖注入，默认行为不变 |

### 统一 JSON 协议 v1

请求只由门户服务端构造，通过 stdin 传输。`preview` 不接收确认文本；`execute` 要求 `--confirm Confirm` 和已保存的计划作用域。入口参数仅允许 `preview`、`execute`、`verify` 三种动作，不提供任意命令/SQL模式。

另提供固定 `--self-check` 标志用于协议握手，不属于业务动作；只返回 `{"protocol":1,"task_keys":[...]}`，不得读取凭据、连接数据库或构造 API 客户端。门户不能仅凭文件存在就激活执行能力。

```json
{
  "protocol": 1,
  "task_key": "ads-sp-us",
  "dates": ["2026-11-20"],
  "operation": "reports",
  "expected_digest": "3a1340d03988dc2ae0baacbc510d591797b5f2a8360e48e50889a66ea5323a18c",
  "run_id": "5f660334-e0fa-4eb0-93e3-f511d82575b2",
  "private_scope": {}
}
```

以上是离线协议示例，不是生产运行请求。预览不要求 `run_id/expected_digest/private_scope`；执行必须全部存在且通过计划存储验证。业务项目不能把缺失作用域解释为“全部”。

响应结构固定为 `protocol/task_key/checked_at_utc/days/steps/disclosure/scope_digest/private_scope/error_codes`。日期为 ISO 日期；时间为带 UTC 时区的 ISO 时间。`private_scope` 只包含执行保护所需的逻辑身份、记录 UUID、版本、不可逆摘要和创建许可，不包含密码、令牌、下载地址、完整响应或订单号；HTTP 响应必须剔除该字段。

日期状态允许 `complete/partial/missing/blocked/unknown/not_available`。运行状态允许 `queued/running/waiting/succeeded/partial/failed/needs_review/cancelled`。不要复用 Windows Task Scheduler 的退出码作为这些业务状态。

门户调用固定桥接脚本：`<project python> -X utf8 -B scripts/portal_backfill.py <action>`；仅执行动作追加 `--confirm Confirm`。使用项目 `.venv\Scripts\python.exe`，已核实两个项目均有该解释器；不存在时显示配置不可用，不偷偷换环境。

## Task 11: 联合验收与交付

**Files:**
- Modify: `D:\python\amz_portal\README.md`
- Modify: `D:\python\amazon_ads_api\README.md`、`D:\python\amazon_ads_api\docs\SP_LOCAL_SYNC.md`
- Create: `D:\python\amazon_sp_api\docs\portal-backfill.md`
- Create: `D:\python\amz_portal\tests\test_backfill_integration.py`
- Create: `D:\python\amz_portal\docs\superpowers\validation\2026-11-23-amazon-task-backfill.md`

**Interfaces:** Consumes three subplans' public interfaces. Produces signed-in portal workflow with offline fake bridges and a separately gated read-only acceptance record.

- [ ] **Step 1:** 写离线端到端测试 `test_complete_preview_confirm_worker_flow_never_uses_production_clients`；用临时目录的可执行假桥接、假时钟、假调度器和临时 SQLite，实际运行预览/确认/worker/轮询；断言重复确认只有一个子进程、完整日期没有执行、失败后剩余批次不启动、用户取消只影响后续批次。
- [ ] **Step 2:** 红测命令：`python -m pytest tests/test_backfill_integration.py -q -p no:cacheprovider --tb=short`（cwd `D:\python\amz_portal`）；期望新增场景在尚未集成时 FAIL。
- [ ] **Step 3:** 集成目录注册与状态刷新；文档明确日期语义、主账号权限、项目 `.venv`、已禁用任务保持原样、生产授权独立。禁止提供复制后立即触发生产的默认命令。
- [ ] **Step 4:** 分仓库执行以下离线回归，预期退出码 0、新增测试无 skipped，既有环境跳过/失败逐项报告，不宣称掩盖失败后的全绿。

```powershell
# cwd D:\python\amz_portal
python -m pytest tests -q -p no:cacheprovider --tb=short
# cwd D:\python\amazon_ads_api
.\.venv\Scripts\python.exe -m pytest tests/test_portal_backfill_inventory.py tests/test_portal_backfill_execute.py tests/test_sp_local_sync.py tests/test_sb_daily_sync.py tests/test_mature_refresh.py -q -p no:cacheprovider --tb=short
# cwd D:\python\amazon_sp_api
.\.venv\Scripts\python.exe -m pytest tests/unit/test_portal_backfill.py tests/unit/test_influencer_order_sync.py tests/unit/test_influencer_order_sync_cli.py tests/unit/test_sync_orchestrator.py -q -p no:cacheprovider --tb=short
```

- [ ] **Step 5:** Playwright 使用所有步骤均为假业务适配器的测试服务，验证 1440×1000、1024×900、390×844、320×720 明暗主题；截图必须包含加载完成、日历状态、错误、确认和进行中的 run。检查无横向溢出、键盘焦点不逃出弹窗、按钮名称与状态可访问。
- [ ] **Step 6:** 仅在用户许可重载门户后执行真实只读预览验收：核对原任务定义摘要、业务进程 PID 与相关数据检查结果。测试中所有真实 `execute` 路径由注入的拒绝执行器阻断；不输入生产 Confirm、不调用 Amazon。若不能隔离执行，停留在离线验收并如实报告。
- [ ] **Step 7:** 核对三个仓库 `git diff --check`，审阅新增文件与工作区原改动边界，记录通过数、残留风险和未执行的生产验收项。不要执行 commit/push 或恢复任何计划任务。

## 计划自检

- 覆盖：日历与缺失证据（Task 1/5/6/9）、精确授权（Task 2/4/7/10）、范围不扩大（Task 3/7/10）、异步与恢复（Task 2/3）、权限/同源（Task 4）、只读预览（Task 6/9）、原生兼容（Task 8/11）。
- 身份：门户任务 key、Windows task ID、站点 Profile 与报表逻辑身份分别保留，不能相互替代。
- 类型：桥接 JSON 只包含基本类型；Python dataclass 与 HTTP schema 的转换集中在契约文件。
- 尚未执行任何实施步骤或生产验收；计划批准后选择 Subagent-Driven 或 Inline 执行。
