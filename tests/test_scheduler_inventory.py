"""The Windows inventory is a separate, read-only projection of the existing monitor."""
from datetime import timedelta
import json

import pytest

import portal
from scheduled_tasks import build_snapshot
from test_scheduler import API, PROJECT, TASKS, inventory


def windows(name, project, *, hour=8, **extra):
    item = dict(
        path="\\", name=name, project_ids=[project], enabled=True, info_available=True,
        state="Ready", last_run=f"2026-12-13T{hour:02d}:00:00+08:00", last_result=0,
        next_run=f"2026-12-14T{hour:02d}:00:00+08:00", restart_count=0,
        triggers=[dict(type="MSFT_TaskDailyTrigger", start=f"2026-09-01T{hour:02d}:00:00")],
    )
    return {**item, **extra}


@pytest.fixture
def projects(inventory, monkeypatch):
    inventory.tasks.pop()  # Replace the pilot fixture's service with its real on-demand shape.
    inventory.tasks.extend([
        windows("AmazonAdsApi-Web", PROJECT, triggers=[], last_result=0xC000013A),
        windows("AmazonReportWeekly-US", "ads", path="\\AdsDashboard\\", triggers=[
            dict(type="MSFT_TaskWeeklyTrigger", days_of_week=32, start="2026-10-30T03:00:00"),
            dict(type="MSFT_TaskBootTrigger"), dict(type="MSFT_TaskTimeTrigger", interval="PT5M")]),
        windows("AmazonInfluencerOrderDailySync", "amazon_official_sp"),
        windows("AmazonPromotionDailySync", "amazon_official_sp", hour=16,
                last_run="2026-10-08T16:30:30+08:00", next_run="2026-12-14T16:30:30+08:00",
                triggers=[dict(type="MSFT_TaskDailyTrigger", start="2026-10-01T16:30:30")]),
        windows("TikTok market collect", "tiktok", hour=2),
        windows("SelectionPlatformWeeklyInspiration", "selection", last_result=3,
                triggers=[dict(type="MSFT_TaskWeeklyTrigger", days_of_week=2, start="2026-12-07T06:00:00")]),
    ])
    names = {PROJECT: "亚马逊官方广告API", "ads": "广告漏斗分析", "tiktok": "TikTok Shop OpenAPI",
             "amazon_official_sp": "亚马逊官方SP API", "selection": "选品开发"}
    inventory.calls = 0

    def read():
        inventory.calls += 1
        snapshot = build_snapshot({"tasks": inventory.tasks}, {k: {"name": v} for k, v in names.items()}, inventory.stamp)
        for group in snapshot["groups"]:
            for task in group["tasks"]:
                task["arguments"] = "PRIVATE_COMMAND"
                task["scripts"] = ["PRIVATE_SCRIPT"]
        return snapshot

    monkeypatch.setattr(portal.schedule_monitor, "snapshot", read)
    return inventory


def read(client):
    res = client.get(API + "/overview")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert "PRIVATE" not in res.text
    data = res.json()
    assert {t["key"] for g in data["groups"] for t in g["tasks"]} == {t[0] for t in TASKS}
    return data["inventory"]


def test_weekly_reports_have_separate_readonly_sites(projects, authenticated_client):
    projects.tasks.append(windows("AmazonReportWeekly-UK", "ads", path="\\AdsDashboard\\", triggers=[
        dict(type="MSFT_TaskWeeklyTrigger", days_of_week=32, start="2026-12-18T03:00:00"),
        dict(type="MSFT_TaskTimeTrigger", interval="PT5M")]))
    full = read(authenticated_client)
    assert (full["scheduled"], full["enabled"], full["project_count"]) == (12, 10, 5)
    rows = {row["name"]: row for row in full["tasks"] if row["project"] == "ads"}
    assert len(rows) == 2 and rows["AmazonReportWeekly-US"]["country"] == "US"
    uk = rows["AmazonReportWeekly-UK"]
    assert (uk["country"], uk["purpose"]) == ("UK", "英国站广告周报")
    assert uk["schedule"] == ["每周五 03:00", "每 5 分钟"]
    assert "上周" in uk["note"] and "control" not in uk and "actions" not in uk


