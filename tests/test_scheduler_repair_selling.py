"""Exercise the standalone SP-API adapter with disposable databases and fake HTTP only."""

import importlib
import json
import socket
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest


PORTAL = Path(__file__).resolve().parents[1]
SP = PORTAL.parent / "amazon_sp_api"
NOW = datetime(2026, 12, 15, 17, 15, 0, tzinfo=timezone(timedelta(hours=8)))
DAY = "2026-12-15"
MARKET = "ATVPDKIKX0DER"
COUPON = "GET_COUPON_PERFORMANCE_REPORT"
PROMOTION = "GET_PROMOTION_PERFORMANCE_REPORT"
PROMOS = dict(key="sp-api-promotions", country="US", dates=[DAY], contents=["promotions"], budget=0)
ORDERS = dict(key="sp-api-influencer-amazon", country="US", dates=[], contents=["order_time"], budget=0)
LOGISTICS = dict(ORDERS, contents=["logistics"])
PAIR = dict(ORDERS, contents=["logistics", "order_time"])


@pytest.fixture
def selling(monkeypatch):
    # Match the native isolated interpreter. Keep stdlib calendar ahead of scheduler/calendar.py.
    monkeypatch.setattr(sys, "path", [*sys.path, str(PORTAL / "scheduler")])
    return importlib.import_module("repairs.selling")


def test_provider_can_load_in_isolated_scheduler_interpreter(monkeypatch):
    import importlib.util
    monkeypatch.setattr(sys, "path", [*sys.path, str(PORTAL / "scheduler")])
    assert importlib.util.find_spec("repairs.selling"), "Missing SP-API repair provider"
    module = importlib.import_module("repairs.selling")
    assert callable(module.preview) and callable(module.execute)


@pytest.mark.parametrize("selection", [
    dict(PROMOS, country="UK"), dict(PROMOS, dates=["2026-12-14"]), dict(PROMOS, dates=[]),
    dict(PROMOS, dates=[DAY, DAY]), dict(PROMOS, contents=["coupon"]),
    dict(ORDERS, country="CA"), dict(ORDERS, contents=["order_time", "order_time"]),
    dict(ORDERS, contents=["order_time", "logistics"]), dict(ORDERS, dates=[DAY]),
    dict(ORDERS, contents=["tiktok"]), dict(ORDERS, budget=True), dict(ORDERS, budget=1),
    dict(ORDERS, key="other"), dict(ORDERS, command="execute"),
])
def test_refuses_out_of_scope_before_loading_business_project(selling, selection, tmp_path):
    with pytest.raises(ValueError):
        selling.preview(selection, tmp_path, NOW)
    with pytest.raises(ValueError):
        selling.execute(selection, tmp_path, NOW, {})


def test_execute_rejects_multiple_steps_and_cross_day(selling, tmp_path):
    with pytest.raises(ValueError):
        selling.execute(PAIR, tmp_path, NOW, {})
    with pytest.raises(ValueError):
        selling.execute(PROMOS, tmp_path, NOW + timedelta(days=1), {})
    with pytest.raises(ValueError):
        selling.preview(PROMOS, tmp_path, NOW.replace(tzinfo=None))


