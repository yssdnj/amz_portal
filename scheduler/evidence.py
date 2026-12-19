"""Read-only, allowlisted projection of paired Ads summaries and morning audits."""

from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo


BJ = timezone(timedelta(hours=8))
PROFILES = {"US": "411773750468707", "UK": "1933207301971003"}
ZONES = {"US": "America/Los_Angeles", "UK": "Europe/London"}
STAGES = {"reports": "日报", "history": "变更历史", "portfolio": "广告组合", "settings": "设置"}
REPORTS = {
    "SP": ("campaigns", "campaign_placements", "ad_groups", "advertised_products", "targeting", "search_terms"),
    "SB": ("campaigns", "ad_groups", "ads", "targeting", "search_terms", "purchased_products"),
}
LABELS = {
    "campaigns": "活动", "campaign_placements": "广告位", "ad_groups": "广告组", "advertised_products": "推广商品",
    "targeting": "投放", "search_terms": "搜索词", "ads": "广告", "purchased_products": "购买商品",
    "adGroups": "广告组", "placements": "广告位", "productAds": "商品广告", "campaignNegativeKeywords": "活动否定关键词",
    "adGroupNegativeKeywords": "广告组否定关键词", "audienceAdjustments": "受众调整", "budgetRules": "预算规则",
    "creativeProducts": "创意商品", "creativeAssets": "创意素材",
}
INVALID = (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)


def _require(condition):
    if not condition:
        raise ValueError("证据不匹配")


def _read(path):
    # Paths are generated here, never taken from a log or request. Reject file links too.
    _require(not path.is_symlink() and path.is_file())
    limit = 2 * 1024 * 1024
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit)
    return data.decode("utf-8-sig")


def _timestamp(value):
    stamp = datetime.fromisoformat(value)
    return stamp.astimezone(BJ) if stamp.tzinfo else stamp.replace(tzinfo=BJ)


def _dates(planned):
    return {f"D-{n}": (planned - timedelta(days=n)).isoformat() for n in (1, 8)}


def _scope(obj, **expected):
    _require(isinstance(obj, dict) and all(obj.get(k, v) == v for k, v in expected.items()))


def _reason(*values):
    text = " ".join(str(v)[:512] for v in values).lower()
    for flag, label in (("429", "Amazon 限流 429"), ("omitt", "源报表遗漏旧行"),
                        ("sqlite_busy", "本地数据库锁冲突"), ("database is locked", "本地数据库锁冲突"),
                        ("history_source_count", "来源数量不符"), ("source count mismatch", "来源数量不符"),
                        ("history_unresolved", "事件归属未确认"), ("orphaned", "报告创建结果不明"),
                        ("dns", "网络域名解析失败"), ("getaddrinfo", "网络域名解析失败"), ("name resolution", "网络域名解析失败"),
                        ("timeout", "请求超时"),
                        ("timed out", "请求超时"), ("count_mismatch", "行数不一致"), ("stale", "仅有旧记录"),
                        ("wrong_cycle", "本轮未刷新"), ("missing", "缺少本轮记录"), ("pending", "仍在等待"),
                        ("pagination", "分页未完成"), ("manifest", "清单与入库证据不符")):
        if flag in text:
            return label
    return "核验未通过"


def _layer(name, item, profile, day):
    actual = item.get("actual", item)
    _scope(actual, profileId=profile, startDate=day, endDate=day, reportDate=day)
    # Failed layers with no eligible report ID can explicitly record a null request.
    # Keep them visible as failures without discarding other stages in the same file.
    body = item.get("requestBody", {})
    if body is not None or item.get("complete") is not False:
        _scope(body, startDate=day, endDate=day)
    counts = [actual.get(k, actual.get(k + "RowCount", actual.get(k + "Rows"))) for k in ("source", "saved", "durable")]
    _require(all(n is None or type(n) is int and 0 <= n < 2**53 for n in counts))
    mismatch = len({n for n in counts if n is not None}) > 1
    ok = item.get("complete") is True and not mismatch
    reason = "" if ok else _reason(item.get("reason"), item.get("errors"), "count_mismatch" if mismatch else "")
    if not ok and "reportId" in item and not item["reportId"]:
        if item.get("status") == "ORPHANED" or reason == "报告创建结果不明":
            reason = "报告创建结果不明" if reason in ("核验未通过", "报告创建结果不明") else reason + "，创建结果不明"
        else:
            reason = "缺少报告 ID" if reason == "核验未通过" else reason + "，缺少报告 ID"
    return dict(label=LABELS[name], status="通过" if ok else "未通过", reason=reason,
                source=counts[0], saved=counts[1], durable=counts[2])


