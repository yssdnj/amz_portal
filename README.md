# Amazon Tools Portal — 整合入口

统一入口门户，汇聚所有 Amazon 运营工具，运行在服务器 `47.84.113.76`。

## Nginx 反向代理架构

```
外网请求 → 47.84.113.76:8080 → Nginx
                                   │
                    ┌──────────────┼──────────────┐
                    │              │              │
                 location /     location /ads/  location /toolkit/
                    │              │              │
              127.0.0.1:5000  127.0.0.1:5001  127.0.0.1:5002
              portal.py        ads_dashboard   amazon_toolkit
              (FastAPI)        (FastAPI)       (Flask)
```

Nginx 监听 8080 端口（对外唯一入口），防火墙关闭 5000/5001/5002 对外访问：

| Location | 代理目标 | 应用 |
|----------|----------|------|
| `/` | `127.0.0.1:5000` | 门户主页（FastAPI） |
| `/ads/` | `127.0.0.1:5001` | 广告漏斗分析（FastAPI） |
| `/toolkit/` | `127.0.0.1:5002` | 运营工具箱（Flask） |

### 关键设计点

| 细节 | 说明 |
|------|------|
| `proxy_pass` 带尾斜杠 | Nginx 自动剥离 location 前缀再转发，后端服务无需感知 `/ads/` `/toolkit/` 前缀 |
| `/ads` `/toolkit`（无斜杠） | 301 重定向到带斜杠版本，防止浏览器相对 URL 解析错位 |
| `proxy_buffering off` | toolkit 专用，支持 SSE 实时日志流不被缓冲截断 |
| `proxy_read_timeout 3600s` | toolkit 长任务不超时断连 |

### 流量示例

```
47.84.113.76:8080/                    → 127.0.0.1:5000/           portal 首页
47.84.113.76:8080/ads/                → 127.0.0.1:5001/           广告漏斗分析首页
47.84.113.76:8080/toolkit/api/tools   → 127.0.0.1:5002/api/tools  toolkit API
```

## 目录结构

```
C:\Users\admin\Desktop\python\
├── amz_portal\      ← 本项目，端口 5000
├── ads_dashboard\   ← 广告漏斗分析，端口 5001
└── amazon_toolkit\  ← 运营工具箱，端口 5002
```

## 文件说明

| 文件 | 说明 |
|------|------|
| `portal.py` | FastAPI 单文件应用，内联 HTML，端口 5000 |
| `nginx.conf` | Nginx 反代配置，复制到服务器 `/etc/nginx/conf.d/` |

## 部署

```bash
sudo cp nginx.conf /etc/nginx/conf.d/amazon-tools.conf
sudo nginx -t
sudo systemctl reload nginx
```

## 计划任务统计

仅门户管理员（`PORTAL_LOGIN_USERNAME`，本机为 `howgo`）可见。普通账号页面不加载任务面板或轮询脚本；任务统计、补齐预览、作业记录和执行接口对非管理员均返回 403。管理员和 `howgo04` 可通过项目开关启动、暂停服务；重启操作仅限管理员，且仍须满足 Linux 部署条件。

首页左侧只读展示已接入项目对应的 Windows 计划任务，按项目、业务用途以及已有配置中的 SP/SB、US/UK 归类。无地区配置时不推断店铺地区；跨项目任务单独分组且只计数一次。网页服务任务与数据同步任务分开标注，真实触发器全部展示，不按任务名称推断频率。未发现任务的项目仍保留分组。

已识别的任务展示中文用途和 Windows 实际任务名，未识别用途时直接显示实际任务名，不显示“其他任务”。`TikTok market collect` 标注为“市场数据采集”；这些都是门户显示名称，不会重命名 Windows 任务。

侧栏右上角的面板按钮可收起或展开整个计划任务区域。桌面收起后保留窄栏按钮并释放工具区宽度，手机收起后保留标题和展开按钮；状态保存在当前浏览器，同源标签页同步。收起不暂停采集、不改变任何任务，浏览器禁用存储时本次页面内仍可切换。