@pytest.fixture
def project(monkeypatch, tmp_path):
    """Use the sibling project's real rules, models and repositories. Never use its settings."""
    if not (SP / "backend/shared/config.py").is_file():
        pytest.skip("Integration requires sibling amazon_sp_api sources")
    monkeypatch.syspath_prepend(str(SP))
    import httpx
    import pymysql
    import sqlalchemy as sa
    from backend.shared import config, database
    from backend.infrastructure.database import models as m
    from backend.infrastructure.database.influencer_models import InfluencerRecordModel

    def forbidden(*args, **kwargs):
        pytest.fail("No real credentials, production DB or HTTP during tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(pymysql, "connect", forbidden)
    monkeypatch.setattr(config, "_read_key_values", forbidden)
    monkeypatch.setattr(config, "load_sp_api_settings", forbidden)
    monkeypatch.setattr(config, "load_database_settings", lambda: config.DatabaseSettings(
        "127.0.0.1", 3306, "amazon_center", "fake", "fake"))
    monkeypatch.setattr(database, "create_engine", forbidden)
    native_send = httpx.Client.send
    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    db = sa.create_engine("sqlite://")
    catalog = sa.create_engine("sqlite://")
    sample = SimpleNamespace(root=tmp_path, db=db, catalog=catalog, native_send=native_send, statements=[], lock=True,
                             lock_hook=None, calls=[], sa=sa, m=m, config=config)

    @sa.event.listens_for(db, "connect")
    def mysql_functions(connection, _record):
        def acquire(name, timeout):
            if sample.lock_hook:
                sample.lock_hook(connection)
            return int(sample.lock)
        connection.create_function("GET_LOCK", 2, acquire)
        connection.create_function("RELEASE_LOCK", 1, lambda name: 1)
        connection.create_function("DATABASE", 0, lambda: "amazon_center")
        connection.create_function("UTC_TIMESTAMP", 1, lambda digits: "2026-12-15 09:15:00")

    @sa.event.listens_for(db, "before_cursor_execute", retval=True)
    def statement_trace(conn, cursor, statement, parameters, context, executemany):
        sample.statements.append(statement)
        if statement.startswith("UPDATE influencer_records"):
            parameters = tuple(p.isoformat(" ", timespec="microseconds") if isinstance(p, datetime) else p
                               for p in parameters)
        return statement.removesuffix(" FOR UPDATE"), parameters

    schema = sa.MetaData()
    for model in (InfluencerRecordModel, m.DataSyncRun, m.DataSyncAttempt,
                  m.PromotionReportJob, m.PromotionReportJobAttempt,
                  m.PromotionActivity, m.PromotionDailySnapshot, m.PromotionAsinDailySnapshot):
        table = model.__table__.to_metadata(schema)
        if model is not InfluencerRecordModel:
            table.c.id.type = sa.Integer()
    schema.create_all(db)
    with catalog.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE products_info(asin TEXT, msku TEXT, name TEXT)")
        conn.exec_driver_sql("INSERT INTO products_info VALUES('B000000001','sku-1','sample')")
    sample.statements.clear()
    monkeypatch.setattr(database, "build_engine", lambda settings: (
        catalog if settings.database == "products_db" else db))
    # Keep the disposable in-memory databases alive for postconditions.
    for engine in (db, catalog):
        monkeypatch.setattr(engine, "dispose", lambda: None)
    monkeypatch.setattr(sa, "create_engine", forbidden)
    sample.sessions = database.build_session_factory(db)
    sample.influencer = InfluencerRecordModel
    yield sample
    db.pool.dispose()
    catalog.pool.dispose()


def _row(project, key="one", order="CONSUMER-123", **changes):
    values = dict(id=key, source="创作者", platform="Amazon US", platform_order_id=order,
                  asin="B000000001", notes="PRIVATE NOTES", email="secret@example.invalid")
    with project.sessions.begin() as session:
        session.add(project.influencer(**(values | changes)))


def _get(project, key="one"):
    with project.sessions() as session:
        return session.get(project.influencer, key)


def _state(plan):
    return [item["state"] for item in plan["items"]]


def _private_check(result):
    encoded = json.dumps(result, ensure_ascii=False)
    for private in ("CONSUMER-123", "PRIVATE", "secret@example", "track-123",
                    "B000000001", "sku-1", "signed.example", "fake-access"):
        assert private not in encoded


def _order_response(order="CONSUMER-123"):
    return {"payload": {
        "fulfillmentOrder": {"sellerFulfillmentOrderId": order, "receivedDate": "2026-09-05T06:15:12Z",
                             "destinationAddress": {"phone": "PRIVATE"}},
        "fulfillmentShipments": [{
            "fulfillmentShipmentItem": [{"sellerSku": "sku-1", "packageNumber": 42}],
            "fulfillmentShipmentPackage": [{"packageNumber": 42, "carrierCode": "Parcel",
                                            "trackingNumber": "track-123"}],
        }],
    }}


def _transport(project, monkeypatch, handler):
    import httpx
    class FakeClient(httpx.Client):
        send = project.native_send
    # Give only this fake transport a usable send implementation.
    def dispatch(request):
        project.calls.append((request.method, request.url.host, request.url.path))
        if request.url.host == "api.amazon.com":
            assert request.url.path == "/auth/o2/token" and request.method == "POST"
            return httpx.Response(200, json={"access_token": "fake-access", "expires_in": 3600})
        return handler(request)
    monkeypatch.setattr(project.config, "load_sp_api_settings",
                        lambda: project.config.SpApiSettings("fake", "fake", "fake"))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: FakeClient(
        transport=httpx.MockTransport(dispatch), **kwargs))


