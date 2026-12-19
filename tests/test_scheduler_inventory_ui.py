"""Exercise the additional Windows inventory only through a mocked scheduler origin."""
from urllib.parse import urlsplit

import pytest

from test_portal_ui import expect, page
from test_scheduler_controls_ui import dashboard, open_task, operation, visit
from test_scheduler_ui import overview


ADS = "amazon_official_ads"
SP = "amazon_official_sp"
TODAY = "2026-12-13"


def inventory():
    def task(project, project_name, name, purpose, schedule, country=None, **changes):
        row = dict(
            id="opaque-" + name, project=project, project_name=project_name, name=name,
            purpose=purpose, country=country, kind="scheduled", enabled=True, execution="空闲",
            schedule=schedule, retry="—", note="", last_result="成功", last_code="0",
            last_run="2026-12-13T00:00:02Z", next_run="2026-12-14T00:00:00Z",
            history=[dict(at="2026-12-13T00:00:02Z", result="成功", code="0"),
                     dict(at="2026-12-12T00:00:01Z", result="中断", code="0xC000013A")])
        return {**row, **changes}

    return dict(scheduled=11, enabled=9, paused=2, running=1, on_demand=1,
                history_available=True, partial=False, tasks=[
        task(SP, "Amazon SP API", "AmazonInfluencerOrderDailySync", "达人订单同步", ["每日 08:00"], "US"),
        task(SP, "Amazon SP API", "AmazonPromotionDailySync", "促销快照", ["每日 16:30"],
             last_result="未运行", last_run=None, last_code=None, history=[]),
        task("market", "TikTok", "TikTok market collect", "市场采集", ["每日 02:00"],
             execution="运行中", last_result="运行中", last_code=None),
        task("selection", "选品平台", "SelectionPlatformWeeklyInspiration", "选品周刊",
             ["周一 06:00"], last_result="失败", last_code="3"),
        task("reports", "广告周报", "AmazonReportWeekly-US", "周报刷新",
             ["周五 03:00", "开机", "每 5 分钟"], "US", note="周五刷新周报，每 5 分钟检查是否到期。"),
        task(ADS, "Amazon Ads API", "AmazonAdsApi-Web", "网页服务", [], kind="on_demand",
             last_result="中断", last_code="0xC000013A", next_run="2030-04-01T00:00:00Z"),
    ])


def sample():
    data = dashboard("managed")
    data["inventory"] = inventory()
    data["control"]["history"] = [operation("succeeded", planned=TODAY)]
    return data


@pytest.mark.parametrize("width,theme", [(1440, "dark"), (390, "light"), (320, "dark")])
def test_all_projects_and_keyboard_readonly_detail_use_only_overview(page, visit, width, theme):
    page.add_init_script(f"localStorage.setItem('amazon-portal-theme', '{theme}')")
    calls = []
    page.on("request", lambda r: calls.append((r.method, urlsplit(r.url).path)) if "/api/" in r.url else None)
    visit(sample(), width=width)
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    for text in ("全部定时任务 11 项", "5 个项目", "按需 1 项", "启用 9", "暂停 2", "运行中 1"):
        expect(page.locator(".title")).to_contain_text(text)
    expect(page.locator("#groups .task")).to_have_count(6)
    expect(page.locator("#audit")).to_contain_text("管理员甲")
    expect(page.get_by_label("项目", exact=True)).to_have_value("")
    expect(page.get_by_label("站点", exact=True).locator("option")).to_have_count(3)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    jump = page.get_by_role("link", name="查看只读任务")
    expect(jump).to_be_in_viewport()
    jump.click()
    section = page.locator("#inventory")
    expect(section.get_by_role("heading", name="只读任务")).to_be_in_viewport()
    expect(section.get_by_role("button")).to_have_count(6)
    expect(section).to_contain_text("按需启动")
    expect(section).not_to_contain_text("2030-04-01")
    assert section.locator("button").evaluate_all("rows => rows.every(r => r.scrollWidth <= r.clientWidth)")
    row = section.get_by_role("button", name="达人订单同步")
    for text in ("Amazon SP API", "AmazonInfluencerOrderDailySync", "每日 08:00",
                 "启用", "空闲", "成功", "2026-12-13 08:00:02", "2026-12-14 08:00:00"):
        expect(row).to_contain_text(text)
    row.focus()
    page.keyboard.press("Enter")
    panel = page.get_by_role("dialog")
    for text in ("达人订单同步", "只读", "最近观察记录", "仅列出最近 7 次观察到的 Windows 启动。",
                 "业务是否完成需查看项目记录。", "0xC000013A"):
        expect(panel).to_contain_text(text)
    expect(panel.get_by_role("row")).to_have_count(3)
    expect(panel.get_by_role("button")).to_have_count(1)
    expect(panel).not_to_contain_text("计划日", use_inner_text=True)
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    page.keyboard.press("Escape")
    expect(row).to_be_focused()
    report = section.get_by_role("button", name="周报刷新")
    check = report.get_by_text("每 5 分钟", exact=True)
    expect(check).to_be_visible()
    assert check.evaluate("""el => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return range.getClientRects().length === 1;
    }""")
    report.click()
    expect(panel).to_contain_text("每 5 分钟检查是否到期")
    expect(panel).to_contain_text("开机")
    page.keyboard.press("Escape")
    section.get_by_role("button", name="网页服务").click()
    expect(panel).to_contain_text("按需启动")
    expect(panel).not_to_contain_text("下次执行")
    expect(panel).not_to_contain_text("2030-04-01")
    expect(panel.get_by_role("button")).to_have_count(1)
    assert calls == [("GET", "/amazon/api/scheduler/overview")]


