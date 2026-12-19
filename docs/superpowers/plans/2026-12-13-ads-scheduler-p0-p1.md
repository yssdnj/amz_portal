# Amazon Ads 调度中心 P0 与 P1 实施计划

> 分块实施，先测后改。独立复核，按工作区规则不提交。

**目标**　保护改名后的两条晨检，交付管理员可用的六项只读调度视图。
**架构**　沿用控制台、同源路径、ScheduledTaskMonitor 和原生脚本。只读解析可信本机证据，按计划日关联两日记录，脱敏后输出。
**技术**　PowerShell、Python、FastAPI、原生 HTML/CSS/JS、pytest。
**依据**　[试点设计](../specs/2026-12-13-ads-scheduler-pilot-design.md)与[跨境运营中台需求与现有资产汇总](../specs/2026-12-13-cross-border-platform-summary.md)。

## 统一边界与复核重点

仅 P0/P1。保留 dev 工作区现有未提交内容、原生任务、开关、触发器及登录身份，禁止真实拉取、发信、重装、调用广告接口或读取凭证。时间按北京时间。重点核查新旧名冲突、子进程未结束、计划日跨午夜、身份或数据日不符、受限账号越权。对照测试、实际只读采集、隔离网页三层验证。

## 接口约定

```text
All strings are Chinese display labels except ISO dates, enum state, identifiers.
GET ../api/scheduler/overview?planned=YYYY-MM-DD (optional)
{planned,today,collected_at:ISO|null,available:bool,stale:bool,groups:[{product:"SP"|"SB",tasks:[{key,name,product,country:"US"|"UK"|"",kind:"sync"|"morning",schedule:"21:00",enabled:bool|null,registration:"正常"|"冲突"|"未注册"|"未知"|"定义异常"|"旧名称",last_run:ISO|null,next_run:ISO|null,last_code:str|null,execution:str (current Windows + process),retry:str,cycle:Cycle}]}]}
GET ../api/scheduler/tasks/{key}/cycles?planned=YYYY-MM-DD => {cycles:[Cycle]} last 7 plan days ending at selected
GET ../api/scheduler/cycles/{key}.{YYYY-MM-DD} => Cycle, same keys expanded with attempts and days, overview also includes details if already read.
Cycle = {id:"ads-sp-us.2026-12-12",planned:"2026-12-12",execution:str,data:str,delivery:str,issues:[str],attempts:[{started:str,finished:str|null,code:int|null}],days:[{country:"US"|"UK",role:"D-1"|"D-8",date:"YYYY-MM-DD",status:str,stages:[{label:str,status:str,reason:str,passed:int|null,total:int|null,layers:[{label:str,status:str,reason:str,source:int|null,saved:int|null,durable:int|null}]}]}],recovery:[str],delivered_at:ISO|null}. No raw logs, IDs, exception text or URLs. Empty unobserved arrays [] and missing scalar null. ID keys ads-sp-us, ads-sp-uk, ads-sp-morning, ads-sb-us, ads-sb-uk, ads-sb-morning. Chinese execution labels include 运行中, 等待重试, 未到期, 暂停, 已结束, 待核实, 未触发, 外层中断，业务仍在运行. data examples 完整, 已补齐, 有缺口, 待核验, 证据不足, 已暂停. delivery examples 已送达, 待发送, 发送失败, 未生成, —.
```

## 任务一　P0 兼容

- [x] 在 D:/python/amazon_ads_api 的 tests/test_sp_morning_install.py、tests/test_sb_morning_install.py、tests/test_sp_morning_check.py 用隔离任务验证新名、有旧名、并存、回执缺失与已送达。运行下述测试，先确认旧名路径失败。
- [x] 修改 scripts/install_sp_morning_check_windows.ps1、scripts/install_sb_morning_check_windows.ps1、scripts/run_daily_sp_local_sync_windows.ps1，优先新名，旧名兼容，安装遇冲突或仅旧名拒绝创建，保留启用、令牌和重试判断。更新 README.md 相关引用。
- [x] 运行 `.\.venv\Scripts\python.exe -B -m pytest -q tests/test_sp_morning_install.py tests/test_sb_morning_install.py tests/test_sp_morning_check.py tests/test_run_daily_sync_windows.py` 全绿。两个安装脚本分别加 -DryRun 为 unchanged。严禁实际安装。

## 任务二　P1 批次解析