def test_preview_only_discloses_selected_amazon_groups_and_skips_invalid_rows(project, selling, monkeypatch):
    import httpx
    _row(project)
    _row(project, "two", carrier="manual")
    _row(project, "three", order="CONSUMER-456", order_time_at_utc=NOW, tracking_number="manual")
    _row(project, "four", order="invalid")
    _row(project, "five", platform="TikTok")
    _row(project, "six", deleted_at_utc=NOW)
    _row(project, "seven", order="CONSUMER-789", asin=None, order_time_at_utc=NOW)
    project.statements.clear()
    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: pytest.fail("HTTP client in preview"))
    plan = selling.preview(PAIR, project.root, NOW)
    assert _state(plan) == ["ready", "ready"]
    assert [(i["date"], i["content"]) for i in plan["items"]] == [("", "logistics"), ("", "order_time")]
    assert "1 条" in plan["items"][0]["note"] and "2 条" in plan["items"][1]["note"]
    disclosure = " ".join(plan["disclosure"])
    for required in ("生产", "NA", MARKET, "GET", "getFulfillmentOrder", "query", "body",
                     "/fba/outbound/2020-07-01/fulfillmentOrders/{sellerFulfillmentOrderId}",
                     "PII", "amazon_center.influencer_records", "order_time_at_utc", "carrier",
                     "tracking_number", "verified_order_times.json", "POST", "/auth/o2/token",
                     "Confirm", "两次"):
        assert required in disclosure
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in project.statements)
    assert all("GET_LOCK" not in sql and "notes" not in sql for sql in project.statements)
    _private_check(plan)


def test_complete_and_partial_logistics_are_never_overwritten(project, selling):
    _row(project, carrier="manual", order_time_at_utc=NOW)
    _row(project, "two", tracking_number="manual", order_time_at_utc=NOW)
    plan = selling.preview(PAIR, project.root, NOW)
    assert _state(plan) == ["skip", "skip"]
    assert selling.execute(ORDERS, project.root, NOW, plan["binding"])["state"] != "succeeded"


def test_delayed_influencer_step_releases_lock_before_more_requests(project, selling, monkeypatch):
    import httpx
    module = importlib.import_module("repairs.selling_orders")
    _row(project)
    _row(project, "two", order="CONSUMER-456")
    before = selling.preview(ORDERS, project.root, NOW)
    elapsed = [0]
    monkeypatch.setattr(module, "monotonic", lambda: elapsed[0], raising=False)
    monkeypatch.setattr(module, "sleep", lambda _: None)
    def handler(request):
        elapsed[0] += 1201
        return httpx.Response(200, json=_order_response(request.url.path.split("/")[-1]))
    _transport(project, monkeypatch, handler)
    outcome = selling.execute(ORDERS, project.root, NOW, before["binding"])
    assert outcome["state"] == "needs_review" and "保护" in outcome["note"]
    assert len([p for m, _, p in project.calls if m == "GET"]) == 1
    assert len([key for key in ("one", "two") if _get(project, key).order_time_at_utc]) == 1


