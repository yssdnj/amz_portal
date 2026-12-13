# Amazon SP API Backfill Adapter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 SP API 促销当前采集和 Amazon US 达人空字段补齐提供不会伪造历史、扩大记录范围或混入 TikTok 的受控入口。

**Architecture:** 预览与执行适配均放在 SP API 项目，读取现有本机配置，复用 PromotionSyncService 和 Amazon 订单 run_sync。增加少量 opt-in 依赖注入/作用域保护，原定时入口默认行为不变；创建意图日志补足原生促销“先 API 创建、后保存 ID”的不确定窗口。

**Tech Stack:** 项目现有 Python/SQLAlchemy/httpx/pytest、标准库 JSON/hashlib；不新增表或依赖。

**Spec:** `D:\python\amz_portal\docs\superpowers\specs\2026-11-23-amazon-task-backfill-design.md`

## Global Constraints

继承主计划全部约束。这里只允许 US Amazon 分支；不调用 TikTok，不调用 `sync_influencers.py --execute`；不允许浏览器传任意 now-utc，不用过去日期冒充观察时点；不覆盖已有字段，不清除 RUNNING，不自动新建第二份未知结果报告。真实 API 逐次披露并等待精确 `Confirm`，开发中全部使用注入 fake。

## Review Focus

主计划风险 4/5 对应 Task 10；另外检查促销已完成不强刷、耗尽重试不重置、订单来源/版本变化、字段组保护、所有输出不含 PII/令牌。

## Task 9: 当前促销与 Amazon 待补记录的只读预览

**Files:**
- Create `D:\python\amazon_sp_api\backend\biz\portal_backfill\__init__.py`、`inspection.py`、`scope.py`
- Create `D:\python\amazon_sp_api\tests\unit\test_portal_backfill.py`

**Interfaces:**
- `inspection.preview_promotions(*, connection_factory: Callable, now_utc: datetime) -> dict`。
- `inspection.preview_influencer_orders(*, repository: object, now_utc: datetime) -> dict`。
- `scope.candidate_scope(rows: list[dict]) -> dict`：返回排序的记录 UUID/版本/不可逆业务身份摘要、待补字段组计数和 scope_digest，不返回订单号。
- `scope.assert_current_day(approved_at_utc: datetime, *, now_utc: datetime) -> None`：仅允许同一北京时间日期且距预览不足 900 秒。

- [ ] **Step 1:** 写完全离线红测，使用 fake repository 与具名结果，不加载数据库配置、不连接 MySQL。

```python
from datetime import datetime, timezone
import pytest
from backend.biz.portal_backfill.scope import assert_current_day


def test_beijing_midnight_invalidates_promotion_plan():
    approved = datetime(2026, 11, 23, 15, 59, tzinfo=timezone.utc)
    now = datetime(2026, 11, 23, 16, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        assert_current_day(approved, now_utc=now)
```

- [ ] **Step 2:** cwd `D:\python\amazon_sp_api`，Run `.\.venv\Scripts\python.exe -m pytest tests/unit/test_portal_backfill.py -q -p no:cacheprovider`，先缺模块 FAIL。
- [ ] **Step 3:** 促销使用只读事务读取 `data_sync_runs/data_sync_attempts/promotion_report_jobs/promotion_report_job_attempts` 与对应 snapshot 证据；按 marketplace/feature/snapshot_date 和 seller scope 限定。核对 source/saved 与 snapshot 持久身份，不仅看退出码。没有采集的历史日显示 not_available；今天已完成无执行步骤，今天缺少时可预览一次正常当前采集；未完成任务只按已保存范围/ID 恢复。
- [ ] **Step 4:** RUNNING、租约未释放、创建结果不确定、终止报表需新代次或原生最多三次 attempt 已耗尽等状态标 blocked，不修改它们。fake SQL 通道拒绝写语句/commit/GET_LOCK；COUNT 查询先按既有索引 EXPLAIN，无可用计划则 unknown。
- [ ] **Step 5:** 达人使用 `OrderSyncRepository.candidates()` 的只读候选与 `needed_groups/valid_order_id` 的现有规则，不进入 `locked()`。预览冻结有效 Amazon 记录 UUID、version 与业务身份摘要；新增记录不自动加入计划。公开结果仅记录数、唯一订单计数和字段组计数，private_scope 也不保存订单号、ASIN、地址或完整记录。
- [ ] **Step 6:** 测试非法 CONSUMER 单号、已删除、非 Amazon、仅一项物流有值、成功合法零候选、不同订单对应多个记录、版本改变、月份越界和凭据缺失。异常只用固定错误码。同命令 PASS。

## Task 10: 受控执行、创建意图与安全桥接

**Files:**
- Create `D:\python\amazon_sp_api\backend\biz\portal_backfill\execution.py`、`creation_journal.py`
- Create `D:\python\amazon_sp_api\scripts\portal_backfill.py`
- Modify `D:\python\amazon_sp_api\scripts\sync_promotions.py`
- Modify `D:\python\amazon_sp_api\scripts\sync_influencer_orders.py`
- Modify `D:\python\amazon_sp_api\tests\unit\test_portal_backfill.py`
- Modify `D:\python\amz_portal\backfill\catalog.py`

