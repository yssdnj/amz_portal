import builtins
from copy import deepcopy
from dataclasses import FrozenInstanceError, fields, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID

import pytest

from backfill.catalog import task_for
from backfill.contracts import TaskSpec, selected_dates, validate_bridge_reply


NOW = datetime(2026, 11, 23, 0, 30, tzinfo=timezone.utc)
DIGEST = "a" * 64
RECORD_ID = "5f660334-e0fa-4eb0-93e3-f511d82575b2"
TASKS = (
    ("ads-sp-us", "amazon_official_ads", "\\AmazonAdsApiDailySpSync", "ads", "SP", "US", "411773750468707", "America/Los_Angeles"),
    ("ads-sp-uk", "amazon_official_ads", "\\AmazonAdsApiDailySpSyncUK", "ads", "SP", "UK", "1933207301971003", "Europe/London"),
    ("ads-sb-us", "amazon_official_ads", "\\AmazonAdsApiDailySbSync", "ads", "SB", "US", "411773750468707", "America/Los_Angeles"),
    ("ads-sb-uk", "amazon_official_ads", "\\AmazonAdsApiDailySbSyncUK", "ads", "SB", "UK", "1933207301971003", "Europe/London"),
    ("sp-api-promotions", "amazon_official_sp", "\\AmazonPromotionDailySync", "promotion", None, "US", None, "Asia/Shanghai"),
    ("sp-api-influencer-amazon", "amazon_official_sp", "\\AmazonInfluencerOrderDailySync", "influencer", None, "US", None, "Asia/Shanghai"),
)


@pytest.fixture
def projects(tmp_path):
    for name in ("amazon_ads_api", "amazon_sp_api"):
        project = tmp_path / name
        (project / ".venv" / "Scripts").mkdir(parents=True)
        (project / ".venv" / "Scripts" / "python.exe").touch()
        (project / "scripts").mkdir()
        (project / "scripts" / "portal_backfill.py").touch()
    return tmp_path


@pytest.fixture
def task(projects):
    return task_for("ads-sp-us", projects, {})


def reply(task):
    return {
        "protocol": 1,
        "task_key": task.key,
        "checked_at_utc": "2026-11-23T00:30:00Z",
        "days": [{
            "date": "2026-11-20", "state": "missing",
            "counts": {"source": None, "saved": 0, "durable": 0},
            "evidence": [{"key": "campaigns", "state": "unknown", "error_codes": ["NO_EVIDENCE"]}],
        }],
        "steps": [{"operation": "reports", "dates": ["2026-11-20"], "state": "queued"}],
        "disclosure": [{
            "method": "POST", "path": "/reporting/reports", "query": {},
            "region": "NA", "marketplace": None, "environment": "production",
            "purpose": "create_report", "dates": ["2026-11-20"],
            "sensitive_fields": [], "storage": ["sp_report_jobs", "project_artifacts"],
        }],
        "scope_digest": DIGEST,
        "private_scope": {"identities": [{
            "product": task.product, "country": task.country, "profile_id": task.profile_id,
            "date": "2026-11-20", "report_key": "campaigns", "spec_version": 1,
            "request_hash": DIGEST,
        }], "creation_permissions": [DIGEST]},
        "error_codes": [],
    }


def test_account_date_and_maximum_range():
    assert selected_dates("2026-11-20", "2026-11-21", country="US", now_utc=NOW) == ("2026-11-20", "2026-11-21")
    with pytest.raises(ValueError):
        selected_dates("2026-11-22", "2026-11-22", country="US", now_utc=NOW)
    with pytest.raises(ValueError):
        selected_dates("2026-10-01", "2026-11-01", country="UK", now_utc=NOW)
    dates = selected_dates("2026-10-01", "2026-10-31", country="UK", now_utc=NOW)
    assert len(dates) == 31
    assert dates[0] == "2026-10-01" and dates[-1] == "2026-10-31"


def test_leap_year_and_cross_month_dates_are_inclusive():
    assert selected_dates("2024-02-28", "2024-03-01", country="UK", now_utc=NOW) == (
        "2024-02-28", "2024-02-29", "2024-03-01",
    )