def test_each_group_writes_only_confirmed_fields_and_deduplicates(project, selling, monkeypatch, caplog):
    import httpx
    caplog.set_level("INFO", logger="httpx")
    _row(project)
    _row(project, "two", tracking_number="manual")
    before = selling.preview(ORDERS, project.root, NOW)
    logistics = selling.preview(LOGISTICS, project.root, NOW)
    _transport(project, monkeypatch, lambda request: httpx.Response(200, json=_order_response()))

    result = selling.execute(LOGISTICS, project.root, NOW, logistics["binding"])
    assert result["state"] == "succeeded", result
    row = _get(project)
    assert (row.order_time_at_utc, row.carrier, row.tracking_number) == (None, "Parcel", "track-123")
    assert _get(project, "two").tracking_number == "manual"
    assert not list(project.root.rglob("*.json"))
    after = selling.preview(ORDERS, project.root, NOW + timedelta(minutes=1))
    assert before["binding"] == after["binding"]
    result = selling.execute(ORDERS, project.root, NOW, before["binding"])
    assert result["state"] == "succeeded", result
    assert _get(project, "two").order_time_at_utc == datetime(2026, 9, 5, 6, 15, 12, tzinfo=UTC)
    assert _get(project, "two").tracking_number == "manual"
    assert _get(project, "two").carrier is None
    assert _get(project).version == 3
    assert [path for method, host, path in project.calls if method == "GET"] == [
        "/fba/outbound/2020-07-01/fulfillmentOrders/CONSUMER-123"] * 2
    cache = project.root / "outputs/influencer-20261007/verified_order_times.json"
    assert json.loads(cache.read_text()) == {"CONSUMER-123": "2026-09-05T06:15:12+00:00"}
    assert _state(selling.preview(PAIR, project.root, NOW)) == ["skip", "skip"]
    _private_check(caplog.text)
    _private_check(result)


def test_native_protocol_binds_only_relevant_groups_and_keeps_private_data_local(project, selling, monkeypatch):
    import httpx
    from repairs import native
    _row(project)
    pair = native.action(selling, "preview", PAIR, project.root, NOW)
    promos = native.action(selling, "preview", PROMOS, project.root, NOW)
    assert len(promos["items"][0]["digest"]) == 64
    assert "binding" not in pair and "binding" not in promos
    _private_check(pair)
    _private_check(promos)
    _transport(project, monkeypatch, lambda request: httpx.Response(200, json=_order_response()))
    for entry in pair["items"]:
        step = dict(ORDERS, contents=[entry["content"]])
        result = native.action(selling, "execute", step, project.root, NOW, expected=entry["digest"])
        assert result["state"] == "succeeded", result
    assert _get(project).version == 3


def test_conflicting_existing_time_on_same_order_cannot_corrupt_trusted_cache(project, selling, monkeypatch):
    import httpx
    _row(project)
    _row(project, "other", order_time_at_utc=NOW)
    plan = selling.preview(ORDERS, project.root, NOW)
    _transport(project, monkeypatch, lambda request: httpx.Response(200, json=_order_response()))
    result = selling.execute(ORDERS, project.root, NOW, plan["binding"])
    assert result["state"] == "needs_review"
    assert _get(project).order_time_at_utc is None
    assert not list(project.root.rglob("*.json"))


@pytest.mark.parametrize("change", ["identity", "extra", "locked", "under_lock", "sku", "wrong_item"])
def test_refuse_changed_targets_or_native_lock_without_http(project, selling, change):
    _row(project)
    plan = selling.preview(LOGISTICS, project.root, NOW)
    if change == "identity":
        with project.sessions.begin() as session:
            session.get(project.influencer, "one").platform_order_id = "CONSUMER-443"
    elif change == "extra":
        _row(project, "two")
    elif change == "locked":
        project.lock = False
    elif change == "under_lock":
        project.lock_hook = lambda conn: conn.execute("UPDATE influencer_records SET carrier='manual'")
    elif change == "sku":
        with project.catalog.begin() as conn:
            conn.exec_driver_sql("UPDATE products_info SET msku='another'")
    elif change == "wrong_item":
        plan = selling.preview(ORDERS, project.root, NOW)
    result = selling.execute(LOGISTICS, project.root, NOW, plan["binding"])
    assert result["state"] in {"failed", "skipped"}, result
    _private_check(result)


