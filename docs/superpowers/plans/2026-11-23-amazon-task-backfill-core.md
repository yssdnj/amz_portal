# Portal Backfill Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 提供不依赖业务网页服务在线的补齐目录、预览、幂等确认、持久运行状态和日历弹窗。

**Architecture:** `backfill/` 按契约、状态、子进程和 HTTP 边界拆分，业务动作只能进入已登记桥接脚本。先用假适配器交付所有门户流程，两个业务适配器完成后才激活对应真实能力。

**Tech Stack:** 现有 FastAPI/HTML/JavaScript、标准库 SQLite/subprocess、pytest/Playwright。

**Spec:** `D:\python\amz_portal\docs\superpowers\specs\2026-11-23-amazon-task-backfill-design.md`

## Global Constraints

继承主计划全部约束：31 天、900 秒、每批最多 2 个日期、间隔至少 300 秒、一个全局运行槽、Windows only、主账号执行、精确 `Confirm`、无生产测试、无自动提交。

## Review Focus

主计划风险 1/2/5 分别由 Task 2/3、Task 1/5、Task 3/4 的测试锁定。未知能力、缺业务解释器、缺数据库或失联子进程必须显示不可用/需核查，不能降级成成功或任意系统 Python。

## Task 1: 目录、日期与协议契约

**Files:** Create `D:\python\amz_portal\backfill\__init__.py`、`contracts.py`、`catalog.py`；Test `D:\python\amz_portal\tests\test_backfill_contracts.py`。

**Interfaces:**
- `catalog.task_for(key: str, projects_root: Path, overrides: Mapping[str,str]) -> TaskSpec`。
- `contracts.selected_dates(start: str, end: str, *, country: str, now_utc: datetime) -> tuple[str,...]`，拒绝非规范 ISO、逆序、超过 31 天或站点未来日期。
- `contracts.validate_bridge_reply(payload: object, *, task: TaskSpec) -> dict`，严格校验协议、任务身份、状态、条数、大小和允许字段。
- `TaskSpec` 为 frozen dataclass：`key/project_id/task_id/kind/product/country/profile_id/timezone`，均为字符串或 `None`；`kind` 仅 `ads/promotion/influencer`。

登记六项固定任务：

| key | project_id | Windows task ID | Profile / kind |
| --- | --- | --- | --- |
| ads-sp-us | amazon_official_ads | `\AmazonAdsApiDailySpSync` | SP/US/411773750468707 |
| ads-sp-uk | amazon_official_ads | `\AmazonAdsApiDailyUkSpReports` | SP/UK/1933207301971003 |
| ads-sb-us | amazon_official_ads | `\AmazonAdsApiDailySbSync` | SB/US/411773750468707 |
| ads-sb-uk | amazon_official_ads | `\AmazonAdsApiDailySbSyncUK` | SB/UK/1933207301971003 |
| sp-api-promotions | amazon_official_sp | `\AmazonPromotionDailySync` | promotion/US |
| sp-api-influencer-amazon | amazon_official_sp | `\AmazonInfluencerOrderDailySync` | influencer/US |

- [ ] **Step 1:** 写完整红测用例（所有时间由测试注入，不取机器当前时区）。

```python
from datetime import datetime, timezone
import pytest
from backfill.contracts import selected_dates


def test_account_date_and_maximum_range():
    now = datetime(2026, 11, 23, 0, 30, tzinfo=timezone.utc)
    assert selected_dates("2026-11-20", "2026-11-21", country="US", now_utc=now) == ("2026-11-20", "2026-11-21")
    with pytest.raises(ValueError):
        selected_dates("2026-11-22", "2026-11-22", country="US", now_utc=now)
    with pytest.raises(ValueError):
        selected_dates("2026-10-01", "2026-11-01", country="UK", now_utc=now)
```

- [ ] **Step 2:** Run `python -m pytest tests/test_backfill_contracts.py -q -p no:cacheprovider`，期望缺新模块 FAIL；补充闰年二月、DST 前后、重复/离散日期、未知国家、任务 key 注入和畸形桥接响应用例。
- [ ] **Step 3:** 实现上述三个公共接口。执行固定解释器与 `scripts/portal_backfill.py` 的绝对解析路径校验，目录 override 沿用 `ServiceController.project_dir` 的现有约定；不得把 Windows Action 命令转作执行命令。
- [ ] **Step 4:** 同命令全 PASS；无 API/数据库连接；不得运行提交命令。