@pytest.mark.parametrize("country,now,last_day,today", [
    ("US", datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc), "2026-03-06", "2026-03-07"),
    ("US", datetime(2026, 3, 9, 7, 30, tzinfo=timezone.utc), "2026-03-08", "2026-03-09"),
    ("US", datetime(2026, 11, 1, 7, 30, tzinfo=timezone.utc), "2026-10-31", "2026-11-01"),
    ("US", datetime(2026, 11, 2, 7, 30, tzinfo=timezone.utc), "2026-10-31", "2026-11-01"),
    ("UK", datetime(2026, 3, 29, 23, 30, tzinfo=timezone.utc), "2026-03-29", "2026-03-30"),
    ("UK", datetime(2026, 10, 25, 23, 30, tzinfo=timezone.utc), "2026-10-24", "2026-10-25"),
])
def test_dst_changes_use_account_midnight(country, now, last_day, today):
    assert selected_dates(last_day, last_day, country=country, now_utc=now) == (last_day,)
    with pytest.raises(ValueError):
        selected_dates(today, today, country=country, now_utc=now)


@pytest.mark.parametrize("start,end", [
    ("2026-11-21", "2026-11-20"), ("2026-02-29", "2026-03-01"),
    ("20261120", "2026-11-20"), ("2026-W47-5", "2026-11-20"),
    ("2026-1-01", "2026-11-20"), (" 2026-11-20", "2026-11-20"),
    ("2026-11-20", "2026-11-20T00:00:00Z"),
    (["2026-11-20", "2026-11-22"], "2026-11-22"),
    (None, "2026-11-20"), (True, "2026-11-20"),
])
def test_date_range_rejects_noncanonical_or_discrete_inputs(start, end):
    with pytest.raises(ValueError):
        selected_dates(start, end, country="UK", now_utc=NOW)


@pytest.mark.parametrize("country", ["CA", "us", "GB", "", None, ["US"]])
def test_unknown_country_is_rejected(country):
    with pytest.raises(ValueError):
        selected_dates("2026-11-20", "2026-11-20", country=country, now_utc=NOW)


@pytest.mark.parametrize("now", [datetime(2026, 11, 23), None, "2026-11-23T00:30:00Z"])
def test_clock_must_be_an_aware_datetime(now):
    with pytest.raises(ValueError):
        selected_dates("2026-11-20", "2026-11-20", country="US", now_utc=now)


def test_aware_clock_uses_instant_not_machine_timezone():
    now = NOW.astimezone(timezone(timedelta(hours=8)))
    assert selected_dates("2026-11-22", "2026-11-22", country="UK", now_utc=now) == ("2026-11-22",)


@pytest.mark.parametrize("expected", TASKS, ids=[row[0] for row in TASKS])
def test_catalog_preserves_fixed_task_identity(projects, expected):
    task = task_for(expected[0], projects, {})
    assert isinstance(task, TaskSpec)
    assert tuple(getattr(task, field.name) for field in fields(task)[:8]) == expected
    assert [field.name for field in fields(task)] == [
        "key", "project_id", "task_id", "kind", "product", "country", "profile_id", "timezone",
        "project_dir", "python_executable", "bridge_script",
    ]
    project_name = "amazon_ads_api" if task.kind == "ads" else "amazon_sp_api"
    assert task.project_dir == (projects / project_name).resolve()
    assert task.python_executable == (task.project_dir / ".venv" / "Scripts" / "python.exe").resolve()
    assert task.bridge_script == (task.project_dir / "scripts" / "portal_backfill.py").resolve()
    assert task.bridge_files_available is True
    with pytest.raises(FrozenInstanceError):
        task.key = "other"


@pytest.mark.parametrize("change", [{"kind": "shell"}, {"profile_id": 123}, {"country": []}])
def test_task_spec_rejects_invalid_field_types_or_kind(task, change):
    with pytest.raises(ValueError):
        replace(task, **change)


