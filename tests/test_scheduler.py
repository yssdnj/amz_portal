"""The six Ads tasks are an admin-only, read-only projection of local evidence."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
import portal
from scheduled_tasks import build_snapshot

NOW = datetime.fromisoformat("2026-12-13T22:09:00+08:00")
API = "/api/scheduler"
PROJECT = "amazon_official_ads"
TASKS = (
    ("ads-sp-us", "AmazonAdsApiDailySpSync", 21),
    ("ads-sp-uk", "AmazonAdsApiDailySpSyncUK", 15),
    ("ads-sp-morning", "AmazonAdsApiSpMorningCheckAndRecovery", 7),
    ("ads-sb-us", "AmazonAdsApiDailySbSync", 22),
    ("ads-sb-uk", "AmazonAdsApiDailySbSyncUK", 16),
    ("ads-sb-morning", "AmazonAdsApiSbMorningCheckAndRecovery", 7),
)


def test_admin_only_no_anonymous_data(client, monkeypatch):
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: pytest.fail("unauthorized read"))
    paths = [API + "/overview", API + "/tasks/ads-sp-morning/cycles", API + "/cycles/ads-sp-us.2026-12-13"]
    for path in paths:
        assert client.get(path).status_code == 401
    headers = {"x-forwarded-prefix": "/amazon"}
    assert client.get("/scheduler", headers=headers, follow_redirects=False).headers["location"] == "/amazon/scheduler/"
    assert client.get("/scheduler/", headers=headers, follow_redirects=False).headers["location"] == "/amazon/login?next=/amazon/scheduler/"
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "limited")
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "regular"})
    for who, password in (("howgo04", "regular"), ("howgo05", "limited")):
        assert client.post("/api/auth/login", json=dict(username=who, password=password)).status_code == 200
        for path in [*paths, "/scheduler/", "/scheduler/static/scheduler.js"]:
            assert client.get(path).status_code == 403
        assert "../scheduler/" not in client.get("/console/").text


def test_console_has_readonly_entry(authenticated_client):
    client = authenticated_client
    assert 'href="../scheduler/"' in client.get("/console/").text
    page = client.get("/scheduler/")
    assert page.status_code == 200 and "static/scheduler.js" in page.text
    assert page.headers["cache-control"] == "no-store"
    for name in ("scheduler.js", "scheduler.css"):
        assert client.get("/scheduler/static/" + name).status_code == 200
    assert client.post(API + "/overview").status_code == 405
    # P2 registers the route but never processes a confirmation without origin and CSRF.
    assert client.post(API + "/actions/confirm").status_code == 403


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    from scheduler import overview
    tasks = [dict(name=name, path="\\", project_ids=[PROJECT], ads_key=key,
                  enabled="uk" not in key, state="Disabled" if "uk" in key else "Ready",
                  last_run=f"2026-12-13T{hour:02d}:00:00+08:00", info_available=True,
                  next_run=f"2026-12-14T{hour:02d}:00:00+08:00",
                  last_result=0x41303 if hour == 7 else 0, restart_count=2,
                  restart_interval="PT15M" if hour == 7 else "PT1H",
                  triggers=[dict(type="MSFT_TaskDailyTrigger", enabled=True, days_interval=1,
                                 start=f"2026-10-01T{hour:02d}:00:00+08:00")])
             for key, name, hour in TASKS]
    tasks.append(dict(tasks[0], ads_key=None, name="AmazonAdsApi-Web"))
    data = SimpleNamespace(tasks=tasks, active=set(), now=NOW, stamp=NOW)
    monkeypatch.setattr(overview, "now_bj", lambda: data.now)
    monkeypatch.setattr(overview, "active_runs", lambda root: data.active)
    monkeypatch.setattr(portal.controller, "project_dir", lambda name: tmp_path)
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: build_snapshot(
        {"tasks": tasks}, {PROJECT: {"name": "Ads", "root": str(tmp_path)}}, data.stamp))
    return data


def get_overview(client, query=""):
    response = client.get(API + "/overview" + query)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    return data, {t["key"]: t for group in data["groups"] for t in group["tasks"]}


def test_six_tasks_child_survives_wrapper_and_cross_midnight(inventory, authenticated_client):
    inventory.tasks[3]["last_result"] = 0xC000013A
    inventory.active.add(("ads-sb-us", NOW.date()))
    data, by_key = get_overview(authenticated_client)
    assert [group["product"] for group in data["groups"]] == ["SP", "SB"]
    assert data["planned"] == "2026-12-13" and not data["stale"]
    assert set(by_key) == {key for key, _, _ in TASKS}
    assert sum(t["enabled"] for t in by_key.values()) == 4
    assert by_key["ads-sb-us"]["execution"] == "外层中断，业务仍在运行"
    assert by_key["ads-sb-us"]["cycle"]["execution"] == "外层中断，业务仍在运行"
    assert by_key["ads-sb-us"]["cycle"]["data"] == "待核验"
    assert by_key["ads-sp-morning"]["last_run"] is None
    assert by_key["ads-sp-morning"]["cycle"]["execution"] == "未到期"
    assert by_key["ads-sp-morning"]["cycle"]["data"] == "—"
    assert by_key["ads-sp-uk"]["next_run"] is None
    inventory.now = inventory.stamp = NOW + timedelta(hours=8)
    assert get_overview(authenticated_client)[0]["planned"] == "2026-12-13"
    _, earlier = get_overview(authenticated_client, "?planned=2026-12-12")
    assert earlier["ads-sb-us"]["cycle"]["execution"] != "外层中断，业务仍在运行"
    assert earlier["ads-sb-us"]["execution"] == "外层中断，业务仍在运行"
    old = authenticated_client.get("/api/schedules").json()["groups"][0]["tasks"]
    item = next(t for t in old if t["name"] == TASKS[2][1])
    assert item["purpose"] == "晨检与补拉" and item["id"] == "\\" + item["name"]


def test_active_lacks_summary_is_not_a_data_error(inventory, authenticated_client, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "daily_sync_20261213_210002.log").write_text(
        "Windows scheduled task started: 2026-12-13 21:00:02 +08:00\nCountry code: US\n"
        "Profile ID: 411773750468707\nReports only: False\nReport date: 2026-12-12\n"
        "D-8 refresh date (Reports + History only): 2026-12-05\n", encoding="utf-8")
    inventory.active.add(("ads-sp-us", NOW.date()))
    _, rows = get_overview(authenticated_client)
    cycle = rows["ads-sp-us"]["cycle"]
    assert cycle["execution"] == "运行中" and cycle["data"] == "待核验"
    assert len(cycle["attempts"]) == 1 and not cycle["issues"]


def test_failure_is_not_a_retry_without_retry_evidence(inventory, authenticated_client):
    row = inventory.tasks[0]
    row.update(last_result=2, next_run="2026-12-13T22:50:00+08:00")
    assert get_overview(authenticated_client)[1]["ads-sp-us"]["execution"] == "等待重试"
    row.update(next_run="2026-12-14T21:00:00+08:00")
    assert get_overview(authenticated_client)[1]["ads-sp-us"]["execution"] == "待核实"


def test_new_windows_run_needs_its_own_evidence(inventory, authenticated_client, monkeypatch):
    from scheduler import overview
    cycle = get_overview(authenticated_client)[1]["ads-sp-us"]["cycle"]
    assert cycle["execution"] == "待核实" and cycle["data"] == "证据不足"
    inventory.tasks[0].update(last_run="2026-12-13T22:00:00+08:00")
    reader = overview.read_cycle

    def with_previous_attempt(root, key, planned, **kwargs):
        result = reader(root, key, planned, **kwargs)
        if key == "ads-sp-us":
            result.update(execution="已结束", data="完整", days=[{"status": "完整"}],
                          attempts=[{"started": "2026-12-13T21:00:02+08:00"}])
        return result
    monkeypatch.setattr(overview, "read_cycle", with_previous_attempt)
    cycle = get_overview(authenticated_client)[1]["ads-sp-us"]["cycle"]
    assert cycle["execution"] == "待核实" and cycle["data"] == "证据不足"
    assert not cycle["days"] and len(cycle["attempts"]) == 1 and cycle["issues"]


def test_interruption_from_previous_plan_does_not_color_live_child(inventory, authenticated_client):
    inventory.tasks[3].update(last_result=0xC000013A, last_run="2026-12-12T22:00:00+08:00")
    inventory.active.add(("ads-sb-us", NOW.date()))
    assert get_overview(authenticated_client)[1]["ads-sb-us"]["execution"] == "运行中"


def test_old_paused_cycle_only_inferred_from_dated_audit(inventory, authenticated_client, monkeypatch):
    from scheduler import overview
    reader = overview.read_cycle
    def with_audit(root, key, planned, **kwargs):
        result = reader(root, key, planned, **kwargs)
        if key == "ads-sb-morning":
            result["countries"].update(UK="已跳过", US="未触发")
        return result
    monkeypatch.setattr(overview, "read_cycle", with_audit)
    _, rows = get_overview(authenticated_client, "?planned=2026-12-12")
    assert rows["ads-sb-uk"]["cycle"]["execution"] == "已跳过"
    assert rows["ads-sb-us"]["cycle"]["execution"] == "未触发"
    assert rows["ads-sp-uk"]["cycle"]["execution"] == "待核实"


def test_morning_windows_trigger_without_audit(inventory, authenticated_client):
    inventory.tasks[2].update(last_result=0)
    _, rows = get_overview(authenticated_client, "?planned=2026-12-12")
    record = rows["ads-sp-morning"]["cycle"]
    assert record["execution"] == "待核实" and record["issues"]
    assert record["delivery"] == "未知"


def test_only_verified_bindings_and_stale_sources(inventory, authenticated_client):
    inventory.tasks.append(dict(inventory.tasks[2], name="US ／ UK SP 定时拉取结果"))
    inventory.tasks[3].update(ads_key=None)
    inventory.tasks[4]["path"] = "\\elsewhere\\"
    inventory.tasks[1]["triggers"][0]["start"] = "2026-10-01T16:00:00+08:00"
    inventory.stamp -= timedelta(minutes=4)
    data, by_key = get_overview(authenticated_client)
    assert data["stale"] and by_key["ads-sp-morning"]["registration"] == "冲突"
    assert by_key["ads-sp-morning"]["enabled"] is None
    for key in ("ads-sb-us", "ads-sb-uk", "ads-sp-uk"):
        assert by_key[key]["registration"] == "定义异常"
    inventory.tasks.clear()
    assert get_overview(authenticated_client)[1]["ads-sp-us"]["registration"] == "未注册"
    portal.schedule_monitor.snapshot = lambda: {"available": False, "groups": []}
    data, rows = get_overview(authenticated_client)
    assert not data["available"] and data["stale"] and all(t["enabled"] is None for t in rows.values())


def test_read_only_cycles_and_bounds(inventory, authenticated_client):
    client = authenticated_client
    path = API + "/tasks/ads-sp-us/cycles"
    cycles = client.get(path + "?planned=2026-12-12").json()["cycles"]
    assert [c["planned"] for c in cycles] == [f"2026-12-{i:02d}" for i in range(12, 5, -1)]
    assert client.get(API + "/cycles/ads-sp-us.2026-12-12").json() == cycles[0]
    assert client.get(API + "/cycles/unknown.2026-12-12").status_code == 404
    assert client.get(API + "/tasks/other/cycles").status_code == 404
    for value in ("2026-12-14", "2026-09-01", "20261213", "not-a-date"):
        assert client.get(path, params={"planned": value}).status_code == 400


def test_process_match_requires_identity_scope_and_deduplicates_launcher(monkeypatch, tmp_path):
    from scheduler import overview
    args = ["python.exe", r"scripts\scheduled_ads_sync.py", "--product", "SB", "--country-code", "US",
            "--profile-id", "411773750468707", "--anchor", "2026-12-13", "--summary-file",
            "logs/sb_daily_sync_US_411773750468707_20261213_220002.summary.json"]
    def proc(argv, path=tmp_path, created=NOW - timedelta(minutes=8)):
        return SimpleNamespace(info={"name": "python.exe"}, cmdline=lambda: argv, cwd=lambda: str(path),
                               create_time=lambda: created.timestamp())
    monkeypatch.setattr(overview, "now_bj", lambda: NOW)
    procs = [proc(args), proc(args), proc(args[:3] + ["SP"] + args[4:] + ["--dry-run"]),
             proc(args[:3] + ["SP"] + args[4:7] + ["different"] + args[8:]),
             proc(args[:3] + ["SP"] + args[4:], tmp_path.parent)]
    monkeypatch.setattr(overview.psutil, "process_iter", lambda *a, **kw: procs)
    assert overview.active_runs(tmp_path) == {("ads-sb-us", date(2026, 12, 13))}
    procs[:] = [proc(args[:-1] + ["logs/file.json"]), proc(args, created=NOW - timedelta(days=1)),
                proc(args[:-1] + ["elsewhere/" + args[-1]]), proc(args[:9] + ["2026-12-12"] + args[10:])]
    assert overview.active_runs(tmp_path) == set()
    def denied(*a, **kw):
        raise overview.psutil.AccessDenied()
    monkeypatch.setattr(overview.psutil, "process_iter", denied)
    assert overview.active_runs(tmp_path) == set()