- [x] tests/test_scheduler_evidence.py 创建临时汇总、重试、回执和坏文件，校验 D−1/D−8、作用域、状态和敏感信息。先运行 `python -B -m pytest -q tests/test_scheduler_evidence.py` 观察缺能力。
- [x] scheduler/evidence.py 实现 `read_cycle(root: Path, key: str, planned: date) -> dict` 返回 Cycle。root 是广告项目根。仅读取匹配日期范围的 logs，固定账户、站点、产品、角色，按摘要与独立回执关联。缺失写“证据不足”，不臆测回执。
- [x] 单测通过后用真实 12 月 12 日样例确认两天、各六层、SB 429、通知投递及脱敏。

## 任务三　P1 接口和集成

- [x] tests/test_scheduler.py 针对权限、日期、六项身份冲突、进程、历史、失败降级、旧接口与无写操作加测试并运行 `python -B -m pytest -q tests/test_scheduler.py`。
- [x] scheduler/__init__.py、scheduler/overview.py 挂载只读 GET，固定稳定键，合并监控快照与同轮进程、证据。portal.py 增加注册。scheduled_tasks.py 增晨检分类并保留旧 ID，scheduled_tasks.ps1 只增加用于判别脚本范围的脱敏字段。console/page.py、console/static/index.html 仅给管理员显示相对链接。
- [x] 同上测试和原有 tests/test_scheduled_tasks.py、tests/test_console.py、tests/test_portal_roles.py 全绿，实际采集 2 组 6 项 4 启用。

## 任务四　P1 页面

- [x] tests/test_scheduler_ui.py 验证真实 DOM 的日期、筛选、切换、历史和详情展示、无写接口、异常显示。先确认未实现。
- [x] scheduler/static/index.html、scheduler/static/scheduler.css、scheduler/static/scheduler.js 实现控制台同源只读页面，数据通过上文 GET 获取。日期、运行和通知独立展示，空值和错误安全降级。
- [x] `python -B -m pytest -q tests/test_scheduler_ui.py` 及完整 Portal 测试全绿。用本机只读数据验证桌面、窄屏、直连和 /amazon/ 前缀。

## 交付前检查

逐项复核后再对整体检查。保留所有现有运行任务，不启动补跑。连续三个完整计划日为后续生产验收，不能用模拟结果代替。

## 2026-12-13 实施记录

已上线至 MWL。管理员可通过中台控制台的「调度中心」进入，网关地址为 `/amazon/scheduler/`。所有时间均为北京时间。

| 项目 | 实测结果 |
|---|---|
| P0 | 广告项目只调整两个晨检安装器和 SP 运行脚本的通知判定。两个安装器只做 DryRun，现有注册均报告 unchanged。两条晨检下次计划为 12 月 14 日 07:00。 |
| P1 | 新增独立 scheduler 模块，复用原登录、注册中心和任务采集。主程序只挂载路由。接入 SP 和 SB 两组共 6 条，4 启用、2 暂停，Web 启动任务未纳入。 |
| 只读样本 | 12 月 12 日 SB 两日各 6/6，变更历史两处限流 429，晨检消息已送达。12 月 13 日 22:48 确认两组美国站子进程存在，其中 SB 的外层中断，英国站保持暂停。 |
| 回归 | Portal 全量 799 项通过。补充晨检缺失样本后相关 106 项通过。广告侧相关 727 项通过。现有 Starlette TestClient 有依赖弃用提示。既有三条测试改为校验注册中心实际值、独立解释器导入和新增控制台入口的键盘顺序。 |
| 上线核验 | 在无活跃补数和连接时，通过 Uvicorn 正常退出并按原启动脚本恢复 Portal。该脚本检测到网关已运行，未启动新网关。6 条任务的 XML 摘要前后一致。本机和网关未登录页面跳转登录，3 个接口均返回 401。管理员和非管理员场景通过隔离会话验证。 |

本次没有接管触发器、手工补跑或发送消息。验收仍需核对改名后的首次自然晨检及 3 个完整计划日。使用原生任务记录、日报和晨检回执比对各站点、两日分层结果、重试与通知时间。未安装额外观察任务。

若只读页面出现问题，原计划仍独立运行。先撤下控制台的调度入口，必要时移除 `portal.py` 中的调度路由注册和导入后单独重载 Portal。无需重装、恢复或重命名 Windows 任务。