@pytest.mark.parametrize("key", [
    "ads-sp-us; calc.exe", "../ads-sp-us", "\\AmazonAdsApiDailySpSync",
    "ADS-SP-US", "tiktok", "amazon_official_ads", "", None, ["ads-sp-us"],
])
def test_unknown_task_never_inspects_paths(monkeypatch, projects, key):
    def forbidden(*args, **kwargs):
        pytest.fail("Unknown tasks must fail before filesystem inspection")
    monkeypatch.setattr(Path, "resolve", forbidden)
    with pytest.raises(ValueError):
        task_for(key, projects, {})


def test_directory_overrides_follow_service_controller_environment_keys(projects, monkeypatch):
    actual = projects / "amazon_ads_api"
    inspected = []
    is_file = Path.is_file

    def inspect(path):
        inspected.append(path)
        return is_file(path)

    monkeypatch.setattr(Path, "is_file", inspect)
    monkeypatch.chdir(projects)
    task = task_for("ads-sp-us", projects / "does-not-exist", {
        "PORTAL_AMAZON_OFFICIAL_ADS_DIR": "amazon_ads_api",
        "ads-sp-us": "ignored", "PORTAL_ADS_DIR": "ignored",
    })
    assert task.key == "ads-sp-us"
    assert task.bridge_files_available is True
    assert inspected == [
        (actual / ".venv" / "Scripts" / "python.exe").resolve(),
        (actual / "scripts" / "portal_backfill.py").resolve(),
    ]
    assert all(path.is_absolute() for path in inspected)


@pytest.mark.parametrize("missing", [".venv/Scripts/python.exe", "scripts/portal_backfill.py"])
def test_missing_fixed_bridge_files_preserve_identity_without_fallback(projects, missing):
    (projects / "amazon_ads_api" / missing).unlink()
    task = task_for("ads-sp-us", projects, {})
    assert task.key == "ads-sp-us"
    assert task.bridge_files_available is False
    assert task.python_executable == (projects / "amazon_ads_api" / ".venv" / "Scripts" / "python.exe").resolve()
    assert task.bridge_script == (projects / "amazon_ads_api" / "scripts" / "portal_backfill.py").resolve()


def test_missing_project_is_distinct_from_unknown_task(tmp_path):
    task = task_for("ads-sp-us", tmp_path / "future-projects", {})
    assert task.key == "ads-sp-us"
    assert task.bridge_files_available is False
    with pytest.raises(ValueError):
        task_for("unknown", tmp_path / "future-projects", {})


def test_resolved_bridge_path_cannot_escape_selected_project(projects, monkeypatch):
    resolve = Path.resolve
    fixed_script = projects / "amazon_ads_api" / "scripts" / "portal_backfill.py"

    def redirected(path, *args, **kwargs):
        if path == fixed_script:
            return projects / "elsewhere" / "portal_backfill.py"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirected)
    with pytest.raises(ValueError):
        task_for("ads-sp-us", projects, {})