def _settings(validation, product):
    if product == "SP":
        entities = validation.get("actual", {})
    else:
        entities = dict(validation.get("entities", {}))
        if "targeting" in validation:
            entities["targeting"] = validation["targeting"]
    return {key: dict(source=value.get("fetched"), saved=value.get("saved"), durable=value.get("durable"),
                      complete=value.get("fetched") is not None and value.get("saved") is not None)
            for key, value in entities.items() if key in LABELS and isinstance(value, dict)}


def _stage(key, obj, product, country, day, audit):
    profile = PROFILES[country]
    _scope(obj, stage=key, profileId=profile, countryCode=country, syncDate=day, date=day)
    validation = obj if audit else obj.get("validation", {})
    levels = validation.get("layers" if audit else "levels", {})
    if key == "settings" and not audit:
        levels = _settings(validation, product)
    _require(isinstance(levels, dict))
    names = REPORTS[product] if key == "reports" else [k for k in LABELS if k in levels]
    layers = [_layer(k, levels[k], profile, day) for k in names if k in levels]
    passed = sum(layer["status"] == "通过" for layer in layers)
    ok = (validation.get("complete") is True and obj.get("complete", True) is True
          and obj.get("status", "COMPLETED") == "COMPLETED" and passed == len(names))
    status = "已补齐" if ok and audit and obj.get("provenance") == "recovery" else "通过" if ok else "未通过"
    reason = "" if ok else _reason(obj.get("reason"), obj.get("error"), validation.get("errors"))
    if not obj or key == "reports" and validation.get("complete") and len(layers) != len(names):
        status, reason = "证据不足", "缺少本轮记录"
    result = dict(label=STAGES[key], status=status, reason=reason, layers=layers,
                  passed=passed if names else None, total=len(names) or None)
    if audit and product == "SB" and key == "history":
        count = obj.get("unresolvedCount")
        if type(count) is int and 0 < count < 2**53:
            result["unresolved"] = count
    return result


def _day(role, day, record, product, country, *, audit=False):
    # D-8 manifests can include old D-1-only stages. Never count them as refreshed.
    required = list(STAGES) if role == "D-1" else ["reports", "history"]
    if not audit and "requestedStages" in record:
        _require(set(record["requestedStages"]) == set(required))
    raw = record.get("stages", {})
    if not audit:
        reports, portfolio = raw.get("reports", {}), raw.get("portfolio", {})
        rows = reports.get("reports", reports.get("data", {}).get("results", []))
        account = portfolio.get("accountId", portfolio.get("data", {}).get("accountId"))
        for row in rows:
            _scope(row, profileId=PROFILES[country], countryCode=country, reportDate=day, startDate=day, endDate=day)
            if "accountId" in row:
                account = account or row["accountId"]
                _require(account == row["accountId"])
    stages = [_stage(k, raw.get(k, {}), product, country, day, audit) for k in required]
    statuses = {s["status"] for s in stages}
    status = "完整" if audit else "待核验"
    if "证据不足" in statuses:
        status = "证据不足"
    elif "未通过" in statuses or record.get("complete" if audit else "requestedComplete") is False:
        status = "有缺口"
    elif "已补齐" in statuses:
        status = "已补齐"
    return dict(country=country, role=role, date=day, status=status, stages=stages)


def _overall(statuses):
    for state in ("有缺口", "证据不足", "待核验", "已补齐", "完整"):
        if state in statuses:
            return state
    return "证据不足"


def _summary(path, product, country, planned, *, recovery=False):
    doc = json.loads(_read(path))
    profile, dates = PROFILES[country], _dates(planned)
    _require((doc["product"], doc["profileId"], doc["countryCode"], doc["anchor"]) ==
             (product, profile, country, planned.isoformat()) and doc.get("dryRun", False) is False)
    _scope(doc, syncDate=dates["D-1"], refreshDate=dates["D-8"])
    if recovery:
        _require(doc["amazonReportCreationAllowed"] is False and (product == "SP" or doc["recovery"] is True))
    else:
        _require(not doc.get("recovery") and "amazonReportCreationAllowed" not in doc)
    runs = {}
    for run in doc["runs"]:
        role, result = run["role"], run["result"]
        _require(role not in runs and run["date"] == dates[role])
        _scope(result, profileId=profile, countryCode=country, syncDate=dates[role])
        runs[role] = result
    _require(runs and (recovery or runs.keys() == dates.keys()))
    return runs


