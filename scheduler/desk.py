"""Read-only scheduler workspace. No dispatch, service initialization or remote lookups."""

from datetime import timedelta
from functools import lru_cache
from pathlib import Path
import re
import sqlite3

from .desk_logs import READERS
from .desk_sources import INVALID, UNKNOWN, check, local_path, local_rows, log, source, windows_rows
from .evidence import LABELS, STAGES, _dates, night_prefix, read_cycle
from .gaps import _explain
from .overview import BJ, BY_KEY, PROJECT, _stamp


def _audit(root, product, planned, now):
    try:
        local_path(root, f"logs/{product.lower()}_morning_check_{planned:%Y%m%d}.json")
        return read_cycle(root, f"ads-{product.lower()}-morning", planned, now=now, audit_only=True)
    except INVALID:
        return {}


def _check_pairs(root, spec, planned):
    """The legacy overview rejects symlinks. Also exclude hard-linked business files."""
    prefix = night_prefix(spec.product, spec.country)
    for day in (planned, planned + timedelta(days=1)):
        for index, path in enumerate((root / "logs").glob(f"{prefix}_{day:%Y%m%d}_*")):
            check(index < 64)
            if re.fullmatch(rf"{prefix}_\d{{8}}_\d{{6}}\.(?:log|summary\.json|progress\.json)", path.name):
                local_path(root, path.relative_to(root))


def _previous_audits(row, spec, planned, audit):
    """Retain earlier successful and failed days as history, never as this run's outcome."""
    seen = set()
    for offset in range(1, 8):
        day = planned - timedelta(days=offset)
        old = audit(spec.product, day)
        if not old.get("attempts"):
            continue
        checked = _stamp(old["attempts"][-1]["finished"])
        for country in row["countries"]:
            outcome = old["countries"].get(country)
            if outcome not in ("完整", "已补齐", "有缺口"):
                continue
            marker = (country, outcome == "有缺口")
            if marker not in seen:
                dates = _dates(day)
                note = f"{country} 计划日 {day}，D-1 {dates['D-1']}、D-8 {dates['D-8']}。"
                row["logs"].append(log(checked, "历史晨检", outcome, note))
                seen.add(marker)
        if len(seen) == len(row["countries"]) * 2:
            break


def _attempts(row, cycle, spec, planned, now):
    due = spec.due(planned)
    stamps = []
    for attempt in cycle.get("attempts", ()):
        start, end = _stamp(attempt["started"]), _stamp(attempt.get("finished"))
        check(start and due <= start < due + timedelta(days=1) and start <= now and (not stamps or start > stamps[-1]))
        check(not end or start <= end <= now)
        stamps.append(start)
        if not spec.morning:
            code = attempt.get("code")
            result = UNKNOWN if not end or type(code) is not int else "已结束" if code == 0 else "失败"
            row["logs"].append(log(start, "广告同步", result, f"计划日 {planned}，第 {len(stamps)} 次启动。"))
    if stamps:
        row["retry_note"] = (f"计划日 {planned} 有 {len(stamps)} 次启动记录，未将补拉计为重试。"
                             if not spec.morning else "晨检保留核验原件，无法据此统计重复投递次数。")
    return stamps


def _day_note(day):
    parts = []
    for stage in day["stages"]:
        label = stage["label"]
        check(label in STAGES.values())
        if label == "日报" and stage.get("total") == 6 and type(stage.get("passed")) is int:
            check(0 <= stage["passed"] <= 6)
            parts.append(f"日报 {stage['passed']}/6")
        if stage["status"] not in ("通过", "已补齐"):
            failed = [layer for layer in stage["layers"] if layer["status"] == "未通过"]
            for layer in failed or [stage]:
                check(layer["label"] in LABELS.values() or layer["label"] == label)
                reason, _ = _explain(layer.get("reason", ""))
                parts.append(f"{layer['label']} {reason}")
    return "，".join(parts) or UNKNOWN


def _summarize(row, cycle, planned, countries, at, *, audit):
    dates = _dates(planned)
    days = [d for d in cycle.get("days", ()) if d["country"] in countries]
    check(len(days) == len({(d["country"], d["role"]) for d in days}))
    for day in days:
        check(day["date"] == dates[day["role"]])
        status = day["status"] if day["status"] in {"有缺口", "完整", "已补齐", "待核验"} else UNKNOWN
        note = f"{day['country']} {day['role']} {day['date']}，{_day_note(day)}"
        row["logs"].append(log(at, "晨检" if audit else "配对汇总", status, note))
    if not audit:
        return "有缺口" if cycle.get("data") == "有缺口" and len(days) == 2 else UNKNOWN
    results = [cycle["countries"].get(country) for country in countries]
    if "有缺口" in results:
        return "有缺口"
    if (all(result in ("完整", "已补齐") for result in results) and len(days) == 2 * len(countries)
            and all(day["status"] in ("完整", "已补齐") for day in days)):
        return "完整"
    return UNKNOWN