@pytest.mark.parametrize("mode", ["missing", "wrong_order", "version", "api_error"])
def test_unverified_response_or_concurrent_edit_cannot_report_success(project, selling, monkeypatch, mode):
    import httpx
    _row(project)
    plan = selling.preview(LOGISTICS, project.root, NOW)
    def handle(request):
        response = _order_response()
        if mode == "missing":
            response["payload"]["fulfillmentShipments"] = []
        if mode == "wrong_order":
            response = _order_response("CONSUMER-999")
        if mode == "version":
            with project.sessions.begin() as session:
                row = session.get(project.influencer, "one")
                row.version += 1
                row.carrier = "manual"
        if mode == "api_error":
            return httpx.Response(503, json={"error": "PRIVATE"})
        return httpx.Response(200, json=response)
    _transport(project, monkeypatch, handle)
    result = selling.execute(LOGISTICS, project.root, NOW, plan["binding"])
    assert result["state"] in {"needs_review", "failed"}
    assert sum(method == "GET" for method, _, _ in project.calls) == 1
    assert _get(project).carrier == ("manual" if mode == "version" else None)
    assert _get(project).tracking_number is None
    _private_check(result)


def _run(project, *, status="PARTIAL", attempts=1):
    from backend.biz.promotions.report_contracts import build_report_specs

    end = NOW.astimezone(UTC) - timedelta(minutes=10)
    spec = build_report_specs(end)[0]
    with project.sessions.begin() as session:
        run = project.m.DataSyncRun(feature_code="promotions", snapshot_date=NOW.date(),
            marketplace_id=MARKET, provider="local", selection_start_utc=spec.selection_start_utc,
            selection_end_utc=end, status=status, attempt_count=attempts, finished_at_utc=end)
        session.add(run)
        session.flush()
        for number in range(1, attempts + 1):
            session.add(project.m.DataSyncAttempt(sync_run_id=run.id, attempt_number=number,
                started_at_utc=end, finished_at_utc=end, status=status,
                coupon_status="COMPLETED" if status != "FAILED" else "FAILED",
                promotion_status="COMPLETED" if status == "COMPLETED" else "FAILED"))
    return run


def _job(project, run, report_type, *, imported=False, processing="DONE", report_id=None,
         no_attempt=False, count=0, **changes):
    from backend.biz.promotions.report_contracts import build_report_specs
    from backend.infrastructure.database.report_job_repository import _payload_hash

    spec = build_report_specs(run.selection_end_utc)[int(report_type == PROMOTION)]
    with project.sessions.begin() as session:
        values = dict(sync_run_id=run.id, snapshot_date=run.snapshot_date,
            seller_account_key="primary-us-seller", marketplace_id=MARKET, report_type=report_type,
            selection_start_utc=run.selection_start_utc, selection_end_utc=run.selection_end_utc,
            request_payload_hash=_payload_hash(spec), processing_status=processing,
            import_status="IMPORTED" if imported else "PENDING",
            source_row_count=count if imported else None, saved_activity_count=count if imported else None,
            saved_asin_count=0 if imported else None, imported_at_utc=run.selection_end_utc if imported else None)
        job = project.m.PromotionReportJob(**(values | changes))
        session.add(job)
        session.flush()
        if not no_attempt:
            suffix = "c" if report_type == COUPON else "p"
            session.add(project.m.PromotionReportJobAttempt(report_job_id=job.id,
                seller_account_key="primary-us-seller", creation_attempt_number=1,
                processing_status=processing, report_id=report_id or f"report-{suffix}",
                report_document_id=f"doc-{suffix}" if processing == "DONE" else None))
    return job


