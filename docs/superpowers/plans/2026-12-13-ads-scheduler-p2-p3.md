# Amazon Ads 单条管理与灰度调度 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Spec**　[已评审的六项试点方案，第 4 至 8 章](../specs/2026-12-13-ads-scheduler-pilot-design.md)。按用户 12 月 13 日的决定，完成 P2 和 P3 的代码、隔离演练及线上对照观察。任何真实开关或归属变动均须另行确认。
**目标**　管理员看清下一轮和操作影响。单任务管理和接管须先留证，换日、安全窗口或证据无法判断时阻止操作。独立观察进程断开不能影响原任务。
**架构**　FastAPI 负责会话、预览、确认与查询。独立的本机 Python 进程负责采集和处理持久化意图。线上以 shadow 启动，不读取控制授权、不派发。只在离线明确授权的受控模式才按白名单调用原 Windows 任务。重试仍归 Windows。经营数据始终由广告项目负责。
**技术**　标准库 SQLite、zoneinfo、psutil、原生 Windows Task Scheduler、FastAPI、原生浏览器页面、pytest 及隔离的 PowerShell 测试。

## 约束与测试约定

沿用现有 dev 工作区，保留两项目既有修改。不得提交、操作真实计划任务、触发业务、通知或输出凭证。只读对照独立于浏览器，重启不自动取得管理权。Windows 任务不追加其他执行入口，不能从请求中传入命令、账号、路径或计划时间。P2 仅暂停和恢复，P3 按 W02、W01、W05、W03 单项迁移，英区保持暂停。以下测试命令均在所属项目根目录执行，先运行失败用例，修改后须全通过。Portal 使用 `python -B -X utf8 -m pytest -q -p no:cacheprovider`，广告项目用 `.venv/Scripts/python.exe`。每步复核行为与质量。实施完成后以实际工作区代码及本文的可执行命令为准。

## 任务一　原生边界

- [x] 在 `D:/python/amz_portal/tests/test_scheduler_native.py` 用样例和假 Windows API 覆盖同名、不同路径、第二入口、时间偏差、权限变化、重复触发、被停用日历和操作前指纹漂移。运行 `python -B -m pytest -q tests/test_scheduler_native.py tests/test_scheduler_bindings.py`。
- [x] 实现 `scheduler/native.py` 和 `scheduler/native.ps1`，复用 `scheduled_tasks.ps1` 的任务身份匹配。仅返回脱敏信息，指纹覆盖执行动作、触发时间、重试、身份、权限和非变更字段。开关和日历位单独校验。仅对指定的一条做备份及变更，拒绝英国站。只读实采预期六条对应，四开二停。
- [x] 对外接口为 `Windows(root: Path, runtime: Path, *, writable=False).snapshot() -> dict[str, Native]` 和 `.apply(key: str, operation: str, expected: Native, token: str) -> None`。Native 为冻结数据类，字段依次为 key、fingerprint、enabled、calendar、state、last、next、result、valid、reason。last、next 是含时区的 datetime 或 None，result 是 int 或 None。operation 限 pause、resume、takeover、rollback、dispatch。token 为 32 位小写十六进制操作号，备份只在本机。测试异常视为结果未知。

## 任务二　业务入口保护

- [x] 在 `D:/python/amazon_ads_api/tests/test_portal_schedule_guard.py` 构造独立临时目录，测无接管、临界换日、版本漂移、缺记录、锁、原生重试、送达后不重发，运行 `.venv/Scripts/python.exe -B -m pytest -q tests/test_portal_schedule_guard.py tests/test_run_daily_sync_windows.py tests/test_sp_morning_install.py tests/test_sb_morning_install.py`。
- [x] 增加 `scripts/portal_schedule_guard.py`，按需增加 `scripts/portal_schedule_guard.ps1`。在 `scripts/run_daily_sp_local_sync_windows.ps1`、`scripts/run_daily_sb_sync_windows.ps1`、`scripts/sp_morning_check.py`、`scripts/sb_morning_check.py` 做接管前置保护。未接管保持原路径。适配 `scripts/read_ads_task_state.ps1`、`scripts/morning_cycle.py`、SP 晨检判定和上述两组夜间、晨检安装器。保留原生锁、回执、英国站暂停、对账和所有业务逻辑。
- [x] 协议固定在同机 `D:/python/amz_portal/.portal-runtime/scheduler-state/`。文件名为任务键加 `.managed`（交接前落盘，内容为十进制版本号）及 `.json`（原子替换）。没有标记且无投影走原入口，任何异常组合均拒绝接管执行。JSON 字段 key、version、owner（portal）、phase（active）、enabled、calendar（false）、fingerprint、hour、heartbeat、next_run、permit。permit 未派发为 null，派发后带 id、key、version、planned、anchor、country、profile、issued_at、expires_at。时间为有时区 ISO 字符串，心跳最多 180 秒，晨检 country、profile 均为空字符串。首次窗口和重试按设计 6.3。运行计数跟随 permit 持久化，禁止重启重置。同轮发现已送达则不重复工作。

