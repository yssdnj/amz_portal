# 调度中心接入 Portal 现有 Windows 任务

依据 12 月 14 日确认的全量只读范围、[统一调度方案](../specs/2026-12-13-amazon-scheduler-design.md)和[广告试点](../specs/2026-12-13-ads-scheduler-pilot-design.md)。延续分模块实施、独立复核。业务项目、控制台、原生计划、调度归属和飞书渠道均保持原样。

## 一、目标

管理员一页看到所有项目已登记的定时任务和单列的按需服务。以 Portal 现有项目根目录匹配和 Windows 任务完整路径为准，同一任务多个触发器只计一次。现有 11 项定时应为 9 启用、2 暂停，另有 1 条按需服务。未知和读取失败不能显示为零。广告的 6 项继续按原批次、计划日和回执核验。其他项目以 Windows 最新观察为准，退出码不替代业务入库或交付证明。

## 二、实现顺序

- [x] 在 `tests/test_scheduler_inventory.py` 先用合成快照验证 `/api/scheduler/overview`。在 `scheduler/inventory.py` 和 `scheduler/__init__.py` 复用同一份采集结果，保留原 `groups`，独立返回 `inventory`。时间采用北京时间，任务标识使用项目和 Windows 任务路径的摘要。附加项不进入 `BY_KEY`、操作、派发、重试或接管。
- [x] 在 `tests/test_scheduler_inventory_history.py` 验证采样、重启、重复和乱序记录、丢失记录与不可写目录。由调度路由生命周期复用 Portal 已有的 Windows 只读采集器，随原观察开关运行，最近七次抽样写到 `.portal-runtime/scheduler-windows-runs.json`。只存任务摘要、Windows 启动时间和结果，不保存命令、原始错误或业务数据。不添加 Windows 计划任务，浏览器不发写请求。
- [x] 在 `tests/test_scheduler_inventory_ui.py` 覆盖全部项目、单项目、SP/SB、美英筛选、按需服务、明暗主题、窄屏、回读和失效会话。调整 `scheduler/static/index.html`、`scheduler/static/scheduler.js`、`scheduler/static/scheduler.css`。一般任务显示 Windows 时间、状态、结果、重试和历史，保留原广告详情。
- [x] 用 `python -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_scheduler_inventory.py tests/test_scheduler_inventory_history.py tests/test_scheduler_inventory_ui.py tests/test_scheduler_inventory_compat_ui.py` 做专项回归，预期全部通过。用相同命令替换目标为 `tests` 完成回归。只读检查实际采集并通过隔离登录会话验证页面。核对权限、调度观察进程、12 份定义和零控制操作。更新 `docs/ads-scheduler-operations.md`，保留独立复核结论。

## 三、上线边界

首次读取只知道 Windows 报告的最后一次启动。未开启系统事件历史，不依据计划推算已发生的运行，也不将业务脚本的单独执行当作任务计划程序的记录。已观测的状态会随同次运行更新，漏采时不保证穷尽每次执行。本次通过静态页面兼容当前 Portal，未重启任何服务。新版本的服务端观察记录在 Portal 下次正常启动并读取到原有观察标记后启用。

## 四、实测与复核

- 在 MWL 只读采集 5 个项目的 12 条 Windows 登记。按任务完整路径去重，核实 11 项定时、9 项启用、2 项暂停、1 项按需。逐条导出定义并比较 SHA-256 和启用状态，全部一致。原广告观察进程心跳正常，6 项仍归 Windows，没有管理操作或派发。
- 本机和网关匿名访问调度页面均转登录，调度接口和 Windows 清单均返回 401。在隔离会话中，旧接口和新接口均用实际任务快照验证了项目、站点、SP/SB、明暗主题及 320 至 1440 像素的 13 个宽度。未使用线上账号和密码。
- 14:00 在已打开的隔离页面中，广告周报检查的自动刷新新增了第二条真实记录。13:55:55、14:00:00 两次退出码均为 0。隔离服务端的临时观察文件记录相同，重启验证没有重复记录。未手动触发任务。
- 独立复核后修正了同名登记、缺失结果、时间顺序、详情打开和隐藏日期下的自动刷新，并补充了旧接口的认证过期、跨会话清理与短暂断线回归。
- Portal 全量回归 1,060 项通过。最后调整页面内观察记录的保留逻辑后，清单专项 46 项、调度中心界面回归 104 项及 JavaScript 语法检查均通过。测试数有重叠。测试客户端已有一条 Starlette 依赖弃用警告。
- 14:05:50 再次核对，页面使用的任务名称与开关、12 条 Windows 登记一一对应。5000、5001、5007、5008、8443 的监听进程均未变更。

## 五、发布状态

5000 端口的 Portal 重载命令被自动审批以策略限制拒绝，原进程保持运行。当前页面检测到旧版总览时，另读一次同源管理员接口 `/api/schedules`。只有时间相符才合并。失败时仅显示广告任务并明确提示，未授权时清空。页面内观察记录不写入浏览器存储，也不跨登录会话保留。

新版本 Portal 使用 `/api/scheduler/overview` 的 `inventory`，页面自动停止补充读取。服务器将新增任务的采样写入专用文件。观察文件无法读取时仍可看最新状态。等待 Portal 常规启动后，可核验该文件与最近的 Windows 启动时间。详细范围见[操作与回退手册](../../ads-scheduler-operations.md)。
