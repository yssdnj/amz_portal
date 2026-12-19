"""Read-only evidence for today's paired SP-API performance snapshot."""

from dataclasses import dataclass, field
from datetime import UTC, timedelta
import re

from sqlalchemy import func, or_, select

from backend.biz.promotions.report_contracts import (
    COUPON_REPORT_TYPE, PROMOTION_REPORT_TYPE, build_report_specs,
)
from backend.infrastructure.database.models import (
    DataSyncAttempt, DataSyncRun as Run, PromotionActivity as Activity,
    PromotionAsinDailySnapshot as Asin, PromotionDailySnapshot as Snapshot,
    PromotionReportJob as Job, PromotionReportJobAttempt as Creation,
)
from backend.infrastructure.database.promotion_repository import PromotionRepository
from backend.infrastructure.database.report_job_repository import _payload_hash

from .selling import ACCOUNT, BEIJING, DISCLOSURE, MARKET, digest, item, result


_LABELS = {COUPON_REPORT_TYPE: "Coupon", PROMOTION_REPORT_TYPE: "Promotion"}
_CONFLICT = "今日批次、报告身份或快照行数不一致，请先核实原项目。"
_BUSY = "今日促销同步正在执行或存在未释放的报告租约。"
_UNKNOWN = "创建结果不明或报告 ID 无法核实，禁止重复创建。"
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}")


class Blocked(Exception):
    """Only fixed messages can reach the preview."""


def _require(condition, message=_CONFLICT):
    if not condition:
        raise Blocked(message)


@dataclass
class Scope:
    day: str
    run: object = None
    jobs: dict = field(default_factory=dict)
    attempts: dict = field(default_factory=dict)

    @property
    def imported(self):
        return {key for key, job in self.jobs.items() if job.import_status == "IMPORTED"}

    @property
    def binding(self):
        # Never return report IDs or account data to the caller.
        run = self.run
        fields = [self.day, MARKET, ACCOUNT]
        if run:
            fields.extend([run.id, run.status, run.attempt_count, run.selection_start_utc.isoformat(),
                           run.selection_end_utc.isoformat()])
        for key, job in sorted(self.jobs.items()):
            attempt = self.attempts[key]
            fields.extend([key, job.id, job.version, job.import_status, job.saved_activity_count,
                           job.saved_asin_count, attempt.id, attempt.processing_status,
                           attempt.report_id, attempt.report_document_id])
        return {"promotions": digest(fields)}

    def action(self, key):
        if key in self.imported:
            return "已导入，跳过"
        if key in self.jobs:
            return "复用原报告"
        return "新建一次"


def _snapshots(session, day, scope):
    # Count both levels and reject orphan rows, including snapshots attributed to the wrong job.
    where = Snapshot.snapshot_date == day
    if scope.run:
        where = or_(where, Snapshot.sync_run_id == scope.run.id,
                    Snapshot.report_job_id.in_([job.id for job in scope.jobs.values()]))
    columns = (Snapshot.report_job_id, Snapshot.sync_run_id, Snapshot.snapshot_date,
               Activity.source_type, Activity.seller_account_key, Activity.marketplace_id)
    query = (select(*columns, func.count(func.distinct(Snapshot.id)), func.count(Asin.id))
             .select_from(Snapshot).outerjoin(Activity, Activity.id == Snapshot.activity_id)
             .outerjoin(Asin, Asin.activity_snapshot_id == Snapshot.id).where(where).group_by(*columns))
    totals = {}
    for job_id, run_id, stamp, source, seller, market, count, asins in session.execute(query):
        match = next((key for key, job in scope.jobs.items() if job.id == job_id), None)
        _require(match in scope.imported and run_id == scope.run.id and stamp == day
                 and (source, seller, market) == (_LABELS[match].upper(), ACCOUNT, MARKET))
        totals[match] = (count, asins)
    for key in _LABELS if scope.run else ():
        prefix = _LABELS[key].lower()
        counters = tuple(getattr(scope.run, f"{prefix}_{name}_count") for name in ("returned", "saved", "asin"))
        if key not in scope.imported:
            _require(counters == (0, 0, 0))
            continue
        job = scope.jobs[key]
        _require(job.source_row_count == job.saved_activity_count and
                 counters == (job.source_row_count, job.saved_activity_count, job.saved_asin_count) and
                 totals.get(key, (0, 0)) == (job.saved_activity_count, job.saved_asin_count))


