"""Read-only Ads scheduler projection. Task state and dated business results are independent."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psutil

from .evidence import PROFILES, ZONES, night_prefix, read_cycle
from .progress import ActiveRuns, read_progress

BJ = timezone(timedelta(hours=8))
PROJECT = "amazon_official_ads"
HISTORY_DAYS = 90


@dataclass(frozen=True)
class Task:
    key: str
    name: str
    hour: int
    legacy: str = ""

    @property
    def product(self):
        return self.key.split("-")[1].upper()

    @property
    def morning(self):
        return self.key.endswith("-morning")

    @property
    def country(self):
        return "" if self.morning else self.key[-2:].upper()

    def due(self, planned):
        return datetime.combine(planned + timedelta(days=int(self.morning)), time(self.hour), BJ)


TASKS = (
    Task("ads-sp-us", "AmazonAdsApiDailySpSync", 21),
    Task("ads-sp-uk", "AmazonAdsApiDailySpSyncUK", 15),
    Task("ads-sp-morning", "AmazonAdsApiSpMorningCheckAndRecovery", 7, "US ／ UK SP 定时拉取结果"),
    Task("ads-sb-us", "AmazonAdsApiDailySbSync", 22),
    Task("ads-sb-uk", "AmazonAdsApiDailySbSyncUK", 16),
    Task("ads-sb-morning", "AmazonAdsApiSbMorningCheckAndRecovery", 7, "US ／ UK SB 定时拉取结果"),
)
BY_KEY = {task.key: task for task in TASKS}


def now_bj():
    return datetime.now(BJ)


def _stamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(BJ) if parsed.tzinfo else parsed.replace(tzinfo=BJ)
    except (ValueError, TypeError, OverflowError):
        return None


def active_runs(root: Path) -> set[tuple[str, date]]:
    """After a wrapper exits, its Python process (and venv launcher) may remain."""
    result = ActiveRuns()
    script = root / "scripts" / "scheduled_ads_sync.py"
    try:
        processes = list(psutil.process_iter(["name"]))
    except (psutil.Error, OSError):
        result.available = False
        return result
    now = now_bj()
    for proc in processes:
        if (proc.info["name"] or "").lower() not in ("python.exe", "pythonw.exe"):
            continue
        try:
            args = proc.cmdline()
            if "--summary-file" not in args or "--dry-run" in args or Path(proc.cwd()) != root:
                continue
            if not any(root / a == script for a in args[1:4]):
                continue
            def argument(flag):
                if args.count(flag) != 1:
                    raise ValueError("ambiguous option")
                return args[args.index(flag) + 1]

            country = argument("--country-code")
            if country not in PROFILES or argument("--profile-id") != PROFILES[country]:
                continue
            product = argument("--product")
            key = f"ads-{product}-{country}".lower()
            if key not in BY_KEY or (product == "SP" and argument("--daily-mode") != "date"):
                continue
            anchor = date.fromisoformat(argument("--anchor"))
            summary = root / argument("--summary-file")
            if summary.parent != root / "logs":
                continue
            pattern = night_prefix(product, country) + "_%Y%m%d_%H%M%S.summary.json"
            stamp = datetime.strptime(summary.name, pattern).replace(tzinfo=BJ)
            created = datetime.fromtimestamp(proc.create_time(), BJ)
            if (BY_KEY[key].due(anchor) <= stamp <= now and abs(created - stamp) <= timedelta(minutes=5)
                    and stamp.astimezone(ZoneInfo(ZONES[country])).date() == anchor):
                result.add((key, anchor))
                result.processes.setdefault((key, anchor), []).append((stamp, getattr(proc, "pid", None), created))
        except (psutil.Error, OSError, ValueError, IndexError, OverflowError, KeyError):
            continue
    return result


def _last_run(row):
    return _stamp(row.get("last_run")) if row.get("last_outcome") != "never" else None


def _same_cycle(spec, planned, last):
    return last is not None and spec.due(planned) <= last < spec.due(planned) + timedelta(days=1)


def _binding(spec, rows, available, managed=False):
    """Match both name and entry point. Don't choose between duplicate registrations."""
    if not available:
        return "未知", {}
    names = {spec.name.casefold(), spec.legacy.casefold()} - {""}
    matches = [r for r in rows if r["name"].casefold() in names or r.get("ads_key") == spec.key]
    if not matches:
        return "未注册", {}
    if len(matches) != 1:
        return "冲突", {}
    row = matches[0]
    if (row["name"].casefold() not in names or row["id"] != "\\" + row["name"]
            or row["project_ids"] != [PROJECT] or row.get("ads_key") != spec.key
            or row["schedule"] != [f"每日 {spec.hour:02d}:00" + ("（触发器已禁用）" if managed else "")]
            or (managed and not row["enabled"])
            or row["retry_count"] != 2
            or row["retry_interval"] != ("15 分钟" if spec.morning else "1 小时")):
        return "定义异常", {}
    return ("旧名称" if row["name"] == spec.legacy else "正常"), row


