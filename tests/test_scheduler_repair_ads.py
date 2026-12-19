"""Offline Ads scheduler contract. No configured clients, external I/O or production locks."""
import importlib.util
import json
import socket
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest


PORTAL = Path(__file__).resolve().parents[1]
ADAPTER = PORTAL / "scheduler" / "repairs" / "ads.py"
NOW = datetime(2026, 11, 25, 15, tzinfo=timezone(timedelta(hours=8)))
DAY = "2026-11-20"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def selection(*contents, product="SP", country="US", dates=(DAY,)):
    return dict(key=f"ads-{product.lower()}-{country.lower()}", country=country,
                dates=list(dates), contents=list(contents or ("reports",)), budget=0)


@pytest.mark.parametrize("change", [
    dict(key="ads-sp-morning"), dict(key="ads-sb-uk"), dict(country="UK"),
    dict(dates=[]), dict(dates=[DAY, DAY]), dict(dates=["2026-11-21", DAY]),
    dict(dates=["2026-10-20", DAY]),
    dict(dates=["20261120"]), dict(dates=["2026-11-24"]),  # Pacific date is still Nov 24
    dict(dates=[(date(2026, 10, 1) + timedelta(days=i)).isoformat() for i in range(32)]),
    dict(contents=[]), dict(contents=["reports", "history"]), dict(contents=["reports", "reports"]),
    dict(contents=["settings"]), dict(contents=["campaigns"]), dict(budget=False), dict(budget=1),
    dict(profile_id="123"), dict(confirm="Confirm"),
])
def test_reject_invalid_selection_before_project_import(change, tmp_path):
    ads = load("ads", ADAPTER)
    value = {**selection(), **change}
    with pytest.raises(ValueError):
        ads.preview(value, tmp_path, NOW)
    with pytest.raises(ValueError):
        ads.execute(value, tmp_path, NOW, {})


def test_execute_accepts_only_one_confirmed_day_and_stage(tmp_path):
    ads = load("ads", ADAPTER)
    for value in (selection("history", "reports"), selection(dates=(DAY, "2026-11-21"))):
        with pytest.raises(ValueError):
            ads.execute(value, tmp_path, NOW, {})


