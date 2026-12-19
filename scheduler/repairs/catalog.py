"""Fixed identities shared by the HTTP layer and isolated project interpreters."""
from dataclasses import dataclass
from datetime import date, timedelta, timezone
from zoneinfo import ZoneInfo


class Problem(ValueError):
    """Only fixed, presentable messages can cross the HTTP boundary."""

    def __init__(self, message, status=409):
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class Capability:
    project: str
    registration: str
    country: str
    kind: str
    limit: int
    zone: str
    labels: dict
    description: str


ADS = "amazon_official_ads"
SELLING = "amazon_official_sp"
ZONES = {"US": "America/Los_Angeles", "UK": "Europe/London"}
CATALOG = {
    "sp-api-promotions": Capability(
        SELLING, r"\AmazonPromotionDailySync", "US", "today", 1, "Asia/Shanghai",
        {"promotions": "优惠券与促销"}, "北京时间 17:00 后补今天的快照。优惠券与促销一起处理，无法还原历史快照。"),
    "sp-api-influencer-amazon": Capability(
        SELLING, r"\AmazonInfluencerOrderDailySync", "US", "none", 0, "Asia/Shanghai",
        {"order_time": "订单时间", "logistics": "物流信息"},
        "仅补 Amazon 达人订单空字段。保留已有值，不调用 TikTok 订单同步。"),
    "tiktok-market": Capability(
        "tiktok", r"\TikTok market collect", "US", "days", 14, "UTC",
        {"products": "商品榜", "videos": "视频榜", "lives": "直播榜", "creators": "达人榜"},
        "按 UTC 日期补授权美国店铺的全类目 1D 榜单。可单独补缺失榜单，不倒填当日线索。"),
    "selection-weekly": Capability(
        "selection", r"\SelectionPlatformWeeklyInspiration", "US", "current_week", 0, "Asia/Shanghai",
        {"missing_nodes": "本周缺失节点"}, "每个缺失节点按 10 积分预检。仅补本周，不重新发布周刊。请设置本次积分上限。"),
}
for country, zone in ZONES.items():
    CATALOG[f"weekly-{country.lower()}"] = Capability(
        "ads", rf"\AdsDashboard\AmazonReportWeekly-{country}", country, "weeks", 8, zone,
        {"weekly": "Amazon API 周报"}, "选择已结束周的周一。按项目周历检查整周，不更改领星报告。")
    for product in ("Sp", "Sb"):
        CATALOG[f"ads-{product.lower()}-{country.lower()}"] = Capability(
            ADS, rf"\AmazonAdsApiDaily{product}Sync{'UK' if country == 'UK' else ''}",
            country, "days", 31, zone, {"reports": "广告日报 · 六层", "history": "变更历史"},
            "按站点业务日选择。日报统一核验六层，只恢复缺项。变更历史可单选，不回填广告组合或设置。")


def describe(key, now):
    spec = CATALOG.get(key) if isinstance(key, str) else None
    if not spec:
        return None
    # The selection project's Python 3.12 install has no IANA timezone package.
    zone = timezone(timedelta(hours=8)) if spec.zone == "Asia/Shanghai" else ZoneInfo(spec.zone)
    today = now.astimezone(zone).date()
    latest = {
        "days": today - timedelta(days=1), "weeks": today - timedelta(days=today.weekday() + 7),
        "today": today, "current_week": today - timedelta(days=today.weekday()),
    }.get(spec.kind)
    return dict(key=key, country=spec.country, kind=spec.kind, max_count=spec.limit,
                latest=latest.isoformat() if latest else "", budget=key == "selection-weekly",
                timezone=spec.zone, description=spec.description,
                contents=[dict(id=k, label=v) for k, v in spec.labels.items()])


def validate(selection, now):
    error = Problem("请选择登记的任务、对应站点、允许的日期和内容。", 422)
    if type(selection) is not dict or set(selection) != {"key", "country", "dates", "contents", "budget"}:
        raise error
    key, dates, parts, budget = (selection[k] for k in ("key", "dates", "contents", "budget"))
    info = describe(key, now)
    if not info or selection["country"] != info["country"] or type(budget) is not int:
        raise error
    if not (1 <= budget <= 5000 if info["budget"] else budget == 0):
        raise Problem("仅选品任务接受积分上限，请填写 1 至 5000 的整数。", 422)
    for values in (dates, parts):
        if (type(values) is not list or any(type(v) is not str for v in values)
                or len(set(values)) != len(values)):
            raise error
    if not parts or not set(parts) <= set(CATALOG[key].labels):
        raise error
    limit = info["max_count"]
    if bool(dates) != bool(limit) or len(dates) > limit:
        raise error
    try:
        days = sorted(date.fromisoformat(d) for d in dates)
    except (ValueError, OverflowError):
        raise error from None
    if days and (days[-1].isoformat() > info["latest"] or [d.isoformat() for d in days] != sorted(dates)):
        raise error
    if info["kind"] == "today" and dates != [info["latest"]]:
        raise Problem("促销只能同步北京今天的快照，请刷新后重新预览。", 422)
    if info["kind"] == "weeks" and any(d.weekday() for d in days):
        raise Problem("请选择已结束周的周一。", 422)
    if info["kind"] == "days" and (days[-1] - days[0]).days >= limit:
        raise Problem(f"日期跨度最多 {limit} 天。", 422)
    return dict(selection, dates=sorted(dates), contents=sorted(parts))