class Overview:
    """A request uses one Windows snapshot and one process scan for all groups and days."""

    def __init__(self, root, snapshot, managed=()):
        self.now = now_bj()
        self.root = Path(root)
        self.available = snapshot.get("available") is True
        self.collected = _stamp(snapshot.get("collected_at"))
        self.stale = (not self.available or self.collected is None
                      or abs(self.now - self.collected) > timedelta(minutes=3))
        rows = [r for group in snapshot.get("groups", []) for r in group["tasks"]]
        self.bindings = {s.key: _binding(s, rows, self.available, s.key in managed) for s in TASKS}
        self.active = active_runs(self.root)

    def default_plan(self):
        # Before tonight's first enabled sync, show the cycle whose morning result is due today.
        first = min((t.hour for t in TASKS if not t.morning and self.bindings[t.key][1].get("enabled")),
                    default=21)
        return self.now.date() - timedelta(days=int(self.now.hour < first))

    def execution(self, spec, row, planned=None):
        """For a historical cycle, never apply a newer Windows result to an older attempt."""
        live = [anchor for key, anchor in self.active if key == spec.key and (planned is None or anchor == planned)]
        last = _last_run(row)
        if live:
            interrupted = row.get("last_outcome") == "interrupted" and _same_cycle(spec, max(live), last)
            return "外层中断，业务仍在运行" if interrupted else "运行中"
        same = last is not None and (planned is None or _same_cycle(spec, planned, last))
        if row.get("state") in {"Running", "Queued"} and (same or planned is None):
            return "运行中" if row["state"] == "Running" else "已排队"
        if not row or self.stale or not row["info_available"]:
            return "待核实"
        if not row["enabled"]:
            return "已暂停"
        if same and row["last_outcome"] in {"interrupted", "failed"}:
            retry = _stamp(row["next_run"])
            next_daily = last.replace(hour=spec.hour, minute=0, second=0, microsecond=0)
            if next_daily <= last:
                next_daily += timedelta(days=1)
            if retry and self.now < retry < next_daily:
                return "等待重试"
            return "待核实"
        return "空闲"

    def cycle(self, spec, planned):
        record = read_cycle(self.root, spec.key, planned, now=self.now)
        _, row = self.bindings[spec.key]
        status = self.execution(spec, row, planned)
        last = _last_run(row)
        if (row.get("enabled") and not self.stale and _same_cycle(spec, planned, last) and last <= self.now):
            latest = _stamp(record["attempts"][-1]["started"]) if record["attempts"] else None
            # A morning retry can resend the original outbox without rechecking the data.
            if latest is None or (not spec.morning and latest + timedelta(minutes=5) < last):
                record.update(execution="待核实", data="证据不足", days=[])
                if status not in {"运行中", "外层中断，业务仍在运行", "已排队"}:
                    record["issues"].append("Windows 已触发，未找到对应的执行日志")
                    if spec.morning:
                        record["delivery"] = "未知"
        if status in {"运行中", "外层中断，业务仍在运行", "已排队", "等待重试"}:
            record["execution"] = status
            if not record["days"] and status != "等待重试":
                pending = {"外层结束时间未知", "尚未见本次汇总"}
                record["issues"] = [issue for issue in record["issues"] if issue not in pending]
                if not record["issues"]:
                    record["data"] = "待核验"
        elif record["execution"] == "未触发":
            morning = BY_KEY[f"ads-{spec.product.lower()}-morning"]
            if status == "已暂停" and planned >= self.default_plan():
                record.update(execution="已暂停", data="已暂停")
            elif self.now < spec.due(planned):
                record.update(execution="未到期", data="—")
            elif not spec.morning and self.now >= morning.due(planned):
                audit = read_cycle(self.root, morning.key, planned, now=self.now)
                outcome = audit["countries"].get(spec.country)
                if outcome == "已跳过":
                    record.update(execution="已跳过", data="已暂停")
                elif outcome != "未触发":
                    record["execution"] = "待核实"
            elif status == "待核实" or planned < self.default_plan():
                record["execution"] = "待核实"
        if not spec.morning and record["attempts"]:
            progress = read_progress(self.root, spec, planned, record, self.now, self.active,
                                     last if _same_cycle(spec, planned, last) else None)
            if progress:
                record["progress"] = progress
        return record

    def task(self, spec, planned):
        registration, row = self.bindings[spec.key]
        return dict(key=spec.key, name=spec.name, product=spec.product,
                    country=spec.country,
                    kind="morning" if spec.morning else "sync", schedule=f"{spec.hour:02d}:00",
                    enabled=row.get("enabled"), registration=registration,
                    last_run=None if row.get("last_outcome") == "never" else row.get("last_run"),
                    next_run=row.get("next_run"), last_code=row.get("last_code"),
                    execution=self.execution(spec, row),
                    retry=f"{row['retry_interval']} × {row['retry_count']}" if row else "—",
                    cycle=self.cycle(spec, planned))

    def summary(self, planned):
        today = self.now.date()
        return dict(planned=planned, today=today, earliest=today - timedelta(days=HISTORY_DAYS - 1),
                    collected_at=self.collected, stale=self.stale, available=self.available,
                    groups=[dict(product=p, tasks=[self.task(t, planned) for t in TASKS if t.product == p])
                            for p in ("SP", "SB")])