def test_new_promotion_window_only_reads_and_discloses_requests(project, selling, monkeypatch):
    import httpx
    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: pytest.fail("HTTP client in preview"))
    plan = selling.preview(PROMOS, project.root, NOW)
    assert _state(plan) == ["ready"]
    assert plan["items"][0]["date"] == DAY and plan["items"][0]["content"] == "promotions"
    assert plan == selling.preview(PROMOS, project.root, NOW + timedelta(minutes=2))
    disclosure = " ".join(plan["disclosure"])
    for required in ("生产", "NA", MARKET, "Confirm", "POST /reports/2021-06-30/reports",
                     "GET /reports/2021-06-30/reports/{reportId}",
                     "GET /reports/2021-06-30/documents/{reportDocumentId}", "query",
                     "reportOptions", "couponStartDateFrom", "couponStartDateTo",
                     "promotionStartDateFrom", "promotionStartDateTo", "30 分钟",
                     "amazon_center", "promotion_daily_snapshots", "PII", COUPON, PROMOTION):
        assert required in disclosure
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in project.statements)
    assert not any("GET_LOCK" in sql or "error_message" in sql for sql in project.statements)
    _private_check(plan)


def test_imported_both_reports_skip_even_for_zero_activity(project, selling):
    run = _run(project, status="COMPLETED")
    _job(project, run, COUPON, imported=True)
    _job(project, run, PROMOTION, imported=True)
    plan = selling.preview(PROMOS, project.root, NOW)
    assert _state(plan) == ["skip"]
    assert selling.execute(PROMOS, project.root, NOW, plan["binding"])["state"] == "skipped"


@pytest.mark.parametrize("reason", [
    "orphan_snapshot", "row_count", "unknown_creation", "bad_hash", "another_account", "invalid_id",
    "active_lease", "running", "attempt_limit", "wrong_window", "wrong_provider", "claimed_complete",
    "pending_already_counted",
])
def test_ambiguous_or_inconsistent_promotion_evidence_blocks(project, selling, reason):
    run = _run(project, status={"running": "RUNNING", "claimed_complete": "COMPLETED"}.get(reason, "PARTIAL"),
               attempts=3 if reason == "attempt_limit" else 1)
    _job(project, run, COUPON, imported=True, count=int(reason == "row_count"))
    changes = {
        "unknown_creation": dict(no_attempt=True, processing="PENDING"),
        "bad_hash": dict(request_payload_hash="x" * 64),
        "another_account": dict(seller_account_key="other"),
        "invalid_id": dict(report_id="PRIVATE?id=bad"),
        "active_lease": dict(lease_owner="busy", lease_expires_at_utc=NOW + timedelta(minutes=1)),
        "wrong_window": dict(selection_end_utc=NOW + timedelta(days=1)),
    }.get(reason, {})
    job = _job(project, run, PROMOTION, **changes)
    with project.sessions.begin() as session:
        if reason == "wrong_provider":
            session.get(project.m.DataSyncRun, run.id).provider = "external"
        if reason == "pending_already_counted":
            session.get(project.m.DataSyncRun, run.id).promotion_saved_count = 2
        if reason == "orphan_snapshot":
            session.add(project.m.PromotionDailySnapshot(activity_id=99, sync_run_id=run.id,
                report_job_id=job.id, snapshot_date=NOW.date(), observed_at_utc=NOW,
                status="ACTIVE", status_origin="SOURCE"))
    plan = selling.preview(PROMOS, project.root, NOW)
    assert _state(plan) == ["blocked"], plan
    assert selling.execute(PROMOS, project.root, NOW, plan["binding"])["state"] != "succeeded"
    _private_check(plan)