def test_projects_do_not_confuse_sp_api_with_sp_ads_or_reuse_ads_day_and_actions(page, visit):
    data = sample()
    data["planned"] = "2026-12-12"
    data["control"]["history"][0]["planned"] = data["planned"]
    visit(data)
    project = page.get_by_label("项目", exact=True)
    country = page.get_by_label("站点", exact=True)
    section = page.locator("#inventory")
    expect(project.locator("option")).to_have_count(6)
    country.select_option("US")
    expect(section.get_by_role("button")).to_have_count(2)
    expect(page.locator("#groups .task")).to_have_count(4)
    expect(page.locator("#headline")).to_contain_text("全部定时任务 11 项")
    expect(page.locator("#groups").get_by_role("button", name="跨站晨检")).to_have_count(2)
    page.get_by_role("button", name="SP", exact=True).click()
    expect(section.get_by_role("button")).to_have_count(0)
    expect(page.locator("#groups .task")).to_have_count(2)
    expect(page.locator("#audit article")).to_have_count(1)
    project.select_option(SP)
    expect(country).to_have_value("")
    expect(section.get_by_role("button")).to_have_count(2)
    for selector in ("#planned", "#scope", "#monitor", "#metrics", "#products", "#groups", "#audit"):
        expect(page.locator(selector)).not_to_be_visible()
    expect(page.locator("#mode")).to_have_text("只读")
    country.select_option("UK")
    expect(section).to_contain_text("暂无")
    country.select_option("")
    section.get_by_role("button", name="促销快照").click()
    expect(page.get_by_role("dialog")).to_contain_text("暂无观察记录")
    page.keyboard.press("Escape")
    project.select_option(ADS)
    expect(page.locator("#planned")).to_have_value("2026-12-12")
    expect(page.locator("#mode")).to_have_text("单项管理")
    expect(page.locator("#groups .task")).to_have_count(6)
    expect(section.get_by_role("button")).to_have_count(1)
    expect(page.locator("#audit")).to_contain_text("管理员甲")
    panel = open_task(page)
    expect(panel.get_by_label("操作原因")).to_be_visible()
    expect(panel).to_contain_text("近 7 个计划日")
    page.keyboard.press("Escape")
    section.get_by_role("button", name="网页服务").click()
    expect(panel.get_by_label("操作原因")).to_have_count(0)
    expect(panel).not_to_contain_text("计划批次")


def test_unscoped_projects_have_no_site_filter_and_show_current_evidence_without_local_history(page, visit):
    data = sample()
    data["inventory"]["history_available"] = False
    row = data["inventory"]["tasks"][3]
    row.update(last_result="中断", last_code="0xC000013A", history=[
        dict(at=row["last_run"], result="中断", code="0xC000013A")])
    visit(data, width=320)
    site = page.locator("#country")
    site.select_option("US")
    page.locator("#project").select_option("selection")
    expect(site).to_be_hidden()
    expect(site).to_have_value("")
    page.locator("#inventory button").click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("本地历史暂不可用")
    evidence = panel.get_by_role("table", name="最近观察记录")
    code = evidence.get_by_role("cell", name="0xC000013A")
    expect(code).to_be_visible()
    assert code.evaluate("el => el.clientHeight < 2 * parseFloat(getComputedStyle(el).lineHeight) + 12")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    page.keyboard.press("Escape")
    page.locator("#project").select_option("")
    expect(site).to_be_visible()