`GET /api/schedules` 要求门户登录，只有读取接口。启用/禁用、当前运行状态、上次退出结果是独立维度；“上次失败”不等于当前任务被禁用，也不等于所有业务数据都失败。统计来自 Windows Task Scheduler 的退出码，不查询 Amazon、MySQL 或业务日志。禁用任务即使 Windows 返回了名义上的下次时间，页面也显示“已禁用”。

采集器只执行 `Get-ScheduledTask` 与 `Get-ScheduledTaskInfo`，不会启动、停止、安装或修改任务。结果缓存 60 秒；子进程最多运行 15 秒、无窗口；失败结果短暂缓存并显示未知，不将读取失败当成零任务。任务操作参数和凭据不返回前端。Windows 优先使用 PowerShell 7，可用 `PORTAL_SCHEDULER_POWERSHELL` 指定可执行文件；其他系统显示不支持，不虚构任务数据。桌面为左侧栏，窄屏将任务列表折叠到模块上方，并适配明暗主题。

## 项目开关与重启

已接入的七个项目各有一个启动/暂停开关和一个重启按钮。开关开启时启动服务，关闭时停止服务进程；这里的“暂停”不是冻结进程，也不会修改开机自启设置。状态每 3 秒刷新，执行操作期间禁用该项目的控制按钮，失败后显示原因。状态仍以端口监听为准，不代表数据库、授权或全部业务接口健康。

启动优先使用项目自己的 `.venv` 或 `venv` Python，找不到时使用门户的 Python。默认项目位于门户的同级目录：

| 服务 ID | 项目目录 | 端口 | 启动入口 |
| --- | --- | --- | --- |
| `products` | `product_catalog` | 5003 | `start.py` |
| `ads` | `ads_dashboard/ads_funnel` | 5001 | `python -m uvicorn api.main:app --host 127.0.0.1 --port 5001` |
| `toolkit` | `amazon_toolkit` | 5002 | `app.py` |
| `xiyou` | `xiyou_api` | 5004 | `start.py` |
| `amazon_official_sp` | `amazon_sp_api` | 5007 | `start.py` |
| `amazon_official_ads` | `amazon_ads_api` | 5008 | `python -m flask --app app run --host 127.0.0.1 --port 5008` |
| `tiktok` | `tiktok-dev-api` | 5009 | `app.py` |
| `sorftime` | `sorftime_api` | 5005 | `app.py` |
| `selection` | `selection_platform` | 5006 | 系统 Python 3.12 运行 `start.py` |

门户使用 5000；业务服务的本机端口与 Nginx 上游统一：广告漏斗 5001、工具箱 5002、产品列表 5003、西柚 5004、Sorftime 5005、选品 5006、SP API 5007、广告 API 5008、TikTok 5009。共享 HTTPS 入口仍为 8443，不需要为业务端口新增公网映射。

「选品开发」指向正式项目目录，网关入口为 `/amazon/selection/`，本机入口为 `http://127.0.0.1:5006/`。首页、静态文件及 API 均通过网关登录校验。启停开关只管理网页服务，不导入数据、不请求第三方接口，也不创建刷新计划任务。

西柚与 Sorftime 在首页共用「第三方数据源」卡片，但独立检测状态、启停、重启和统计计划任务。默认打开西柚，顶部可切换数据源。共享 HTTPS 入口是 `/amazon/3rd/xiyou/` 和 `/amazon/3rd/sorftime/`；本机 5000 与独立 8080 入口不带 `/amazon`。旧首页永久跳转到对应的新地址，旧 API 和静态资源路径内部转发以保留原请求。网关通过受登录保护的 `view/` 子路径加载所选页面；本机 5000 使用现有回环地址。浏览文档不会触发计费调用，实时调用仍遵守原服务的授权与积分限制。

TikTok 卡片位于亚马逊官方广告 API 后，本机入口为 `http://127.0.0.1:5009/reference/`。共享 HTTPS 网关用 `/amazon/tiktok/` 代理到 `/reference/`，页面及其 `data/`、`api/` 子路径均要求门户登录；API 未登录返回 `401`，页面未登录跳转登录页。不代理 TikTok OAuth 回调，不复制授权记录，也不因启动页面而执行订单拉取。实时调用沿用 TikTok 项目自己的配置和授权。`nginx.conf` 的独立服务器示例对应 `/tiktok/`。

