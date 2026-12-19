"""Read-only Windows tasks outside the six controlled Ads definitions."""

from hashlib import sha256

from .overview import PROJECT, TASKS, _stamp

# Windows registration and execution are separate from the business result.
PILOT = {
    ("\\" + name).casefold(): spec.key for spec in TASKS for name in (spec.name, spec.legacy) if name
}
PROJECT_NAMES = {PROJECT: "Amazon Ads API", "amazon_official_sp": "Amazon SP API"}
DESCRIPTIONS = {
    ("ads", "amazonreportweekly-us"): (
        "美国站广告周报",
        "Windows 定期唤醒程序检查周报是否到期。唤醒成功不代表周报已刷新。",
    ),
    ("ads", "amazonreportweekly-uk"): (
        "英国站广告周报",
        "每周五汇总上周英国站 SP、SB 广告数据。缺日时先重试，仍不完整就不发布。每 5 分钟检查一次到期任务。",
    ),
    ("amazon_official_sp", "amazoninfluencerorderdailysync"): (
        "达人订单同步", "同一任务处理 Amazon 美国站和 TikTok 达人订单，Windows 仅记录整体退出结果。",
    ),
    ("amazon_official_sp", "amazonpromotiondailysync"): ("促销数据同步", "请按上次实际执行时间核对促销数据。"),
    ("tiktok", "tiktok market collect"): ("市场数据采集", "任务结果不代表所有市场榜单都已更新。"),
    ("selection", "selectionplatformweeklyinspiration"): ("选品灵感周刊", "周刊发布和找货源结果请在选品开发中核实。"),
    (PROJECT, "amazonadsapi-web"): ("广告 API 网页服务", "此处记录 Windows 启动任务，网页服务的在线状态请在控制台查看。"),
}
RESULTS = {
    "success": "成功", "running": "运行中", "interrupted": "中断", "failed": "失败",
    "never": "未运行", "pending": "待核实", "unknown": "待核实",
}


def registrations(snapshot):
    """Keep distinct folders, count each registration once, and never expose its arguments."""
    seen = set()
    for group in snapshot.get("groups", ()):
        for task in group["tasks"]:
            path = task["id"].casefold()
            if path in seen:
                continue
            seen.add(path)
            pilot = PILOT.get(path) if group["id"] == PROJECT else None
            yield pilot, group, task


def task_id(group, task):
    identity = group["id"] + "\0" + task["id"].casefold()
    return sha256(identity.encode("utf-8")).hexdigest()[:32]


def latest(task, collected):
    when = _stamp(task.get("last_run"))
    if (not task["info_available"] or task["last_outcome"] == "never" or not when
            or (collected and when > collected)):
        return None
    running = task["state"] == "Running"
    result = "运行中" if running else RESULTS.get(task["last_outcome"], "待核实")
    if not running and result == "运行中":
        result = "待核实"
    code = task.get("last_code") if not running or task["last_outcome"] == "running" else None
    return dict(at=when.isoformat(), result=result, code=code)


def execution(task, stale):
    if stale or task["state"] == "Unknown":
        return "待核实"
    if task["state"] == "Running":
        return "运行中"
    if task["state"] == "Queued":
        return "已排队"
    if not task["enabled"]:
        return "已暂停"
    return "空闲" if task["info_available"] and task["state"] == "Ready" else "待核实"


def is_service(task):
    # The existing monitor emits this sentinel only when no trigger is registered.
    return task["schedule"] == ["按需触发"]


def extra_task(group, task, stale, collected, pilot_issue=None):
    project = group["id"]
    identity = (project, task["name"].casefold())
    purpose, note = DESCRIPTIONS.get(identity, (task["purpose"], ""))
    if pilot_issue:
        note = f"广告任务登记{pilot_issue}，此处仅展示 Windows 实际登记。"
    country = task["country"] or {
        ("ads", "amazonreportweekly-us"): "US", ("ads", "amazonreportweekly-uk"): "UK",
    }.get(identity)
    last = latest(task, collected)
    service = is_service(task)
    state = execution(task, stale)
    retry_count = task["retry_count"]
    retry = f"{task['retry_interval'] or '间隔未知'} × {retry_count}" if retry_count else "—"
    previous = last["result"] if last else "未运行" if task["last_outcome"] == "never" else "待核实"
    upcoming = _stamp(task["next_run"]) if not service and state != "待核实" and task["enabled"] else None
    return dict(
        id=task_id(group, task), project=project, project_name=PROJECT_NAMES.get(project, group["name"]),
        name=task["name"], purpose=purpose if purpose != "其他任务" else task["name"], note=note,
        country=country, kind="on_demand" if service else "scheduled",
        enabled=task["enabled"] if not stale else None, execution=state,
        last_result=previous, last_run=last and last["at"], last_code=last and last["code"],
        next_run=upcoming.isoformat() if upcoming else None,
        retry=retry, schedule=task["schedule"], history=[last] if last else [],
    )


def inventory(snapshot, overview):
    """Use exactly the same Windows read as the Ads projection for a consistent overview."""
    available = overview["available"]
    stale = overview["stale"]
    collected = _stamp(snapshot.get("collected_at"))
    ads = {task["key"]: task for group in overview["groups"] for task in group["tasks"]}
    extras = []
    projects = set()
    scheduled = enabled = running = demand = 0
    unknown_state = False
    if available:
        for pilot, group, task in registrations(snapshot):
            projects.add(group["id"])
            binding = ads.get(pilot)
            matched = binding and binding["registration"] in {"正常", "旧名称"}
            if not matched:
                extras.append(extra_task(group, task, stale, collected, binding and binding["registration"]))
            if is_service(task):
                demand += 1
                continue
            scheduled += 1
            enabled += int(task["enabled"])
            unknown_state |= task["state"] not in {"Disabled", "Ready", "Running", "Queued"}
            live = matched and binding["execution"] in {"运行中", "外层中断，业务仍在运行"}
            running += int(task["running"] or bool(live))
    return dict(
        project_count=len(projects) if not stale else None,
        scheduled=scheduled if not stale else None, enabled=enabled if not stale else None,
        paused=scheduled - enabled if not stale else None, running=running if not stale and not unknown_state else None,
        on_demand=demand if not stale else None, partial=bool(snapshot.get("partial")), tasks=extras,
    )
