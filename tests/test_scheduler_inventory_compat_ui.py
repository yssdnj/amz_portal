"""The static assets and the running Portal can be upgraded independently."""
from urllib.parse import urlsplit

import pytest

from test_portal_ui import expect, page
from test_scheduler import inventory
from test_scheduler_inventory import projects, windows
from test_scheduler_ui import show


def split_payload(client):
    data = client.get("/api/scheduler/overview").json()
    reference = data.pop("inventory")
    return {**data, "windows": client.get("/api/schedules").json()}, reference


@pytest.mark.parametrize("prefix", ["", "/amazon"])
def test_running_portal_has_all_projects_without_an_extra_control_surface(page, projects, authenticated_client, prefix):
    projects.active.add(("ads-sb-us", projects.now.date()))
    projects.tasks[2]["name"] = "US ／ UK SP 定时拉取结果"
    projects.tasks[6].update(state="Running", last_result=0x41301)
    projects.tasks.extend([windows("new job", "selection", path="\\a\\"),
                           windows("NEW JOB", "selection", path="\\A\\"),
                           windows("new job", "selection", path="\\b\\")])
    data, ref = split_payload(authenticated_client)
    calls = []
    page.on("request", lambda r: calls.append((r.method, urlsplit(r.url).path)) if "/api/" in r.url else None)
    errors = show(page, prefix, **data)
    expect(page.locator("#headline")).to_contain_text(f"全部定时任务 {ref['scheduled']} 项")
    expect(page.locator("#headline")).to_contain_text("5 个项目")
    expect(page.locator("#headline")).to_contain_text("按需 1 项")
    for label, key in [("启用", "enabled"), ("暂停", "paused"), ("运行中", "running")]:
        expect(page.locator("#totals")).to_contain_text(f"{label} {ref[key]}")
    expect(page.locator(".task")).to_have_count(6)
    rows = page.locator(".inventory-row")
    expect(rows).to_have_count(len(ref["tasks"]))
    expect(page.locator(".manual .inventory-row")).to_have_count(1)
    expect(page.locator("#country option")).to_have_count(3)
    # The UI groups manual entries after the schedules, independently of project order.
    for i, task in enumerate(sorted(ref["tasks"], key=lambda t: t["kind"] == "on_demand")):
        row = rows.nth(i)
        for text in [task["purpose"], task["name"], task["project_name"], task["last_result"], task["execution"]]:
            expect(row).to_contain_text(text)
        row.click()
        panel = page.get_by_role("dialog")
        expect(panel.get_by_role("button")).to_have_count(1)
        expect(panel).to_contain_text("本页")
        if task["kind"] == "on_demand":
            expect(panel).not_to_contain_text("下次执行")
        if task["note"]:
            expect(panel).to_contain_text(task["note"])
        page.keyboard.press("Escape")
    assert all(s not in page.content() for s in ("PRIVATE_", "\\AdsDashboard", "undefined"))
    assert calls == [("GET", prefix + "/api/scheduler/overview"), ("GET", prefix + "/api/schedules")]
    assert not errors


@pytest.mark.parametrize("old_inventory", [False, True])
def test_weekly_reports_site_filter_on_existing_server(page, projects, authenticated_client, old_inventory):
    projects.tasks.append(windows("AmazonReportWeekly-UK", "ads", path="\\AdsDashboard\\"))
    data, ref = split_payload(authenticated_client)
    for group in data["windows"]["groups"]:
        for task in group["tasks"]:
            if task["name"] == "AmazonReportWeekly-UK":
                task.update(country=None, purpose="其他任务")
    note = next(t["note"] for t in ref["tasks"] if t["name"] == "AmazonReportWeekly-UK")
    if old_inventory:
        data["inventory"] = ref
        uk = next(t for t in ref["tasks"] if t["name"] == "AmazonReportWeekly-UK")
        uk.update(country=None, purpose=uk["name"], note="")
    errors = show(page, "/amazon", **data)
    rows = page.locator(".inventory-row")
    expect(rows).to_have_count(len(ref["tasks"]))
    page.locator("#country").select_option("UK")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("英国站广告周报")
    rows.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text(note)
    expect(panel.get_by_role("button")).to_have_count(1)
    page.keyboard.press("Escape")
    page.locator("#country").select_option("US")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("AmazonReportWeekly-US")
    assert not errors


def test_split_refresh_limits_observations_and_clears_them_on_session_change(page, projects, authenticated_client):
    data, _ = split_payload(authenticated_client)
    raw = next(t for g in data["windows"]["groups"] for t in g["tasks"] if t["name"] == "AmazonReportWeekly-US")
    errors = show(page, "/amazon", **data)
    row = page.locator(".inventory-row").filter(has_text="AmazonReportWeekly-US")
    expect(row).to_contain_text("成功")
    for i in range(1, 9):
        raw.update(last_run=f"2026-12-13T08:{i:02d}:00+08:00", state="Running", running=True)
        page.locator("#refresh").click()
        expect(row).to_contain_text(f"08:{i:02d}:00")
        expect(row).to_contain_text("运行中")
    raw.update(last_outcome="failed", last_code="6", state="Ready", running=False)
    page.locator("#refresh").click()
    expect(row).to_contain_text("失败")
    row.click()
    table = page.get_by_role("table", name="最近观察记录")
    expect(table.locator("tbody tr")).to_have_count(7)
    expect(table).to_contain_text("待核实")
    expect(table).not_to_contain_text("运行中")
    expect(table).not_to_contain_text("08:01:00")
    page.keyboard.press("Escape")
    # A transient failure must hide the rows, but should not erase this session's observations.
    page.route("**/api/schedules", lambda r: r.fulfill(status=503, body=""), times=1)
    page.locator("#refresh").click()
    expect(page.locator("#message")).to_contain_text("仅显示广告任务")
    expect(row).to_have_count(0)
    page.locator("#refresh").click()
    row.click()
    expect(table.locator("tbody tr")).to_have_count(7)
    page.keyboard.press("Escape")
    data["control"]["csrf"] = "another-session"
    page.locator("#refresh").click()
    row.click()
    expect(table.locator("tbody tr")).to_have_count(1)
    assert not errors


@pytest.mark.parametrize("code", [401, 403, 503, "different_sample"])
def test_split_request_failure_or_mismatched_snapshot_is_never_an_empty_success(page, projects, authenticated_client, code):
    data, _ = split_payload(authenticated_client)
    errors = show(page, "/amazon", **data)
    expect(page.locator(".inventory-row")).to_have_count(6)
    if code == "different_sample":
        data["windows"]["collected_at"] = "2026-12-11T02:00:00+08:00"
    else:
        page.route("**/api/schedules", lambda r: r.fulfill(status=code, body="PRIVATE_"))
    page.locator("#refresh").click()
    if code in (401, 403):
        expect(page.locator("#message")).to_contain_text("重新登录")
        expect(page.locator(".task")).to_have_count(0)
    else:
        expect(page.locator("#message")).to_contain_text("仅显示广告任务")
        expect(page.locator(".task")).to_have_count(6)
    expect(page.locator(".inventory-row")).to_have_count(0)
    expect(page.locator("body")).not_to_contain_text("0 项")
    expect(page.locator("body")).not_to_contain_text("PRIVATE_")
    assert not errors
