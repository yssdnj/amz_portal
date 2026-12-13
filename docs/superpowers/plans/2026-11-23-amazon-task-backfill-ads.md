# Amazon Ads Backfill Adapter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 US/UK SP/SB 提供真实业务证据驱动的日期缺失检查，以及受原生进程锁与创建许可保护的 Reports/History 恢复。

**Architecture:** 适配代码位于 Ads 项目内，通过固定 JSON 桥接访问门户，不向门户暴露数据库/API 配置。预览单独打开只读连接；执行公开入口在原生锁内再次核查，复用既有协调器和导入验证。

**Tech Stack:** Ads 项目既有 Python/PyMySQL/报告协调器/pytest；不新增 HTTP 服务或数据库表。

**Spec:** `D:\python\amz_portal\docs\superpowers\specs\2026-11-23-amazon-task-backfill-design.md`

## Global Constraints

继承主计划全部约束与协议 v1。尤其禁止 snapshots/date/refresh/capability-probe/schema 被门户执行；历史最多两天一批、间隔至少 300 秒；首版不加 retry-failed、不复活 ORPHANED、不强制索引/建表、不恢复 UK 任务。测试不连接真实 MySQL、不调用 Amazon。

## Review Focus

主计划风险 3/4/5 对应 Task 6/7；另核查 native CLI 兼容、锁内前置检查必须早于 `find_profile`/客户端构造、country/Profile/request hash 一致、非法空响应与当前规格错配。

## Task 6: 只读库存核查与日期完整度

**Files:**
- Create `D:\python\amazon_ads_api\amazon_ads_api\business\portal_backfill\__init__.py`、`inventory.py`、`evidence.py`、`windows.py`
- Create `D:\python\amazon_ads_api\tests\test_portal_backfill_inventory.py`

**Interfaces:**
- `inventory.inspect_scope(task: dict, dates: tuple[str,...], *, connection_factory: Callable, reports_root: Path, now_utc: datetime, windows: Mapping) -> dict`，返回协议 v1。
- `evidence.classify_report(job: dict | None, attempt: dict | None, *, expected: dict, durable_rows: int | None, matching_rows: int | None) -> dict`，返回 state/reason_codes/recovery_kind，不产生 SQL 或 API。
- `windows.can_create(product: str, report_key: str, report_date: date, *, now_utc: datetime, country: str, evidence: Mapping) -> bool`；未知能力窗口为 false，不猜统一保留天数。

- [ ] **Step 1:** 写以下纯函数红测；另覆盖 job 缺失、遗留行无协调身份、跨国/规格/请求哈希错配、ORPHANED/CREATING、导入失败、有 ID 的处理中状态与非法源行数。

```python
from amazon_ads_api.business.portal_backfill.evidence import classify_report


def test_zero_rows_require_explicit_completed_import_evidence():
    expected = {"profile_id": "411773750468707", "country_code": "US", "report_key": "campaigns", "report_date": "2026-11-20", "spec_version": 1, "request_hash": "request-a"}
    job = {**expected, "status": "COMPLETED", "import_status": "IMPORTED", "report_id": "report-a", "source_row_count": 0, "saved_row_count": 0}
    attempt = {"report_id": "report-a", "status": "COMPLETED", "explicit_zero_rows": True}
    ok = classify_report(job, attempt, expected=expected, durable_rows=0, matching_rows=0)
    assert ok["state"] == "complete"
    bad = classify_report({**job, "source_row_count": None}, attempt, expected=expected, durable_rows=0, matching_rows=0)
    assert bad["state"] != "complete"
```

