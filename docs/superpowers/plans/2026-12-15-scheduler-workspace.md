# 全量任务与按需补拉实施计划

> 采用 Superpowers 分模块开发、独立规格与质量复核，保留当前 dev 工作区，不自动提交代码。

**目标**　从统一清单选到具体业务，查看真实执行、数据与重试，并按允许的内容预览和确认补拉。

**结构**　Portal 只读观察层、固定项目适配器、可持久追踪的单一操作队列、同页运营界面。业务校验留在各自项目的解释器进程内，门户不保管业务凭证。

**技术**　FastAPI、Python、SQLite、原生 JavaScript 与 CSS、pytest、Chrome Playwright。

**依据**　[设计稿](../specs/2026-12-15-scheduler-workspace-design.md)。用户已选择统一展示、预览确认、中心内执行，并委托开发者决定细节交付验收。

## 全局约束与复核要点

Windows 继续执行日程，禁止修改系统任务、Codex 自动化、开关和接管。不得调用真实业务 API、写业务库、花费积分、实际运行补数或对外通知。优先只在 Portal 新增文件。项目已有大量未跟踪源文件，保留其余会话的所有变更。先用失败用例确认缺失，再实现并复跑，隔离演练后独立复核。原有广告页、权限、反向代理、浅色和深色、窄屏必须继续可用。

清单由 scheduler/desk.py 的 desk(snapshot, overview, roots, now, *, codex_home=None) 生成。snapshot 是 Windows 快照，overview 是既有含 inventory 且附带 history 的调度汇总字典，roots 是 project_id→Path 字典，now 为带时区的北京时间 datetime。返回 {'tasks':[...], 'sources':[{'name':str,'note':str,'available':bool}]}。每项固定字段 key 唯一、category 中文、title 中文、project 项目 ID、project_name 中文或原展示名、name 来源任务名、source 值 Windows/Codex/项目内、kind 值 scheduled/on_demand、countries 为 US/UK 的列表（不限站为空）、enabled 布尔或 null、schedule 字符串、content 中文、execution 当前执行状态、last_result 上次结果、last_run/next_run 为带时区 ISO 或 null、data_state 为 完整/有缺口/待核实/已更新/待生成/不适用 之一、data_date 为业务日期或周次字符串或空字符串、data_note 中文、retry_policy 中文、retry_note 中文、logs 数组，每项 {at:带时区 ISO 或 null,source:str,result:str,note:str}。字段均只含白名单材料。六条 Ads 用已有 task.key。其余 Windows 任务严格按项目和完整路径指定 weekly-us, weekly-uk, sp-api-promotions, sp-api-influencer-amazon, tiktok-market, selection-weekly, ads-web；不匹配或重复登记不得借用这些键，按需服务独立计数。商品目录内部任务 product-refresh，三个限定 Codex 名称分别标识，其余动态任务只读。主进程根据可补任务 key 附加 repair 字段或 null，晨检可引导到分站补拉，不重发。

新增调度与补拉框架放在 D:/python/amz_portal。实测发现两个原有广告手动补拉校验与本机原件不兼容，在原有补拉模块做了限定修正，说明见文末。独立执行器文件 scheduler/repairs/ads.py, selling.py, extras.py 仅由可信 native.py 从固定目录导入。在执行器进程内 cwd=对应项目根目录，sys.path 含对应项目和 Portal，项目代码延迟导入，禁止在线测试。每模块实现 preview(selection: dict, root: Path, now: datetime) -> dict 和 execute(selection: dict, root: Path, now: datetime, binding: dict) -> dict。now 为带北京时间时区的 datetime。selection 仅有 key:str, country:str, dates:list[str], contents:list[str], budget:int。dates 为升序唯一 YYYY-MM-DD，周为周一；非日期型空列表。contents 按字典序，无重复，budget 默认 0。主进程按登记限定项目、国家、日期和内容，执行器也须验证范围。详情如下。
- ads.py 对 ads-sp-us, ads-sp-uk, ads-sb-us, ads-sb-uk，US/UK，1 至 31 个站点昨天或更早业务日，contents 是 reports（六层缺失部分）、history 任一或两者。优先安全，也可在可证明无越界时额外支持单层，先沟通。
- selling.py 对 sp-api-promotions，US，[北京今天]，contents=['promotions']（Coupon 与 Promotion 一起）；sp-api-influencer-amazon，US，[]，contents 为 order_time,logistics 任一或两者。只补必要空字段。披露按原项目规定，不回传订单、PII 或凭证。
- extras.py 对 weekly-us / weekly-uk，US/UK，已结束的周一，1 至 8 周，contents=['weekly']；tiktok-market，US，最多 14 个 UTC 昨天或更早日期，contents 为 products,videos,lives,creators 一个或多个；selection-weekly，US，[]，contents=['missing_nodes']，仅本周缺失抓取，budget 手填 1..5000 积分，严格预算，不重发或生成付费推荐。与各项目时间语义或能力冲突先说明。
- preview 仅返回 {'items':[{'date':'YYYY-MM-DD'或'', 'content':同上内容枚举, 'state':'ready'|'skip'|'blocked', 'note':'固定说明'}], 'disclosure':['已脱敏的固定说明，必要的接口及参数、用途、保存位置、费用等'], 'binding':{只供执行核对的 JSON 可序列化对象}}。每一日期×内容一条，无日期以 '' 表示，note 最多 320 字，disclosure 最多 48 条每条 640 字。禁止包含原始报错、URL 密钥、个人数据、文件路径及外部自由文本。binding 留在子进程，父进程只保存其摘要。native.py 执行前再次预览并核对摘要后传入刚取的 binding，执行器在实际操作前核验身份、范围和项目锁。binding 要稳定，不带本次检查时间和不相关的易变数据。跳过完整，不要扩面。只要含 blocked 不会启动。execute 每次只收到已确认的一项 ready（selection.dates 为单日或空，contents 单项），binding 是该单项重新预览的 binding。返回 {'state':'succeeded'|'failed'|'needs_review'|'skipped', 'note':'不超过 320 字的固定说明'}。严禁单纯依据退出码断言已完成。预览或执行不确定时表明原因，禁止假成功。所有写入只允许 execute 路径并使用真实项目已有的受控业务方法，测试必须注入假环境。

