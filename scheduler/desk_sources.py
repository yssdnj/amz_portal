"""Scope the read-only desk to registered Windows projects and three known local monitors."""

from collections import Counter
from datetime import timedelta
import mmap
from pathlib import Path
import re
import stat
import tomllib

from .inventory import PROJECT_NAMES, RESULTS, extra_task, is_service, registrations, task_id
from .overview import BY_KEY, PROJECT, _stamp
from .repairs.catalog import CATALOG

INVALID = (OSError, ValueError, OverflowError, KeyError, IndexError, TypeError, AttributeError, RecursionError)
UNKNOWN = "待核实"
SITE = {"US": "美国站", "UK": "英国站"}
TITLES = {
    "weekly-us": ("广告周报", "美国站广告周报"),
    "weekly-uk": ("广告周报", "英国站广告周报"),
    "sp-api-promotions": ("促销与达人", "促销数据同步"),
    "sp-api-influencer-amazon": ("促销与达人", "达人订单同步"),
    "tiktok-market": ("市场与选品", "TikTok 市场采集"),
    "selection-weekly": ("市场与选品", "选品灵感周刊"),
}
EXTRAS = {(CATALOG[key].project, CATALOG[key].registration): key for key in TITLES}
CONTENT = {
    "weekly": "按周五到期日检查上一周 Amazon SP、SB 报告。每 5 分钟唤醒检查，不代表刷新成功。",
    "sp-api-promotions": "按北京时间生成美国站 Coupon 和 Promotion 当日快照。",
    "sp-api-influencer-amazon": "检查 Amazon 美国站订单时间和物流空字段，再处理 TikTok 样品、评价及备注。",
    "tiktok-market": "采集商品、视频、直播和达人榜，回查缺失日，另采集当日市场线索。",
    "selection-weekly": "按本周缺失节点抓取 Dogs 选品数据、发布周刊并查找货源。抓取和找货源可能消耗积分。",
    "ads-web": "按需启动广告 API 网页。Windows 启动记录不能证明服务仍在线。",
}
CODEX = {
    "automation": ("codex-price-us", "Amazon US 每日库存与最低价格", "美国站库存与最低价", "US"),
    "amazon-uk": ("codex-price-uk", "Amazon UK 每日库存与最低价格", "英国站库存与最低价", "UK"),
    "slip-lead-leash-mcp-daily-monitor": (
        "codex-slip-lead", "Slip Lead Leash MCP Daily Monitor", "牵引绳市场监控", ""),
}


def check(condition):
    if not condition:
        raise ValueError("证据不匹配")