- [ ] **Step 2:** cwd `D:\python\amazon_ads_api`，Run `.\.venv\Scripts\python.exe -m pytest tests/test_portal_backfill_inventory.py -q -p no:cacheprovider`，先缺模块 FAIL。
- [ ] **Step 3:** 在只读事务中查询固定白名单表的必要列：`sp/sb_report_jobs`、对应 attempts、`sp/sb_daily_sync_stage_runs`、`sp/sb_daily_report_rows`；History 使用对应 stage 的分页/验证/manifest 证据并核对 `ads_change_history` 身份。规格与 key 列表从各自现有 specs 导入，不复制成另一套常量。
- [ ] **Step 4:** 所有预览 SQL 先 `SHOW INDEX` 与 `EXPLAIN`；匹配已有索引且 Extra 无 filesort/temporary 才执行。按 Profile/国家/日期/key 做命名列读取及独立范围 COUNT；没有 key 或 type=ALL 的明细计数拒绝执行。不得调用具有 commit/DDL/状态修复副作用的既有 repository 读方法。fake connection 对写语句、commit、API 客户端构造直接抛错，测试证明这些路径未触达。
- [ ] **Step 5:** 对每个有效逻辑 job 核对规范请求、当前 spec version、Report ID 与 source/saved/durable。manifest 必须在项目 reports root 内、体积最多 4 MiB、作用域吻合；缺失证据标 partial/unknown，允许有原 ID 的受控证据恢复，不能据此自动新建报告。
- [ ] **Step 6:** 创建窗口策略保存在 `windows.py` 的验证元数据中，包含产品/key、官方来源链接、核对日期与具体窗口；激活前由实施者只读查核官方公开文档并记录到 `docs/PORTAL_BACKFILL.md`，不是生产接口探测。未核实的窗口为 unknown、禁止新建，只开放能复用既有身份的恢复路径。测试分别注入已核实/未知/过期三种策略，不用测试假常量冒充已核实生产值。
- [ ] **Step 7:** 同命令 PASS；六层任一缺失不算整日完成；History 单独展示。scope_digest 使用排序、固定键序列化后的身份/计数/验证证据，不含采集时间等易变展示字段。

## Task 7: 原生锁内的公开受控执行边界

**Files:**
- Create `D:\python\amazon_ads_api\amazon_ads_api\business\portal_backfill\execution.py`
- Modify `D:\python\amazon_ads_api\scripts\sp_local_sync.py`
- Modify `D:\python\amazon_ads_api\scripts\sb_local_sync.py`
- Create `D:\python\amazon_ads_api\tests\test_portal_backfill_execute.py`

**Interfaces:**
- 两个原生 CLI 公开 `execute_plan(args: argparse.Namespace, *, before_live: Callable[[],None] | None = None, report_guard: object | None = None) -> dict`；`main()` 保留原输出、退出码和按模式的授权约定。公开函数自身执行原有授权条件，不依赖 main 独有检查；传入 portal 保护钩子时，对所有模式额外要求精确 Confirm。不改变原生独立 history 模式原本的确认规则。
- `execution.execute_step(request: dict, *, inspector: Callable, native_executor: Callable, now_utc: datetime) -> dict`。
- `execution.ReportCreateGuard(allowed_requests: Mapping[str,int])`；`wrap(reports_api: object) -> object` 仅包裹 create/get/wait/download 的既有方法，每个许可最多消费一次。