def test_one_snapshot_for_all_projects_without_widening_ads_controls(projects, authenticated_client):
    full = read(authenticated_client)
    assert projects.calls == 1
    assert full["project_count"] == 5
    assert [full[k] for k in ("scheduled", "enabled", "paused", "running", "on_demand")] == [11, 9, 2, 0, 1]
    rows = {t["name"]: t for t in full["tasks"]}
    assert len(rows) == 6 and all("control" not in task and "actions" not in task for task in rows.values())
    assert len({t["id"] for t in rows.values()}) == 6
    assert "\\AdsDashboard" not in json.dumps(full)
    assert not any(t["name"] in t["id"] for t in rows.values())
    demand = rows["AmazonAdsApi-Web"]
    assert demand["kind"] == "on_demand" and demand["next_run"] is None
    assert demand["last_result"] == "中断" and demand["last_code"] == "0xC000013A"
    weekly = rows["AmazonReportWeekly-US"]
    assert weekly["country"] == "US" and weekly["project_name"] == "广告漏斗分析"
    assert weekly["schedule"] == ["每周五 03:00", "开机时", "每 5 分钟"]
    assert "唤醒" in weekly["note"] or "检查" in weekly["note"]
    assert rows["AmazonInfluencerOrderDailySync"]["country"] is None
    assert rows["AmazonPromotionDailySync"]["last_run"].startswith("2026-10-08T16:30:30")
    assert rows["TikTok market collect"]["purpose"] == "市场数据采集"
    issue = rows["SelectionPlatformWeeklyInspiration"]
    assert issue["schedule"] == ["每周一 06:00"] and issue["last_result"] == "失败"
    assert "选品" in issue["purpose"] and issue["last_code"] == "3"
    assert issue["history"] == [dict(at=issue["last_run"], result="失败", code="3")]
    assert authenticated_client.get(API + "/tasks/" + weekly["id"] + "/cycles").status_code == 404
    token = authenticated_client.get(API + "/overview").json()["control"]["csrf"]
    headers = {"origin": "https://testserver", "x-scheduler-csrf": token}
    for key in (weekly["id"], weekly["name"], demand["id"]):
        res = authenticated_client.post(API + "/actions/preview", headers=headers,
            json=dict(key=key, action="pause", reason="隔离测试"))
        assert res.status_code == 422


def test_runtime_counts_live_business_and_windows_once_and_ignores_manual_service(projects, authenticated_client):
    projects.active.add(("ads-sb-us", projects.now.date()))
    projects.tasks[3].update(last_result=0xC000013A)
    projects.tasks[6].update(state="Running", last_result=0x41301)
    projects.tasks[10].update(state="Running", last_result=0x41301)
    projects.tasks[11].update(state="Disabled", enabled=False)
    full = read(authenticated_client)
    assert full["running"] == 2 and full["enabled"] == 8 and full["paused"] == 3
    by_name = {t["name"]: t for t in full["tasks"]}
    assert by_name["TikTok market collect"]["execution"] == "运行中"
    assert by_name["SelectionPlatformWeeklyInspiration"]["next_run"] is None
    assert by_name["SelectionPlatformWeeklyInspiration"]["execution"] == "已暂停"


def test_partial_disabled_never_and_unknown_are_not_success(projects, authenticated_client):
    projects.tasks[8].update(last_result=0x41303, last_run="2001-01-01T00:00:00+08:00")
    projects.tasks[9].update(state="Unknown", info_available=False)
    projects.tasks[10].update(state="Queued")
    full = read(authenticated_client)
    assert full["partial"]
    assert full["scheduled"] == 11 and full["running"] is None
    rows = {t["name"]: t for t in full["tasks"]}
    never = rows["AmazonInfluencerOrderDailySync"]
    assert never["last_result"] == "未运行" and never["last_run"] is None and not never["history"]
    unknown = rows["AmazonPromotionDailySync"]
    assert unknown["execution"] == "待核实" and unknown["last_result"] == "待核实"
    assert unknown["next_run"] is None and unknown["last_code"] is None
    assert rows["TikTok market collect"]["execution"] == "已排队"


