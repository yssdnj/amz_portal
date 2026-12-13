import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from scheduled_tasks import ScheduledTaskMonitor, build_snapshot


PROJECTS = {
    "ads": {"name": "广告漏斗分析", "root": "D:/python/ads_dashboard"},
    "amazon_official_sp": {"name": "亚马逊官方SP API", "root": "D:/python/amazon_sp_api"},
    "amazon_official_ads": {"name": "亚马逊官方广告API", "root": "D:/python/amazon_ads_api"},
    "tiktok": {"name": "TikTok Shop OpenAPI", "root": "D:/python/tiktok-dev-api"},
}
NOW = datetime(2026, 11, 19, 6, 0, tzinfo=timezone.utc)


def record(name="AmazonAdsApiDailySpSync", **overrides):
    return {
        "name": name, "path": "\\", "project_ids": ["amazon_official_ads"],
        "enabled": True, "state": "Ready", "info_available": True,
        "last_run": "2026-11-18T21:00:00+08:00", "next_run": "2026-11-19T21:00:00+08:00",
        "last_result": 0, "country": "US", "product": "SP", "scripts": [],
        "triggers": [{"type": "MSFT_TaskDailyTrigger", "enabled": True,
                      "start": "2026-10-19T21:00:00+08:00", "days_interval": 1}],
        **overrides,
    }


def snapshot(records, **extra):
    return build_snapshot({"tasks": records, "time_zone": "China Standard Time", **extra}, PROJECTS, now=NOW)


def test_project_groups_and_us_uk_product_labels_are_separate():
    data = snapshot([
        record(),
        record("AmazonAdsApiDailySbSyncUK", product="SB", country="UK", enabled=False, state="Disabled", last_result=2),
        record("AmazonReportWeekly-US", path="\\AdsDashboard\\", project_ids=["ads"], product=None),
        record("Clash Verge", project_ids=[]),
    ])
    assert data["available"] and data["supported"]
    assert data["summary"] == {"total": 3, "enabled": 2, "disabled": 1, "running": 0,
                               "failed": 1, "interrupted": 0, "unknown": 0}
    ads = next(g for g in data["groups"] if g["id"] == "amazon_official_ads")
    assert [(t["product"], t["country"]) for t in ads["tasks"]] == [("SB", "UK"), ("SP", "US")]
    assert next(g for g in data["groups"] if g["id"] == "tiktok")["tasks"] == []


@pytest.mark.parametrize("code,outcome", [(0, "success"), (2, "failed"), (0xC000013A, "interrupted"),
                                         (0x41301, "running"), (0x41303, "never"), (None, "unknown")])
def test_last_result_is_not_the_enable_or_run_state(code, outcome):
    task = snapshot([record(last_result=code)])["groups"][2]["tasks"][0]
    assert task["enabled"] is True
    assert task["running"] is False
    assert task["last_outcome"] == outcome


def test_disabled_task_has_no_promised_next_run_and_keeps_last_failure():
    data = snapshot([record(enabled=False, state="Disabled", last_result=2)])
    task = data["groups"][2]["tasks"][0]
    assert task["next_run"] is None
    assert task["last_outcome"] == "failed"
    assert data["summary"]["disabled"] == data["summary"]["failed"] == 1


def test_running_never_run_and_missing_metadata_are_not_false_successes():
    data = snapshot([
        record("a", state="Running", last_result=0x41301),
        record("b", last_run=None, last_result=0),
        record("c", info_available=False, last_result=0, next_run="2026-11-19T21:00:00+08:00"),
    ])
    tasks = data["groups"][2]["tasks"]
    assert [x["last_outcome"] for x in tasks] == ["running", "never", "unknown"]
    assert data["partial"] is True
    assert data["summary"]["running"] == 1
    assert tasks[2]["next_run"] is None


def test_all_real_triggers_are_displayed_instead_of_guessing_from_task_name():
    data = snapshot([record("AmazonReportWeekly-US", project_ids=["ads"], triggers=[
        {"type": "MSFT_TaskWeeklyTrigger", "enabled": True, "start": "2026-10-30T03:00:00", "days_of_week": 32, "weeks_interval": 1},
        {"type": "MSFT_TaskBootTrigger", "enabled": True},
        {"type": "MSFT_TaskTimeTrigger", "enabled": True, "start": "2000-01-01T00:00:00", "interval": "PT5M"},
    ])])
    task = data["groups"][0]["tasks"][0]
    assert task["schedule"] == ["每周五 03:00", "开机时", "每 5 分钟"]
    assert task["purpose"] == "报表刷新"


def test_no_trigger_is_on_demand_and_service_is_not_a_data_sync():
    task = snapshot([record("AmazonAdsApi-Web", country=None, product=None, triggers=[])])["groups"][2]["tasks"][0]
    assert task["purpose"] == "网页服务"
    assert task["schedule"] == ["按需触发"]
    assert task["next_run"] is None