def test_contracts_do_not_import_portal_or_read_project_files(projects, monkeypatch):
    # The shared fixtures already loaded portal. Check module imports in a clean interpreter.
    subprocess.run([sys.executable, "-B", "-c",
                    "import sys, backfill.catalog, backfill.contracts; assert 'portal' not in sys.modules"],
                   cwd=Path(__file__).resolve().parents[1], check=True)
    monkeypatch.delitem(sys.modules, "portal", raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Contracts may inspect existence, never open project files")
    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    task = task_for("ads-sp-us", projects, {})
    assert task.bridge_files_available is True
    assert validate_bridge_reply(reply(task), task=task)["task_key"] == "ads-sp-us"
    assert "portal" not in sys.modules


def test_valid_reply_is_a_detached_plain_json_dictionary(task):
    payload = reply(task)
    validated = validate_bridge_reply(payload, task=task)
    assert validated == payload
    validated["private_scope"]["identities"].clear()
    assert len(payload["private_scope"]["identities"]) == 1


@pytest.mark.parametrize("state", ["complete", "partial", "missing", "blocked", "unknown", "not_available"])
def test_all_day_states_are_accepted(task, state):
    payload = reply(task)
    payload["days"][0]["state"] = state
    assert validate_bridge_reply(payload, task=task)["days"][0]["state"] == state


@pytest.mark.parametrize("state", ["queued", "running", "waiting", "succeeded", "partial", "failed", "needs_review", "cancelled"])
def test_all_run_states_are_accepted_for_steps(task, state):
    payload = reply(task)
    payload["steps"][0]["state"] = state
    assert validate_bridge_reply(payload, task=task)["steps"][0]["state"] == state


@pytest.mark.parametrize("key,operation", [
    ("ads-sb-uk", "history"), ("sp-api-promotions", "promotions"),
    ("sp-api-influencer-amazon", "influencer"),
])
def test_kind_specific_operations_and_private_record_scope(projects, key, operation):
    task = task_for(key, projects, {})
    payload = reply(task)
    payload["steps"][0]["operation"] = operation
    if task.kind == "influencer":
        payload["days"] = []
        payload["steps"][0]["dates"] = []
        payload["disclosure"][0]["dates"] = []
        payload["private_scope"] = {"records": [{
            "record_id": RECORD_ID, "version": 3, "identity_digest": DIGEST,
        }], "record_ids": [RECORD_ID]}
    assert validate_bridge_reply(payload, task=task) == payload


def test_empty_unavailable_reply_is_not_fabricated_success(task):
    payload = reply(task)
    payload.update(days=[], steps=[], disclosure=[], private_scope={}, error_codes=["BRIDGE_UNAVAILABLE"])
    assert validate_bridge_reply(payload, task=task) == payload


@pytest.mark.parametrize("path,value", [
    (("protocol",), True), (("protocol",), 1.0), (("protocol",), 2),
    (("task_key",), "ads-sp-uk"), (("checked_at_utc",), "2026-11-23T08:30:00+08:00"),
    (("checked_at_utc",), "2026-11-23T00:30:00"), (("checked_at_utc",), "20261123T003000Z"),
    (("scope_digest",), "A" * 64), (("scope_digest",), "not-a-digest"),
    (("days",), {}), (("days", 0, "date"), "20261120"),
    (("days", 0, "state"), "succeeded"), (("steps", 0, "state"), "complete"),
    (("days", 0, "counts", "saved"), True), (("days", 0, "counts", "saved"), -1),
    (("days", 0, "counts", "saved"), 1.5), (("days", 0, "counts", "saved"), 2**63),
    (("days", 0, "counts", "saved"), float("nan")),
    (("steps", 0, "operation"), "shell"), (("steps", 0, "operation"), "promotions"),
    (("steps", 0, "dates"), ["2026-11-19"]),
    (("steps", 0, "dates"), ["2026-11-20", "2026-11-20"]),
    (("private_scope", "identities", 0, "profile_id"), "1933207301971003"),
    (("private_scope", "identities", 0, "country"), "UK"),
    (("private_scope", "identities", 0, "product"), "SB"),
    (("private_scope", "identities", 0, "spec_version"), True),
    (("private_scope", "creation_permissions"), ["not-a-digest"]),
    (("error_codes",), ["password=secret"]), (("error_codes",), "UNKNOWN"),
    (("disclosure", 0, "path"), "https://example.invalid/download?token=secret"),
    (("disclosure", 0, "path"), "/reports/../secrets"),
    (("disclosure", 0, "method"), "DELETE"),
    (("disclosure", 0, "storage"), ["D:\\project\\.env"]),
    (("disclosure", 0, "query"), {"profile_id": "wrong"}),
    (("disclosure", 0, "query"), {"start_date": "2026-11-19"}),
])
def test_malformed_bridge_values_are_rejected(task, path, value):
    payload = reply(task)
    parent = payload
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("path,field", [
    ((), "password"), (("days", 0), "order_number"),
    (("days", 0, "counts"), "access_token"),
    (("days", 0, "evidence", 0), "raw_response"),
    (("steps", 0), "command"), (("disclosure", 0), "download_url"),
    (("disclosure", 0, "query"), "access_token"),
    (("private_scope",), "credentials"),
    (("private_scope", "identities", 0), "order_id"),
])
def test_unexpected_fields_are_rejected_at_every_boundary(task, path, field):
    payload = reply(task)
    target = payload
    for key in path:
        target = target[key]
    target[field] = "SECRET_MARKER"
    with pytest.raises(ValueError) as error:
        validate_bridge_reply(payload, task=task)
    assert "SECRET_MARKER" not in str(error.value)


@pytest.mark.parametrize("field", [
    "protocol", "task_key", "checked_at_utc", "days", "steps", "disclosure",
    "scope_digest", "private_scope", "error_codes",
])
def test_all_envelope_fields_are_required(task, field):
    payload = reply(task)
    del payload[field]
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("payload", [None, [], "{}", b"{}", {"protocol": 1}])
def test_nonobject_or_incomplete_envelopes_are_rejected(task, payload):
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_duplicate_or_unsorted_days_are_rejected(task):
    payload = reply(task)
    payload["days"].append(deepcopy(payload["days"][0]))
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)
    payload["days"][1]["date"] = "2026-11-19"
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_discrete_dates_are_preserved_without_filling_gaps(task):
    payload = reply(task)
    payload["days"].append({"date": "2026-11-22", "state": "unknown"})
    payload["steps"][0]["dates"].append("2026-11-22")
    result = validate_bridge_reply(payload, task=task)
    assert result["steps"][0]["dates"] == ["2026-11-20", "2026-11-22"]
    assert len(result["days"]) == 2