def test_project_membership_uses_actual_paths_and_deduplicates_trigger_aliases(projects, authenticated_client):
    projects.tasks[2]["name"] = "US ／ UK SP 定时拉取结果"
    projects.tasks.extend([
        windows("new job", "tiktok", path="\\a\\"),
        windows("NEW JOB", "tiktok", path="\\A\\"),
        windows("new job", "tiktok", path="\\b\\"),
        windows("shared job", "selection", project_ids=["selection", "tiktok"]),
        windows("not a Portal task", "external"),
    ])
    full = read(authenticated_client)
    assert full["scheduled"] == 14 and full["on_demand"] == 1
    assert len(full["tasks"]) == 9
    assert len({r["id"] for r in full["tasks"] if r["name"].lower() == "new job"}) == 2
    assert sum(r["project"] == "shared" for r in full["tasks"]) == 1
    projects.tasks.pop(0)
    missing = read(authenticated_client)
    assert missing["scheduled"] == 13 and missing["enabled"] == 11


def test_failed_or_stale_monitor_does_not_claim_zero_or_live_status(projects, authenticated_client, monkeypatch):
    projects.stamp -= timedelta(minutes=4)
    stale = read(authenticated_client)
    assert stale["enabled"] is None and stale["running"] is None
    assert all(t["execution"] == "待核实" and not t["next_run"] for t in stale["tasks"])
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: {"available": False, "groups": []})
    unavailable = read(authenticated_client)
    assert all(unavailable[k] is None for k in ("scheduled", "enabled", "paused", "running", "on_demand"))
    assert unavailable["tasks"] == []


def test_conflicting_and_on_demand_ads_definitions_stay_visible_but_read_only(projects, authenticated_client):
    legacy = "US ／ UK SP 定时拉取结果"
    projects.tasks.append(dict(projects.tasks[2], name=legacy))
    projects.tasks[0]["triggers"] = []
    full = read(authenticated_client)
    assert full["scheduled"] == 11 and full["on_demand"] == 2
    by_name = {t["name"]: t for t in full["tasks"]}
    assert {legacy, TASKS[2][1], TASKS[0][1]} <= by_name.keys()
    assert by_name[TASKS[0][1]]["kind"] == "on_demand"
    assert all(t["note"] and "control" not in t for t in by_name.values())


def test_unconfirmed_exit_is_not_running_and_all_times_are_sanitized(projects, authenticated_client):
    projects.tasks[7].update(name="amazonreportweekly-us", next_run="2026-12-14T02:01:02Z")
    projects.tasks[8].update(last_result=0x41301, next_run="PRIVATE_CORRUPT_TIME")
    rows = {t["name"]: t for t in read(authenticated_client)["tasks"]}
    weekly = rows["amazonreportweekly-us"]
    assert weekly["country"] == "US" and weekly["next_run"] == "2026-12-14T10:01:02+08:00"
    order = rows["AmazonInfluencerOrderDailySync"]
    assert order["last_result"] == "待核实" and order["last_code"] == "0x00041301"
    assert order["next_run"] is None


def test_observation_cannot_attest_to_a_future_windows_start(projects, authenticated_client):
    projects.tasks[8].update(last_run=(projects.stamp + timedelta(hours=1)).isoformat())
    rows = {t["name"]: t for t in read(authenticated_client)["tasks"]}
    order = rows["AmazonInfluencerOrderDailySync"]
    assert order["last_run"] is None and order["last_result"] == "待核实" and not order["history"]


def test_unregistered_pilot_placeholders_do_not_count_as_windows_projects(projects, authenticated_client):
    projects.tasks[:] = [windows("Weekly", "selection")]
    full = read(authenticated_client)
    assert full["project_count"] == full["scheduled"] == 1 and full["on_demand"] == 0