## 任务三　计划计算、历史与独立采集

- [x] `tests/test_scheduler_engine.py` 和 `tests/test_scheduler_store.py` 用固定时钟覆盖 07:00、15:00、夏令时、英国暂停、业务残留、重复启动和失败恢复。执行 `python -B -m pytest -q tests/test_scheduler_engine.py tests/test_scheduler_store.py`。
- [x] `scheduler/calendar.py` 只计算首次时间、站点日、下一轮、同组依赖和冲突。每项保留三个将来计划。07:00 起仅晨检，15:00 起不追跑早报，站点日期不同即拒绝。Windows 已重试或已触发时不得再派发。
- [x] `scheduler/store.py` 单库 `.portal-runtime/scheduler.sqlite3` 保存原始脱敏证据、操作意图、归属和版本、唯一批次、审计和对照进度。用事务保证唯一和冻结，终态明细保留 90 天、审计 365 天，保留未决。
- [x] `scheduler/worker.py`、`scheduler/engine.py`、`scheduler/dispatch.py` 独立运行，跨进程单实例，每分钟采集和对照。首选手段为随现有 MWL 启动入口 `windows_startup.ps1` 启动独立 shadow 进程。不增加计划任务。重启从日志恢复可核实的尝试，记录观察缺口，不补造连续天数。交接采用冻结、备份、单条原日历关闭并回读、版本投影、解冻。先提交唯一意图再按需调用，结果未知冻结，回退先撤派发权再恢复当前英文原定义。

## 任务四　管理和授权

- [x] `tests/test_scheduler_actions.py`、`tests/test_scheduler_api.py` 检查身份、来源、会话、重复确认、过期、欺骗字段、确认前漂移、生产观察模式、越权、回读失败、回退，运行 `python -B -m pytest -q tests/test_scheduler_actions.py tests/test_scheduler_api.py tests/test_scheduler.py`。
- [x] `scheduler/actions.py`、`scheduler/routes.py`、`scheduler/__init__.py`、`scheduler/overview.py`。沿用管理员，校验 Origin、一次性凭据、会话、幂等操作号、操作原因、版本与本机新采集。确认先持久化、独立进程再直接核验，静默模式无提交写权限。检查最后一次晨检、发送及重试、同组进程、锁、补数作业、计划间隔及登录。英国暂停不得触发。恢复只限本系统暂停且指纹一致的任务。
- [x] 使用 `GET /api/scheduler/overview` 增量字段和 `POST /api/scheduler/actions/preview`、`POST /api/scheduler/actions/confirm`、`GET /api/scheduler/actions/{id}`。浏览器无直接 Windows 写权限，缺少授权或进程退化一律拒绝。读路径无副作用且敏感信息不外发。

## 任务五　前端和运行演练

- [x] `tests/test_scheduler_controls_ui.py` 覆盖读模式、可控模式、重复提交、冲突及移动端，运行 `python -B -m pytest -q tests/test_scheduler_ui.py tests/test_scheduler_controls_ui.py`。
- [x] 在 `scheduler/static/index.html`、`scheduler/static/scheduler.css`、`scheduler/static/scheduler.js` 显示归属、采集心跳、对照状态、三次时间、阻止原因、影响预览、二次确认和审计。测试不接入生产服务。
- [x] 增加 `tests/test_scheduler_drill.py` 全流程独立演练，运行 `python -B -m pytest -q tests/test_scheduler_drill.py`。用隔离适配器走真实引擎和广告保护代码，对比变更前后六项、模拟两次原生重试、重启、无重复触发、回退及故障冻结。完成工程复核和两项目回归。在 `README.md` 写明启动和回退。真实部署只上线对照，核对六条 Windows 定义、任务状态、进程、接口和观察心跳。连续七日验收按真实时间滚动，禁止用模拟时间替代。

## 上线核对

已完成代码、隔离演练和 MWL 对照观察上线。进度标记只覆盖此次授权的实施部分。真实 Windows 原生重试演练、连续七个完整计划日验收及逐条切换仍独立保留。见[上线核对记录](../../ads-scheduler-rollout-2026-12-13.md)和[运行手册](../../ads-scheduler-operations.md)。