def test_tiktok_market_collection_has_a_specific_display_name():
    data = snapshot([record("TikTok market collect", project_ids=["tiktok"],
                            country=None, product=None, scripts=[])])
    task = next(g for g in data["groups"] if g["id"] == "tiktok")["tasks"][0]
    assert task["purpose"] == "市场数据采集"
    assert task["name"] == "TikTok market collect"
    assert task["product"] is None and task["country"] is None


@pytest.mark.parametrize("product,prefix,name", [
    ("SP", "daily_sync", "AmazonAdsApiDailySpSync"),
    ("SB", "sb_daily_sync_US_123", "AmazonAdsApiDailySbSync"),
])
def test_ads_stages_match_scheduler_start_and_expose_no_raw_fields(tmp_path, product, prefix, name):
    logs = tmp_path / "logs"
    logs.mkdir()
    doc = {"formatVersion": 1, "product": product, "countryCode": "US", "dryRun": False, "anchor": "2026-12-07",
           "runs": [
               {"role": "D-1", "date": "2026-12-06", "exitCode": 0, "result": {"requestedComplete": True, "secret": "not-public"}},
               {"role": "D-8", "date": "2026-11-29", "exitCode": 2, "result": {"status": "PARTIAL"}},
           ]}
    projects = {"amazon_official_ads": {"name": "Ads", "root": tmp_path}}
    def task():
        raw = record(name, last_result=2, product=product, last_run="2026-12-07T20:59:59+08:00")
        return build_snapshot({"tasks": [raw]}, projects)["groups"][0]["tasks"][0]
    (logs / (prefix + "_20261206_210002.summary.json")).write_text(json.dumps(doc))
    assert task()["stages"] == []
    current = logs / (prefix + "_20261207_210002.summary.json")
    current.write_text(json.dumps(doc))
    assert task()["stages"] == [{"role": "D-1", "date": "2026-12-06", "status": "success"},
                                {"role": "D-8", "date": "2026-11-29", "status": "partial"}]
    assert task()["last_outcome"] == "failed" and "not-public" not in json.dumps(task())
    current.write_text(json.dumps({**doc, "dryRun": True}))
    assert task()["stages"] == []
    current.write_text("{")
    assert task()["stages"] == []


def test_shared_task_is_counted_once_and_sensitive_action_fields_are_not_returned():
    raw = record(project_ids=["ads", "amazon_official_ads"], command="password=do-not-expose", arguments="token=private")
    data = snapshot([raw, raw])
    assert data["summary"]["total"] == 1
    assert data["groups"][-1]["id"] == "shared"
    assert "do-not-expose" not in json.dumps(data)
    assert "token=private" not in json.dumps(data)


def test_monitor_caches_one_read_only_powershell_query():
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout=json.dumps({"tasks": [record()], "time_zone": "China Standard Time"}))

    monitor = ScheduledTaskMonitor(PROJECTS, runner=run, system=lambda: "Windows")
    first = monitor.snapshot()
    assert monitor.snapshot() == first
    assert len(calls) == 1
    args, options = calls[0]
    assert "-File" in args and args[args.index("-File") + 1].endswith("scheduled_tasks.ps1")
    assert options["timeout"] == 15 and options.get("shell", False) is False


def test_cache_expires_and_disabled_trigger_does_not_promise_next_run():
    ticks = [0]
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=json.dumps({"tasks": [record(triggers=[{
            "type": "MSFT_TaskDailyTrigger", "enabled": False,
        }])]}))

    monitor = ScheduledTaskMonitor(PROJECTS, runner=run, system=lambda: "Windows", clock=lambda: ticks[0])
    data = monitor.snapshot()
    task = data['groups'][2]['tasks'][0]
    assert task['next_run'] is None
    assert '触发器已禁用' in task['schedule'][0]
    ticks[0] = 59
    monitor.snapshot()
    assert len(calls) == 1
    ticks[0] = 61
    monitor.snapshot()
    assert len(calls) == 2


def test_collection_errors_and_unsupported_platform_do_not_look_like_zero_tasks():
    def fail(*args, **kwargs):
        raise OSError("secret-internal-path")

    data = ScheduledTaskMonitor(PROJECTS, runner=fail, system=lambda: "Windows").snapshot()
    assert data["available"] is False and data["summary"] is None
    assert "secret-internal-path" not in json.dumps(data)
    unsupported = ScheduledTaskMonitor(PROJECTS, runner=fail, system=lambda: "Linux").snapshot()
    assert unsupported["supported"] is False and unsupported["summary"] is None


def test_schedule_api_requires_login_and_is_read_only(client, authenticated_client, monkeypatch):
    import portal

    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: snapshot([record()]))
    authenticated_client.post("/api/auth/logout")
    assert client.get("/api/schedules").status_code == 401
    client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"})
    response = client.get("/api/schedules")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["summary"]["total"] == 1
    assert client.post("/api/schedules").status_code == 405