市场数据页的本机入口为 `http://127.0.0.1:5009/market/`，共享 HTTPS 网关入口为 `/amazon/market/`，代理到同一服务的 `/market/`。其 `/api/` 子路径同样要求门户登录，未登录保持 `401`；页面返回“接口速查”的链接改写为 `/amazon/tiktok/`。独立服务器示例对应 `/market/`。

可以用 `PORTAL_PROJECTS_ROOT` 指定所有项目的父目录，或用 `PORTAL_<服务ID大写>_DIR` 覆盖某个项目根目录，例如 `PORTAL_ADS_DIR=/opt/ads_dashboard`。广告漏斗仍在该目录下的 `ads_funnel` 中启动。

重启仅在 **门户服务端为 Linux** 时可用，必须在弹窗中确认；后端也会校验操作系统。门户停止项目后，在项目根目录执行：

```bash
chmod +x deploy.sh && ./deploy.sh
```

脚本以门户进程的用户身份执行，最长等待 10 分钟，并在脚本成功退出后检查端口。运行日志保存在门户的 `.portal-runtime/<服务ID>.log`。部分现有项目脚本包含 `pkill -f "python3 $APP"`，可能停止其他同名入口项目；页面会对此显示确认提示。推荐将各项目脚本的停止逻辑改成按项目目录或专属 PID 识别进程。

Linux 下会识别正在运行项目所属的 systemd 服务，并记录到 `.portal-runtime/`，暂停时调用 `systemctl stop`，防止 `Restart=always` 立即拉起。对于已停止、尚未被门户识别的 systemd 服务，配置 `PORTAL_<服务ID大写>_UNIT`，例如 `PORTAL_ADS_UNIT=ads-dashboard.service`，值须为服务器上真实的服务名；该 unit 的 `WorkingDirectory` 必须属于对应项目。重启部署后会将进程交回 systemd。门户用户需要相应的进程管理和 systemd 权限。

### 门户登录与控制权限

门户使用独立的账号登录会话保护首页、状态 API、项目服务 API，以及 Nginx 下的所有 `/amazon/` 页面和 API。已配置账号权限相同，登录成功后即可使用启动、暂停和重启控制，不再需要额外的管理员控制密钥。会话有效期为 12 小时，退出登录会立即清除会话。

从示例创建仅供本项目使用的 `.env`，并限制文件权限：

```bash
cp .env.example .env
chmod 600 .env
chmod +x deploy.sh && ./deploy.sh
```

必须配置 `PORTAL_LOGIN_USERNAME`、`PORTAL_LOGIN_PASSWORD` 和 `PORTAL_SESSION_SECRET`；缺少任意一项时门户会明确拒绝启动。生产 HTTPS 网关应设置 `PORTAL_COOKIE_SECURE=true`。`.env` 已被 Git 忽略，不要提交或输出其中的真实密码和会话密钥。

共享网关使用 `amazon.conf` 中独立的 `/_amazon_session` 子请求验证 Amazon 会话。`/amazon/login`、登录提交和退出接口公开；其他 Amazon 页面在未登录时跳转到 `/amazon/login`，API 保持 `401`。该配置不依赖或修改 stock 门户会话。

可选配置 `PORTAL_EXTRA_USERS` 为额外账号到密码的 JSON 对象，保留原主账号。例如下面仅为虚构配置：

```dotenv
PORTAL_EXTRA_USERS='{"example-user":"replace-with-a-unique-password"}'
```

未配置或 `{}` 表示没有额外账号。非法 JSON、非对象、重复账号、主账号重名和空账号/密码会拒绝启动，错误信息不包含配置内容。账号名大小写和空格准确匹配，不自动裁剪。修改配置后重启门户；删除账号后，该账号旧会话不能继续访问。

门户首页右上角显示经过服务端会话验证的当前账号，旁边的太阳/月亮按钮切换明暗外观。初次默认暗色，选择保存在当前浏览器，同源标签页同步，登录页和首页共用；后续项目的主题不受影响。浏览器不允许存储时仍可切换，但刷新后不保证保留。

