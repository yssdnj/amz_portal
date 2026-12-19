"""Business evidence adapters. Only time, enumerated states, stages and counts leave this module."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from itertools import islice
import json
from pathlib import Path
import re
import sqlite3
from time import monotonic

from .desk_sources import INVALID, UNKNOWN, check, local_path, log, read_text
from .overview import BJ, _stamp


def _epoch(value):
    check(type(value) is int and value > 0)
    return datetime.fromtimestamp(value, BJ)


def _ledger(path, country):
    # An immutable reader cannot see uncheckpointed WAL data. Refuse transitional
    # files rather than creating sidecars or opening a live ledger for recovery.
    def signature():
        for suffix in ("-wal", "-journal", "-shm"):
            sidecar = path.with_name(path.name + suffix)
            check(not sidecar.exists() and not sidecar.is_symlink())
        info = path.stat()
        check(0 < info.st_size <= 4 * 1024 * 1024)
        return info.st_ino, info.st_size, info.st_mtime_ns

    before = signature()
    sid = f"amazon-reports-{country.lower()}-weekly-v1"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        end = monotonic() + 0.08
        db.set_progress_handler(lambda: monotonic() >= end, 500)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        check({r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' LIMIT 4")}
              == {"schedule", "occurrences", "attempts"})
        schedule, = db.execute("SELECT schedule_id,version,enabled,activated_at_utc FROM schedule LIMIT 2")
        check(schedule[:2] == (sid, 1) and schedule[2] in (0, 1))
        occurrences = db.execute(
            """SELECT id,schedule_id,country,scheduled_at_utc,week_key,status,attempts_used,next_attempt_at_utc
               FROM occurrences ORDER BY scheduled_at_utc DESC LIMIT 4""").fetchall()
        records = []
        for occurrence in occurrences:
            check(occurrence[1:3] == (sid, country))
            attempts = db.execute(
                """SELECT number,started_at_utc,finished_at_utc,outcome,error_code
                   FROM attempts WHERE occurrence_id=? ORDER BY id LIMIT 33""", (occurrence[0],)).fetchall()
            check(len(attempts) <= 32)
            records.append((occurrence, attempts))
    check(signature() == before)
    return schedule[2], schedule[3], records


WEEKLY_CAUSES = {"permission_denied": "权限不足", "source_unavailable": "来源不可用或覆盖不足",
                 "database_unavailable": "数据库不可用", "refresh_failed": "刷新失败"}
OUTCOMES = {"running": "运行中", "saved": "已保存", "recent": "近期已有报告", "busy": "占用",
            "failed": "失败", "interrupted": "中断"}


def _occurrence(occurrence, attempts, activation, now):
    _, _, _, scheduled, week, status, count, upcoming = occurrence
    due = _epoch(scheduled)
    check(activation <= due <= now and due.weekday() == 4 and (due.hour, due.minute, due.second) == (3, 0, 0))
    check(week == (due - timedelta(days=7)).strftime("%gW%V"))
    used, expected, deadline, logs = 0, "pending", scheduled, []
    for number, start, finish, outcome, error in attempts:
        check(deadline is not None and number == used + 1 <= 4 and deadline <= start <= now.timestamp())
        check(outcome in OUTCOMES and (outcome == "running") == (finish is None))
        check(finish is None or start <= finish <= now.timestamp())
        used += int(outcome != "busy")
        deadline = None
        reason = WEEKLY_CAUSES.get(error, "")
        if outcome == "busy":
            expected, deadline, reason = "retry_wait", finish + 60, "资源占用，不扣尝试次数"
        elif outcome in ("failed", "interrupted"):
            expected = "failed" if used == 4 else "retry_wait"
            if used < 4:
                deadline = finish + (300, 900, 1800)[used - 1]
        elif outcome == "running":
            expected = "running"
        else:
            check(error is None)
            expected = "succeeded" if outcome == "saved" else "succeeded_recent"
        note = f"{week} 第 {number} 次尝试" + (f"，{reason}" if reason else "")
        logs.append(log(_epoch(start), "周报", OUTCOMES[outcome], note))
    check((status, count, upcoming) == (expected, used, deadline))
    return due, logs


def _weekly(row, root, now):
    country, = row["countries"]
    path = ".runtime/report-refresh" + ("-uk" if country == "UK" else "") + "/state.sqlite3"
    enabled, activated, records = _ledger(local_path(root, path), country)
    row["retry_policy"] = "业务失败后间隔 5、15、30 分钟，含首次最多 4 次。占用时延后 1 分钟。"
    row["retry_note"] = "每 5 分钟唤醒检查，不计入业务尝试。"
    if not enabled:
        row["data_note"] = "本地周报计划未启用，Windows 仅负责唤醒。"
        return True
    activation = _epoch(activated)
    check(activation <= now)
    due = (now - timedelta(days=(now.weekday() - 4) % 7)).replace(hour=3, minute=0, second=0, microsecond=0)
    if due > now:
        due -= timedelta(weeks=1)
    last = None
    for index, (occurrence, attempts) in enumerate(records):
        when, logs = _occurrence(occurrence, attempts, activation, now)
        check(not last or when < last)
        last = when
        row["logs"].extend(logs[-6:])
        if index or when != due:
            continue
        week, status, count, retry = occurrence[4:]
        state = {"succeeded": "已更新", "succeeded_recent": "已更新", "failed": "有缺口",
                 "pending": "待生成", "retry_wait": "待生成"}.get(status, UNKNOWN)
        result = {"succeeded": "已保存", "succeeded_recent": "近期已有报告", "failed": "刷新失败",
                  "running": "账本标记运行中", "pending": "待首次尝试", "retry_wait": "等待重试"}[status]
        note = f"业务尝试 {count} 次，含 {max(0, count - 1)} 次重试。"
        if retry is not None:
            note += f"账本登记的下次尝试时间 {_epoch(retry).isoformat()}。"
        row.update(data_state=state, data_date=week, data_note=f"本地周报记录显示{result}，未复核线上报告目录。",
                   retry_note=note)
    if not records or _epoch(records[0][0][3]) < due:
        if activation > due:
            row.update(data_state="待生成", data_note="周报计划启用后尚未到首个周五 03:00。")
        else:
            row["data_note"] = "本周已到期，暂未找到对应业务记录。"
            return False
    return True


def _files(root, pattern, now):
    folder = local_path(root, "logs", folder=True)
    matches = []
    for index, path in enumerate(islice(folder.iterdir(), 4097)):
        check(index < 4096)
        match = re.fullmatch(pattern, path.name)
        if match:
            stamp = datetime.strptime(match[1], "%Y%m%d_%H%M%S").replace(tzinfo=BJ)
            if stamp <= now:
                matches.append((stamp, path.name))
    check(matches)
    return sorted(matches, reverse=True)[:7]


def _unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs))
    return obj


def _promotion(lines, stamp, now):
    # The runner appends unrelated stderr after stdout. Never expose or interpret it.
    doc = json.loads(lines[0], object_pairs_hook=_unique)
    check(doc["snapshot_date"] == stamp.date().isoformat())
    check(doc.get("country", "US") == "US" and doc.get("dry_run", False) is False)
    states = doc["report_statuses"]
    labels = {"COMPLETED": "完成", "FAILED": "失败", "PENDING": "待处理", "LOCKED": "占用"}
    statuses = [states[f"GET_{key}_PERFORMANCE_REPORT"] for key in ("COUPON", "PROMOTION")]
    note = f"Coupon {labels[statuses[0]]}，Promotion {labels[statuses[1]]}。"
    if doc["status"] == "COMPLETED":
        check(statuses == ["COMPLETED", "COMPLETED"] and not doc.get("errors"))
        return "已更新", note
    check(doc["status"] in ("PARTIAL", "FAILED") and statuses != ["COMPLETED", "COMPLETED"])
    return "有缺口", note


def _count(obj, key):
    value = obj[key]
    check(type(value) is int and 0 <= value < 10**8)
    return value


def _influencer(lines, stamp, now):
    summaries, errors = {}, set()
    trailer = json.loads(lines[-1], object_pairs_hook=_unique)
    finish = _stamp(trailer["finished_at"])
    check(finish and stamp <= finish <= min(now, stamp + timedelta(hours=4)) and type(trailer["exit_code"]) is int)
    for line in lines[:-1]:
        doc = json.loads(line, object_pairs_hook=_unique)
        provider = doc.get("provider")
        check(provider in ("amazon_us", "tiktok"))
        if "error" in doc:
            errors.add(provider)
        elif "dry_run" in doc:
            check(provider not in summaries and doc["dry_run"] is False)
            summaries[provider] = doc
    notes, gap, incomplete = [], bool(errors or trailer["exit_code"]), False
    for provider, label in (("amazon_us", "Amazon"), ("tiktok", "TikTok")):
        if provider not in summaries:
            notes.append(label + (" 分支失败" if provider in errors else " 待核实"))
            incomplete = True
            continue
        doc = summaries[provider]
        if provider == "amazon_us":
            failed = _count(doc, "failed_orders") + _count(doc, "cache_errors")
            counts = f"时间 {_count(doc, 'updated_time')}、物流 {_count(doc, 'updated_logistics')}"
        else:
            failed = sum(_count(doc, k) for k in ("failed_records", "failed_imports", "unmapped_records"))
            counts = f"导入 {_count(doc, 'imported_records')}、更新 {_count(doc, 'updated_records')}"
        skipped = _count(doc, "skipped_records") + _count(doc, "invalid_records")
        gap |= failed > 0
        notes.append(f"{label} {counts}、失败 {failed}、跳过或无效 {skipped}" + ("，分支异常" if provider in errors else ""))
    return ("有缺口" if gap else UNKNOWN if incomplete else "已更新"), "。".join(notes) + "。"


def _selling(row, root, now):
    promotion = row["key"] == "sp-api-promotions"
    prefix = "promotion_sync" if promotion else "influencer_order_sync"
    parser = _promotion if promotion else _influencer
    files = _files(root, prefix + r"_(\d{8}_\d{6})_\d{1,10}_[0-9a-f]{32}\.log", now)
    last = _stamp(row["last_run"])
    matched = 0
    for stamp, name in files:
        try:
            state, note = parser(read_text(root, "logs/" + name).splitlines(), stamp, now)
        except INVALID:
            state, note = UNKNOWN, "按次汇总不可用、不完整或范围不符。"
        row["logs"].append(log(stamp, "促销" if promotion else "达人", state, note))
        # On this host Windows records the promotion trigger at :30, while
        # wrappers from that minute can start at :01 or :02. Reject ambiguity.
        if last and (stamp.replace(second=0) == last.replace(second=0, microsecond=0)
                     or 0 <= (stamp - last).total_seconds() <= 120):
            matched += 1
            row.update(data_state=state, data_date=stamp.date().isoformat() if state != UNKNOWN else "", data_note=note)
    if matched != 1:
        row.update(data_state=UNKNOWN, data_date="", data_note="未唯一匹配到上次 Windows 启动的按次日志，其他记录仅供参考。")
        return False
    return row["data_state"] != UNKNOWN


def _selection_run(lines, stamp):
    week = stamp.strftime("%G-W%V")
    batches, publication, sourcing, retried = [], "", "", False
    for line in lines:
        match = re.fullmatch(r"weekly:(\d{4}-W\d{2}) batch \d+: (done|stopped_budget|stopped_floor|failed), "
                             r"done=(\d{1,6}), failed=(\d{1,6}), skipped=(\d{1,6})", line)
        if match:
            check(match[1] == week)
            status = {"done": "结束", "stopped_floor": "余额不足", "stopped_budget": "达到预算上限", "failed": "失败"}
            batches.append(f"抓取{status[match[2]]}，完成 {match[3]}、失败 {match[4]}、跳过 {match[5]}")
        elif line.startswith("本轮失败节点 ID ") and line.endswith("开始唯一一轮补抓"):
            retried = True
        elif line.startswith(week + " "):
            if line in (f"{week} 已发布（只用规则）", f"{week} 已发布（claude）"):
                publication = "已发布"
            elif line == f"{week} 本周期刊已存在":
                publication = "期刊已存在"
            elif line.startswith(f"{week} 本周未发布"):
                publication = "未发布"
        elif line.startswith("找货源中断"):
            sourcing = "找货源中断"
        elif line.endswith("跳过找货源"):
            sourcing = "已跳过找货源"
        elif match := re.match(r"找货源完成：搜 (\d{1,5}) 条", line):
            sourcing = f"找货源完成，已搜 {match[1]} 条"
    state = UNKNOWN
    if sourcing == "找货源中断":
        state = "有缺口"
    elif publication in ("已发布", "期刊已存在"):
        state = "已更新"
    elif publication == "未发布" or batches:
        state = "待生成"
    note = "。".join([*batches[:2], publication or "发布待核实", sourcing or "找货源待核实"]) + "。"
    return week, state, note, retried


def _selection(row, root, now):
    files = _files(root, r"weekly_[\w.\-]{1,80}_(\d{8}_\d{6})_\d{6}\.log", now)
    row["retry_policy"] = "项目只对本轮抓取失败节点补抓一次，受积分预算和余额下限约束。"
    due = now - timedelta(days=now.weekday())
    if now < due.replace(hour=6, minute=0, second=0, microsecond=0):
        due -= timedelta(weeks=1)
    for index, (stamp, name) in enumerate(files):
        try:
            week, state, note, retried = _selection_run(read_text(root, "logs/" + name).splitlines(), stamp)
        except INVALID:
            week, state, note, retried = "", UNKNOWN, "周刊日志不可用或范围不符。", False
        row["logs"].append(log(stamp, "选品周刊", state, f"{week} {note}"))
        if not index and week == due.strftime("%G-W%V"):
            row.update(data_state=state, data_date=week if state != UNKNOWN else "", data_note=note,
                       retry_note="本轮有 1 次失败节点补抓记录。" if retried else "未见本轮补抓记录，其他运行不计作重试。")
    return row["data_state"] != UNKNOWN


BOARDS = {"products": "商品", "videos": "视频", "lives": "直播", "creators": "达人"}
LEADS = {"PRODUCT": "商品", "KEYWORD": "关键词", "CATEGORY": "类目"}


def _market_run(lines, today):
    dates, leads, problems, filled = {}, {}, set(), 0
    retried = 0
    closed = False
    for line in lines:
        latest = re.fullmatch(r"(products|videos|lives|creators): latest (\d{4}-\d\d-\d\d)"
                              r"(?:, filled (\d{1,3}) missing day\(s\))?", line)
        if latest:
            day = date.fromisoformat(latest[2])
            check(day <= today and latest[1] not in dates)
            dates[latest[1]] = day
            filled += int(latest[3] or "0")
        elif match := re.match(r"(products|videos|lives|creators): |  (products|videos|lives|creators) \d{4}-\d\d-\d\d ", line):
            problems.add(match[1] or match[2])
        elif match := re.fullmatch(r"opportunities (?:PRODUCT|KEYWORD|CATEGORY): asking (\d{1,6}) failed categories again", line):
            retried += int(match[1])
        elif match := re.match(r"opportunities (PRODUCT|KEYWORD|CATEGORY): (ok|empty|error) \d+\b", line):
            check(match[1] not in leads)
            partial = re.search(r"\((\d{1,6}) of (\d{1,6}) failed:", line)
            if partial:
                check(0 < int(partial[1]) <= int(partial[2]))
                leads[match[1]] = f"{partial[1]}/{partial[2]} 个分类失败"
            else:
                leads[match[1]] = {"ok": "已采集", "empty": "空", "error": "失败"}[match[2]]
        elif re.fullmatch(r"\d+ API call\(s\) in \d+s", line):
            closed = True
    parts = []
    for key, label in BOARDS.items():
        text = dates[key].isoformat() if key in dates else ""
        parts.append(f"{label} {text}" + (" 有异常" if key in problems else "" if text else UNKNOWN))
    note = "、".join(parts) + f"。日志记录回补 {filled} 个榜单日。"
    detail = "当日线索 " + "、".join(f"{label} {leads.get(key, UNKNOWN)}" for key, label in LEADS.items()) + "。"
    state = UNKNOWN
    if closed:
        if problems or any("失败" in value for value in leads.values()):
            state = "有缺口"
        elif len(dates) == len(BOARDS) and len(leads) == len(LEADS):
            state = "已更新"
    retries = f"日志显示已重新请求 {retried} 个分类。" if retried else ""
    return state, max(dates.values()).isoformat() if dates else "", note, detail, retries


def _market(row, root, now):
    lines = read_text(Path.home(), ".tiktok-shop/collect.log", tail=True).splitlines()
    # Daily logs have no wall-clock stamps. Keep the business dates and never
    # assign Windows' last start (or a file timestamp) to a particular block.
    starts = [i for i, line in enumerate(lines)
              if line.startswith(("store: ", "cannot start: ", "TIKTOK_SHOP_AUTH_RECORD is not set"))]
    if not starts:
        starts = [i for i, line in enumerate(lines) if line.startswith("categories: ")]
    check(starts)
    end = len(lines)
    row["retry_policy"] = "日采会回查缺失榜单日，线索按当天采集。"
    row["retry_note"] = "榜单回补与 Windows 失败重试分别记录。"
    for index, start in enumerate(reversed(starts[-3:])):
        retry = ""
        try:
            if lines[start].startswith(("cannot start: ", "TIKTOK_SHOP_AUTH_RECORD is not set")):
                state, day, note, detail = UNKNOWN, "", "最近一次未能开始采集。", ""
            else:
                state, day, note, detail, retry = _market_run(lines[start:end], now.astimezone(timezone.utc).date())
        except INVALID:
            state, day, note, detail = UNKNOWN, "", "榜单记录日期或结构异常。", ""
        end = start
        row["logs"].append(log(None, "市场采集", state, note + detail + retry + "未记录执行时间。"))
        if not index:
            row.update(data_state=state, data_date=day, data_note=note + detail)
            row["retry_note"] = retry + row["retry_note"]
    return row["data_state"] != UNKNOWN


READERS = {
    "weekly-us": _weekly, "weekly-uk": _weekly, "sp-api-promotions": _selling,
    "sp-api-influencer-amazon": _selling, "selection-weekly": _selection, "tiktok-market": _market,
}