@pytest.mark.parametrize("field,limit", [("days", 31), ("steps", 62), ("disclosure", 64)])
def test_bridge_array_limits(task, field, limit):
    payload = reply(task)
    payload[field] = payload[field] * (limit + 1)
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_step_batches_cannot_exceed_two_dates(task):
    payload = reply(task)
    payload["days"] = [{"date": day, "state": "missing"} for day in (
        "2026-11-18", "2026-11-19", "2026-11-20",
    )]
    payload["steps"][0]["dates"] = [day["date"] for day in payload["days"]]
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_repeated_operation_date_cannot_schedule_duplicate_work(task):
    payload = reply(task)
    payload["steps"].append(deepcopy(payload["steps"][0]))
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)
    payload["steps"][1]["operation"] = "history"
    assert len(validate_bridge_reply(payload, task=task)["steps"]) == 2


@pytest.mark.parametrize("record_ids,records", [
    ([RECORD_ID], []),
    ([], [{"record_id": RECORD_ID, "version": 1, "identity_digest": DIGEST}]),
])
def test_parallel_private_record_representations_must_agree(task, record_ids, records):
    payload = reply(task)
    payload["private_scope"] = {"record_ids": record_ids, "records": records}
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("record", [
    {"record_id": "ORDER-123", "version": 1, "identity_digest": DIGEST},
    {"record_id": RECORD_ID, "version": -1, "identity_digest": DIGEST},
    {"record_id": RECORD_ID, "version": True, "identity_digest": DIGEST},
    {"record_id": RECORD_ID, "version": 1, "identity_digest": DIGEST, "order_id": "SECRET_MARKER"},
])
def test_private_record_scope_rejects_pii_and_invalid_versions(task, record):
    payload = reply(task)
    payload["private_scope"] = {"records": [record]}
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_reply_byte_limit_rejects_an_otherwise_valid_large_scope(task):
    payload = reply(task)
    evidence = [{
        "key": f"layer_{index}", "state": "unknown",
        "error_codes": [f"E_{code:02}_" + "A" * 59 for code in range(32)],
        "counts": {key: 2**63 - 1 for key in (
            "source", "saved", "durable", "matching", "records", "orders", "order_time", "tracking",
        )},
    } for index in range(32)]
    payload["days"] = [{
        "date": f"2026-10-{day:02}", "state": "unknown", "evidence": evidence,
    } for day in range(1, 32)]
    payload["steps"] = []
    payload["disclosure"] = []
    payload["private_scope"] = {"records": [{
        "record_id": str(UUID(int=index + 1)), "version": 1, "identity_digest": DIGEST,
    } for index in range(10000)]}
    payload["private_scope"]["record_ids"] = [record["record_id"] for record in payload["private_scope"]["records"]]
    # Both halves are valid independently; together they cross the wire limit.
    only_days = deepcopy(payload)
    only_days["private_scope"] = {}
    assert len(validate_bridge_reply(only_days, task=task)["days"]) == 31
    only_records = deepcopy(payload)
    only_records["days"] = []
    assert len(validate_bridge_reply(only_records, task=task)["private_scope"]["records"]) == 10000
    assert len(json.dumps(payload, separators=(",", ":")).encode("utf-8")) > 4 * 1024 * 1024
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_non_json_values_and_cycles_are_safely_rejected(task):
    payload = reply(task)
    payload["private_scope"]["records"] = [object()]
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)
    payload = reply(task)
    payload["private_scope"]["cycle"] = payload
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.fixture(params=[
    {
        "reportType": "GET_COUPON_PERFORMANCE_REPORT",
        "marketplaceIds": ["ATVPDKIKX0DER"],
        "reportOptions": {
            "couponStartDateFrom": "2024-11-22T18:30:17Z",
            "couponStartDateTo": "2026-11-22T18:00:17Z",
        },
    },
    {
        "reportType": "GET_PROMOTION_PERFORMANCE_REPORT",
        "marketplaceIds": ["ATVPDKIKX0DER"],
        "reportOptions": {
            "promotionStartDateFrom": "2024-11-22T18:30:17Z",
            "promotionStartDateTo": "2026-11-22T18:00:17Z",
        },
    },
], ids=["coupon", "promotion"])
def promotion_disclosure(projects, request):
    task = task_for("sp-api-promotions", projects, {})
    payload = reply(task)
    payload["days"] = [{"date": "2026-11-23", "state": "missing"}]
    payload["steps"] = [{"operation": "promotions", "dates": ["2026-11-23"]}]
    payload["private_scope"] = {}
    payload["disclosure"][0].update(
        path="/reports/2021-06-30/reports", marketplace="ATVPDKIKX0DER",
        dates=["2026-11-23"], storage=["promotion_snapshots"],
        request_body=deepcopy(request.param),
    )
    return task, payload