def _attempt(path, stamp, product, country, planned, now):
    tag = "Windows SB scheduled task" if product == "SB" else "Windows scheduled task"
    dates = _dates(planned)
    expected = {"Country code": country, "Profile ID": PROFILES[country], "Report date": dates["D-1"],
                "D-8 refresh date (Reports + History only)": dates["D-8"]}
    if product == "SP":
        expected["Reports only"] = "False"
    header = {}
    for line in _read(path).splitlines():
        if len(line) <= 150:
            name, _, value = line.strip().partition(": ")
            if name in expected or name in ("Report timezone", tag + " started", tag + " finished"):
                _require(name not in header)
                header[name] = value
    _require(all(header[k] == v for k, v in expected.items()))
    if "Report timezone" in header:
        _require(header["Report timezone"] == ("Pacific Standard Time" if country == "US" else "GMT Standard Time"))
    started = _timestamp(header[tag + " started"])
    if started > now:
        return None
    _require(abs(started - stamp) <= timedelta(minutes=5) and started.astimezone(ZoneInfo(ZONES[country])).date() == planned)
    finished = code = None
    if tag + " finished" in header:
        end, _, rc = header[tag + " finished"].partition(" exit=")
        finished, code = _timestamp(end), int(rc)
        _require(started <= finished <= now + timedelta(minutes=1) and -2**31 <= code < 2**32)
    return dict(started=started.isoformat(), finished=finished.isoformat() if finished else None, code=code)


def night_prefix(product, country) -> str:
    if product == "SB":
        return f"sb_daily_sync_{country}_{PROFILES[country]}"
    return "daily_sync" if country == "US" else "daily_sync_uk"


def _night(logs, product, country, planned, cycle, now):
    prefix = night_prefix(product, country)
    due = datetime.combine(planned, time((21 if country == "US" else 15) + (product == "SB")), BJ)
    stamps = set()
    for day in (planned, planned + timedelta(days=1)):
        for path in logs.glob(f"{prefix}_{day:%Y%m%d}_*"):
            match = re.fullmatch(rf"{prefix}_(\d{{8}}_\d{{6}})\.(?:log|summary\.json)", path.name)
            if match:
                stamp = datetime.strptime(match[1], "%Y%m%d_%H%M%S").replace(tzinfo=BJ)
                if stamp <= now and due <= stamp < due + timedelta(days=1):
                    stamps.add(stamp)
                    _require(len(stamps) <= 12)
    for stamp in sorted(stamps):
        base = logs / f"{prefix}_{stamp:%Y%m%d_%H%M%S}"
        attempt = None
        try:
            attempt = _attempt(base.with_suffix(".log"), stamp, product, country, planned, now)
            if attempt is None:
                continue
            cycle.update(days=[], execution="待核实", data="证据不足")
            cycle["attempts"].append(attempt)
            if attempt["finished"]:
                cycle["execution"] = "已结束"
            else:
                cycle["issues"].append("外层结束时间未知")
            path = base.with_suffix(".summary.json")
            if not path.exists():
                cycle["issues"].append("尚未见本次汇总")
                continue
            runs = _summary(path, product, country, planned)
            days = [_day(role, day, runs[role], product, country) for role, day in _dates(planned).items()]
            cycle.update(days=days, data=_overall({d["status"] for d in days}))
        except INVALID:
            cycle.update(days=[], data="证据不足")
            if attempt is None:
                cycle["execution"] = "待核实"
            cycle["issues"].append(f"{stamp:%m-%d %H:%M} 日志或汇总缺失、损坏，或账户、日期不符")


def _audit(obj, product, country, planned):
    records, dates = obj["days"], _dates(planned)
    _require(records.keys() == dates.keys() and type(obj["complete"]) is bool)
    days = []
    for role, day in dates.items():
        record = records[role]
        _require(record["date"] == day and type(record["complete"]) is bool)
        _scope(record, role=role, countryCode=country, profileId=PROFILES[country])
        days.append(_day(role, day, record, product, country, audit=True))
    return days


