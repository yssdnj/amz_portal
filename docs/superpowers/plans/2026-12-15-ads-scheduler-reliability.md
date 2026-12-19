# 广告同步可靠性实施计划

> 使用 Superpowers 分模块开发和独立复核。工作区禁止自动提交。

**目标**　保留 Windows 现有六条任务，交付独立业务进度、按页有限重试及最近 90 个计划日的只读缺口追踪。

**结构**　Windows 继续运行本地 Python。日同步进程原子写入独立进度文件。Portal 只读关联现有汇总、晨检、进程和 SQLite 账本，按需向管理员显示。History 继续使用现有账户限流通道。

**技术**　Python 3.14、SQLite、FastAPI、原生 JavaScript、pytest、Playwright。按[设计稿](../specs/2026-12-15-ads-scheduler-reliability-design.md)第 4.1 和 4.2 节执行。

## 全局约束

两个项目均在 dev，已存在大量未提交的运行代码。操作仅限本次影响文件。测试在临时目录使用假执行器、模拟响应与独立账本。禁止修改 Windows 登记、管理与接管规则、真实补拉、广告数据、账户、通知和原生重试。独立复核后才上线界面，保护正在执行的任务。

## 复核重点

1. 旧批次、错站、伪造或过期进度不能覆盖当前业务证据。
2. 写进度失败不能打断原业务，外层中断不推断数据成功。
3. 提交冲突不得重发 HTTP，429 不能绕过共享冷却，手动路径不变。
4. 未归属事件、缺 ID、旧行遗漏和过期档案不能视为数据已补齐。
5. 分站筛选、会话退出、切换项目、过期响应、移动端和旧后端均需验证。

## 一　日同步进度与终态

广告项目在 `D:/python/amazon_ads_api`。新增 `scripts/sync_progress.py`，修改 `scripts/scheduled_ads_sync.py`。Portal 在 `D:/python/amz_portal`，新增 `scheduler/progress.py`，只在 `scheduler/overview.py` 的展示路径关联。测试文件分别为 `tests/test_sync_progress.py` 和 `tests/test_scheduler_progress.py`。

- [x] 先用失效、错站、被中断、外层早退而业务结束和写入失败的临时样例验证现有实现不提供进度。两个目录分别运行下方命令，新增断言先失败。
- [x] 实现 `track(args, plan)` 上下文，在定时环境、标准日志名及任务范围均匹配时启用。开始、每 30 秒、两阶段切换和最终汇总落盘后更新，退出可靠停止，失败降级。每个时间戳对应独立 `.progress.json`。写入字段为 version、product、country、profile、anchor、stamp、pid、startedAt、updatedAt、role、state、exitCode。状态为 running、completed 或 failed。
- [x] 关联 `cycle.progress`。返回 state、role、updated_at、stale、code，state 为 运行中、已结束、失败、待核实 或 已生成汇总。超过 180 秒且仍运行提示过期。只对匹配外层、账户、进程和日期的证据开放。终态以同轮配对汇总核验为准，不对外返回进程号、账户标识、路径。不得改变调度逻辑依赖的原始 attempts、execution、data。
- [x] 重跑以下用例，均应通过。用受控假执行器实际观察心跳更新和结束，核实没有残留写入。

```powershell
Set-Location -LiteralPath D:\python\amazon_ads_api
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_sync_progress.py tests/test_mature_refresh.py
Set-Location -LiteralPath D:\python\amz_portal
python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_progress.py tests/test_scheduler.py
```

## 二　History 锁冲突与网络重试

广告项目涉及 `amazon_ads_api/api/scheduled_history.py`、`amazon_ads_api/business/daily_sync/history_stage.py`、`scripts/sp_morning_recovery.py`，测试 `tests/test_change_history_sync.py` 和 `tests/test_sp_morning_recovery.py`。

- [x] 临时库持有读事务再执行一次模拟成功请求，复现提交时 SQLITE_BUSY。用假时钟复现底层 429、网络中断及外层整批重试。断言同一页最多 4 次、提交遇锁请求次数为 1、永久冲突有界退出。
- [x] 在 `HistoryLane.call` 处理既有锁的等待。已成功或已收到 429 的请求只重试本地提交，不重复发请求。尊重 Retry-After、原 900 秒预算、同账户排队与 D−1 优先，瞬时 DNS/连接故障使用同一页预算。永久错误、身份不明和计数异常拒绝继续。限制定时 SP 的外层重复重试，非定时调用维持原逻辑。
- [x] 实际运行以下用例至全部通过，复查冷却落盘和连接释放。不触及手工拉取及报告创建。

```powershell
Set-Location -LiteralPath D:\python\amazon_ads_api
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_change_history_sync.py tests/test_sp_morning_recovery.py tests/test_sb_morning_recovery.py
```

## 三　缺口原因与只读查询