## 任务一　汇总与日志

- [x] 新建 tests/test_scheduler_desk.py。临时目录构造 12 项 Windows 定时、按需、暂停、跨日、错站、未知、重复和日志损坏。加入付费项目和工作区外任务，测试不能读到个人内容。
- [x] 实现 scheduler/desk.py 及按职责拆分的 scheduler/desk_sources.py、scheduler/desk_logs.py。读取稳定白名单日志和有界只读 SQLite，拒绝链接、越界和未脱敏异常。核对广告的业务日与计划日，周报以实际 occurrence 而非轮询计重试，历史和当前状态分开。Codex 仅限已确认业务定义，绝不读取 prompt 或记忆正文。
- [x] 运行 `python -B -X utf8 -m pytest -p no:cacheprovider -q tests/test_scheduler_desk.py tests/test_scheduler_inventory.py`。正常输入时同一实际登记只出现一次，错误源独立降级。

## 任务二　Ads 日报与 History

- [x] 新建 tests/test_scheduler_repair_ads.py，临时数据覆盖按日期、站点、阶段授权，不可重建和过期、已有 ID、计数不符、正在运行与并发变化。真实调用路径使用假依赖。
- [x] 实现 scheduler/repairs/ads.py，复用 amazon_ads_api/business/portal_backfill 的 inventory、windows、execution 与现有报告防重逻辑。站点日期、权限、scope 和 stage_plan 在执行前及原生锁内核对。核验失败不能伪造完成。
- [x] 运行 `python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_repair_ads.py`，并在项目解释器跑隔离演练，核实其中一个日期、一个阶段不能放大写入范围。

## 任务三　促销与达人

- [x] 新建 tests/test_scheduler_repair_selling.py，模拟今日快照、空字段、错站、越界日期、漏报、已经更新和并发变化。禁止实际请求。
- [x] 实现 scheduler/repairs/selling.py，复用同级 amazon_sp_api 的固定入口和项目数据模型。预览计算可写范围并披露调用，不构造真实网络客户端。执行使用同一范围及原项目锁，禁止读取不相干的私有字段、覆盖现有值。
- [x] 运行 `python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_repair_selling.py`，验证独立脚本接入。

## 任务四　周报、市场和选品

- [x] 新建 tests/test_scheduler_repair_extras.py，模拟跨年周历、空数据、完整数据、单榜单、采集中、预算不足与不可回填的线索。
- [x] 实现 scheduler/repairs/extras.py。使用各项目现有服务或业务函数，细分缺失和业务执行结果。只读检查不触发初始化、迁移、登录、远程请求或费用，执行要防并发。缺失源或范围不可靠时给出脱敏说明。
- [x] 运行 `python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_repair_extras.py`。核对锁、范围与结果。

## 任务五　路由、计划和单队列

- [x] 新建 tests/test_scheduler_repairs.py、tests/test_scheduler_desk_api.py，模拟失效会话、伪造范围、越权、脚本调用、重复确认、计划过期、更改后重检、断线恢复和旧补数占用。
- [x] 新建 scheduler/repairs/{__init__,catalog,native,runner,store,service}.py 与 scheduler/desk_routes.py。固定协议，GET /api/scheduler/workspace 返回清单，GET /api/scheduler/repairs 返回最近作业，POST /api/scheduler/repairs/preview 接收 selection，POST /api/scheduler/repairs/confirm 仅接收 plan_id 与 confirmation，POST /api/scheduler/repairs/cancel 仅接收 run_id。复用 require_admin、_guard、no-store，严格字段校验。预览绑定会话和范围，确认原子去重，临近定时和业务运行中禁止启动。
- [x] 将新路由附加到 scheduler/__init__.py，分开手动记录与 Windows 日程，统一新旧补数互斥。单步运行前在固定解释器内复核摘要和原业务范围。作业状态按步骤持久化，服务中断不重放，明确不确定结果并允许安全复核，取消只影响剩余步骤。
- [x] 运行 `python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_repairs.py tests/test_scheduler_desk_api.py tests/test_scheduler_api.py tests/test_backfill_routes.py`，核对所有拒绝分支无派发。