## Task 2: 本地计划与运行状态持久化

**Files:** Create `D:\python\amz_portal\backfill\store.py`；Test `D:\python\amz_portal\tests\test_backfill_store.py`。

**Interfaces:** `PlanStore(path: Path, *, clock: Callable[[],datetime])`；`create_plan(owner: str, task_key: str, preview: dict) -> dict`、`confirm(plan_id: str, *, owner: str, text: str) -> dict`、`get_run(run_id: str) -> dict`、`cancel_after_current(run_id: str) -> dict`、`mark_recovery_required() -> None`。HTTP 可见结果不含 `private_scope`。

worker 需要的服务端专用接口也在本任务实现：`get_private_run(run_id: str) -> dict`、`reserve_launch(run_id: str) -> bool`、`transition_run(run_id: str, *, expected_statuses: tuple[str,...], status: str, updates: dict | None = None) -> bool`、`append_event(run_id: str, *, code: str, counts: dict | None = None) -> None`。更新字段仅允许已声明的进度、错误码、worker/child PID 与创建时间、取消/恢复标记，不允许覆盖 task_key、owner、steps、scope_digest 或 private_scope。public get_run 另做白名单投影，不能直接返回内部行。

另提供 `active_run() -> dict | None`，返回唯一活动 run 的公开投影；runtime 可据其 run_id 调用内部 getter 做恢复核查，capabilities 可据其 run_id 让刷新后的页面重新找到任务。不得要求后续任务自行查询 store 私有连接或把 PID/私有作用域塞进公共结果。

- [ ] **Step 1:** 写以下实际 SQLite 测试及双连接并发确认、过期、owner 不同、主账号检查前不确认等场景。

```python
from datetime import datetime, timezone
from hashlib import sha256
from backfill.store import PlanStore


def test_confirmation_is_idempotent(tmp_path):
    clock = lambda: datetime(2026, 11, 23, 4, 0, tzinfo=timezone.utc)
    store = PlanStore(tmp_path / "jobs.sqlite3", clock=clock)
    preview = {"protocol": 1, "task_key": "ads-sp-us", "checked_at_utc": "2026-11-23T04:00:00Z", "scope_digest": sha256(b"empty-scope").hexdigest(), "days": [], "steps": [], "disclosure": [], "private_scope": {"record_ids": []}, "error_codes": []}
    plan = store.create_plan("primary", "ads-sp-us", preview)
    first = store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    second = store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    assert first["run_id"] == second["run_id"]
    assert first["status"] == "succeeded"
    assert "private_scope" not in first
```

- [ ] **Step 2:** Run `python -m pytest tests/test_backfill_store.py -q -p no:cacheprovider`，先缺模块 FAIL。
- [ ] **Step 3:** 在 `.portal-runtime/backfill/jobs.sqlite3` 保存 plans/runs/events；使用参数化 SQL、`BEGIN IMMEDIATE` 与 `UNIQUE(plan_id)` 实现一次确认。零步骤计划为 `succeeded` 且不生成 worker。状态库初始化只影响门户 SQLite；不把业务凭据/原始错误/订单号写入其中。
- [ ] **Step 3a:** 计划有效期不晚于业务 checked_at_utc 加 900 秒，不能通过重新保存旧预览延长有效期。已有 queued/running/waiting/needs_review run 时，新确认返回 busy，保持原计划可检查；同一 plan 的幂等重发优先返回原 run。reserve_launch 为一次性原子声明，避免同一 run 并发启动两个 worker。
- [ ] **Step 4:** 加入断言：`confirm` 小写被拒、900 秒边界过期、确认重发不刷新有效期、活动 run 的全局槽不允许第二个 run 进入执行、恢复标记不能回到 queued、取消不更改业务结果。所有测试 PASS。

## Task 3: 桥接、串行 worker 与安全恢复

**Files:** Create `D:\python\amz_portal\backfill\bridge.py`、`runtime.py`、`worker.py`；Test `D:\python\amz_portal\tests\test_backfill_runtime.py`。