修改广告项目 `scripts/sp_morning_audit.py` 和 `scripts/sb_morning_audit.py` 的有限原因映射，Portal `scheduler/evidence.py`、`scheduler/__init__.py`，新增 `scheduler/gaps.py`。测试 `tests/test_sp_morning_audit.py`、`tests/test_sb_morning_audit.py`、`tests/test_scheduler_gaps.py`、`tests/test_scheduler_evidence.py`。

- [x] 构造跨站、同一天多次中间结果、仅归档、旧证据、同轮后来完成、缺失和损坏样本。验证不存在错误解除、静默计零或敏感字段输出。
- [x] 实现 `gap_report(root, store, now)`，仅使用最近 90 个北京时间计划日的两组晨检和现有只读账本。按计划、产品、站点、角色、日期、阶段、层去重。只用同轮当前已核实结果解除。无可靠结果则保留历史缺口并注明仅归档。对未知失败给固定提示。按需响应管理员 GET `/api/scheduler/gaps`，禁止缓存。字段为 from、through、available、partial、reviewed、expected、gaps。reviewed 与 expected 按已到期的产品晨检批次计数。每个缺口为 planned、product、country、role、date、stage、layer、reason、advice、archived，后一个字段为布尔值。其余为脱敏文本，日期用 ISO，产品 SP/SB，国家 US/UK。
- [x] 在临时账本、损坏文件、匿名请求及已有只读记录上验证查询。仅返回已核实的阶段和白名单标签，数据不足时标明覆盖范围。

```powershell
Set-Location -LiteralPath D:\python\amazon_ads_api
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_sp_morning_audit.py tests/test_sb_morning_audit.py
Set-Location -LiteralPath D:\python\amz_portal
python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_gaps.py tests/test_scheduler_evidence.py tests/test_scheduler_api.py
```

## 四　运营界面与验收

Portal `scheduler/static/index.html`、`scheduler/static/scheduler.js`、`scheduler/static/scheduler.css`、`tests/test_scheduler_reliability_ui.py`。说明写入 Portal `docs/ads-scheduler-operations.md`、广告项目 `README.md` 和 `docs/SP_LOCAL_SYNC.md`。

- [x] 浏览器先验证旧页面未显示业务心跳与遗留缺口，再接入一、三的只读字段。沿用现有项目、站点、任务组、主题与权限。在日同步详情列明外层、业务状态、阶段和心跳时间。历史缺口按需展开，单独标明统计窗口、覆盖程度、日期、站点、原因与建议，不能影响当天缺口组数。
- [x] 验证失败响应、旧接口、并发切换筛选、会话失效及窄屏布局。分别用实际浏览器和临时服务器执行，确保不触发真实任务。
- [x] 规格及质量独立复核，记录通过项、受限项和当前加载状态。禁止自动提交或启动任何既有计划任务。

```powershell
Set-Location -LiteralPath D:\python\amz_portal
node --check scheduler/static/scheduler.js
python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_reliability_ui.py tests/test_scheduler_ui.py tests/test_scheduler_controls_ui.py
```

## 2026 年 12 月 15 日验收记录

完成四项开发、分模块复核及修正后的独立终审。管理和接管校验仍按原有逻辑运行。原有 SB 晨检复用 SP 原因分类器，因此只需修改一处分类逻辑。SB 晨检另在 History 请求前接入同一窗口检查，并保留末页入库前检查。

| 验收范围 | 结果 |
|---|---|
| 广告侧日同步、晨检、补拉和 History 相关回归 | 655 项通过。假执行器实测 30 秒心跳，临时 SQLite 复现提交遇锁，确认不重放请求。 |
| Portal 调度中心 | 后端 313 项、浏览器 123 项通过。另用临时账本、隔离登录和本地 HTTP 服务在 Chrome 验证按需查询与窄屏筛选。 |
| 独立复核后修正 | 外层正常结束后的错误时间戳降级显示。补拉异常保留已知失败。成功标记与入库数、报告状态不符时不能解除缺口。混合 SB 事件另列未归属数。 |
| 现有记录只读复核 | 9 月 16 日至 12 月 14 日共 180 个产品晨检批次，能读取 6 份原件，5 批各站均有可核实结论或明确暂停，1 批英国 SP 未触发。可见 24 条明细。 |
| 扩大回归 | 其他 Portal 用例在商品目录并行变更期间有 1 项失败，按更新后的版本单独复跑通过。广告项目分组重跑，Git Bash 脚本 49 项通过，隔离锁目录的补数用例 207 项通过。AI 优化历史页语言切换断言在原提交 6914eb3 也失败，未改该页面。未运行需额外授权的 MySQL 写入测试。 |
| 加载状态 | 16:44 启动的 Portal 已注册新接口，本机匿名访问返回 401。管理员查询在隔离服务验证。对照进程沿用原实例。日同步和晨检脚本随下次自然启动加载，生产心跳、重试及晨检结果仍待自然运行确认。 |

本次没有操作 Windows 任务、真实补拉、主动投递通知或变更广告数据。历史缺口查询不附带执行入口。运行中的任务没有因本次实施被终止或重新启动。
