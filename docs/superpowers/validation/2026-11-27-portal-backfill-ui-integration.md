# 门户「补齐数据」离线联调（2026-11-27）

**结果：131 项通过**（9 项 Chromium 联调、122 项后端路由回归），耗时 30.12 秒。唯一警告是 Starlette 测试客户端对 AnyIO 旧别名的弃用提示。

浏览器运行真实门户 HTML。测试用签名会话把页面请求交给进程内 FastAPI，实际经过权限检查、日期日历、补齐计划、确认、临时 SQLite、队列执行和状态轮询。仅业务预览、执行和核验采用合成数据，Windows 任务和进程也由测试替身提供。测试不监听 HTTP 端口。本机根路径与模拟 Nginx 剥离后的 `/amazon/` 子路径均有覆盖。

| 浏览器场景 | 核验结果 |
| --- | --- |
| Ads SP US、SP UK、SB US、SB UK | 四种任务分别选日、预览、确认；浏览器轮询到的成功状态与临时库记录一致 |
| SP-API 促销快照、Amazon 达人订单 | 当日快照与无日期的订单流程分别完成 |
| 业务端返回失败 | 页面显示失败，没有把所选日期记为完成 |
| 业务桥接未启用 | 页面显示不可用，不能检查或提交，没有创建作业 |
| 普通账号 | 可以预览，页面没有确认执行入口，没有创建作业 |

测试入口：`tests/test_backfill_panel_integration.py` 和 `tests/test_backfill_routes.py`。解释器：独立测试环境 `%LOCALAPPDATA%\Codex\TestEnvs\portal-backfill-ui-py312`（Python 3.12.10，FastAPI 0.139.0，Starlette 1.3.1）。未改现有环境或业务代码。

**边界：**没有连接生产 MySQL、调用 Amazon、启动业务项目、执行补数、重启门户或加载真实 Nginx 配置。测试通过不代表线上功能已经启用。