## 任务六　任务工作台

- [x] 新建 tests/test_scheduler_workspace_ui.py，Chrome 隔离验证筛选、手动补拉、选择不同站点和内容、预览差异、二次提交、会话切换、错误和历史。
- [x] 创建 scheduler/static/workspace.js 与 workspace.css，最少修改 scheduler/static/index.html、scheduler.js。默认进入全部任务，支持分类、项目、站点、状态、来源检索，任务详情显示任务内容、执行记录、最新数据和重试。广告批次保留原有独立视图，旧服务能力缺失时原页继续使用。
- [x] 自定义入口按 capability 生成日期、周、具体内容、预算。点击仅预览，展示跳过项与影响，确认后只传 plan_id 和精确确认文本。允许查看记录、进度、结果和取消。运行 `node --check scheduler/static/workspace.js` 与 `python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_workspace_ui.py`。

## 收尾与交付

- [x] 核对本机实时只读基线。复核数据分类、能力限制、任务身份、执行器和最终合并结果。浏览器端对接临时 HTTP 服务，实际验证预览、执行假任务、查询历史。运行调度与补数回归。更新 docs/ads-scheduler-operations.md，交代真实可用能力与上线状态。

## 验收记录（2026 年 12 月 15 日，北京时间）

**交付范围**　按业务归类的 16 条定时任务和 1 项按需服务，来自 9 个 Portal 项目的实际登记和限定的本机配置。每项都有内容、执行、数据和重试栏。数据不可证实时保留「待核实」。在 10 项可单独核验的任务上提供补拉入口。两项晨检共用日报入口，不增加后台任务，也不重发通知。

**实现中的调整**

- 周报增加只读本机报告目录核对，商品目录增加启用商品和定时保存记录核对。结果缓存不超过一分钟，来源异常时单独降级。区分数据保存、程序唤醒及任务成功。
- 原定只改 Portal。用本机真实原件只读核验时发现，广告项目的手动补拉模块把无筛选的空值和 MySQL 唯一索引明确查无记录的部分计划判作异常。因此在 `amazon_ads_api/business/portal_backfill/evidence.py` 和 `inventory.py` 做了有限兼容，并补充项目侧回归。未知筛选、索引不符、冲突身份、孤立明细及结果不明仍拒绝创建。未改 Windows 日常拉取和晨检入口。
- 主程序共用现有补数库进行并发控制。在可执行预览首次保存时才创建本机作业记录，业务库无结构变更。取消权限只属于发起会话。

**验证证据**

| 检查 | 观察结果 |
|---|---|
| 真实来源，只读 | Windows 12 条定时及 1 条按需，另有项目内每小时检查和 3 条暂停的 Codex 配置。美国周报 26W49，英国周报 26W50，商品目录无启用商品 |
| 本机 10 项预览 | 已有周报、榜单、促销和完整日报跳过。原有 SB 进程占用时两站受阻。广告变更历史前次失败时保留原生限制。未调用业务 API |
| 路由与 Chrome 隔离演练 | 英国 SP 两日两项共 4 步，模拟执行 3 步，已完整跳过 1 步。刷新后能查记录。新旧响应的 4 个晨检单站结果一致 |
| 测试及独立复核 | Portal 非浏览器回归 1,281 项、浏览器全量回归 253 项通过。随后新增旧接口兼容用例，工作台 34 项通过。广告原生回归 374 项通过。分模块审查及最终独立复核无遗留阻断 |
| 运行情况 | 自动审批拦截了本次主动重载命令。之后观察到 Portal 5000 已于 17:59:16 独立重启，晚于所有调度后端改动。本机及公网入口均跳转登录，未登录的清单、记录接口均返回 401。未用真实账号登录，也未提交生产作业 |

**回退**　保留 Windows 日程、业务库和 Portal 作业账本。确认新旧补拉无在途步骤后，协调其他工作区改动，仅回退本次调度前后端、任务采集字段、旧队列互斥和两个手动补拉校验改动。整体回退前后都要核对已发起的作业和子进程，勿通过删除本地记录重新执行。不回退其他会话的控制台和商品目录代码。

运营验收按[使用手册](../../ads-scheduler-operations.md#manual-repairs)进行。在实际界面输入确认文本并提交之前，只做预览。