def _sqlite_promotion_upserts(project, monkeypatch):
    """Only replace MySQL-specific INSERT ON DUPLICATE KEY, keeping native leases and imports."""
    from backend.infrastructure.database.promotion_repository import PromotionRepository
    from backend.infrastructure.database.report_job_repository import ReportJobRepository

    def new_run(self, snapshot_date, marketplace_id, selection_start_utc, selection_end_utc, provider):
        with project.sessions.begin() as session:
            run = project.m.DataSyncRun(feature_code="promotions", snapshot_date=snapshot_date,
                marketplace_id=marketplace_id, provider=provider, status="RUNNING", attempt_count=0,
                selection_start_utc=selection_start_utc, selection_end_utc=selection_end_utc)
            session.add(run)
        return run

    def new_job(self, spec, sync_run):
        with project.sessions() as session:
            saved = session.scalar(project.sa.select(project.m.PromotionReportJob.id)
                .where(project.m.PromotionReportJob.report_type == spec.report_type))
        if saved:
            return saved
        return _job(project, sync_run, spec.report_type, processing="PENDING", no_attempt=True).id

    monkeypatch.setattr(PromotionRepository, "get_or_create_run", new_run)
    monkeypatch.setattr(ReportJobRepository, "get_or_create_job", new_job)


def _reports(project, monkeypatch, mode="normal"):
    import httpx
    _sqlite_promotion_upserts(project, monkeypatch)
    project.creates = []

    def dispatch(request):
        path = request.url.path
        if request.method == "POST":
            body = json.loads(request.content)
            project.creates.append(body)
            if mode == "unknown_create":
                return httpx.Response(503, json={"errors": [{"code": "PRIVATE"}]})
            suffix = "c" if body["reportType"] == COUPON else "p"
            return httpx.Response(202, json={"reportId": f"report-{suffix}"})
        suffix = path[-1]
        if request.url.host == "signed.example":
            key = "coupons" if suffix == "c" else "promotions"
            body = {key: []}
            if mode == "absent_array":
                body = {"PRIVATE": "missing array"}
            if mode == "wrong_market":
                body = {key: [{"couponId": "a", "promotionId": "a", "marketplaceId": "another"}]}
            return httpx.Response(200, json=body)
        if "/documents/" in path:
            return httpx.Response(200, json={"url": f"https://signed.example/download-{suffix}"})
        return httpx.Response(200, json={"reportId": f"report-{suffix}", "marketplaceIds": [MARKET],
            "processingStatus": "DONE", "reportType": COUPON if suffix == "c" else PROMOTION,
            "reportDocumentId": f"doc-{suffix}"})

    _transport(project, monkeypatch, dispatch)


def test_new_snapshot_persists_both_verified_imports(project, selling, monkeypatch):
    plan = selling.preview(PROMOS, project.root, NOW - timedelta(minutes=2))
    _reports(project, monkeypatch)
    result = selling.execute(PROMOS, project.root, NOW, plan["binding"])
    assert result["state"] == "succeeded", result
    assert project.creates == [
        {"reportType": COUPON, "marketplaceIds": [MARKET], "reportOptions": {
            "couponStartDateFrom": "2024-12-15T09:45:00Z", "couponStartDateTo": "2026-12-15T09:15:00Z"}},
        {"reportType": PROMOTION, "marketplaceIds": [MARKET], "reportOptions": {
            "promotionStartDateFrom": "2024-12-15T09:45:00Z", "promotionStartDateTo": "2026-12-15T09:15:00Z"}},
    ]
    assert _state(selling.preview(PROMOS, project.root, NOW)) == ["skip"]
    _private_check(result)


def test_wrong_credentials_scope_cannot_leave_phantom_running_batch(project, selling, monkeypatch):
    plan = selling.preview(PROMOS, project.root, NOW)
    _sqlite_promotion_upserts(project, monkeypatch)
    monkeypatch.setattr(project.config, "load_sp_api_settings",
                        lambda: project.config.SpApiSettings("fake", "fake", "fake", region="EU"))
    result = selling.execute(PROMOS, project.root, NOW, plan["binding"])
    with project.sessions() as session:
        assert not session.scalars(project.sa.select(project.m.DataSyncRun)).all()
    assert result["state"] == "failed"


