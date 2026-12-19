"""Read-only backlog. Only a matching, current morning audit may retire an archived failure."""
from datetime import date, datetime, time, timedelta
import json
import sqlite3

from .evidence import BJ, INVALID, LABELS, PROFILES, REPORTS, STAGES, _dates, _require, _timestamp, read_cycle
from .overview import HISTORY_DAYS
from .store import digest, stamp


ADVICE = {
    "Amazon 限流 429": "等待账户冷却结束，再核对本轮晨检。",
    "网络域名解析失败": "检查网络和域名解析，核对本轮请求结果。",
    "请求超时": "核对网络和本轮请求结果。",
    "本地数据库锁冲突": "检查本地限流库占用，先核实原请求结果。",
    "来源数量不符": "核对来源总数与分页明细，未确认前不采信本批数据。",
    "分页未完成": "核对分页游标和来源总数。",
    "事件归属未确认": "核对变更事件所属广告类型，不能按零条处理。",
    "行数不一致": "对照来源、保存和实际入库行数。",
    "源报表遗漏旧行": "保留原有行，核对源报表遗漏的明细。",
    "仅有旧记录": "检查本轮启动记录和对应日期的核验结果。",
    "本轮未刷新": "核对本轮任务与报告日期。",
    "仍在等待": "核对原报告状态和导入记录。",
    "缺少本轮记录": "核对本轮任务日志及晨检原件。",
    "清单与入库证据不符": "对照本轮清单与实际入库记录。",
    "未触发": "检查对应站点的 Windows 任务运行记录。",
    "核验未通过": "检查本轮对应阶段的原始核验记录。",
}
NO_ID = "先核实原请求和报告 ID，不自动重新创建报告。"
COUNTRY_OK = {"完整", "已补齐", "有缺口"}
PASS = {"通过", "已补齐"}


def _explain(reason):
    # Even a correctly hashed archive must not reflect arbitrary text back into the page.
    base, _, suffix = reason.partition("，")
    if base in ("报告创建结果不明", "缺少报告 ID"):
        return base, NO_ID
    if base in ADVICE:
        if suffix in ("创建结果不明", "缺少报告 ID"):
            return reason, NO_ID
        return base, ADVICE[base]
    return "核验未通过", ADVICE["核验未通过"]


def _failures(cycle, product, planned):
    """Project failures and scopes actually verified by this audit. Never include 'before'."""
    dates = _dates(planned)
    key = f"ads-{product.lower()}-morning"
    _require(cycle["id"] == f"{key}.{planned}" and cycle["planned"] == planned.isoformat())
    _require(cycle["execution"] == "已结束" and set(cycle["countries"]) == set(PROFILES))
    attempt, = cycle["attempts"]
    start, checked = _timestamp(attempt["started"]), _timestamp(attempt["finished"])
    due = datetime.combine(planned + timedelta(days=1), time(7), BJ)
    _require(due <= start < due + timedelta(days=1) and start <= checked)
    issues, verified = {}, set()
    for country, state in cycle["countries"].items():
        if state == "未触发":
            issues[country, "", "晨检", ""] = state
        days = [day for day in cycle["days"] if day["country"] == country]
        uncertain = state == "证据不足" and bool(days)
        if state not in COUNTRY_OK and not uncertain:
            continue
        _require(len(days) == 2 and {d["role"] for d in days} == set(dates))
        for day in days:
            role = day["role"]
            _require(day["date"] == dates[role])
            required = STAGES.values() if role == "D-1" else ("日报", "变更历史")
            _require(len(day["stages"]) == len(required) and {s["label"] for s in day["stages"]} == set(required))
            for stage in day["stages"]:
                name = stage["label"]
                names = {LABELS[k] for k in REPORTS[product]} if name == "日报" else set(LABELS.values())
                scope = country, role, name
                failed = False
                for layer in stage["layers"]:
                    _require(layer["label"] in names)
                    item = (*scope, layer["label"])
                    if layer["status"] == "未通过":
                        issues[item] = layer["reason"]
                        failed = True
                    elif not uncertain and layer["status"] in PASS:
                        verified.add(item)
                if uncertain:
                    if stage["status"] == "未通过" and not failed:
                        issues[(*scope, "")] = stage["reason"]
                elif stage["status"] in PASS and not failed:
                    verified.add((*scope, ""))
                elif not failed:
                    issues[(*scope, "")] = stage["reason"]
        if state == "有缺口" and not any(k[0] == country for k in issues):
            issues[country, "", "晨检", ""] = "核验未通过"
        elif not uncertain:
            verified.add((country, "", "晨检", ""))
    return checked, issues, verified


