"""Beijing plan dates, account anchors and Windows comparison, without side effects."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .evidence import ZONES
from .overview import BJ, BY_KEY, Task

DAY = timedelta(days=1)
ORDER = ("ads-sb-morning", "ads-sp-morning", "ads-sb-us", "ads-sp-us")


@dataclass(frozen=True)
class Slot:
    planned: date
    due: datetime
    anchor: date
    first_end: datetime
    expires: datetime


def slot(task: Task, planned: date) -> Slot:
    due = task.due(planned)
    morning = datetime.combine(planned + DAY, time(7), BJ)
    cutoff = morning + timedelta(hours=8)
    if task.morning:
        return Slot(planned, due, planned, cutoff, morning + DAY)
    zone = ZoneInfo(ZONES[task.country])
    return Slot(planned, due, due.astimezone(zone).date(), morning, cutoff)


def recent(task, now):
    """Last due slot, including the previous calendar day's pre-07:00 morning."""
    local = now.astimezone(BJ)
    return slot(task, local.date() - (int(task.morning) + int(local.hour < task.hour)) * DAY)


def forecast(task, now):
    before = recent(task, now).planned
    result = []
    for i in range(1, 4):
        row = slot(task, before + DAY * i)
        result.append(
            dict(at=row.due.isoformat(), planned=row.planned.isoformat(), anchor=row.anchor.isoformat())
        )
    return result


def first_window(task, planned, now):
    if task.country == "UK":
        return "英国站由 Windows 调度，仅供查看"
    batch = slot(task, planned)
    if now < batch.due:
        return "未到期"
    if now >= batch.first_end:
        return "已过首发窗口"
    if not task.morning and now.astimezone(ZoneInfo(ZONES[task.country])).date() != batch.anchor:
        return "站点已换日"
    return "可首发"


def in_change_window(product, now):
    local = now.astimezone(BJ)
    earliest = BY_KEY[f"ads-{product.lower()}-uk"].due(local.date())
    return local.hour >= 7 and local < earliest - timedelta(minutes=30)


def retrying(task, row, now):
    if not (row.last and row.next and row.result not in (None, 0, 0x41301, 0x41303)):
        return False
    # A failure code alone is not a promise that Windows will retry.
    following = recent(task, row.last).due + DAY
    return row.last <= now < row.next < following


def compare(task, row, now):
    if not row or not row.valid or row.state not in {"Ready", "Running", "Queued", "Disabled"}:
        return False, "任务登记待核实"
    if not row.calendar:
        return False, "Windows 日历已关闭"
    if task.country == "UK" and not row.enabled and row.state == "Disabled":
        return True, "Windows 已暂停，仅预览日历"
    if not row.enabled or row.state == "Disabled":
        return False, "任务已暂停"
    if retrying(task, row, now):
        return True, "Windows 等待重试"
    if not row.next or (row.last and row.last > now + timedelta(seconds=10)):
        return False, "Windows 时间待核实"
    expected = recent(task, now).due + DAY
    if abs(expected - row.next) > timedelta(seconds=5):
        return False, "下次时间不符"
    return True, "下次时间一致"