EXPECTED = {
    "weekly-us": ["每周五 03:00", "开机时", "每 5 分钟"],
    "weekly-uk": ["每周五 03:00", "每 5 分钟"],
    "sp-api-promotions": ["每日 16:30"], "sp-api-influencer-amazon": ["每日 08:00"],
    "selection-weekly": ["每周一 06:00"], "tiktok-market": ["每日 02:00"],
}


def registered(key, snapshot):
    """Common page and execution identity. Never infer write access from a path alone."""
    from ..overview import BY_KEY, _binding, _stamp

    spec = CATALOG.get(key)
    if not spec or snapshot.get("available") is not True or snapshot.get("partial"):
        return False
    pairs = [(group["id"], r) for group in snapshot["groups"] for r in group["tasks"]]
    name = spec.registration.split("\\")[-1]
    matches = [(g, r) for g, r in pairs if r["id"].casefold() == spec.registration.casefold()
               or r["name"].casefold() == name.casefold()]
    if len(matches) != 1:
        return False
    group, row = matches[0]
    if (group != spec.project or row["id"] != spec.registration or row["name"] != name
            or row["project_ids"] != [spec.project] or row.get("enabled") is not True
            or row.get("state") not in ("Ready", "Running", "Queued")
            or not row.get("info_available") or not _stamp(row.get("next_run"))
            or row.get("country") not in (None, spec.country)):
        return False
    if spec.project == ADS:
        return (row.get("product") in (None, BY_KEY[key].product)
                and _binding(BY_KEY[key], [r for _, r in pairs], True)[0] == "正常")
    return (row.get("product") is None and row.get("repair_key") == key
            and sorted(row["schedule"]) == sorted(EXPECTED[key]))


def selection_protected(now):
    return (now.weekday() == 6 and now.hour >= 23) or (now.weekday() == 0 and now.hour < 7)


def eligibility(key, snapshot, now, *, busy):
    """Require the real registration, an idle project and room before its next schedule."""
    from ..overview import BY_KEY, _stamp

    checked = _stamp(snapshot.get("collected_at"))
    if not checked or abs(now - checked) > timedelta(minutes=2):
        return "Windows 计划信息不完整或已过期，稍后刷新再试。"
    if not registered(key, snapshot):
        return "任务暂停、登记有冲突或计划定义已变化，请先核对。"
    spec = CATALOG[key]
    if key == "sp-api-promotions" and now.hour < 17:
        return "今日 16:30 的定时快照尚未过保护期，请在北京时间 17:00 后核对缺口。"
    if key == "selection-weekly" and selection_protected(now):
        return "周日 23:00 至周一 07:00 为换周和周刊定时任务保留，暂不补拉。"
    if busy is not False:
        return "项目仍有业务进程，稍后重试。" if busy else "无法核实业务进程，请稍后重试。"
    for row in (r for group in snapshot["groups"] for r in group["tasks"]):
        if spec.project not in row["project_ids"] or row["id"] == r"\AmazonAdsApi-Web":
            continue
        if row.get("running") or row.get("state") not in ("Ready", "Disabled"):
            return "项目任务运行中、排队中或状态不明，稍后重试。"
        if not row.get("enabled"):
            continue
        due = _stamp(row.get("next_run"))
        if (spec.project == "ads" and row.get("repair_key") in ("weekly-us", "weekly-uk")
                and registered(row["repair_key"], snapshot)):
            # Five-minute wakeups check due work. The business run is Friday 03:00 Beijing time.
            due = now.replace(hour=3, minute=0, second=0, microsecond=0) + timedelta(days=(4 - now.weekday()) % 7)
            # Allow 5 + 15 + 30 min retries, wakeup alignment and execution overhead.
            if due < now - timedelta(minutes=90):
                due += timedelta(days=7)
        # The same product shares a lock across sites. Six sequential layers may each wait 15 min.
        shared = spec.project == ADS and (row.get("ads_key") or "").startswith("ads-" + BY_KEY[key].product.lower() + "-")
        if not due or due <= now + timedelta(minutes=105 if shared else 30):
            return "临近项目定时执行或下次执行时间不明，请稍后重试。"
    return ""