def _recovery(logs, product, country, planned, cycle):
    """Partial repair summaries are never substituted for a paired nightly result or audit."""
    path = logs / f"{product.lower()}_morning_recovery_{country}_{PROFILES[country]}_{planned:%Y%m%d}.summary.json"
    if not path.exists():
        return
    try:
        runs = _summary(path, product, country, planned, recovery=True)
        details = []
        for role, result in runs.items():
            _require(set(result["requestedStages"]) == result["stages"].keys() and result["stages"])
            for name, item in result["stages"].items():
                _require(role == "D-1" or name in ("reports", "history"))
                stage = _stage(name, item, product, country, _dates(planned)[role], False)
                details.append(f"{country} {role} {stage['label']} 补拉记录 · {stage['status']}")
        cycle["recovery"].extend(details)
        cycle["execution"] = "待核实"
    except INVALID:
        cycle["issues"].append(f"{country} 补拉记录损坏或范围不符")


def _delivery(doc, cycle, checked, now):
    if not doc.get("deliveredAt"):
        cycle["delivery"] = "发送失败" if doc.get("deliveryError") else "待发送"
        return
    try:
        # Legacy SP outboxes have deliveredAt but neither product nor receiptHash.
        sent = _timestamp(doc["deliveredAt"])
        _require(checked <= sent <= now + timedelta(minutes=1) and not doc.get("deliveryError"))
        if "receiptHash" in doc:
            _require(re.fullmatch("[0-9a-f]{64}", doc["receiptHash"]))
        cycle.update(delivery="已送达", delivered_at=sent.isoformat())
    except INVALID:
        cycle["delivery"] = "未知"
        cycle["issues"].append("投递回执或时间不符")


def _country(info, product, country, planned, cycle):
    if info["state"] == "PAUSED":
        return "已跳过"
    if info["state"] in ("UNVERIFIED", "UNAVAILABLE"):
        return "待核实"
    if info["state"] not in ("READY", "NO_SUMMARY"):
        return {"NO_RUN": "未触发", "RUNNING": "运行中", "RETRY_WAIT": "等待重试"}.get(info["state"], "证据不足")
    audit = info["audit"]
    days = _audit(audit, product, country, planned)
    cycle["days"].extend(days)
    status = _overall({day["status"] for day in days})
    if not audit["complete"]:
        status = "有缺口" if status != "证据不足" else status
    if info.get("error"):
        status = "证据不足"
    before = _audit(info["initialAudit"], product, country, planned) if info.get("initialAudit") else []
    for field, label in (("attempted", "尝试补拉"), ("priorRecovery", "此前补拉")):
        for item in info.get(field, [])[:12]:
            if isinstance(item, str) and re.fullmatch(r"D-[18]/(reports|history|portfolio|settings)", item):
                role, name = item.split("/")
                if role == "D-1" or name in ("reports", "history"):
                    cycle["recovery"].append(f"{country} {role} {STAGES[name]} · {label}")
    for error in info.get("recoveryErrors", [])[:6]:
        cycle["issues"].append(f"{country} 补拉异常，" + _reason(error))
    if before:
        cycle["before"].extend(before)
        cycle["before_labels"][country] = "补拉前核验"
        if (status == "完整" and any(item.startswith(country + " ") for item in cycle["recovery"])
                and any(d["status"] == "有缺口" for d in before)):
            status = "已补齐"
    return status


def _validate_clearance(info, product):
    """Don't use a contradictory success to clear an archived failure."""
    def consistent(item):
        fields = ("source", "saved", "durable")
        if any(key in item for key in fields):
            counts = [item.get(key) for key in fields]
            _require(all(type(n) is int and 0 <= n < 2**53 for n in counts) and len(set(counts)) == 1)
        _require(not item.get("reason") and item.get("status", "COMPLETED") == "COMPLETED")

    for day in info.get("audit", {}).get("days", {}).values():
        for key, stage in day["stages"].items():
            if stage.get("complete") is True:
                consistent(stage)
                if product == "SB" and key == "history":
                    count = stage.get("unresolvedCount", 0)
                    _require(type(count) is int and 0 <= count < 2**53)
                    _require(not count or stage.get("source", 0) > 0)
            for layer in stage.get("layers", {}).values():
                if layer.get("complete") is True:
                    consistent(layer)
                    if key == "reports":
                        _require(isinstance(layer.get("reportId"), str) and layer["reportId"].strip()
                                 and layer.get("importStatus", "IMPORTED") == "IMPORTED")