def _jobs(session, day, scope):
    run = scope.run
    where = (Job.snapshot_date == day) & (Job.marketplace_id == MARKET)
    if run:
        where = or_(where, Job.sync_run_id == run.id)
    query = select(Job.id, Job.sync_run_id, Job.snapshot_date, Job.report_type, Job.seller_account_key,
        Job.marketplace_id, Job.selection_start_utc, Job.selection_end_utc, Job.request_payload_hash,
        Job.processing_status, Job.import_status, Job.lease_owner, Job.version, Job.source_row_count,
        Job.saved_activity_count, Job.saved_asin_count, Job.imported_at_utc).where(where)
    specs = {s.report_type: s for s in build_report_specs(run.selection_end_utc)} if run else {}
    for job in session.execute(query):
        key = job.report_type
        _require(run and key in specs and key not in scope.jobs and job.sync_run_id == run.id
                 and (job.snapshot_date, job.seller_account_key, job.marketplace_id) == (day, ACCOUNT, MARKET)
                 and (job.selection_start_utc, job.selection_end_utc) ==
                     (run.selection_start_utc, run.selection_end_utc)
                 and job.request_payload_hash == _payload_hash(specs[key]))
        _require(job.lease_owner is None, _BUSY)
        attempt = session.execute(select(Creation.id, Creation.report_id, Creation.report_document_id,
            Creation.processing_status, Creation.seller_account_key).where(Creation.report_job_id == job.id)
            .order_by(Creation.creation_attempt_number.desc()).limit(1)).first()
        _require(attempt and attempt.seller_account_key == ACCOUNT and _ID.fullmatch(attempt.report_id or "")
                 and job.processing_status == attempt.processing_status
                 and attempt.processing_status in {"DONE", "IN_QUEUE", "IN_PROGRESS"}, _UNKNOWN)
        if attempt.processing_status == "DONE":
            _require(_ID.fullmatch(attempt.report_document_id or ""), _UNKNOWN)
        else:
            _require(not attempt.report_document_id, _UNKNOWN)
        _require(all(other.report_id != attempt.report_id and
                     (not attempt.report_document_id or other.report_document_id != attempt.report_document_id)
                     for other in scope.attempts.values()), _UNKNOWN)
        if job.import_status == "IMPORTED":
            _require(job.processing_status == "DONE" and job.imported_at_utc is not None)
        else:
            _require(job.import_status == "PENDING" and job.imported_at_utc is None
                     and job.source_row_count is None and job.saved_activity_count is None
                     and job.saved_asin_count is None)
        scope.jobs[key] = job
        scope.attempts[key] = attempt


def _read(project, *, just_created=None):
    day = project.now.date()
    with project.sessions() as session:
        run = session.execute(select(Run.id, Run.feature_code, Run.snapshot_date, Run.marketplace_id,
            Run.provider, Run.selection_start_utc, Run.selection_end_utc, Run.status, Run.attempt_count,
            Run.coupon_returned_count, Run.coupon_saved_count, Run.coupon_asin_count,
            Run.promotion_returned_count, Run.promotion_saved_count, Run.promotion_asin_count)
            .where(Run.feature_code == "promotions", Run.marketplace_id == MARKET,
                   Run.snapshot_date == day)).one_or_none()
        scope = Scope(day.isoformat(), run)
        _jobs(session, day, scope)
        _snapshots(session, day, scope)
        if not run:
            _require(just_created is None)
            return scope
        end = run.selection_end_utc
        _require((run.feature_code, run.marketplace_id, run.provider) == ("promotions", MARKET, "local")
                 and end.astimezone(BEIJING).date() == day and end <= project.now
                 and run.selection_start_utc == build_report_specs(end)[0].selection_start_utc)
        attempts = session.execute(select(DataSyncAttempt.attempt_number, DataSyncAttempt.status,
            DataSyncAttempt.finished_at_utc, DataSyncAttempt.coupon_status, DataSyncAttempt.promotion_status)
            .where(DataSyncAttempt.sync_run_id == run.id).order_by(DataSyncAttempt.attempt_number)).all()
        if just_created is not None:
            _require(run.id == just_created and end == project.now and run.status == "RUNNING"
                     and not scope.jobs and not attempts and run.attempt_count == 0)
            return scope
        _require(run.status != "RUNNING", _BUSY)
        _require(1 <= run.attempt_count <= 3 and
                 [a.attempt_number for a in attempts] == list(range(1, run.attempt_count + 1)))
        last = attempts[-1]
        expected = ("FAILED", "PARTIAL", "COMPLETED")[len(scope.imported)]
        _require(last.finished_at_utc and last.status == run.status == expected)
        for key, label in _LABELS.items():
            _require(getattr(last, label.lower() + "_status") ==
                     ("COMPLETED" if key in scope.imported else "FAILED"))
        if expected != "COMPLETED":
            _require(run.attempt_count < 3, "今日原生同步的三次尝试额度已用完，禁止绕过限制。")
            _require(project.now - last.finished_at_utc >= timedelta(minutes=5), "请等待原项目五分钟重试间隔结束后再预览。")
            if len(scope.jobs) < 2:
                _require(project.now - end < timedelta(minutes=30), "已固化的报告窗口超出可新建范围。")
        return scope