def _archive(store, first, last, now):
    # seen is the FIRST observation of a distinct payload. A -> B -> A has two rows.
    history, damaged = {}, False
    try:
        with store.db() as db:
            records = db.execute(
                """SELECT key, planned, payload, digest, seen FROM evidence
                   WHERE key IN ('ads-sp-morning', 'ads-sb-morning') AND planned BETWEEN ? AND ? AND seen <= ?
                   AND length(payload) <= 2097152 ORDER BY seen""",
                (first.isoformat(), last.isoformat(), stamp(now)))
            for row in records:
                try:
                    cycle = json.loads(row["payload"])
                    _require(digest(cycle) == row["digest"])
                    if not cycle.get("attempts"):
                        continue
                    product = row["key"].split("-")[1].upper()
                    planned = date.fromisoformat(row["planned"])
                    _require(planned.isoformat() == row["planned"])
                    checked, issues, _ = _failures(cycle, product, planned)
                    _require(checked <= _timestamp(row["seen"]) + timedelta(minutes=1))
                    batch = history.setdefault((planned, product), {})
                    for key, reason in issues.items():
                        if key not in batch or checked >= batch[key][0]:
                            batch[key] = checked, _explain(reason)
                except INVALID:
                    damaged = True
    except (OSError, sqlite3.Error):
        damaged = True
    return history, damaged


def gap_report(root, store, now):
    now = now.astimezone(BJ)
    last = now.date() - timedelta(days=1 if now.hour >= 7 else 2)
    first = last - timedelta(days=HISTORY_DAYS - 1)
    history, partial = _archive(store, first, last, now)
    reviewed, gaps = 0, []
    for offset in range(HISTORY_DAYS):
        planned = last - timedelta(days=offset)
        dates = _dates(planned)
        for product in REPORTS:
            archived = history.get((planned, product), {})
            pending = {key: (*detail, True) for key, (_, detail) in archived.items()}
            cycle = read_cycle(root, f"ads-{product.lower()}-morning", planned, now=now, audit_only=True)
            if cycle["execution"] == "已结束":
                try:
                    checked, issues, verified = _failures(cycle, product, planned)
                    if set(cycle["countries"].values()) <= COUNTRY_OK | {"已跳过"}:
                        reviewed += 1
                    for key in verified:
                        if key in archived and checked >= archived[key][0]:
                            pending.pop(key, None)
                    for key, reason in issues.items():
                        if key not in archived or checked >= archived[key][0]:
                            label, advice = _explain(reason)
                            if cycle["countries"][key[0]] == "证据不足":
                                advice = "本轮结果待核实。" + advice
                            pending[key] = (label, advice, False)
                except INVALID:
                    partial = True
            for (country, role, stage, layer), (reason, advice, old) in sorted(pending.items()):
                partial |= old
                gaps.append(dict(planned=planned.isoformat(), product=product, country=country, role=role,
                                 date=dates.get(role, ""), stage=stage, layer=layer, reason=reason,
                                 advice=advice, archived=old))
    expected = HISTORY_DAYS * len(REPORTS)
    return {"from": first.isoformat(), "through": last.isoformat(), "available": bool(reviewed or gaps),
            "partial": partial or reviewed < expected, "reviewed": reviewed, "expected": expected, "gaps": gaps}