def test_native_promotion_body_preserves_selection_bounds_separate_from_observation(promotion_disclosure):
    task, payload = promotion_disclosure
    expected_body = deepcopy(payload["disclosure"][0]["request_body"])
    result = validate_bridge_reply(payload, task=task)
    assert result["disclosure"][0]["request_body"] == expected_body
    assert result["disclosure"][0]["query"] == {}
    assert result["disclosure"][0]["dates"] == ["2026-11-23"]
    assert list(result["disclosure"][0]["request_body"]["reportOptions"].values()) == [
        "2024-11-22T18:30:17Z", "2026-11-22T18:00:17Z",
    ]


@pytest.mark.parametrize("start,end", [
    ("2026-11-22T18:00:17Z", "2026-11-22T18:00:17Z"),
    ("2026-11-22T18:00:17.100000+00:00", "2026-11-22T18:00:17.2Z"),
])
def test_native_promotion_body_accepts_equal_or_precise_utc_bounds(promotion_disclosure, start, end):
    task, payload = promotion_disclosure
    options = payload["disclosure"][0]["request_body"]["reportOptions"]
    from_key, to_key = options
    options.update({from_key: start, to_key: end})
    assert validate_bridge_reply(payload, task=task)["disclosure"][0]["request_body"]["reportOptions"] == options