def _disclosure(scope):
    lines = [*DISCLOSURE,
        "仅补北京今天的累计活动快照。只对标明新建的报告调用 createReport，"
        "POST /reports/2021-06-30/reports，无 query，body 为 reportType、marketplaceIds=[ATVPDKIKX0DER] "
        "和以下 reportOptions。各类最多创建一次，创建结果不明时停止。",
        "按需轮询 getReport，GET /reports/2021-06-30/reports/{reportId}；"
        "getReportDocument，GET /reports/2021-06-30/documents/{reportDocumentId}。"
        "均无 query 和 body。GET 返回的临时签名下载地址，沿用其路径和签名参数，不追加参数。",
        "预计返回优惠券、促销活动、ASIN、预算、折扣及销售额等经营敏感数据。"
        "不另查订单、买家、库存、财务流水、地址或 PII，不修改线上活动。"
        "原始报告与签名地址仅在内存处理。",
        "本地 amazon_center 保存 data_sync_runs、data_sync_attempts、promotion_report_jobs、"
        "promotion_report_job_attempts、promotion_activities、promotion_daily_snapshots 及 "
        "promotion_asin_daily_snapshots。门户只保留汇总结果。"]
    if scope.run:
        options = {s.report_type: dict(s.report_options) for s in build_report_specs(scope.run.selection_end_utc)}
    else:
        lines.append("首次同步以实际执行时点 T（UTC，精确至秒）为上界，回溯两个日历年并加 30 分钟为下界，"
                     "两项使用同一窗口。既有批次沿用原窗口。")
        options = {key: {f"{label.lower()}StartDateFrom": "T 回溯两年加 30 分钟",
                         f"{label.lower()}StartDateTo": "T"} for key, label in _LABELS.items()}
    for key in _LABELS:
        values = "，".join(f"{name}={value}" for name, value in options[key].items())
        lines.append(f"{scope.action(key)}，reportType={key}，reportOptions 为 {values}。")
    return lines


def preview(project, contents):
    try:
        scope = _read(project)
    except Blocked as exc:
        entry = item(project.now.date().isoformat(), "promotions", "blocked", str(exc))
        return {"items": [entry], "binding": {}, "disclosure": []}
    ready = len(scope.imported) < 2
    note = "。".join(f"{label} {scope.action(key)}" for key, label in _LABELS.items()) + "。"
    entry = item(scope.day, "promotions", "ready" if ready else "skip", note)
    return {"items": [entry], "binding": scope.binding, "disclosure": _disclosure(scope) if ready else []}


def execute(project, content, binding):
    from .selling_reports import import_once

    scope = _read(project)
    if binding != scope.binding:
        return result("failed", "今日促销批次已改变，请重新预览。")
    if len(scope.imported) == 2:
        return result("skipped", "今日两类促销报告均已导入且行数核验通过。")
    repository = PromotionRepository(project.sessions, seller_account_key=ACCOUNT)
    run = scope.run
    created = None
    settings = None
    if not run:
        settings = project.remote_settings()
        spec = build_report_specs(project.now.astimezone(UTC))[0]
        # This native insert-or-select is required to obtain the MySQL run-lock identity.
        project.started = True
        run = repository.get_or_create_run(project.now.date(), MARKET, spec.selection_start_utc,
                                           spec.selection_end_utc, "local")
        created = run.id
    with repository.run_lock(run.id):
        locked = _read(project, just_created=created)
        if created is None and locked.binding != binding:
            return result("failed", "锁内复核发现报告身份已有变化，请重新预览。")
        complete = import_once(project, repository, locked, settings or project.remote_settings())
        if complete:
            verified = _read(project)
            if verified.run and verified.run.id == run.id and len(verified.imported) == 2:
                return result("succeeded", "今日 Coupon 与 Promotion 均已导入，活动及 ASIN 快照行数核验通过。")
        return result("needs_review", "今日报告未全部通过核验，未自动重试。请核对原项目批次与报告状态。")