def test_imported_counts_cover_real_activity_and_asin_rows(project, selling):
    run = _run(project, status="COMPLETED")
    job = _job(project, run, COUPON, imported=True, count=1)
    _job(project, run, PROMOTION, imported=True)
    m = project.m
    with project.sessions.begin() as session:
        stored = session.get(m.DataSyncRun, run.id)
        stored.coupon_saved_count = stored.coupon_returned_count = 1
        stored.coupon_asin_count = session.get(m.PromotionReportJob, job.id).saved_asin_count = 1
        session.add(m.PromotionActivity(id=11, seller_account_key="primary-us-seller", marketplace_id=MARKET,
            source_type="COUPON", external_activity_id="sample", activity_name="sample", activity_type="TEST"))
        session.add(m.PromotionDailySnapshot(id=22, activity_id=11, sync_run_id=run.id,
            report_job_id=job.id, snapshot_date=NOW.date(), observed_at_utc=NOW, status="ACTIVE", status_origin="SOURCE"))
    assert _state(selling.preview(PROMOS, project.root, NOW)) == ["blocked"]
    with project.sessions.begin() as session:
        session.add(m.PromotionAsinDailySnapshot(activity_snapshot_id=22, asin="B000000001", metrics_available=False))
    assert _state(selling.preview(PROMOS, project.root, NOW)) == ["skip"]


def test_partial_snapshot_resumes_only_missing_document_and_preserves_frozen_range(project, selling, monkeypatch):
    run = _run(project)
    _job(project, run, COUPON, imported=True)
    _job(project, run, PROMOTION)
    plan = selling.preview(PROMOS, project.root, NOW)
    assert _state(plan) == ["ready"]
    assert "2026-12-15T09:05:00Z" in " ".join(plan["disclosure"])
    _reports(project, monkeypatch)
    result = selling.execute(PROMOS, project.root, NOW, plan["binding"])
    assert result["state"] == "succeeded", result
    assert project.creates == []
    assert [path for method, host, path in project.calls if method == "GET"] == [
        "/reports/2021-06-30/documents/doc-p", "/download-p"]
    assert _state(selling.preview(PROMOS, project.root, NOW)) == ["skip"]
    _private_check(result)


@pytest.mark.parametrize("mode", ["unknown_create", "absent_array", "wrong_market"])
def test_missing_or_ambiguous_remote_result_never_confirms_completion(project, selling, monkeypatch, mode):
    plan = selling.preview(PROMOS, project.root, NOW)
    _reports(project, monkeypatch, mode)
    result = selling.execute(PROMOS, project.root, NOW, plan["binding"])
    assert result["state"] == "needs_review", result
    assert project.creates and len(set(b["reportType"] for b in project.creates)) == len(project.creates)
    with project.sessions() as session:
        jobs = session.scalars(project.sa.select(project.m.PromotionReportJob)).all()
        assert jobs and all(job.import_status != "IMPORTED" for job in jobs)
    if mode == "unknown_create":
        assert _state(selling.preview(PROMOS, project.root, NOW)) == ["blocked"]
    _private_check(result)


@pytest.mark.parametrize("mode", ["lock", "after_preview", "under_lock"])
def test_new_report_identity_or_lock_failure_rejects_exec_before_network(project, selling, mode):
    run = _run(project)
    _job(project, run, COUPON, imported=True)
    job = _job(project, run, PROMOTION)
    plan = selling.preview(PROMOS, project.root, NOW)
    assert _state(plan) == ["ready"]
    if mode == "lock":
        project.lock = False
    if mode == "after_preview":
        with project.sessions.begin() as session:
            session.get(project.m.PromotionReportJob, job.id).version += 1
    if mode == "under_lock":
        project.lock_hook = lambda conn: conn.execute(
            "UPDATE promotion_report_job_attempts SET report_document_id='PRIVATE' WHERE report_id='report-p'")
    result = selling.execute(PROMOS, project.root, NOW, plan["binding"])
    assert result["state"] == "failed"
    _private_check(result)
