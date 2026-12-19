"""History is a read-only explanation of morning evidence, never a retry queue."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

import portal
from scheduler.evidence import BJ, read_cycle
from scheduler.gaps import gap_report
from scheduler.store import Store
from test_scheduler_evidence import PLAN, US, UK, SENSITIVE, digest, logs, save


NOW = datetime(2026, 12, 13, 8, tzinfo=BJ)
API = "/api/scheduler/gaps"


@pytest.fixture
def ledger(tmp_path):
    store = Store(tmp_path / "runtime")
    store.initialize()
    return store


def failed(doc, country="US", role="D-8", cause="HISTORY_SOURCE_COUNT"):
    audit = doc["countries"][country]["audit"]
    day = audit["days"][role]
    audit["complete"] = day["complete"] = False
    day["stages"]["history"].update(complete=False, status="FAILED", reason=cause)


def archive(logs, ledger, transform=None):
    key = "ads-sb-morning"
    cycle = read_cycle(logs.parent, key, PLAN, now=NOW)
    if transform:
        transform(cycle)
    with ledger.db(write=True) as db:
        ledger.remember(db, key, PLAN, NOW, cycle)


def test_window_includes_only_due_mornings_in_beijing(logs, ledger):
    before = (NOW - timedelta(hours=1, seconds=1)).astimezone(timezone.utc)
    data = gap_report(logs.parent, ledger, before)
    assert data["through"] == "2026-12-11" and data["from"] == "2026-09-13"
    assert not data["available"] and data["partial"] and not data["gaps"]
    assert data["reviewed"] == 0 and data["expected"] == 180
    path, doc = digest(logs)
    failed(doc)
    save(path, doc)
    archive(logs, ledger)
    assert gap_report(logs.parent, ledger, NOW + timedelta(days=89))["gaps"]
    assert not gap_report(logs.parent, ledger, NOW + timedelta(days=90))["gaps"]


def test_archive_cannot_be_cleared_by_other_station_day_or_product(logs, ledger):
    path, doc = digest(logs)
    doc["countries"]["UK"] = dict(doc["countries"]["UK"], state="READY",
                                  audit=deepcopy(doc["countries"]["US"]["audit"]))
    original = deepcopy(doc)
    failed(doc)
    save(path, doc)
    archive(logs, ledger)
    doc["countries"]["US"]["audit"]["days"]["D-8"]["date"] = "2026-12-11"
    save(path, doc)
    save(*digest(logs, "SP"))
    gaps = gap_report(logs.parent, ledger, NOW)["gaps"]
    assert any(g["archived"] and g["country"] == "US" and g["date"] == "2026-12-04" for g in gaps)
    save(path, original)
    assert not gap_report(logs.parent, ledger, NOW)["gaps"]


def test_latest_current_original_wins_even_if_archive_deduplicated(logs, ledger):
    path, doc = digest(logs)
    clean = deepcopy(doc)
    for record in (clean, doc, clean):
        if record is doc:
            failed(record)
        save(path, record)
        archive(logs, ledger)
    data = gap_report(logs.parent, ledger, NOW)
    assert data["reviewed"] == 1 and data["partial"] and data["available"] and not data["gaps"]
    path.write_text("{", encoding="utf-8")
    result = gap_report(logs.parent, ledger, NOW)
    assert result["partial"] and result["reviewed"] == 0 and result["available"]
    assert len(result["gaps"]) == 1
    item = result["gaps"][0]
    assert item["archived"] and item["stage"] == "变更历史" and item["reason"] == "来源数量不符"


def test_one_row_per_failed_layer_no_secrets_or_new_ids(logs, ledger):
    path, doc = digest(logs)
    audit = doc["countries"]["US"]["audit"]
    day = audit["days"]["D-1"]
    reports = day["stages"]["reports"]
    reports.update(complete=False, status="FAILED")
    audit["complete"] = day["complete"] = False
    reports["layers"]["ads"].update(complete=False, status="ORPHANED", reportId=None, reason="DNS")
    reports["layers"]["search_terms"].update(complete=False, reason="OMITTED_ROWS")
    save(path, doc)
    archive(logs, ledger)
    failed(doc, cause=SENSITIVE)
    save(path, doc)
    archive(logs, ledger)
    result = gap_report(logs.parent, ledger, NOW)
    assert len(result["gaps"]) == 3 and result["reviewed"] == 1
    rows = {item["layer"]: item for item in result["gaps"]}
    assert "解析" in rows["广告"]["reason"] and "ID" in rows["广告"]["advice"]
    assert rows["搜索词"]["reason"] == "源报表遗漏旧行"
    assert rows[""]["reason"] == "核验未通过"
    assert all(not g["archived"] and g["country"] == "US" for g in rows.values())
    assert all(s not in json.dumps(result) for s in (US, UK, "FAKE_SECRET", "private.invalid"))


@pytest.mark.parametrize("reason, label", [
    ("SQLITE_BUSY", "本地数据库锁冲突"), ("DNS", "网络域名解析失败"), ("HTTP_429", "Amazon 限流 429"),
    ("HISTORY_UNRESOLVED", "事件归属未确认"), ("STALE_STAGE", "仅有旧记录"),
])
def test_specific_advice_for_audited_history(logs, ledger, reason, label):
    path, doc = digest(logs)
    failed(doc, cause=reason)
    save(path, doc)
    item, = gap_report(logs.parent, ledger, NOW)["gaps"]
    assert item["reason"] == label and item["advice"] and item["role"] == "D-8"


def test_bad_ledger_scope_and_noncanonical_layers_never_leave_server(logs, ledger):
    path, doc = digest(logs)
    failed(doc)
    save(path, doc)
    archive(logs, ledger, lambda c: c.update(id=SENSITIVE))
    archive(logs, ledger, lambda c: c["days"][1].update(date="2026-11-11"))
    archive(logs, ledger, lambda c: c["days"][1]["stages"][1].update(label=SENSITIVE))
    path.unlink()
    data = gap_report(logs.parent, ledger, NOW)
    assert not data["gaps"] and data["partial"] and not data["available"]


def test_no_run_is_not_paused_and_does_not_clear_old_rows(logs, ledger):
    path, doc = digest(logs)
    failed(doc)
    save(path, doc)
    archive(logs, ledger)
    doc["countries"]["US"].update(state="NO_RUN")
    save(path, doc)
    result = gap_report(logs.parent, ledger, NOW)
    assert result["partial"] and {g["country"] for g in result["gaps"]} == {"US"}
    assert {(g["stage"], g["archived"]) for g in result["gaps"]} == {("晨检", False), ("变更历史", True)}


@pytest.mark.parametrize("conflict", ["missing_id", "unresolved", "mixed_bad", "missing_counts",
                                       "failed_import", "failed_status", "omitted", "stale", "error"])
def test_a_contradictory_success_cannot_retire_a_gap(logs, ledger, conflict):
    path, doc = digest(logs)
    record = deepcopy(doc)
    failed(record)
    save(path, record)
    archive(logs, ledger)
    stages = doc["countries"]["US"]["audit"]["days"]["D-8"]["stages"]
    if conflict == "missing_id":
        stages["reports"]["layers"]["ads"]["reportId"] = None
    elif conflict == "unresolved":
        stages["history"].update(unresolvedCount=2, source=0)
    elif conflict == "mixed_bad":
        stages["history"].update(unresolvedCount=2, source=1, saved=0, durable=0)
    elif conflict == "missing_counts":
        del stages["reports"]["layers"]["ads"]["durable"]
    elif conflict == "failed_import":
        stages["reports"]["layers"]["ads"]["importStatus"] = "FAILED"
    elif conflict == "failed_status":
        stages["reports"]["layers"]["ads"]["status"] = "FAILED"
    elif conflict == "omitted":
        stages["reports"]["layers"]["ads"]["reason"] = "OMITTED_ROWS"
    elif conflict == "stale":
        stages["history"]["reason"] = "STALE_STAGE"
    else:
        doc["error"] = SENSITIVE
    save(path, doc)
    report = gap_report(logs.parent, ledger, NOW)
    assert report["partial"] and report["reviewed"] == 0
    assert any(row["archived"] and row["stage"] == "变更历史" for row in report["gaps"])


def test_matching_sb_counts_keep_unassigned_events_separate(logs, ledger):
    path, doc = digest(logs)
    doc["countries"]["US"]["audit"]["days"]["D-8"]["stages"]["history"].update(
        unresolvedCount=3, source=2, saved=2, durable=2)
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN, now=NOW)
    stage = cycle["days"][1]["stages"][1]
    assert stage["status"] == "通过" and stage["unresolved"] == 3
    report = gap_report(logs.parent, ledger, NOW)
    assert report["reviewed"] == 1 and not report["gaps"]


def test_failed_recovery_shows_verified_failures_and_cannot_retire_earlier_ones(logs, ledger):
    path, doc = digest(logs)
    prior = deepcopy(doc)
    failed(prior, role="D-1")
    save(path, prior)
    archive(logs, ledger)
    failed(doc, cause="DNS")
    doc["countries"]["US"]["error"] = SENSITIVE
    save(path, doc)
    data = gap_report(logs.parent, ledger, NOW)
    assert data["partial"] and data["reviewed"] == 0
    assert {(g["role"], g["archived"]) for g in data["gaps"]} == {("D-1", True), ("D-8", False)}
    assert "待核实" in data["gaps"][1]["advice"] and "private.invalid" not in str(data)


def test_earlier_success_cannot_close_newer_archived_failure(logs, ledger):
    path, doc = digest(logs)
    record = deepcopy(doc)
    failed(record)
    save(path, record)
    archive(logs, ledger)
    doc["checkedAt"] = "2026-12-13T07:01:00+08:00"
    save(path, doc)
    report = gap_report(logs.parent, ledger, NOW)
    assert report["gaps"][0]["archived"]


def test_admin_only_no_store_no_windows_or_database_creation(logs, monkeypatch, authenticated_client):
    store = Store(logs.parent / "missing")
    monkeypatch.setattr(portal.controller, "project_dir", lambda project: logs.parent)
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: pytest.fail("native read"))
    monkeypatch.setattr(portal.app.state.scheduler_actions, "store", store)
    monkeypatch.setattr(portal.app.state.scheduler_actions, "clock", lambda: NOW)
    save(*digest(logs))
    response = authenticated_client.get(API)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["reviewed"] == 1 and response.json()["partial"]
    assert not store.path.exists()


def test_gaps_reject_anonymous_and_regular_users(client, monkeypatch):
    assert client.get(API).status_code == 401
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "regular"})
    assert client.post("/api/auth/login", json=dict(username="howgo04", password="regular")).status_code == 200
    assert client.get(API).status_code == 403