### 后续项目的用户身份校验

后续项目后端可向固定地址 `http://127.0.0.1:5000/api/auth/user` 发送 GET，并携带浏览器原请求的 Cookie。有效登录返回 `200` 和仅含字符串 `user_id` 的 JSON；未登录、无效签名、过期、缺少身份或身份不匹配返回 `401`。响应设置 `Cache-Control: no-store`。

用户 ID 来自已验证的配置账号，与密码、浏览器和会话密钥无关；各账号身份不同，修改账号名称会产生新的 ID。原主账号含有效 `user_id` 的会话继续有效；旧版本只含登录标记而无身份的会话需重新登录。

设置本机私有环境变量 `PORTAL_HOWGO05_PASSWORD` 可启用受限账号 `howgo05`，不把它同时放进普通账号列表。该账号只可访问选品开发和 TikTok Shop（含市场数据）。网关仅给门户首页和这两个项目使用允许受限账号的会话检查；其他业务入口使用 `/api/auth/check`（未登录 401、受限账号 403）。门户账号权限不代替业务服务裸端口的网络隔离。

调用地址必须由后续项目服务端固定配置，不能由前端请求指定。后续项目只信任门户成功校验后的 `user_id`，不信任客户端身份头，也不共享门户签名密钥。Cookie 不写入日志；不缓存其他用户的身份，也不向浏览器转发身份接口返回的 Set-Cookie。校验超时、连接失败或响应格式不正确时，不得保存账户偏好。

通过 HTTPS 网关访问 `/amazon/official-sp/` 时，门户 Cookie 的 `/` 或 `/amazon/` Path 均覆盖 SP 路由，浏览器会自动携带 Cookie，前端无需读取它。直连 HTTP `127.0.0.1:5007` 通常没有适用的门户 Secure Cookie，未验证身份时只允许临时调整，不保存账户偏好。跨主机部署需另行配置受保护的身份校验传输。

退出登录清除浏览器 Cookie。本项目继续使用原有签名会话，不提供复制保存的旧 Cookie 的服务端即时撤销。

## 门户与中台控制台

- **旧版首页**：网关 `/amazon/`，本机 `http://127.0.0.1:5000/`。
- **中台控制台（v1）**：网关 `/amazon/console/`，本机 `http://127.0.0.1:5000/console/`（顶部「旧版首页」和「中台控制台」按钮可互相切换；受限账号 `howgo05` 不可访问控制台）。
- **项目注册中心**：所有业务服务与客户端数据源（含 `lingxing_api`）统一登记在 `registry/projects.json`，按「平台 × 分层（数据层 / 应用层 / Harness 层 / Agent 层）」组织。

### 库存管理 / 物流商