def test_partial_inventory_and_unavailable_history_never_infer_success_or_schedule(page, visit):
    data = sample()
    items = data["inventory"]
    items.update(scheduled=12, enabled=None, paused=None, running=None, on_demand=2,
                 partial=True, history_available=False)
    target = items["tasks"][0]
    target.update(name='<img src="/never">', enabled=None, execution="待核实", last_result="待核实",
                  last_run=None, last_code=None, history=[])
    visit(data)
    expect(page.locator(".title")).to_contain_text("全部定时任务 12 项")
    expect(page.locator(".title")).to_contain_text("按需 2 项")
    for text in ("启用 未知", "暂停 未知", "运行中 未知"):
        expect(page.locator(".title")).to_contain_text(text)
    expect(page.locator("main")).to_contain_text("部分任务")
    row = page.locator("#inventory").get_by_role("button", name="达人订单同步")
    expect(row).to_contain_text("待核实")
    expect(row).not_to_contain_text("2026-12-14")
    row.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("本地历史暂不可用")
    expect(panel).to_contain_text(target["name"])
    expect(panel.locator("img")).to_have_count(0)
    for text in ("null", "undefined", "2026-12-14", "成功", "暂无观察记录"):
        expect(panel).not_to_contain_text(text)


def test_failed_inventory_collection_does_not_turn_into_an_empty_success(page, visit):
    data = sample()
    data.update(available=False, collected_at=None)
    data["inventory"] = dict.fromkeys(("scheduled", "enabled", "paused", "running", "on_demand"))
    data["inventory"].update(tasks=[], history_available=False, partial=False)
    visit(data)
    expect(page.locator(".title")).to_contain_text("全部定时任务 未知")
    expect(page.locator(".title")).to_contain_text("按需 未知")
    expect(page.locator("#message")).to_contain_text("未能采集")
    expect(page.locator("main")).not_to_contain_text("null")
    expect(page.locator("main")).not_to_contain_text("0 项")
    expect(page.locator("#groups .task")).to_have_count(6)


def test_inventory_refresh_reconciles_selection_and_clears_permissions(page, visit):
    data = sample()
    visit(data, ticking=True)
    project = page.get_by_label("项目", exact=True)
    project.select_option(SP)
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(status=503, body="private"))
    page.clock.fast_forward(61000)
    expect(page.locator("#message")).to_contain_text("保留上次")
    expect(project).to_have_value(SP)
    expect(page.locator("#inventory")).to_contain_text("达人订单同步")
    expect(page.locator("#inventory")).not_to_contain_text("2026-12-14")
    data["inventory"]["tasks"] = data["inventory"]["tasks"][2:]
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(json=data))
    page.clock.fast_forward(61000)
    expect(project).to_have_value("")
    expect(project).not_to_contain_text("Amazon SP API")
    expect(page.locator("#groups .task")).to_have_count(6)
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(status=403, body="private"))
    page.clock.fast_forward(61000)
    expect(page.locator("#message")).to_contain_text("重新登录")
    for text in ("市场采集", "选品平台", "管理员甲", "11 项", "private"):
        expect(page.locator("body")).not_to_contain_text(text)


def test_independent_unknown_count_and_conflicting_ads_registration_are_read_only(page, visit):
    data = sample()
    data["inventory"].update(running=None, partial=True, scheduled=12, paused=3)
    data["groups"][0]["tasks"][0]["registration"] = "冲突"
    extra = {**data["inventory"]["tasks"][0], "project": ADS, "project_name": "Amazon Ads API",
             "id": "ads-sp-us", "purpose": "定时登记待核实", "name": "AmazonDuplicateSpTask",
             "enabled": False, "execution": "暂停", "note": "检测到同名登记"}
    data["inventory"]["tasks"].append(extra)
    visit(data)
    for label in ("全部定时任务 12 项", "启用 9", "暂停 3", "运行中 未知"):
        expect(page.locator(".title")).to_contain_text(label)
    page.get_by_label("项目", exact=True).select_option(ADS)
    expect(page.locator("#groups")).to_contain_text("冲突")
    row = page.locator("#inventory").get_by_role("button", name="AmazonDuplicateSpTask")
    expect(row).to_contain_text("已暂停")
    expect(row).not_to_contain_text("2026-12-14")
    calls = []
    page.on("request", lambda request: calls.append(request.url))
    row.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("检测到同名登记")
    expect(panel.get_by_role("button")).to_have_count(1)
    assert calls == []