- [ ] **Step 1:** 红测 `test_preflight_and_lock_precede_any_client_construction`、`test_existing_report_id_never_creates_a_second_report`、`test_only_selected_missing_stages_are_requested`、`test_unknown_create_outcome_consumes_permission`、`test_orphaned_profile_blocks_native_recovery_side_effect`、`test_scope_change_requires_new_check`。
- [ ] **Step 2:** 同目录 Run `.\.venv\Scripts\python.exe -m pytest tests/test_portal_backfill_execute.py -q -p no:cacheprovider`，期望公开入口不存在而 FAIL。
- [ ] **Step 3:** SP 保留固定 `LocalProcessLock`；SB 用 `SBLocalProcessLock`。SB 受控路径必须先获锁再调用 `build_live_runner`（现有代码顺序相反，会先查 Profile）；二者在锁内先 `before_live`，之后才构造原生 API/DB 写入口，不能外层获锁后再次调用 CLI main 造成双重锁。
- [ ] **Step 4:** `before_live` 使用 Task 6 的只读核查：本 Profile 的任何 CREATING 会被原生 `recover_creating` 扫到，因此必须阻塞以免顺带修复范围外记录；ORPHANED 则只阻塞本次请求范围，其他日期已有 ORPHANED 不会被该原生恢复函数改动，不应误封整个账户。实际相关同步进程/原生锁忙时拒绝。新完成的范围跳过，新增缺失/新版本/新请求身份必须重新确认；不清理旧 RUNNING 状态。
- [ ] **Step 5:** Portal 只执行 `reports --date ... --resume` 或 `history --date ... --resume` 对应的公开函数，country/Profile 固定。不得执行 snapshots/date/range/refresh/schema，不传 `--retry-failed`。由门户把最多两个选中日期分为一个 batch，逐阶段 fail-fast；离散日期不能转换成含未选中日期的连续 range。
- [ ] **Step 6:** `ReportCreateGuard` 仅对预览明确披露且仍无已有 ID 的 canonical request hash 放行一次；调用上游前先消费许可，即使异常也不在同一步重新创建。有原 ID 的层新建许可为 0；已有 native 状态继续是创建结果不确定时的持久事实。guard 传给实际 coordinator/provider，不能仅包裹一个未被执行器使用的对象。
- [ ] **Step 7:** 公开函数返回 native 结果；适配层仅抽取 requestedComplete、各层安全状态/计数、固定错误码。成功还要 Task 6 的独立只读 verify；原生任一非预期失败阻断后续步骤，不把聚合 PARTIAL 当作阶段完成。
- [ ] **Step 8:** 运行新测试与 `tests/test_sp_local_sync.py tests/test_sb_daily_sync.py tests/test_mature_refresh.py`，保证未传新钩子的原生 CLI 默认语义、独立 history 授权条件、定时 D-1/D-8 和锁路径不变。不得运行真实 CLI 作验收。

## Task 8: 桥接入口、披露与能力激活

**Files:**
- Create `D:\python\amazon_ads_api\scripts\portal_backfill.py`
- Create `D:\python\amazon_ads_api\docs\PORTAL_BACKFILL.md`
- Modify `D:\python\amz_portal\backfill\catalog.py`
- Modify `D:\python\amazon_ads_api\tests\test_portal_backfill_execute.py`

**Interfaces:** `scripts.portal_backfill.main(argv: list[str] | None = None, *, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int`。协议及 task key 继承主计划；API 操作披露由项目根据真实 specs 与选定 scope 生成。

- [ ] **Step 1:** 写 JSON stdin/输出一轮测试、unknown field/unknown task 拒绝、preview 不调用 native_executor、execute 未带精确 Confirm 在任何 DB/API 构造前失败、verify 仅只读、超大输入拒绝等测试。
- [ ] **Step 2:** Run `.\.venv\Scripts\python.exe -m pytest tests/test_portal_backfill_execute.py -q -p no:cacheprovider`，先新入口 FAIL。
- [ ] **Step 3:** 严格 schema、固定六层 specs、确定国家/Profile；preview 输入不能指定 db-config/output-dir/lock-file/command。桥接内部运行时使用项目默认配置，不把凭据传给门户或保存到 request。
- [ ] **Step 3a:** `--self-check` 走纯静态分支，仅返回 protocol/task_keys 两字段，与门户 Task 3 握手约定一致；必须早于业务模块/配置载入，测试证明它不打开数据库、凭据或 API 客户端。
- [ ] **Step 4:** disclosure 列出 Profile 查询、报告创建/状态查询/下载、History 与认证刷新可能调用的真实方法/path、region、日期/body、保存表/项目产物与原生重试次数。既有 ID 和每个新建许可均可核对；未知下载 URL 只说明由报告状态返回，不输出签名链接。不暗示会更改广告配置。
- [ ] **Step 5:** 用有界内存捕获 native 输出，只输出白名单 JSON 字段；stderr 不原样转发或落门户日志。主路径未知异常只输出固定 error_code。
- [ ] **Step 6:** 门户只有在脚本、项目解释器与协议自检均可用时激活四项 Ads 任务。文档记录“只读检查需要数据库，不需要网页服务 5010；真实补数需要独立 Confirm”。全部离线测试 PASS；不安装/启动/恢复原任务。