def _ads(row, binding, root, now, audit):
    spec = BY_KEY[row["key"]]
    # The overview uses one shared plan. At 16:00, for example, UK has started a
    # new cycle but US and this morning's audit still refer to the previous plan.
    planned = now.date() - timedelta(days=int(spec.morning) + int(now.hour < spec.hour))
    dates = _dates(planned)
    local_path(root, "logs", folder=True)
    key = spec.key
    cycle = binding.get("cycle", {})
    if spec.morning:
        cycle = audit(spec.product, planned)
    else:
        _check_pairs(root, spec, planned)
        if cycle.get("id") != f"{key}.{planned}":
            cycle = read_cycle(root, key, planned, now=now)
    stamps = _attempts(row, cycle, spec, planned, now)
    state, note, paired = UNKNOWN, [], False
    last = _stamp(row["last_run"])
    if not spec.morning:
        progress = cycle.get("progress", {})
        updated = _stamp(progress.get("updated_at"))
        if progress.get("state") in {"运行中", "失败", "已结束", "已生成汇总", UNKNOWN}:
            role = progress["role"] if progress.get("role") in dates else ""
            row["logs"].append(log(updated, "业务进程", progress["state"], f"{role} 心跳已过期" if progress.get("stale")
                                   else f"计划日 {planned} {role}".rstrip()))
        paired = bool(stamps and len(cycle.get("days", ())) == 2)
        if paired:
            state = _summarize(row, cycle, planned, row["countries"], stamps[-1], audit=False)
            note.append("已取得配对汇总")
    morning = audit(spec.product, planned)
    attempts = morning.get("attempts")
    checked = _stamp(attempts[-1]["finished"]) if attempts else None
    if checked and checked <= now:
        delivery = morning.get("delivery")
        if spec.morning and delivery in {"已送达", "待发送", "发送失败", "未知"}:
            row["logs"].append(log(_stamp(morning.get("delivered_at")) or checked, "晨检", "已结束", f"投递{delivery}"))
        if not stamps or checked >= stamps[-1]:
            verified = _summarize(row, morning, planned, row["countries"], checked, audit=True)
            states = []
            for country in row["countries"]:
                value = morning["countries"].get(country)
                states.append(country + " " + (value if value in {"已补齐", "有缺口", "完整", "已跳过", "未触发"} else UNKNOWN))
            note.append("晨检 " + "、".join(states))
            if verified != UNKNOWN:
                state = verified
    if (not spec.morning and last and spec.due(planned) <= last <= now
            and (not stamps or last > stamps[-1] + timedelta(minutes=5)) and (not checked or last > checked)):
        state = UNKNOWN
        note.append("最新启动尚未匹配到业务日志")
    if paired or checked:
        scoped = paired or any(day["country"] in row["countries"] for day in morning.get("days", ()))
        row.update(data_state=state, data_date=dates["D-1"] if scoped else "",
                   data_note=f"计划日 {planned}，D-1 {dates['D-1']}、D-8 {dates['D-8']}。" + "。".join(note) + "。")
    else:
        row["data_note"] = f"计划日 {planned} 暂无可核实的配对记录。"
    _previous_audits(row, spec, planned, audit)
    return bool(checked or paired or stamps)


def _site_views(row, binding, root, now, audit):
    """Reuse one cached morning receipt. Only the site evidence varies, never the Windows job."""
    views = {}
    for site in row["countries"]:
        scoped = dict(row, countries=[site], logs=list(row["logs"]))
        _ads(scoped, binding, root, now, audit)
        scoped["logs"].sort(key=lambda line: line["at"] or "", reverse=True)
        views[site] = {field: scoped[field] for field in ("data_state", "data_date", "data_note", "logs")}
    return views


def desk(snapshot, overview, roots, now, *, codex_home=None):
    """Project a single Windows snapshot and bounded local evidence into public fields."""
    now = now.astimezone(BJ)
    sources, tasks = [], []
    home = Path(codex_home) if codex_home is not None else Path.home() / ".codex"

    @lru_cache(maxsize=20)
    def audit(product, planned):
        return _audit(roots[PROJECT], product, planned, now)

    missing = []
    for row, binding in windows_rows(snapshot, overview, roots, now, sources):
        key = row["key"]
        try:
            if key in BY_KEY:
                if BY_KEY[key].morning:
                    row["site_data"] = {}
                    row["site_data"] = _site_views(row, binding, roots[PROJECT], now, audit)
                if not _ads(row, binding, roots[PROJECT], now, audit):
                    missing.append(row["title"])
            elif key in READERS and not READERS[key](row, roots[row["project"]], now):
                missing.append(row["title"])
        except INVALID + (sqlite3.Error,):
            row.update(data_state=UNKNOWN, data_date="", data_note="业务来源不可用、记录损坏或范围不匹配。")
            missing.append(row["title"])
        row["logs"].sort(key=lambda line: line["at"] or "", reverse=True)
        tasks.append(row)
    if missing:
        sources.append(source("业务记录", False, "未能核实：" + "、".join(missing) + "。"))
    tasks.extend(local_rows(roots, home, sources))
    return dict(tasks=tasks, sources=sources)