@pytest.mark.parametrize("start,end", [
    ("2026-11-22T18:00:18Z", "2026-11-22T18:00:17Z"),
    ("2026-11-22T18:00:17.2Z", "2026-11-22T18:00:17.100000+00:00"),
    ("2026-11-22", "2026-11-22T18:00:17Z"),
    ("2026-11-22T18:00:17", "2026-11-22T18:00:17Z"),
    ("2026-11-22T18:00:17+08:00", "2026-11-22T18:00:17Z"),
    ("20261122T180017Z", "2026-11-22T18:00:17Z"),
    ("2026-02-30T18:00:17Z", "2026-11-22T18:00:17Z"),
    ("2026-11-22T18:00Z", "2026-11-22T18:00:17Z"),
    (None, "2026-11-22T18:00:17Z"),
    (True, "2026-11-22T18:00:17Z"),
    ("2026-11-22T18:00:17Z", "2026-11-23"),
    ("2026-11-22T18:00:17Z", "2026-11-23T18:00:17+08:00"),
])
def test_native_promotion_body_rejects_bad_utc_bounds(promotion_disclosure, start, end):
    task, payload = promotion_disclosure
    options = payload["disclosure"][0]["request_body"]["reportOptions"]
    from_key, to_key = options
    options.update({from_key: start, to_key: end})
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("path,value", [
    ((), None), ((), []),
    (("reportType",), "GET_ORDERS_DATA"), (("reportType",), ["GET_COUPON_PERFORMANCE_REPORT"]),
    (("marketplaceIds",), ["A1F83G8C2ARO7P"]), (("marketplaceIds",), []),
    (("marketplaceIds",), ["ATVPDKIKX0DER", "ATVPDKIKX0DER"]),
    (("marketplaceIds",), "ATVPDKIKX0DER"),
    (("reportOptions",), []),
    (("reportOptions", "access_token"), "SECRET_MARKER"),
    (("reportOptions", "dataStartTime"), "2024-11-22T18:30:17Z"),
    (("access_token",), "SECRET_MARKER"), (("report_type",), "GET_COUPON_PERFORMANCE_REPORT"),
])
def test_native_promotion_body_rejects_wrong_shapes_and_extra_fields(promotion_disclosure, path, value):
    task, payload = promotion_disclosure
    disclosure = payload["disclosure"][0]
    if not path:
        disclosure["request_body"] = value
    else:
        target = disclosure["request_body"]
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    with pytest.raises(ValueError) as error:
        validate_bridge_reply(payload, task=task)
    assert "SECRET_MARKER" not in str(error.value)


@pytest.mark.parametrize("field", ["reportType", "marketplaceIds", "reportOptions"])
def test_native_promotion_body_requires_exact_native_fields(promotion_disclosure, field):
    task, payload = promotion_disclosure
    del payload["disclosure"][0]["request_body"][field]
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_native_promotion_body_requires_the_report_type_option_pair(promotion_disclosure):
    task, payload = promotion_disclosure
    body = payload["disclosure"][0]["request_body"]
    body["reportType"] = (
        "GET_PROMOTION_PERFORMANCE_REPORT" if body["reportType"] == "GET_COUPON_PERFORMANCE_REPORT"
        else "GET_COUPON_PERFORMANCE_REPORT"
    )
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("change", [
    "missing_from", "missing_to", "mixed_pair", "extra_pair",
])
def test_native_promotion_body_rejects_incomplete_or_mixed_options(promotion_disclosure, change):
    task, payload = promotion_disclosure
    body = payload["disclosure"][0]["request_body"]
    options = body["reportOptions"]
    from_key, to_key = options
    if change == "missing_from":
        del options[from_key]
    elif change == "missing_to":
        del options[to_key]
    else:
        other = "promotion" if from_key.startswith("coupon") else "coupon"
        options[f"{other}StartDateTo"] = options[to_key]
        if change == "mixed_pair":
            del options[to_key]
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("field,value", [
    ("method", "GET"), ("path", "/reporting/reports"),
    ("region", "EU"), ("marketplace", "A1F83G8C2ARO7P"), ("marketplace", None),
])
def test_native_promotion_body_is_restricted_to_the_us_creation_context(promotion_disclosure, field, value):
    task, payload = promotion_disclosure
    payload["disclosure"][0][field] = value
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


@pytest.mark.parametrize("kind,country", [("ads", "US"), ("influencer", "US"), ("promotion", "UK")])
def test_native_promotion_body_is_restricted_to_promotion_us_tasks(promotion_disclosure, kind, country):
    task, payload = promotion_disclosure
    task = replace(task, kind=kind, country=country)
    payload["steps"] = []
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)


def test_native_promotion_body_cannot_be_passed_as_query_options(promotion_disclosure):
    task, payload = promotion_disclosure
    disclosure = payload["disclosure"][0]
    disclosure["query"] = disclosure.pop("request_body")
    with pytest.raises(ValueError):
        validate_bridge_reply(payload, task=task)