**Interfaces:**
- `execution.execute_promotions(request: dict, *, inspector: Callable, runner: Callable, now_utc: datetime) -> dict`。
- `execution.execute_influencer_orders(request: dict, *, repository: object, catalog: object, client_factory: Callable, times_path: Path) -> dict`。
- `creation_journal.CreationJournal(root: Path)`，`begin(identity: dict) -> str`、`record_id(intent_id: str, report_id: str) -> None`、`acknowledge(intent_id: str, *, report_id: str) -> None`、`unresolved(identity: dict) -> bool`。只有独立读取原协调表确认同一 ID 已持久化后，才允许 acknowledge；不能因 API 返回了 ID 就宣告协调落库成功。
- `execution.ScopedOrderRepository(base: object, private_scope: dict)` 实现原订单 repository 的 `locked/candidates/apply/verified_times` 协议；`locked` 只获取一次原锁并在锁内校验冻结范围，其他方法限制候选或委托原 repository。
- `scripts.sync_promotions.run_local(now_utc: datetime, *, reports_client_wrapper: Callable | None = None) -> SyncResult`，新增可选 wrapper 默认不改变现有执行路径。
- `scripts.sync_influencer_orders.run_sync` 新增可选 `event_sink: Callable[[dict],None] | None = None`；无 sink 保留现有 CLI，门户模式只发送允许的字段/计数。
- JSON bridge `main(argv=None, *, stdin=sys.stdin, stdout=sys.stdout) -> int` 与主计划协议相同。
- `--self-check` 在任何业务配置和客户端载入前返回封闭 `protocol/task_keys` 静态握手，不能以一次真实 preview 代替能力自检。

- [ ] **Step 1:** 添加 `test_missing_confirm_never_builds_an_api_client`、`test_all_order_calls_belong_to_frozen_amazon_scope`、`test_new_or_changed_record_requires_recheck`、`test_order_native_lock_is_acquired_exactly_once`、`test_unchanged_completed_promotion_does_nothing`、`test_uncertain_create_journal_blocks_repeat`、`test_report_id_survives_repository_ack_failure`、`test_public_output_contains_no_order_or_credentials`、`test_native_entrypoints_keep_existing_defaults`。
- [ ] **Step 2:** 同目录 Run `.\.venv\Scripts\python.exe -m pytest tests/unit/test_portal_backfill.py -q -p no:cacheprovider`，先新接口 FAIL。
- [ ] **Step 3:** 执行桥接在任何客户端/写库构造前校验精确 Confirm、任务、15 分钟期限与当前日期。促销确认范围冻结于服务端预览时间；只允许同一北京时间当日的新鲜预览，沿用同日既有 run 的已保存窗口，禁止输入任意历史时刻、重复已完成 run 或重置 attempt_count。新的候选窗口由既有 `build_report_specs` 生成，在确认页完整展示；原生观察时间仍记录真实采集时间。
- [ ] **Step 4:** 为促销 reports client 注入创建保护 wrapper：有原 ID 时不允许新的 create；仅预览明确披露的新逻辑身份可创建一次。调用 API 前在项目 `logs/portal_backfill/` 原子落创建意图并 fsync，收到 ID 后先安全记下 ID，再交回原协调器持久化；意图只含逻辑摘要、run/intent UUID、时间和 report ID，不存凭据/原始响应。
- [ ] **Step 5:** 意图未确定、API 超时/无响应或有 ID 但协调持久化未确认时，整个运行 needs_review，后续预览必须读取 journal 并阻塞重建。独立只读验证原协调表的同一 ID 已持久化后，才能 acknowledge 该意图；导入仍未完成时可按原 ID 恢复，不能因此允许再次 create。不能让 PromotionSyncService 的下一轮 attempt 盲目再次创建；同一步创建许可预先消费，任何异常不恢复许可。已确认 FATAL/CANCELLED 也不自动开启新代次，由人工重新审查。
- [ ] **Step 6:** 把 `ScopedOrderRepository` 传给原 `run_sync(..., execute=True)`，由 run_sync 调用其 `locked()`，仅获取一次原 `OrderSyncRepository.locked()`；不得在外层获锁后再让 run_sync 重复获锁。在原锁内重新核查冻结 UUID/版本/业务身份摘要，candidates 只返回确认范围；任何原记录改变则重新检查，不补新出现的记录。apply 委托原空字段组与并发保护；只构造 Amazon FulfillmentOutboundClient，绝不调用混合同步入口或 TikTok client。
- [ ] **Step 7:** 日志使用白名单 event_sink，不能依赖正则去删除任意 PII 后再输出；stdout/native 异常文本不原样进入门户。私有 journal 保存无原始订单号，公开 JSON 也不包含本地凭据路径或签名下载地址。
- [ ] **Step 8:** disclosure 包含生产 NA/US、`ATVPDKIKX0DER`、Reports POST/GET/document/下载与 LWA token 刷新；达人包含 `GET /fba/outbound/2020-07-01/fulfillmentOrders/{sellerFulfillmentOrderId}`、无 query/body、记录范围/计数、可能读取的敏感信息与仅保存的允许字段。使用完整操作 path 模板与冻结记录作用域，不在侧栏或运行日志泄露订单号。
- [ ] **Step 9:** 运行新测试与 `tests/unit/test_influencer_order_sync.py tests/unit/test_influencer_order_sync_cli.py tests/unit/test_sync_orchestrator.py`。确认原 08:00 混合任务与促销任务的入口/时间/启用状态均未改变；只有新桥接接受新受控请求。激活门户两个 SP API 任务能力后进入主计划 Task 11，仍不执行真实补齐。
