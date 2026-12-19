"""Read-only, cached Windows Task Scheduler inventory for portal projects."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import threading
import time


TASK_KINDS = {
    "AmazonAdsApi-Web": ("网页服务", None, None),
    "AmazonAdsApiDailySpSync": ("日报同步", "SP", "US"),
    "AmazonAdsApiDailySpSyncUK": ("日报同步", "SP", "UK"),
    "AmazonAdsApiDailySbSync": ("日报同步", "SB", "US"),
    "AmazonAdsApiDailySbSyncUK": ("日报同步", "SB", "UK"),
    "AmazonAdsApiSpMorningCheckAndRecovery": ("晨检与补拉", "SP", None),
    "AmazonAdsApiSbMorningCheckAndRecovery": ("晨检与补拉", "SB", None),
    "US ／ UK SP 定时拉取结果": ("晨检与补拉", "SP", None),
    "US ／ UK SB 定时拉取结果": ("晨检与补拉", "SB", None),
    "AmazonInfluencerOrderDailySync": ("达人订单同步", None, None),
    "AmazonPromotionDailySync": ("促销数据同步", None, None),
    "AmazonPromotionCatalogDailySync": ("促销配置增量同步", None, None),
    "AmazonPromotionCatalogWeeklySync": ("促销配置全量校准", None, None),
    "AmazonPromotionOrderAttributionDailySync": ("促销关联订单反算", None, None),
    "AmazonReportWeekly-US": ("报表刷新", None, "US"),
    "AmazonReportWeekly-UK": ("报表刷新", None, "UK"),
    "TikTok market collect": ("市场数据采集", None, None),
}


def duration_label(value):
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", str(value or ""))
    if not match:
        return None
    parts = [f"{int(n)} {unit}" for n, unit in zip(match.groups(), ("天", "小时", "分钟", "秒")) if n and int(n)]
    return " ".join(parts) or None


def trigger_labels(triggers):
    labels = []
    for trigger in triggers or []:
        if not isinstance(trigger, dict):
            continue
        kind = trigger.get("type")
        start = str(trigger.get("start") or "")
        clock = re.search(r"T(\d{2}:\d{2})", start)
        clock = " " + clock[1] if clock else ""
        repetition = duration_label(trigger.get("interval"))
        if kind == "MSFT_TaskDailyTrigger":
            n = trigger.get("days_interval") or 1
            label = ("每日" if n == 1 else f"每 {n} 天") + clock
        elif kind == "MSFT_TaskWeeklyTrigger":
            names = [name for bit, name in enumerate("日一二三四五六") if int(trigger.get("days_of_week") or 0) & (1 << bit)]
            n = trigger.get("weeks_interval") or 1
            label = ("每周" if n == 1 else f"每 {n} 周") + "、".join(names) + clock
        elif kind == "MSFT_TaskBootTrigger":
            label = "开机时"
        elif kind == "MSFT_TaskLogonTrigger":
            label = "用户登录时"
        elif kind == "MSFT_TaskTimeTrigger":
            label = "每 " + repetition if repetition else "单次 " + start.replace("T", " ")[:16]
        elif kind == "MSFT_TaskMonthlyTrigger":
            label = "每月" + clock
        elif kind == "MSFT_TaskMonthlyDOWTrigger":
            label = "按月及星期" + clock
        elif kind == "MSFT_TaskEventTrigger":
            label = "事件触发"
        elif kind == "MSFT_TaskIdleTrigger":
            label = "空闲时"
        elif kind == "MSFT_TaskSessionStateChangeTrigger":
            label = "会话状态变化时"
        else:
            label = "其他触发器"
        if repetition and kind != "MSFT_TaskTimeTrigger":
            label += "；每 " + repetition + " 重复"
        duration = duration_label(trigger.get("duration"))
        if repetition and duration:
            label += "，持续 " + duration
        if trigger.get("enabled") is False:
            label += "（触发器已禁用）"
        if label not in labels:
            labels.append(label)
    return labels or ["按需触发"]


def last_outcome(code, last_run, info_available):
    if not info_available:
        return "unknown"
    if not last_run or code == 0x41303:
        return "never"
    if code is None:
        return "unknown"
    if code == 0:
        return "success"
    if code == 0x41301:
        return "running"
    if code in (0xC000013A, 0x41306, 0x800704C7):
        return "interrupted"
    if code in (0x41300, 0x41302, 0x41304, 0x41305, 0x41307, 0x41308):
        return "pending"
    return "failed"


def task_purpose(raw):
    purpose, product, country = TASK_KINDS.get(raw.get("name"), ("其他任务", None, None))
    scripts = raw.get("scripts") or []
    if purpose == "其他任务":
        joined = " ".join(scripts).lower()
        if "optimization" in joined:
            purpose = "广告优化"
        elif "snapshot" in joined:
            purpose = "快照更新"
        elif "refresh" in joined:
            purpose = "数据刷新"
        elif "sync" in joined:
            purpose = "数据同步"
        elif "start" in joined or "web" in joined:
            purpose = "服务启动"
    if raw.get("product") in ("SP", "SB"):
        product = raw["product"]
    if raw.get("country") in ("US", "UK"):
        country = raw["country"]
    return purpose, product, country


@lru_cache(maxsize=24)
def _read_ads_stages(path, mtime_ns, size, product, country):
    # Cache only the small public result, never raw report rows or error details.
    limit = 8 * 1024 * 1024
    if size > limit:
        return ()
    with path.open("rb") as src:
        raw = src.read(limit + 1)
    if len(raw) > limit:
        return ()
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or doc.get("formatVersion") != 1 or doc.get("dryRun") is not False
            or doc.get("product") != product or doc.get("countryCode") != country):
        return ()
    runs = doc.get("runs")
    if not isinstance(runs, list) or len(runs) != 2:
        return ()
    anchor = date.fromisoformat(doc["anchor"])
    stages = []
    for days, run in zip((1, 8), runs):
        role = f"D-{days}"
        day = (anchor - timedelta(days=days)).isoformat()
        if not isinstance(run, dict) or run.get("role") != role or run.get("date") != day:
            return ()
        result, code = run.get("result"), run.get("exitCode")
        if not isinstance(result, dict) or type(code) is not int:
            return ()
        complete = result.get("requestedComplete", result.get("complete"))
        status = ("success" if code == 0 and complete is True else
                  "partial" if result.get("status") == "PARTIAL" else "failed")
        stages.append((role, day, status))
    return tuple(stages)


def ads_run_stages(root, previous, product, country):
    if not root or not previous:
        return []
    try:
        # The PowerShell wrapper timestamps its summary just after Scheduler starts it.
        start = datetime.fromisoformat(previous).replace(tzinfo=None, microsecond=0)
        end = start + timedelta(seconds=60)
        prefix = ("daily_sync" if country == "US" else "daily_sync_uk") if product == "SP" else f"sb_daily_sync_{country}_[0-9]*"
        logs = Path(root).resolve() / "logs"
        if logs.is_symlink() or logs.resolve() != logs:
            return []
        matches = []
        for minute in {start.strftime("%Y%m%d_%H%M"), end.strftime("%Y%m%d_%H%M")}:
            for path in logs.glob(f"{prefix}_{minute}??.summary.json"):
                stamp = re.search(r"_(\d{8}_\d{6})\.summary\.json$", path.name)
                if stamp and start <= datetime.strptime(stamp[1], "%Y%m%d_%H%M%S") <= end:
                    matches.append(path)
        if len(matches) == 1:
            path = matches[0]
            if path.is_symlink() or not path.is_file():
                return []
            stat = path.stat()
            return [dict(role=r, date=d, status=s) for r, d, s in
                    _read_ads_stages(path, stat.st_mtime_ns, stat.st_size, product, country)]
    except (OSError, TypeError, ValueError, OverflowError, RecursionError, KeyError):
        pass
    return []


def build_snapshot(payload, projects, now=None):
    now = now or datetime.now().astimezone()
    groups = {key: {"id": key, "name": project["name"], "tasks": []} for key, project in projects.items()}
    counts = dict.fromkeys(("total", "enabled", "disabled", "running", "failed", "interrupted", "unknown"), 0)
    seen = set()
    for raw in payload["tasks"]:
        ids = sorted({key for key in raw.get("project_ids", []) if key in projects})
        identity = str(raw.get("path") or "\\") + str(raw.get("name") or "")
        if not ids or identity in seen:
            continue
        seen.add(identity)
        project = ids[0] if len(ids) == 1 else "shared"
        if project == "shared" and project not in groups:
            groups[project] = {"id": project, "name": "跨项目任务", "tasks": []}
        enabled = raw.get("enabled") is True
        running = raw.get("state") == "Running"
        available = raw.get("info_available") is True
        code = raw.get("last_result")
        code = (code & 0xFFFFFFFF) if type(code) is int else None
        previous = raw.get("last_run") if available else None
        outcome = last_outcome(code, previous, available)
        triggers = raw.get("triggers") or []
        active_trigger = any(isinstance(t, dict) and t.get("enabled") is not False for t in triggers)
        purpose, product, country = task_purpose(raw)
        task = {
            "id": identity, "name": str(raw.get("name") or "未命名任务"), "project_ids": ids,
            "purpose": purpose, "product": product, "country": country,
            "enabled": enabled, "running": running,
            "state": str(raw.get("state") or "Unknown"), "info_available": available,
            "last_run": previous, "last_result": code, "last_outcome": outcome,
            "last_code": f"0x{code:08X}" if code is not None and code > 0xFFFF else str(code) if code is not None else None,
            "next_run": raw.get("next_run") if enabled and available and active_trigger else None,
            "schedule": trigger_labels(triggers),
            "retry_count": int(raw.get("restart_count") or 0),
            "retry_interval": duration_label(raw.get("restart_interval")),
        }
        if project == "amazon_official_ads" and raw.get("ads_key"):
            task["ads_key"] = raw["ads_key"]
        if raw.get("repair_key") in ("weekly-us", "weekly-uk", "sp-api-promotions",
                                     "sp-api-influencer-amazon", "selection-weekly", "tiktok-market"):
            task["repair_key"] = raw["repair_key"]
        if project == "amazon_official_ads" and TASK_KINDS.get(raw.get("name")) == ("日报同步", product, country):
            task["stages"] = (ads_run_stages(projects[project].get("root"), previous, product, country)
                              if not running and outcome in {"success", "failed", "interrupted"} else [])
        groups[project]["tasks"].append(task)
        counts["total"] += 1
        counts["enabled" if enabled else "disabled"] += 1
        counts["running"] += int(running)
        counts["failed"] += int(outcome == "failed")
        counts["interrupted"] += int(outcome == "interrupted")
        counts["unknown"] += int(not available or raw.get("state") == "Unknown")
    for group in groups.values():
        group["tasks"].sort(key=lambda t: t["name"].casefold())
    return {
        "supported": True, "available": True, "partial": bool(counts["unknown"]),
        "platform": "Windows", "source": "Windows Task Scheduler", "error": None,
        "collected_at": now.isoformat(), "time_zone": payload.get("time_zone"),
        "utc_offset_minutes": payload.get("utc_offset_minutes"),
        "summary": counts, "groups": list(groups.values()),
    }


class ScheduledTaskMonitor:
    def __init__(self, projects, *, ttl=60, runner=None, system=None, clock=None):
        self.projects = projects
        self.ttl = ttl
        self.runner = runner or subprocess.run
        self.system = system or platform.system
        self.clock = clock or time.monotonic
        self.lock = threading.Lock()
        self.cached = None
        self.expires = 0

    def snapshot(self):
        with self.lock:
            if self.cached is not None and self.clock() < self.expires:
                return self.cached
            system = self.system()
            result = {"supported": system == "Windows", "available": False, "partial": False,
                      "platform": system, "summary": None, "groups": [], "collected_at": None,
                      "error": "当前仅支持读取 Windows 计划任务"}
            if system == "Windows":
                try:
                    candidates = [os.environ.get("PORTAL_SCHEDULER_POWERSHELL"), shutil.which("pwsh.exe"),
                                  str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PowerShell/7/pwsh.exe"),
                                  str(Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/native/powershell/pwsh.exe")]
                    powershell = next((p for p in candidates if p and Path(p).is_file()),
                                      str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"))
                    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
                    response = self.runner([
                        str(powershell), "-NoProfile", "-NonInteractive", "-File",
                        str(Path(__file__).with_suffix(".ps1")), "-ProjectRootsJson",
                        json.dumps({key: p["root"] for key, p in self.projects.items()}),
                    ], check=True, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                        encoding="utf-8-sig", errors="replace", timeout=15, **options)
                    payload = json.loads(response.stdout)
                    if not isinstance(payload, dict) or not isinstance(payload.get("tasks"), list):
                        raise ValueError("Invalid scheduler response")
                    result = build_snapshot(payload, self.projects)
                except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
                    result["error"] = "计划任务读取失败，请检查系统权限后重试"
            self.cached = result
            self.expires = self.clock() + (self.ttl if result["available"] else min(self.ttl, 15))
            return result
