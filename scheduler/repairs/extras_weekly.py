"""Only publish one fully covered, missing Amazon week under the dashboard locks."""
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

from ads_funnel.api import db
from ads_funnel.api.report_sources import scheduled_runner, scheduled_store, service
from ads_funnel.api.report_sources.base import SourceCoverage, SourceIncompleteError
from ads_funnel.api.report_sources.scheduled_policy import due_occurrences

from .extras import Check, fingerprint, require

SOURCE = "amazon_ads_api"
DISCLOSURE = (
    "只读广告库内本周的 SP、SB 活动和广告组合数据，按广告漏斗项目周历在本地生成 Amazon API 周报。",
    "确认后仅写入广告漏斗 reports 表内缺失的所选站点周报。不拉取远端广告数据，不覆盖已生成周报，不修改领星记录。",
)


def _store(scope):
    require(Path(db.__file__).resolve().parents[2] == scope.root and db.REPORT_SOURCE_AMAZON == SOURCE)
    return scheduled_store.ScheduledStore(country=scope.country)


def _lookup(country, week):
    # The dashboard accepts both 26W1 and 26W01. Never treat an old alias as absent.
    with db.get_engine().connect() as conn:
        rows = conn.execute(text(
            "SELECT id, week_key, week_start, week_end FROM reports "
            "WHERE data_source=:source AND UPPER(TRIM(country))=:country "
            "AND UPPER(TRIM(week_key)) IN (:canonical,:short)"
        ), dict(source=SOURCE, country=country, canonical=week, short=db._report_week_aliases(week)[-1])).mappings().all()
    require(len(rows) <= 1)
    return rows[0] if rows else None


def _prepare(country, monday, sunday):
    # Capture exactly the rows to be published. US needs the same per-type, seven-day
    # check as UK, because the dashboard also supports partial weeks for other uses.
    with service.get_source(SOURCE).refresh_snapshot() as reader:
        frames = reader.load_frames(country, monday, sunday)
        campaigns, ports = frames.campaigns, frames.portfolios
        if (not campaigns["国家"].eq(country).all() or not ports["国家"].eq(country).all()
                or not campaigns["类型"].isin(("SP", "SB2")).all()):
            raise SourceIncompleteError("country")
        days = {monday + timedelta(days=n) for n in range(7)}
        for kind in ("SP", "SB2"):
            selected = campaigns.loc[campaigns["类型"] == kind, "日期"]
            if {value.date() for value in selected} != days:
                raise SourceIncompleteError("coverage")

    class Captured:
        def coverage(self, site):
            require(site == country)
            return SourceCoverage(monday, sunday, None)

        def load_frames(self, site, start, end):
            require((site, start, end) == (country, monday, sunday))
            return frames

    prepared = service.prepare_source_weeks(SOURCE, country, monday, sunday, adapter=Captured())
    entry, = prepared.weeks
    require((prepared.country, prepared.data_source, entry.week_start, entry.week_end)
            == (country, SOURCE, monday, sunday))
    return entry


def _check(scope, store):
    status = store.list_status()
    schedule = status["schedule"]
    require(schedule["enabled"])
    scheduled_runner.verify_target_identity(schedule)
    country, monday = scope.country, date.fromisoformat(scope.date)
    week = db.normalize_report_week_key(db._week_key_for_date(monday))
    if _lookup(country, week):
        return Check("skip", f"{week} 已存在 Amazon API 周报，保留原报告。"), None
    # A delayed wake-up may not have enqueued Friday's occurrence yet.
    due = due_occurrences(datetime.fromisoformat(schedule["activated_at_utc"]), scope.now, country=country)
    registered = [row for row in status["occurrences"] if row["week_key"] == week]
    if ((not registered and any(event.week_key == week for event in due)) or
            any(row["status"] in {"pending", "running", "retry_wait"} for row in registered)):
        return Check("blocked", f"{week} 的自动周报已到期、执行中或待重试，请等待本轮结束。"), None
    service.ensure_source_enabled(SOURCE, country)
    try:
        entry = _prepare(country, monday, monday + timedelta(days=6))
    except SourceIncompleteError:
        return Check("blocked", f"{week} 的 SP、SB 站点或整周数据未通过核验，请先检查广告日报。"), None
    require(week == entry.week_key and entry.campaign_rows > 0)
    digest = fingerprint(scope.key, week, schedule["target_identity"], entry.payload)
    return Check("ready", f"{week} 缺失。SP 和 SB 均覆盖 7 天，共 {entry.campaign_rows} 条活动记录。",
                 digest, DISCLOSURE), entry


def inspect(scope):
    return _check(scope, _store(scope))[0]


def run(scope, digest):
    store = _store(scope)
    try:
        with store.runner_lock(), db.report_refresh_lock(SOURCE, scope.country):
            check, entry = _check(scope, store)
            if check.state == "skip":
                return dict(state="skipped", note=check.note)
            if check.state != "ready" or check.digest != digest:
                return dict(state="needs_review", note="源数据或周报范围已变化，请重新预览。")
            week = entry.week_key
            if _lookup(scope.country, week):
                return dict(state="skipped", note=f"{week} 在核验期间已生成，保留原报告。")
            identity = db.upsert_week_report(
                SOURCE, scope.country, week, entry.payload,
                refresh_cooldown_seconds=db.REPORT_REFRESH_COOLDOWN_SECONDS,
            )
            saved = _lookup(scope.country, week)
            require(identity and saved and saved["id"] == identity and saved["week_key"] == week
                    and str(saved["week_start"]) == str(entry.week_start)
                    and str(saved["week_end"]) == str(entry.week_end)
                    and scheduled_runner.read_recent_report(scope.country, week) == {"report_id": identity})
    except (scheduled_store.LocalRunnerBusy, db.ReportRefreshBusyError):
        return dict(state="failed", note="周报正在刷新，未重复生成。")
    return dict(state="succeeded", note=f"已核对 {week} 的站点、来源、起止日期和新增周报记录。")