在中台控制台选择「库存管理 → 物流商」，或打开[本机物流商页面](http://127.0.0.1:5000/console/?inventory=carriers)。网关使用 `/amazon/console/?inventory=carriers`。管理员和运营账号均可查询。

- 锦联国际默认查询近 30 天的预报单，单次最多 90 天。点击「本月」查询当月 1 日至今天，点击「上月」查询上一个完整自然月。也可用最多 50 个客户单号查询。全局站点切换会筛选目的国，英国使用 GB。日期筛选、运单列表、轨迹详情与 CSV 统一使用北京时间。
- 预报单和实际运单按客户单号关联。展开「查看轨迹」核对物流节点与逐箱入库数据。FBA 接收数量来自上次同步的本地货件，按站点和货件号精确匹配。物流签收和亚马逊接收分别统计。CSV 导出当前筛选结果的全部页。
- 「运费试算」读取锦联收货点和实时报价。没有报价时页面会提示更换收货点或调整重量。「可用渠道」支持按代码或名称检索。查询和试算不会创建、取消或修改订单。

在服务端 `.env` 设置 `PORTAL_JINLIAN_API_KEY`、`PORTAL_JINLIAN_PARTNER_CODE`、`PORTAL_JINLIAN_APP_SECRET`，重启门户生效。未配置只影响锦联查询。接口签名在服务端完成，无需向浏览器提供密钥。

### 调度中心（全部任务、广告批次和补拉记录）

管理员登录中台控制台，打开「调度中心」。网关路径为 `/amazon/scheduler/`，本机路径为 `/scheduler/`。普通及受限账号无访问权限。定时和重试仍由 Windows 负责，打开页面、查看历史、刷新都不会拉取广告数据、补跑或发送飞书。

- 「全部任务」按业务分类。按项目、站点、来源、状态或关键字定位工作，打开详情核对任务内容、执行日志、最新业务日期和重试情况。多个触发器按一个登记计数，按需服务单列。另展示已核实的项目内检查和三条指定的 Codex 监控配置。
- 「手动补拉」可选站点、业务日或已结束周、具体内容和必要的积分预算。核对可补、跳过、受阻及影响后，管理员输入 `Confirm` 才会创建作业。完整内容自动跳过。到「补拉记录」查看核验结果或取消剩余项。原调度来源独立运行。见[补拉范围与验收步骤](docs/ads-scheduler-operations.md#manual-repairs)。
- 旧版 Portal 仍在运行时，静态页面会读取原有的管理员清单接口，只在当前网页会话保留观察记录。新版 Portal 启动后，在观察标记启用期间约每分钟采样一次，记录保存在 `.portal-runtime/scheduler-windows-runs.json`。
- SP、SB 各显示美国站、英国站和次日晨检。按北京时间，当天首个启用的同步任务到点前，页面默认显示上一计划日，到点后切换到当天。可查最近 90 天，每项详情向前列出最多 7 个计划日。
- 排查时先看当前 Windows 状态，再看所选批次的执行记录、D−1 和 D−8 核验及飞书回执。缺口按组计数，已得到的晨检结论优先。回执只代表送达。缺日志、账户或日期不符时不能据此判断已完成。
- 数据来自原有计划任务快照和本机广告项目的日志、汇总及回执。独立进程每分钟采集一次，超过 3 分钟标记过期。对照记录和操作审计在 Portal 本地单独保存。浏览器关闭后继续观察。
- P2 单条暂停与恢复、P3 单条接管与回退已提供代码和隔离演练。观察期间只可预览，未授予执行权。达到天数也不会自动切换。已启用观察的 MWL 可用 `& .\scheduler\start_shadow.ps1` 拉起观察进程，用 `python -B -X utf8 -m scheduler.worker --status` 核查。停观察仅撤下本机 `scheduler.shadow.enabled` 标记，不动六项计划。详见[操作与回退手册](docs/ads-scheduler-operations.md)。

## 本地运行与验证

```bash
python -m pip install -r requirements.txt
python portal.py
python -m pytest tests -q --basetemp .test-runs/pytest-simple-login -p no:cacheprovider
```

门户应保持单个 worker 运行，操作锁和执行状态保存在该进程中。Windows 支持启动/暂停，重启按钮禁用。

### Windows 门户恢复

登录时，`windows_startup.ps1` 在当前用户下启动 `portal_guard.ps1`，守护脚本独占本目录的锁，只负责端口 5000 的单 worker 门户。它不启动业务项目、Nginx 或同步任务。已有监听时只等待，进程退出后按 3、10、30、60、300 秒退避，连续稳定运行 5 分钟后重置。守护启动禁用开发热重载，并启用 Python 故障栈记录。

- 日志：`.portal-runtime/portal.guard.log` 记录进程号与退出码，`portal.guard.err.log` 记录异常，`portal.guard.out.log` 记录请求。上一次运行的日志后缀为 `.previous`。
- 维护停机：先在 `.portal-runtime` 下创建空文件 `portal.maintenance`，再停门户。标记存在时不会自动拉起，登录也会跳过门户守护。标记本身不会中断运行中的请求。
- 维护结束：移除标记，在项目根目录运行以下命令，仅启动门户守护，不触发其他启动逻辑：

```powershell
Start-Process powershell.exe -WindowStyle Hidden -ArgumentList '-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File','"D:\python\amz_portal\portal_guard.ps1"'
```