**Interfaces:**
- `BridgeClient.preview(task: TaskSpec, dates: tuple[str,...], *, now_utc: datetime) -> dict`。
- `BridgeClient.check_protocol(task: TaskSpec) -> bool`，调用固定 `--self-check`，校验封闭两字段握手；按脚本修改时间短缓存，失败只能禁用能力，不转而执行真实 preview。
- `BridgeClient.execute(task: TaskSpec, step: dict, *, run_id: str, private_scope: dict) -> dict`；`verify` 相同作用域但无 Confirm。
- `BridgeClient.verify(task: TaskSpec, step: dict, *, run_id: str, private_scope: dict) -> dict`。execute/verify 都返回已有协议 v1 信封，不新增未验证的顶层 status/success。对请求的 operation/dates，在 steps 中返回明确的 succeeded/failed/needs_review；核验 Reports 阶段时，不能因同日 History 仍缺失而误判 Reports 未完成。
- `BackfillRuntime.start_once(run_id: str) -> dict`、`run_queue(run_id: str) -> None`、`reconcile() -> None`；构造时注入 store/catalog/bridge/scheduler/process_inspector/clock/sleeper。
- worker 固定入口：`python -m backfill.worker --run-id <UUID> --runtime-dir <已核实目录>`。此参数由服务端构造，不接受用户任意路径。

- [ ] **Step 1:** 在测试内定义 FakeBridge（保存调用列表，返回标准安全摘要）、FakeScheduler（仅 snapshot）、FakeClock/Sleeper；写 `test_second_batch_waits_300_seconds`、`test_failure_stops_future_steps`、`test_cancel_preserves_current_step`、`test_restart_never_relaunches_active_child`、`test_new_candidates_cannot_expand_scope`、`test_automatic_sync_already_completed_scope_is_skipped`。
- [ ] **Step 2:** Run `python -m pytest tests/test_backfill_runtime.py -q -p no:cacheprovider`，期望新功能 FAIL。
- [ ] **Step 3:** 桥接只使用数组参数、`shell=False`、UTF-8 和固定 cwd。预览最多 30 秒，只能终止本次只读预览子进程；业务执行不得超时强杀。限制安全 JSON 响应 4 MiB，日志事件单条 4096 字节、公开最近 200 条；未知错误映射固定错误代码，不转发 stdout/stderr 原文。
- [ ] **Step 4:** worker 持久保存自身 PID/create_time 与业务子进程 PID/create_time。门户启动时设置活动 run 的 recovery 标记与“取消后续”，不重启或强杀子进程。worker 每 10 秒记录心跳，并在每个步骤/批次边界检查取消和恢复标记；已有当前步骤结束后停止。不能确认归属时将全局槽保持为需核查，避免第二次创建。
- [ ] **Step 5:** 每步检查相关任务/同步进程并由业务项目在原生锁内最终再核验；状态变化仅能使本次动作被跳过或被阻塞，不能加入新日期/新订单。成功不能仅凭退出码，必须执行 verify。等待以 `remaining=max(0,300-(clock()-batch_finished))` 计算；测试不真实 sleep 300 秒。
- [ ] **Step 5a:** 原计划 digest 标识冻结计划，不能在每步后用整个月份的新计数硬比较旧 digest，否则本次已完成步骤本身就会阻断后续步骤。逐步守卫按当前 operation/dates 的原逻辑身份、原 Report ID 和创建许可检查；允许本次或其他已核实同步造成的完成而缩小范围，不允许新身份/新日期/新记录扩张。
- [ ] **Step 6:** 同命令 PASS；增加实际临时假桥接子进程验证 stdin/Unicode/输出上限/退出异常，禁止用生产入口作测试。

## Task 4: HTTP 接口、权限与前缀

**Files:** Create `D:\python\amz_portal\backfill\routes.py`；Modify `D:\python\amz_portal\portal.py`（注册新路由，保留现有权限逻辑）、`backfill\catalog.py`（公开只读 `task_keys() -> tuple[str,...]`，避免路由复制六项注册表）；Test `D:\python\amz_portal\tests\test_backfill_routes.py`。

**Interfaces:** `install_backfill_routes(app: FastAPI, *, require_session: Callable, primary_username: str, service: BackfillService) -> None`。`BackfillService` 在 routes 文件中组合目录、store、runtime，不另造业务查询层。

| endpoint | 行为 |
| --- | --- |
| GET `/api/backfill/capabilities` | 目录、是否可执行、主账号执行权限；不连接业务库 |
| GET `/api/backfill/calendar?task_key=...&month=YYYY-MM` | 有界只读月状态；无结果不假装完成 |
| POST `/api/backfill/check` | 接收 task_key/start_date/end_date，返回已保存计划的安全摘要 |
| POST `/api/backfill/execute` | 仅 plan_id/confirmation；精确 Confirm、主账号与同源校验 |
| GET `/api/backfill/runs/{run_id}` | 安全状态和摘要 |
| POST `/api/backfill/runs/{run_id}/cancel` | 仅取消后续，主账号与同源校验 |