@pytest.fixture
def local(tmp_path, monkeypatch):
    """Use the sibling project's native fixtures and readers with a synthetic project root."""
    project = PORTAL.parent / "amazon_ads_api"
    samples = project / "tests" / "test_portal_backfill_inventory.py"
    if not project.is_dir():
        pytest.skip("Separate Ads project is not installed")
    import pymysql

    def forbidden(*args, **kwargs):
        pytest.fail("No live API, database or network in Ads repair tests")

    monkeypatch.setattr(pymysql, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.syspath_prepend(str(project))
    config = ModuleType("amazon_ads_api.config")
    config.COUNTRY_BASE_URL = {"US": "https://na.invalid", "UK": "https://eu.invalid"}
    with patch.dict(sys.modules, {config.__name__: config}):
        from amazon_ads_api.business.portal_backfill import execution as ex
        from amazon_ads_api import AmazonAds, AmazonAdsClient
        from scripts import sb_local_sync as sb, sp_local_sync as sp
        # Its patch.dict(sys.modules) must not leave a stale child module on the package.
        importlib.import_module("amazon_ads_api.business.change_history_sync")
        fixtures = load("samples", samples)
        env = SimpleNamespace(ads=load("ads", ADAPTER), ex=ex, sp=sp, sb=sb, root=tmp_path,
                              reports=tmp_path / "data" / "reports", fixtures=fixtures,
                              db=fixtures.Snapshot())
        monkeypatch.setattr(ex, "ROOT", tmp_path)
        monkeypatch.setattr(AmazonAds, "__init__", forbidden)
        monkeypatch.setattr(AmazonAdsClient, "__init__", forbidden)
        for cli in (sp, sb):
            monkeypatch.setattr(cli, "PROJECT_DIR", tmp_path)
            monkeypatch.setattr(cli, "find_profile", forbidden)

        def factory(path, *, guarded=False):
            if Path(path) != tmp_path / "config" / "database.json":
                pytest.fail("Unexpected project configuration")
            return lambda: env.db

        monkeypatch.setattr(sp, "local_connection_factory", factory)
        monkeypatch.setattr(sb, "local_connection_factory", factory)
        # Never let the native default path seize a real process lock.
        lock = sp.LocalProcessLock
        monkeypatch.setattr(sp, "LocalProcessLock", lambda: lock(env.reports / ".sp_local_sync.lock"))
        yield env


def singleton(result, day, content):
    binding, = [v for v in result["binding"]["items"] if v["date"] == day and v["content"] == content]
    return {"items": [binding]}


@pytest.mark.parametrize("product,country", [("SP", "US"), ("SP", "UK"), ("SB", "US"), ("SB", "UK")])
def test_read_only_preview_preserves_day_and_stage_commitments(local, product, country):
    last = "2026-11-23" if country == "US" else "2026-11-24"
    both = selection("history", "reports", product=product, country=country, dates=(DAY, last))
    plan = local.ads.preview(both, local.root, NOW)
    assert plan and set(plan) == {"items", "binding", "disclosure"}
    assert [(i["date"], i["content"], i["state"]) for i in plan["items"]] == [
        (DAY, "history", "ready"), (DAY, "reports", "ready"),
        (last, "history", "ready"), (last, "reports", "ready"),
    ]
    for item in plan["items"]:
        content = item["content"]
        value = selection(content, product=product, country=country, dates=[item["date"]])
        alone = local.ads.preview(value, local.root, NOW + timedelta(minutes=3))
        assert singleton(plan, item["date"], content) == alone["binding"]
        disclosure = "\n".join(alone["disclosure"])
        assert ("POST /history" in disclosure) == (content == "history")
        assert ("POST /reporting/reports" in disclosure) == (content == "reports")
        if content == "reports":
            layers = ("广告位", "推广商品") if product == "SP" else ("广告素材", "购买商品")
            for name in ("广告活动", "广告组", "投放", "搜索词", *layers, "新建"):
                assert name in item["note"]
    assert not list(local.root.iterdir())
    assert local.db.closed and local.db.rolled_back
    assert any("READ ONLY" in sql for sql, _ in local.db.calls)
    serialized = json.dumps(plan, ensure_ascii=False)
    assert all(s not in serialized for s in ("411773750468707", "1933207301971003", "https:", str(local.root)))


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_skip_only_verified_complete_and_reuse_existing_ids(local, product):
    local.db, manifest, path = local.fixtures.populated(local.reports, product)
    both = selection("history", "reports", product=product)
    full = local.ads.preview(both, local.root, NOW)
    assert [i["state"] for i in full["items"]] == ["skip", "skip"]
    assert not full["disclosure"]
    del manifest["stages"]["reports"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = local.ads.preview(both, local.root, NOW)
    assert [i["state"] for i in result["items"]] == ["skip", "ready"]
    assert "复用" in result["items"][1]["note"]
    assert "POST /reporting/reports" not in "\n".join(result["disclosure"])
    assert "private-report-" not in json.dumps(result)


@pytest.mark.parametrize("problem", [
    "expired", "unknown", "orphan", "mismatch", "busy", "running", "failed_history",
    "checkpoint", "nonempty_pending", "missing_count", "failed_import", "wrong_root", "duplicate_day_id",
])
def test_unrecoverable_or_conflicting_evidence_blocks_without_leakage(local, problem):
    value = selection()
    if problem == "expired":
        value["dates"] = ["2026-07-01"]
    elif problem == "unknown":
        def fail(*args):
            raise RuntimeError("private-report-secret https://sensitive.invalid/")
        local.db.execute = fail
    elif problem == "wrong_root":
        local.ex.ROOT = local.root / "wrong"
    elif problem == "busy":
        local.db.creating = True
    elif problem == "running":
        local.db.stages["reports"] = {"status": "RUNNING"}
    elif problem == "failed_history":
        value = selection("history")
        local.db.stages["history"] = {"status": "FAILED"}
    elif problem == "checkpoint":
        value = selection("history", product="SB")
        directory = local.reports / "sb_daily" / DAY
        directory.mkdir(parents=True)
        (directory / "history-checkpoint.json").touch()
    else:
        local.db, manifest, path = local.fixtures.populated(local.reports, "SP")
        job = local.db.jobs["campaigns"]
        if problem == "orphan":
            job.update(status="ORPHANED", report_id=None)
        elif problem == "mismatch":
            job["saved_row_count"] = 1
        elif problem == "failed_import":
            job["import_status"] = "FAILED"
        elif problem == "missing_count":
            job["source_row_count"] = None
        elif problem == "nonempty_pending":
            job["import_status"] = "PENDING"
        elif problem == "duplicate_day_id":
            value["dates"].append("2026-11-22")
    result = local.ads.preview(value, local.root, NOW)
    assert any(i["state"] == "blocked" for i in result["items"])
    assert not result["disclosure"]
    assert all(s not in json.dumps(result) for s in ("private-report-", "sensitive.invalid", "https:"))


def fake_boundary(local, monkeypatch, product, op, fault=None, *, no_reports=False):
    """Keep native CLI, lock, guard and verifier. Substitute the final remote work and storage."""
    change_history_sync = importlib.import_module("amazon_ads_api.business.change_history_sync")
    cli = local.sp if product == "SP" else local.sb
    db, manifest, path = local.fixtures.populated(local.reports, product)
    local.db = db
    history_proof = path.parent / "portal-evidence-v1" / "history.json"
    if no_reports:
        db.jobs.clear()
        db.attempts.clear()
        db.rows.clear()
        db.stages.pop("reports")
        del manifest["stages"]["reports"]
        manifest["requestedStages"] = ["history"]
    finished = deepcopy(manifest)
    prior = db.stages.pop(op)
    del manifest["stages"][op]
    manifest["requestedStages"] = list(manifest["stages"])
    if manifest["stages"]:
        path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        path.unlink()
    if op == "reports":
        job = db.jobs.pop("campaigns")
        attempt = db.attempts.pop(job["id"])
        del db.rows["campaigns"]
    else:
        proof = history_proof.read_bytes()
        history_proof.unlink()
    query = db.execute

    def read(sql, params=()):
        if not (sql.startswith("SELECT ") and sql.endswith(" LIMIT 0")):
            return query(sql, params)
    monkeypatch.setattr(db, "execute", read)
    monkeypatch.setattr(change_history_sync, "check_history_import_schema", lambda factory: None)
    trace = []
    lock_name = "LocalProcessLock" if product == "SP" else "SBLocalProcessLock"
    native_lock = getattr(cli, lock_name)

    @contextmanager
    def lock(*args):
        with native_lock(*args):
            trace.append("locked")
            if fault == "changed":
                db.stages[op] = dict(prior, status="RUNNING")
            if fault == "creating":
                db.creating = True
            try:
                yield
            finally:
                trace.append("unlocked")
    monkeypatch.setattr(cli, lock_name, lock)

    def write(args, guard, factory):
        trace.append((args.country_code, args.date, args.mode))
        assert args.profile_id == local.fixtures.PROFILE and args.resume and args.confirm == "Confirm"
        assert guard.scope == (product, "US", args.profile_id, DAY)
        if op == "history":
            assert not guard.remaining and not guard.ids and not guard.expected
            if fault != "receipt":
                history_proof.write_bytes(proof)
        else:
            assert guard.remaining == {job["request_hash"]: 1}
            assert set(guard.ids) == {j["report_id"] for j in db.jobs.values()}
            guard.active = "campaigns"
            identity = "unrelated-id" if fault == "wrong_id" else job["report_id"]
            remote = SimpleNamespace(create_report=lambda request: {"reportId": identity})
            guard.wrap(remote).create_report(json.loads(job["request_body_json"]))
            db.jobs["campaigns"], db.attempts[job["id"]] = job, attempt
            db.rows["campaigns"] = (2, 2) if fault != "recount" else (1, 1)
        db.stages[op] = prior
        path.write_text(json.dumps(finished), encoding="utf-8")
        return dict(complete=True, requestedComplete=True, requestedStages=[op])

    if op == "history" or product == "SP":
        monkeypatch.setattr(cli, "_guarded_" + op, write)
    else:
        def runner(args, *, report_guard, connection_factory):
            def run_date(day, stages, *, resume):
                assert day == DAY and stages == ("reports",) and resume is True
                return write(args, report_guard, connection_factory)
            return SimpleNamespace(run_date=run_date), connection_factory
        monkeypatch.setattr(cli, "build_live_runner", runner)
    return trace


@pytest.mark.parametrize("product", ["SP", "SB"])
@pytest.mark.parametrize("op", ["reports", "history"])
def test_one_stage_under_native_lock_with_independent_verification(local, monkeypatch, product, op):
    trace = fake_boundary(local, monkeypatch, product, op)
    value = selection(op, product=product)
    plan = local.ads.preview(value, local.root, NOW)
    assert plan["items"][0]["state"] == "ready"
    if op == "reports":
        assert plan["items"][0]["note"].count("新建") == 1
        assert "广告活动 新建" in plan["items"][0]["note"]
    assert not trace
    result = local.ads.execute(value, local.root, NOW, plan["binding"])
    assert result and result["state"] == "succeeded"
    assert trace == ["locked", ("US", DAY, op), "unlocked"]
    assert local.ads.preview(value, local.root, NOW)["items"][0]["state"] == "skip"
    assert "private-report-" not in json.dumps(result)


@pytest.mark.parametrize("fault", ["recount", "receipt", "wrong_id", "changed", "creating"])
def test_native_change_or_missing_verification_never_succeeds(local, monkeypatch, fault):
    op = "history" if fault == "receipt" else "reports"
    trace = fake_boundary(local, monkeypatch, "SP", op, fault)
    value = selection(op)
    plan = local.ads.preview(value, local.root, NOW)
    result = local.ads.execute(value, local.root, NOW, plan["binding"])
    assert result and result["state"] == "needs_review"
    if fault in ("changed", "creating"):
        assert trace == ["locked", "unlocked"]
    else:
        assert trace == ["locked", ("US", DAY, op), "unlocked"]


@pytest.mark.parametrize("change", ["digest", "permission", "date", "operation", "task"])
def test_binding_cannot_be_reused_after_change(local, monkeypatch, change):
    value = selection()
    binding = local.ads.preview(value, local.root, NOW)["binding"]
    if change == "digest":
        binding["items"][0]["fingerprint"] = "0" * 64
    elif change == "permission":
        binding["items"][0]["scope_fingerprint"] = "1" * 64
    elif change == "date":
        value["dates"] = ["2026-11-21"]
    elif change == "operation":
        value["contents"] = ["history"]
    elif change == "task":
        value["key"] = "ads-sb-us"
    monkeypatch.setattr(local.ex, "execute_step", lambda *a, **kw: pytest.fail("Dispatched altered plan"))
    assert local.ads.execute(value, local.root, NOW, binding)["state"] == "failed"


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_preview_never_takes_or_changes_a_busy_project_lock(local, product):
    if product == "SP":
        path = local.reports / ".sp_local_sync.lock"
        native_lock = local.sp.LocalProcessLock()
    else:
        path = local.reports / "sb_daily" / ".sb_local_sync.lock"
        native_lock = local.sb.SBLocalProcessLock(path)
    with native_lock:
        before = path.stat().st_mtime_ns
        result = local.ads.preview(selection(product=product), local.root, NOW)
        assert result["items"][0]["state"] == "blocked"
        assert path.stat().st_mtime_ns == before
        assert not local.db.calls


@pytest.mark.parametrize("fault", ["missing_permit", "extra_grant", "wrong_stage", "indeterminate_idle"])
def test_inconsistent_native_permissions_cannot_be_presented_as_ready(local, monkeypatch, fault):
    inspect = local.ex.inspect_committed_scope

    def corrupt(*args, **kwargs):
        bundle = inspect(*args, **kwargs)
        grants = bundle["preview"]["private_scope"]["creation_permissions"]
        if fault == "missing_permit":
            grants.pop()
        elif fault == "extra_grant":
            grants.append("1" * 64)
        elif fault == "wrong_stage":
            bundle["preview"]["steps"] = [v for v in bundle["preview"]["steps"] if v["operation"] == "history"]
        return bundle
    monkeypatch.setattr(local.ex, "inspect_committed_scope", corrupt)
    if fault == "indeterminate_idle":
        monkeypatch.setattr(local.ex.inventory, "profile_has_creating", lambda *a, **kw: None)
    assert local.ads.preview(selection(), local.root, NOW)["items"][0]["state"] == "blocked"


def test_readonly_config_may_be_shared_with_project_checkout_only(local):
    config = local.root / "config" / "database.json"
    config.parent.mkdir()
    config.touch()
    checkout = local.root / ".worktrees" / "sample" / "config" / "database.json"
    checkout.parent.mkdir(parents=True)
    checkout.hardlink_to(config)
    assert local.ads.preview(selection(), local.root, NOW)["items"][0]["state"] == "ready"
    (local.root / "other").hardlink_to(config)
    assert local.ads.preview(selection(), local.root, NOW)["items"][0]["state"] == "blocked"


def test_linked_live_lock_is_never_opened_for_writing(local):
    folder = local.reports / "sb_daily"
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / ".sb_local_sync.lock"
    lock.write_text("held")
    (local.root / "elsewhere").hardlink_to(lock)
    item = local.ads.preview(selection(product="SB"), local.root, NOW)["items"][0]
    assert item["state"] == "blocked" and "锁" in item["note"] and lock.read_text() == "held"


@pytest.mark.parametrize("fault", ["manifest_link", "unfinished", "history_limit", "history_counts"])
def test_reject_invalid_publication_or_unsafe_history(local, fault):
    local.db, manifest, path = local.fixtures.populated(local.reports, "SP", witnessed_history=False)
    if fault == "manifest_link":
        (local.root / "other.json").hardlink_to(path)
    elif fault == "unfinished":
        (path.parent / "manifest.json.tmp").touch()
    elif fault == "history_limit":
        local.db.history = 10001
    elif fault == "history_counts":
        manifest["stages"]["history"]["data"]["savedRows"] = 1
        path.write_text(json.dumps(manifest), encoding="utf-8")
    assert local.ads.preview(selection("history"), local.root, NOW)["items"][0]["state"] == "blocked"


def test_history_grants_no_create_even_when_all_reports_are_missing(local, monkeypatch):
    trace = fake_boundary(local, monkeypatch, "SP", "history", no_reports=True)
    path = local.reports / "sp_local" / "US" / local.fixtures.PROFILE / DAY / "manifest.json"
    value = selection("history")
    plan = local.ads.preview(value, local.root, NOW)
    assert plan["items"][0]["state"] == "ready"
    assert "reporting/reports" not in "\n".join(plan["disclosure"])
    assert local.ads.execute(value, local.root, NOW, plan["binding"])["state"] == "succeeded"
    assert trace == ["locked", ("US", DAY, "history"), "unlocked"]
    assert not local.db.jobs
    assert list(json.loads(path.read_text(encoding="utf-8"))["stages"]) == ["history"]


def test_no_dispatch_when_complete_at_execution_time(local, monkeypatch):
    value = selection("reports")
    old = local.ads.preview(value, local.root, NOW)
    local.db, _, _ = local.fixtures.populated(local.reports, "SP")
    monkeypatch.setattr(local.ex, "execute_step", lambda *a, **kw: pytest.fail("Re-ran complete stage"))
    result = local.ads.execute(value, local.root, NOW, old["binding"])
    assert result["state"] == "skipped"


def test_mixed_preview_discloses_only_recoverable_content(local, monkeypatch):
    monkeypatch.setattr(sys, "path", [*sys.path, str(PORTAL / "scheduler")])
    from repairs.native import action

    local.db.stages["history"] = {"status": "FAILED"}
    plan = action(local.ads, "preview", selection("history", "reports"), local.root, NOW)
    assert [i["state"] for i in plan["items"]] == ["blocked", "ready"]
    assert "POST /reporting/reports" in "\n".join(plan["disclosure"])
    assert "POST /history" not in "\n".join(plan["disclosure"])


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_native_single_step_digest_survives_completion_of_sibling(local, monkeypatch, product):
    monkeypatch.setattr(sys, "path", [*sys.path, str(PORTAL / "scheduler")])
    from repairs.native import action

    trace = fake_boundary(local, monkeypatch, product, "reports")
    prefix = "sp_local" if product == "SP" else "sb_daily"
    path = local.reports / prefix / "US" / local.fixtures.PROFILE / DAY / "portal-evidence-v1" / "history.json"
    proof = path.read_bytes()
    path.unlink()
    combined = selection("history", "reports", product=product)
    plan = action(local.ads, "preview", combined, local.root, NOW)
    assert [i["state"] for i in plan["items"]] == ["ready", "ready"]
    path.write_bytes(proof)
    day = selection("reports", product=product)
    result = action(local.ads, "execute", day, local.root, NOW, expected=plan["items"][1]["digest"])
    assert result["state"] == "succeeded"
    assert trace == ["locked", ("US", DAY, "reports"), "unlocked"]


def test_partial_batch_uses_bounded_read_only_transactions(local):
    local.db.stages["history"] = {"status": "PARTIAL"}

    def transactions(dates):
        local.db.calls.clear()
        result = local.ads.preview(selection("history", dates=dates), local.root, NOW)
        assert all(item["state"] == "ready" for item in result["items"])
        return sum("READ ONLY" in sql for sql, _ in local.db.calls)

    assert transactions([DAY]) == transactions([DAY, "2026-11-21", "2026-11-22"])


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_legacy_empty_history_without_page_receipt_is_disclosed_separately(local, product):
    local.db, _, _ = local.fixtures.populated(local.reports, product, witnessed_history=False)
    both = selection("history", "reports", product=product)
    plan = local.ads.preview(both, local.root, NOW)
    history, reports = plan["items"]
    assert reports["state"] == "skip" and history["state"] == "ready"
    assert "0 行" in history["note"] and "凭据" in history["note"]
    assert "POST /history" in "\n".join(plan["disclosure"])
    assert "reporting/reports" not in "\n".join(plan["disclosure"])


def test_failed_history_blocks_its_own_operation_not_report_creation(local):
    local.db.stages["history"] = {"status": "FAILED"}
    history = local.ads.preview(selection("history"), local.root, NOW)
    assert history["items"][0]["state"] == "blocked" and "失败" in history["items"][0]["note"]
    assert "运行中" not in history["items"][0]["note"] and "仍在运行" not in history["items"][0]["note"]
    reports = local.ads.preview(selection("reports"), local.root, NOW)
    assert reports["items"][0]["state"] == "ready"
    assert "POST /history" not in "\n".join(reports["disclosure"])


def test_cross_stage_veto_explains_native_authorization_limit(local):
    local.db.rows["campaigns"] = (1, 0)
    result = local.ads.preview(selection("history"), local.root, NOW)
    item, = result["items"]
    assert not result["disclosure"] and item["state"] == "blocked"
    assert all(word in item["note"] for word in ("日报", "广告活动", "变更历史"))