def _morning(logs, product, planned, cycle, now, *, audit_only=False):
    due = datetime.combine(planned + timedelta(days=1), time(7), BJ)
    if now < due:
        return
    if not audit_only:
        for country in PROFILES:
            _recovery(logs, product, country, planned, cycle)
    path = logs / f"{product.lower()}_morning_check_{planned:%Y%m%d}.json"
    if not path.exists():
        return
    cycle["delivery"] = "未知"
    doc = json.loads(_read(path))
    _require(doc["planned"] == planned.isoformat() and doc.get("product", "SP") == product)
    started = _timestamp(doc["startedAt"])
    if started > now:
        cycle["delivery"] = "未生成"
        return
    checked = _timestamp(doc["checkedAt"])
    _require(due <= started < due + timedelta(days=1) and started <= checked <= now + timedelta(minutes=1))
    for country, info in doc["countries"].items():
        # Older SB digests can include only an error for one country, with no audit to trust.
        if (product == "SB" and country in PROFILES and info.keys() == {"state", "error", "errorType"}
                and info["state"] in ("UNVERIFIED", "UNAVAILABLE") and isinstance(info["error"], str)
                and isinstance(info["errorType"], str)):
            continue
        _require((info["country"], info["profile"], info["anchor"]) == (country, PROFILES[country], planned.isoformat()))
        _scope(info.get("task", {}), profile=PROFILES[country])
    cycle["execution"] = "已结束"
    cycle["attempts"].append(dict(started=started.isoformat(), finished=checked.isoformat(), code=None))
    _delivery(doc, cycle, checked, now)
    for country in PROFILES:
        try:
            state = _country(doc["countries"][country], product, country, planned, cycle)
            if audit_only:
                _require(not doc.get("error"))
                _validate_clearance(doc["countries"][country], product)
        except INVALID:
            state = "证据不足"
        cycle["countries"][country] = state
        if state not in ("完整", "有缺口", "已补齐", "已跳过"):
            cycle["issues"].append(f"{country} {state}")
    states = set(cycle["countries"].values()) - {"已跳过"}
    if doc.get("error") or states - {"完整", "有缺口", "已补齐"}:
        states.add("证据不足")
    cycle["data"] = _overall(states)
    if audit_only:
        return
    # Older digests may not include an initial audit. Look up only that site's original run.
    for country in PROFILES:
        if any(day["country"] == country for day in cycle["before"]):
            continue
        if not (any(item.startswith(country + " ") for item in cycle["recovery"]) or any(
                s["status"] == "已补齐" for d in cycle["days"] if d["country"] == country for s in d["stages"])):
            continue
        original = read_cycle(logs.parent, f"ads-{product.lower()}-{country.lower()}", planned, now=now)
        if original["days"]:
            cycle["before"].extend(original["days"])
            cycle["before_labels"][country] = "夜间原始结果"
    labels = set(cycle["before_labels"].values())
    if labels:
        cycle["before_label"] = "补拉前核验与原始结果" if len(labels) > 1 else labels.pop()


def read_cycle(root: Path, key: str, planned: date, *, now: datetime | None = None, audit_only=False) -> dict:
    """Read a single Beijing plan day. Windows and process state are joined by overview."""
    match = re.fullmatch(r"ads-(sp|sb)-(us|uk|morning)", key)
    _require(match)
    product, country = match[1].upper(), match[2].upper()
    morning = country == "MORNING"
    now = now or datetime.now(BJ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=BJ)
    cycle = dict(id=f"{key}.{planned.isoformat()}", planned=planned.isoformat(), execution="未触发",
                 data="证据不足", delivery="未生成" if morning else "—", delivered_at=None,
                 issues=[], attempts=[], days=[], recovery=[], countries={}, before=[], before_label=None, before_labels={})
    try:
        logs = root.resolve() / "logs"
        _require(logs.resolve() == logs)
        if morning:
            _morning(logs, product, planned, cycle, now, audit_only=audit_only)
        else:
            _night(logs, product, country, planned, cycle, now)
    except INVALID:
        cycle.update(execution="待核实", data="证据不足")
        cycle["issues"].append("本轮文件不可用或范围不符")
    return cycle