- [ ] **Step 1:** 复用现有 `client/authenticated_client`，注入假的 service，写认证矩阵、未知/额外参数、跨站、主账号/其他账号、Confirm 大小写、计划重发/过期/变更、XSS 日志和缺业务环境测试。
- [ ] **Step 2:** Run `python -m pytest tests/test_backfill_routes.py -q -p no:cacheprovider`，新 endpoint 先 404 FAIL。
- [ ] **Step 3:** 请求模型禁止额外字段。执行、取消、检查 POST 要求 `X-Portal-Backfill: 1` 与同源验证；浏览器 Origin 按完整 scheme/host/有效端口验证，可信反代规则不照搬旧服务开关只比 hostname 的做法。直接本机/LAN 与共享 HTTPS 前缀各有测试。
- [ ] **Step 4:** GET 和只读 check 所有登录账号可用；执行/取消服务端比较 `require_session(request)` 与 `LOGIN_USERNAME`。不修改 howgo04 或其他既有账号的服务开关权限；无登录返回 401，越权/跨站 403，过期/范围改变 409，参数错误 422。
- [ ] **Step 5:** 同命令 PASS；`Cache-Control: no-store`；未知任务不触发进程。生产启动仅创建惰性 service，不能在 import/startup 连接 MySQL、构造 Amazon 客户端或调度补齐。

## Task 5: 侧栏按钮、弹窗与完整日历

**Files:** Create `D:\python\amz_portal\backfill_panel.py`；Modify `D:\python\amz_portal\schedule_panel.py`、`portal.py`、`tests\test_portal_ui.py`（仅为原有 UI helper 增加 backfill capabilities 的空目录 mock，禁止旧测试请求真实服务）；Test `D:\python\amz_portal\tests\test_backfill_panel_ui.py`。

**Interfaces:** `apply_backfill_panel(html: str) -> str`；前端 `appendBackfillAction(row, task)` 仅对目录中准确 task ID 加图标按钮；`openBackfill(taskKey)` 打开唯一 dialog。新脚本先定义函数再运行现有 schedule refresh，能力载入后补齐当前 task 行，不反复叠加按钮。

- [ ] **Step 1:** 仿现有 `test_schedule_panel_ui.py` 使用路由 mock 定义完整月份，包括 complete/partial/missing/blocked/unknown/not_available 六种状态，另设 promotion 和 influencer 两种非 Ads 视图。测试切月、起止输入、只选缺失、被阻塞日期、跨月最多 31 天、取消和精确 Confirm。
- [ ] **Step 1a:** 原有 `setup_page` 在导航前 mock 新 capabilities 请求为空目录，确保既有主题、服务开关、任务侧栏用例不会因新 JS fetch 触达真实 5000 服务或误跳登录。新补齐用例按需覆盖该路由，禁止以真实业务接口替代 fixture。
- [ ] **Step 2:** Run `python -m pytest tests/test_backfill_panel_ui.py -q -p no:cacheprovider --tb=short`，先缺按钮/dialog FAIL。
- [ ] **Step 3:** 复用主题 token 与现有 dialog 模式。Lucide 日历补齐图标带 title/aria-label；月份用前后箭头、原生日期输入与固定 7 列日历，状态文字/符号同在。按钮尺寸稳定，不让错误文案挤压日期格。
- [ ] **Step 4:** 确认页展示服务端 disclosure 与具体范围，其他账号只见查看/检查能力；没有有效计划、不精确 Confirm、有 blocker 时不能提交。所有接口身份与权限还由服务端复核，关闭 dialog 不取消后台作业。
- [ ] **Step 5:** 使用 textContent 渲染任务、错误与日志。请求相对 `/api/backfill/`，由现有 `/amazon/api/` 转发，不添加影响 stock 的通用根 API 规则。run 状态轮询每 3 秒；401 回登录，失败保留可核查 run ID，不能自动再次 POST execute。
- [ ] **Step 6:** 同命令 PASS，测试桌面/手机明暗主题、Tab/Escape/Enter、焦点恢复、界面错误和两个浏览器标签页重复提交；截图检查无空日历、文本截断、遮挡或横向溢出。保持当前侧栏收起记忆与分钟刷新不变。