def local_path(root, relative, *, folder=False):
    """Only fixed local paths. No redirects through directory junctions or shared inodes."""
    root = Path(root)
    path = root / relative
    check(root.is_absolute() and not root.drive.startswith("\\\\") and ".." not in path.parts
          and path.is_relative_to(root) and path.resolve(strict=True) == path)
    info = path.lstat()
    check(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))
    check(stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return path


def read_text(root, relative, *, tail=False, limit=512 * 1024):
    path = local_path(root, relative)
    with path.open("rb") as stream:
        if tail and stream.seek(0, 2) > limit:
            stream.seek(-limit, 2)
            stream.readline(limit)
        else:
            stream.seek(0)
        data = stream.read(limit + 1)
    check(len(data) <= limit)
    return data.decode("utf-8-sig")


def source(name, available, note):
    return dict(name=name, available=available, note=note)


def log(at, source, result, note):
    return dict(at=at.isoformat() if at else None, source=source, result=result, note=note)


def _base(key, category, title, project, project_name, name, source, countries, schedule, content):
    return dict(
        key=key, category=category, title=title, project=project, project_name=project_name, name=name,
        source=source, kind="scheduled", countries=countries, enabled=None, schedule=schedule, content=content,
        execution=UNKNOWN, last_result=UNKNOWN, last_run=None, next_run=None, data_state=UNKNOWN, data_date="",
        data_note="暂无可核实的业务记录。", retry_policy="重试策略未知", retry_note="暂无可核实的重试记录。", logs=[],
    )


def _label(value, default):
    if (isinstance(value, str) and re.fullmatch(r"[\w .·／（）()\-]{1,128}", value)
            and not re.search(r"(?i)token|secret|password|private|credential", value)):
        return value
    return default


def _history(entries, collected):
    logs = []
    for entry in entries[:7]:
        when = _stamp(entry.get("at"))
        result, code = entry.get("result"), entry.get("code")
        if not when or not collected or when > collected or result not in RESULTS.values():
            continue
        note = "系统启动记录"
        if result != "运行中" and isinstance(code, str) and re.fullmatch(r"0x[0-9A-F]{8}|[0-9]{1,5}", code):
            note += f"，结果码 {code}"
        logs.append(log(when, "Windows", result, note))
    return logs


def _definition(group, task, pilot, binding, duplicate):
    project = group["id"]
    path = task["id"]
    name = _label(task["name"], "未命名任务")
    demand = is_service(task)
    unique = not duplicate and task["project_ids"] == [project] and name == path.rsplit("\\", 1)[-1]
    if unique and pilot and binding.get("registration") in {"正常", "旧名称"} and not demand:
        spec = BY_KEY[pilot]
        if (task.get("ads_key") == pilot and task.get("product") in (None, spec.product)
                and task.get("country") in (None, spec.country)):
            if spec.morning:
                return (pilot, "广告核验", f"美英 {spec.product} 晨检", ["US", "UK"],
                        "按前一计划日分站核对日报与变更历史，记录恢复及汇报投递结果。")
            return (pilot, "广告日报", f"{SITE[spec.country]} {spec.product} 同步", [spec.country],
                    "按站点业务日同步 D-1 六层日报、变更历史、广告组合和设置，并刷新 D-8 日报及变更历史。")
    if unique and demand and (project, path) == (PROJECT, r"\AmazonAdsApi-Web"):
        return "ads-web", "系统服务", "广告 API 网页服务", [], CONTENT["ads-web"]
    key = EXTRAS.get((project, path))
    if unique and key and not demand and task.get("country") in (None, CATALOG[key].country):
        return key, *TITLES[key], [CATALOG[key].country], CONTENT["weekly" if key.startswith("weekly-") else key]
    country = task.get("country")
    return ("windows-" + task_id(group, task), "系统服务", f"其他任务 · {name}", [country] if country in SITE else [],
            "仅展示 Windows 登记和观察记录。项目、路径或定义未唯一匹配到业务任务，暂不支持补拉。")


def _row(group, task, pilot, binding, duplicate, history, collected, stale, now):
    key, category, title, countries, content = _definition(group, task, pilot, binding, duplicate)
    project = group["id"]
    name = _label(task["name"], "未命名任务")
    project_name = PROJECT_NAMES.get(project, _label(group["name"], project))
    item = extra_task(group, task, stale, collected)
    schedule = "、".join(s for s in task["schedule"][:10] if re.fullmatch(
        r"[0-9 :\-，；、（）每周日一二三四五六年月天小时分钟秒开机用户登录单次按及星期事件触发空闲会话状态变化其器需重复持续已禁用]{1,128}", s))
    row = _base(key, category, title, project, project_name, name, "Windows", countries, schedule or UNKNOWN, content)
    execution = item["execution"]
    if key in BY_KEY and not stale and task["state"] != "Unknown" and binding.get("execution") in {
            "外层中断，业务仍在运行", "运行中", "已排队", "等待重试", UNKNOWN, "已暂停", "空闲"}:
        execution = binding["execution"]
    upcoming = _stamp(item["next_run"])
    logs = _history(history.get(item["id"], item["history"]), collected)
    retry = item["retry"]
    policy = "Windows 未配置失败重试"
    if task["retry_count"]:
        policy = (f"Windows 失败后 {retry}" if re.fullmatch(r"[0-9 天小时分钟秒间隔未知]{1,48} × \d{1,4}", retry)
                  else "Windows 重试策略未知")
    row.update(kind=item["kind"], enabled=item["enabled"], execution=execution, last_result=item["last_result"],
               last_run=item["last_run"], next_run=upcoming.isoformat() if upcoming and upcoming > now else None,
               retry_policy=policy, logs=logs)
    if key == "ads-web":
        row.update(data_state="不适用", data_note="按需启动，不生成业务数据。")
    return row


def windows_rows(snapshot, overview, roots, now, sources):
    collected = _stamp(snapshot.get("collected_at"))
    available = snapshot.get("available") is True and overview.get("available") is True
    stale = not available or overview.get("stale") or not collected or abs(collected - now) > timedelta(minutes=3)
    inventory = overview.get("inventory", {})
    bindings = {t["key"]: t for g in overview.get("groups", ()) for t in g["tasks"]}
    history = {t["id"]: t["history"] for t in inventory.get("tasks", ())}
    registered = [t for g in snapshot.get("groups", ()) for t in g["tasks"]]
    paths = Counter(t["id"].casefold() for t in registered)
    names = Counter(t["name"].casefold() for t in registered)
    notes, rows = [], []
    if not available:
        notes.append("计划任务清单不可用。")
    elif stale:
        notes.append("快照已过期，当前执行状态和开关待核实。")
    elif snapshot.get("partial"):
        notes.append("部分登记的运行信息不可用。")
    if any(count > 1 for count in names.values()):
        notes.append("重复路径已合并，不同路径的同名任务各自保留，相关登记只读。")
    if available:
        for pilot, group, task in registrations(snapshot):
            project = group["id"]
            if project not in roots and not (project == "shared" and set(task["project_ids"]) <= roots.keys()):
                continue
            binding = bindings.get(pilot, {})
            duplicate = paths[task["id"].casefold()] > 1 or names[task["name"].casefold()] > 1
            row = _row(group, task, pilot, binding, duplicate, history, min(collected, now) if collected else None,
                       stale, now)
            rows.append((row, binding))
    if any(row["key"].startswith("windows-") for row, _ in rows):
        notes.append("新登记、别名冲突或定义不符的任务仅供查看。")
    if any(b.get("registration") == "旧名称" for _, b in rows):
        notes.append("已按核对过的旧名称合并广告晨检。")
    sources.append(source("Windows", not stale and not snapshot.get("partial"),
                          "".join(notes) or "按已登记项目和完整路径去重。"))
    sources.append(source("Windows 运行记录", inventory.get("history_available") is True,
                          "仅含已观察记录，未读取完整系统事件日志。" if inventory.get("history_available") else
                          "历史观察记录不可用，仅展示快照中的最近一次执行。"))
    return rows


def _metadata(home, directory, name, expected_root):
    path = local_path(home, f"automations/{directory}/automation.toml")
    check(0 < path.stat().st_size <= 128 * 1024)
    # Map only these three definitions. Extract single-line public keys without decoding
    # any prompt, personal instructions or memory file into application objects.
    fields = rb"(?m)^(?:version|id|kind|name|status|rrule|cwds) *= *[^\r\n]{1,1024}(?=\r?$)"
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        info = tomllib.loads(b"\n".join(re.findall(fields, data)).decode("utf-8"))
    check(info["id"] == directory and info["name"] == name and info["kind"] == "cron"
          and info["version"] == 1 and info["status"] in ("ACTIVE", "PAUSED")
          and isinstance(info["cwds"], list) and len(info["cwds"]) == 1
          and Path(info["cwds"][0]) == expected_root)
    match = re.fullmatch(r"(?:RRULE:)?FREQ=(DAILY|WEEKLY);BYHOUR=(\d{1,2});BYMINUTE=(\d{1,2})"
                         r"(;BYDAY=SU,MO,TU,WE,TH,FR,SA)?", info["rrule"])
    check(match and (match[1] == "WEEKLY") == bool(match[4]) and int(match[2]) < 24 and int(match[3]) < 60)
    return info["status"] == "ACTIVE", f"每日 {int(match[2]):02d}:{int(match[3]):02d}"


def local_rows(roots, home, sources):
    rows = []
    try:
        job = read_text(roots["products"], "core/scheduler.py", limit=65536)
        entry = read_text(roots["products"], "start.py", limit=65536)
        check(re.search(r'(?m)^ +scheduler\.add_job\(_refresh_job, "interval", hours=1, id="listing_refresh"\)', job)
              and re.search(r"(?m)^ +start_scheduler\(\)\s*$", entry))
        row = _base("product-refresh", "商品与监控", "商品目录到期检查", "products", "产品列表",
                    "listing_refresh", "项目内", [], "每小时", "服务启动后检查已启用商品的动态信息、趋势与评论是否到期。")
        row.update(data_note="已核对任务定义，服务在线状态及最近一次检查时间待核实。")
        rows.append(row)
    except INVALID:
        pass
    sources.append(source("商品目录", bool(rows), "只读应用内任务定义。" if rows else "未能核对每小时检查的定义和启动入口。"))
    found = 0
    for directory, (key, name, title, country) in CODEX.items():
        try:
            root = Path(roots["ads"])
            expected = root.parent / "amz mcp" if country else root
            enabled, schedule = _metadata(home, directory, name, expected)
            row = _base(key, "商品与监控", title, "amz_mcp" if country else "ads",
                        "库存与价格" if country else "广告漏斗分析", name, "Codex", [country] if country else [],
                        schedule, "检查库存和最低价格。" if country else "监测牵引绳市场数据与日报。")
            row.update(enabled=enabled, execution=UNKNOWN if enabled else "已暂停",
                       data_note="仅核对本地配置，没有可独立核实的执行和数据记录。")
            rows.append(row)
            found += 1
        except INVALID:
            continue
    sources.append(source("Codex", found == len(CODEX), f"核对到 {found} / {len(CODEX)} 项指定业务配置，未读取执行正文。"))
    return rows