def test_delayed_overview_for_another_session_wipes_open_inventory_detail(page, visit):
    data = sample()
    visit(data, ticking=True)
    waiting = []
    page.route("**/api/scheduler/overview*", lambda route: waiting.append(route))
    with page.expect_request("**/api/scheduler/overview*"):
        page.clock.fast_forward(61000)
    page.locator("#inventory button").first.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("AmazonInfluencerOrderDailySync")
    data["control"]["csrf"] = "second-session"
    waiting.pop().fulfill(json=data)
    expect(panel).to_contain_text("重新登录")
    for text in ("AmazonInfluencerOrderDailySync", "Amazon SP API", "管理员甲", "0xC000013A"):
        expect(page.locator("body")).not_to_contain_text(text)


def test_refresh_to_legacy_readonly_overview_clears_new_controls_and_audit(page, visit):
    visit(sample(), ticking=True)
    page.get_by_label("项目", exact=True).select_option(ADS)
    expect(page.locator("#mode")).to_have_text("单项管理")
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(json=overview(TODAY)))
    page.clock.fast_forward(61000)
    expect(page.locator("#project")).not_to_be_visible()
    expect(page.locator("#mode")).to_have_text("只读")
    expect(page.locator("#groups .task")).to_have_count(6)
    for selector in ("#monitor", "#audit", "#inventory"):
        expect(page.locator(selector)).to_be_empty()


@pytest.mark.parametrize("change", [401, 403, "new_session"])
def test_visible_inventory_dialog_rechecks_access_and_clears_previous_evidence(page, visit, change):
    data = sample()
    visit(data, ticking=True)
    page.locator("#inventory button").first.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("0xC000013A")
    data["control"]["csrf"] = "new-session"
    if change == "new_session":
        page.route("**/api/scheduler/overview*", lambda r: r.fulfill(json=data))
    else:
        page.route("**/api/scheduler/overview*", lambda r: r.fulfill(status=change, body="private"))
    page.clock.fast_forward(61000)
    expect(panel).to_contain_text("重新登录")
    for text in ("AmazonInfluencerOrderDailySync", "Amazon SP API", "管理员甲", "0xC000013A", "private"):
        expect(page.locator("body")).not_to_contain_text(text)


def test_inventory_poll_updates_open_detail_without_disturbing_ads_form(page, visit):
    data = sample()
    visit(data, ticking=True)
    row = page.locator("#inventory button").first
    row.click()
    panel = page.get_by_role("dialog")
    data["inventory"]["tasks"][0].update(execution="已排队", note="重新采集结果")
    calls = []

    def send(route):
        calls.append(route.request.method)
        route.fulfill(json=data)

    page.route("**/api/scheduler/overview*", send)
    page.clock.fast_forward(61000)
    expect(panel).to_contain_text("重新采集结果")
    expect(panel).to_contain_text("已排队")
    page.keyboard.press("Escape")
    expect(row).to_be_focused()
    panel = open_task(page)
    panel.get_by_label("操作原因").fill("临时维护")
    page.clock.fast_forward(61000)
    expect(panel.get_by_label("操作原因")).to_have_value("临时维护")
    assert calls == ["GET"]


def test_cleared_ads_date_does_not_suspend_monitoring_other_projects(page, visit):
    data = sample()
    visit(data, ticking=True)
    day = page.locator("#planned")
    day.fill("")
    page.locator("#project").select_option(SP)
    expect(day).to_be_hidden()
    data["inventory"]["tasks"][0].update(purpose="订单状态已更新")
    data["planned"] = "2026-12-12"
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(json=data))
    page.clock.fast_forward(61000)
    expect(page.locator("#inventory")).to_contain_text("订单状态已更新")
    page.locator("#project").select_option(ADS)
    expect(day).to_have_value("2026-12-12")
    expect(day).to_be_visible()
