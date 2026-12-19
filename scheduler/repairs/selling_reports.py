"""A single native promotion attempt. Only imported after an explicit confirmation."""

from datetime import timedelta
from time import monotonic

import httpx

from backend.biz.promotions.report_contracts import (
    COUPON_REPORT_TYPE, PROMOTION_REPORT_TYPE, build_report_specs,
)
from backend.biz.promotions.report_coordinator import LocalReportCoordinator
from backend.infrastructure.amazon_sp_api.common.auth import LwaTokenProvider
from backend.infrastructure.amazon_sp_api.common.client import SpApiClient
from backend.infrastructure.amazon_sp_api.reports import ReportsClient
from backend.infrastructure.database.report_job_repository import ReportJobRepository

from .selling import ACCOUNT, MARKET
from .selling_promotions import _ID, _LABELS


def _no_retry(seconds):
    # The standard transport retries POST on timeout or a transient response. A report
    # may already exist remotely even though its ID never reached this process.
    raise RuntimeError("unverified_report_response")


class _Reports:
    """Restrict the native coordinator to the disclosed job, creation and document."""

    def __init__(self, client, scope, spec, clock):
        self.client = client
        self.spec = spec
        self.clock = clock
        self.run = scope.run
        previous = scope.attempts.get(spec.report_type)
        self.report_id = previous.report_id if previous else None
        self.document = previous.report_document_id if previous else None

    def create_report(self, spec):
        now = self.clock()
        if (self.report_id or spec != self.spec or now.date() != self.run.snapshot_date
                or now - self.run.selection_end_utc >= timedelta(minutes=30)):
            raise ValueError("creation_not_authorized")
        self.report_id = self.client.create_report(spec)
        if not _ID.fullmatch(self.report_id):
            raise ValueError("invalid_report_id")
        return self.report_id

    def get_report(self, report_id):
        if report_id != self.report_id:
            raise ValueError("unexpected_report_id")
        body = self.client.get_report(report_id)
        if (body.get("reportId") != report_id or body.get("reportType") != self.spec.report_type
                or body.get("marketplaceIds") != [MARKET]):
            raise ValueError("unexpected_report")
        self.document = body.get("reportDocumentId")
        if self.document is not None and not _ID.fullmatch(self.document):
            raise ValueError("invalid_report_document")
        return body

    def download_report(self, document_id):
        if not document_id or self.document != document_id:
            raise ValueError("unexpected_document")
        payload = self.client.download_report(document_id)
        key = "coupons" if self.spec.report_type == COUPON_REPORT_TYPE else "promotions"
        if not isinstance(payload.get(key), list):
            # The native parser otherwise defaults a missing array to a successful empty report.
            raise ValueError("missing_report_rows")
        if "reportSpecification" in payload:
            meta = payload["reportSpecification"]
            if (meta.get("reportType") != self.spec.report_type or meta.get("marketplaceIds") != [MARKET]
                    or meta.get("reportOptions", dict(self.spec.report_options)) != dict(self.spec.report_options)):
                raise ValueError("mismatched_document")
        return payload


def _client(project, settings):
    lwa, api, downloads = [project.stack.enter_context(httpx.Client(follow_redirects=False)) for _ in range(3)]
    transport = SpApiClient(settings, LwaTokenProvider(settings, lwa), api, downloads, sleep=_no_retry)
    return ReportsClient(transport)


def import_once(project, repository, scope, settings):
    """Use native attempt accounting, leases, parsing and transactions without the automatic retry loop."""
    run = scope.run
    start = monotonic()

    def clock():
        return project.now + timedelta(seconds=monotonic() - start)

    client = _client(project, settings)
    jobs = ReportJobRepository(project.sessions, seller_account_key=ACCOUNT)
    counters = {}
    done = scope.imported
    project.started = True
    attempt = repository.start_attempt(run.id, run.attempt_count + 1)
    for spec in build_report_specs(run.selection_end_utc):
        key = spec.report_type
        if key in done:
            continue
        try:
            reports = _Reports(client, scope, spec, clock)
            coordinator = LocalReportCoordinator(job_repository=jobs, reports_client=reports)
            job, parsed = coordinator.fetch(spec, run, run.selection_end_utc)
            if (job.sync_run_id != run.id or job.report_type != key or job.import_status != "PENDING"
                    or job.marketplace_id != MARKET or job.seller_account_key != ACCOUNT
                    or key in scope.jobs and job.id != scope.jobs[key].id
                    or parsed.source_row_count != len(parsed.activities)
                    or len({a.external_activity_id for a in parsed.activities}) != len(parsed.activities)
                    or any(a.marketplace_id != MARKET or a.source_type != _LABELS[key].upper()
                           for a in parsed.activities)):
                raise ValueError("unverified_report")
            counts = repository.import_report(run.id, job.id, run.snapshot_date, parsed)
        except Exception:
            # Stop this attempt. Never auto-replay a report creation whose outcome is unclear.
            break
        done.add(key)
        prefix = _LABELS[key].lower()
        counters[f"{prefix}_returned_count"] = counts.source_row_count
        counters[f"{prefix}_saved_count"] = counts.saved_activity_count
        counters[f"{prefix}_asin_count"] = counts.saved_asin_count
    status = ("FAILED", "PARTIAL", "COMPLETED")[len(done)]
    error = None if len(done) == 2 else "manual_report_verification_incomplete"
    repository.finish_attempt(attempt.id, status,
        "COMPLETED" if COUPON_REPORT_TYPE in done else "FAILED",
        "COMPLETED" if PROMOTION_REPORT_TYPE in done else "FAILED", error)
    repository.finalize_run(run.id, status, counters, error)
    return len(done) == 2
