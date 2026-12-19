"""Read-only Ads evidence in Chrome, with the Portal origin entirely intercepted."""

import pytest

from test_portal_ui import expect, page
from test_scheduler_controls_ui import PREFIX, open_task, visit
from test_scheduler_inventory_ui import ADS, SP, TODAY, sample
from test_scheduler_ui import detail, overview


GAPS = f"https://portal.test{PREFIX}/api/scheduler/gaps"


def report(**changes):
    first = dict(planned="2026-10-15", product="SB", country="UK", role="D-8",
                 date="2026-10-07", stage="日报", layer="购买商品", reason="未取得报告 ID",
                 advice="核实创建结果，勿重复申请", archived=True)
    return {
        "from": "2026-09-14", "through": "2026-12-12", "reviewed": 163, "expected": 180,
        "available": True, "partial": True, "gaps": [
            first,
            dict(first, country="US", reason="来源数量不符", archived=False),
            dict(first, product="SP", role="", date="", layer="", stage="晨检",
                 reason="核验异常", advice="请核实晨检记录", archived=False),
        ],
        **changes,
    }


def test_selected_sync_separates_windows_business_and_data_without_reusing_last_code(page, visit):
    visit(sample(), width=320)
    live = detail("ads-sb-us", TODAY)
    live.update(execution="外层中断，业务仍在运行", data="待核验",
                attempts=[dict(started="2026-12-13T22:00:02+08:00", finished=None, code=None)],
                progress=dict(state="运行中", role="D-8", updated_at="2026-12-13T14:20:00Z",
                              stale=False, code=None))
    earlier = detail("ads-sb-us", "2026-12-12")
    earlier.update(progress=dict(state="失败", role="D-8", updated_at="2026-12-13T00:03:41+08:00",
                                 stale=False, code=2))
    page.route("**/cycles/" + live["id"], lambda route: route.fulfill(json=live))
    page.route("**/cycles/" + earlier["id"], lambda route: route.fulfill(json=earlier))
    panel = open_task(page, "美国站同步", sb=True)
    expect(panel.locator("#windows")).to_contain_text("0xC000013A")
    batch = panel.locator("#detail")
    for text in ("Windows 外层", "中断", "业务进程", "运行中", "业务阶段", "D-8", "最近心跳",
                 "2026-12-13 22:20:00", "待核验"):
        expect(batch).to_contain_text(text)
    expect(batch).not_to_contain_text("过期")
    expect(batch).not_to_contain_text("业务退出码")
    panel.get_by_role("button", name="2026-12-12").click()
    for text in ("业务进程", "失败", "业务退出码", "最后更新", "00:03:41", "有缺口"):
        expect(batch).to_contain_text(text)
    for text in ("0xC000013A", "22:20:00", "过期"):
        expect(batch).not_to_contain_text(text)
    panel.get_by_role("button", name="2026-12-11").click()
    expect(batch).to_contain_text("2026-12-11 计划批次")
    expect(batch).not_to_contain_text("业务进程")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


def test_mixed_sb_history_discloses_unassigned_events_separately(page, visit):
    visit(sample(), width=320)
    run = detail("ads-sb-morning", TODAY)
    run["days"] = [dict(country="US", role="D-1", date="2026-12-12", status="完整",
                        stages=[dict(label="变更历史", status="通过", layers=[], unresolved=3)])]
    page.route("**/cycles/" + run["id"], lambda route: route.fulfill(json=run))
    panel = open_task(page, sb=True)
    expect(panel.locator("#detail")).to_contain_text("另有 3 条事件归属未确认，未计入 SB", timeout=2500)
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


def test_stale_business_heartbeat_calls_for_verification_and_no_restart(page, visit):
    visit(sample())
    run = detail("ads-sp-us", TODAY)
    run.update(execution="运行中", data="待核验",
               progress=dict(state="待核实", role=None, updated_at="2026-12-13T14:16:55Z",
                             stale=True, code=None))
    page.route("**/cycles/" + run["id"], lambda route: route.fulfill(json=run))
    batch = open_task(page, "美国站同步").locator("#detail")
    for text in ("心跳已过期", "待核实", "请勿重复启动", "22:16:55"):
        expect(batch).to_contain_text(text)
    for text in ("已停止", "已结束", "null", "undefined"):
        expect(batch).not_to_contain_text(text)


def test_legacy_summary_is_not_treated_as_wrapper_exit_or_verified_business_success(page, visit):
    visit(sample())
    run = detail("ads-sp-us", TODAY)
    run.update(execution="待核实", data="证据不足", issues=["外层结束时间未知"],
               progress=dict(state="已生成汇总", role=None, updated_at=None, stale=False, code=None))
    page.route("**/cycles/" + run["id"], lambda route: route.fulfill(json=run))
    batch = open_task(page, "美国站同步").locator("#detail")
    for text in ("已生成汇总", "外层结束时间未知", "证据不足"):
        expect(batch).to_contain_text(text)
    for text in ("成功", "已结束", "业务退出码", "null", "undefined"):
        expect(batch).not_to_contain_text(text)


def test_open_dialog_flags_an_aging_reading_without_polling_the_business_process(page, visit):
    visit(sample(), ticking=True)
    run = detail("ads-sp-us", TODAY)
    run.update(execution="运行中", data="待核验",
               progress=dict(state="运行中", role="D-1", updated_at="2026-12-13T14:17:12Z",
                             stale=False, code=None))
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.route("**/cycles/" + run["id"], lambda route: route.fulfill(json=run))
    batch = open_task(page, "美国站同步").locator("#detail")
    expect(batch).to_contain_text("D-1")
    before = list(requests)
    page.clock.fast_forward(2000)
    expect(batch).not_to_contain_text("过期")
    page.clock.fast_forward(1000)
    expect(batch).to_contain_text("过期")
    expect(batch).to_contain_text("核实")
    expect(batch).not_to_contain_text("已结束")
    assert requests == before


@pytest.mark.parametrize("width,theme", [(1440, "dark"), (320, "light")])
def test_gap_report_is_lazy_uses_active_filters_and_keeps_daily_metrics_separate(page, visit, width, theme):
    calls, pending = [], []
    page.add_init_script(f"localStorage.setItem('amazon-portal-theme', '{theme}')")
    page.on("request", lambda r: calls.append((r.method, r.url)) if "/api/" in r.url else None)
    data = sample()
    data["planned"] = "2026-12-10"
    visit(data, width=width)
    page.route(GAPS, lambda route: pending.append(route))
    toggle = page.get_by_role("button", name="遗留缺口")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_contain_text("90 个计划日")
    assert calls == [("GET", GAPS.removesuffix("gaps") + "overview")]
    toggle.focus()
    with page.expect_request(GAPS):
        page.keyboard.press("Enter")
    gaps = page.get_by_role("region", name="遗留缺口")
    expect(gaps).to_contain_text("正在读取")
    country = page.get_by_label("站点", exact=True)
    country.select_option("UK")
    page.get_by_role("button", name="SB", exact=True).click()
    before = page.locator("#metrics").inner_text()
    pending.pop().fulfill(json=report())
    for text in ("2026-09-14", "2026-12-12", "163 / 180", "覆盖不完整", "2026-10-15", "SB", "英国站",
                 "D-8", "2026-10-07", "日报", "购买商品", "未取得报告 ID", "核实创建结果，勿重复申请",
                 "仅归档", "待核实"):
        expect(gaps).to_contain_text(text)
    for text in ("美国站", "来源数量不符", "核验异常"):
        expect(gaps).not_to_contain_text(text)
    assert page.locator("#metrics").inner_text() == before
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert gaps.evaluate("el => el.scrollWidth <= el.clientWidth")
    page.get_by_role("button", name="SP", exact=True).click()
    expect(gaps).to_contain_text("核验异常")
    expect(gaps).not_to_contain_text("购买商品")
    expect(gaps).not_to_contain_text("2026-10-07")
    country.select_option("US")
    expect(gaps).to_contain_text("覆盖不完整")
    expect(gaps).not_to_contain_text("无缺口")
    expect(gaps).not_to_contain_text("0 条")
    page.get_by_role("button", name="全部任务组").click()
    expect(gaps).to_contain_text("来源数量不符")
    expect(gaps).not_to_contain_text("英国站")
    assert calls[1:] == [("GET", GAPS)]


def test_old_backend_and_invalid_or_incomplete_reports_never_suggest_zero_gaps(page, visit):
    visit(sample())
    toggle = page.get_by_role("button", name="遗留缺口")
    gaps = page.get_by_role("region", name="遗留缺口")
    replies = [
        dict(status=404, body="private"),
        dict(status=503, body="private"),
        dict(json={"available": True, "partial": False, "gaps": []}),
        dict(json=report(available=False, reviewed=0, gaps=[])),
        dict(json=report(reviewed=180, partial=False, gaps=[])),
    ]
    page.route(GAPS, lambda route: route.fulfill(**replies.pop(0)))
    toggle.click()
    for message in ("暂不支持", "读取失败", "读取失败", "暂不可用", "未发现遗留缺口"):
        expect(gaps).to_contain_text(message)
        expect(gaps).not_to_contain_text("private")
        expect(page.locator(".task")).to_have_count(6)
        if replies:
            expect(gaps).not_to_contain_text("未发现遗留缺口")
            gaps.get_by_role("button", name="重新查询").click()


def test_late_gap_responses_do_not_restore_hidden_project_or_previous_session(page, visit):
    data = sample()
    visit(data, ticking=True)
    pending = []
    page.route(GAPS, lambda route: pending.append(route))
    project = page.get_by_label("项目", exact=True)
    toggle = page.get_by_role("button", name="遗留缺口")
    # Issue both queries just before the overview poll, inside the fetch timeout.
    page.clock.fast_forward(50000)
    with page.expect_request(GAPS):
        toggle.click()
    project.select_option(SP)
    expect(toggle).not_to_be_visible()
    project.select_option(ADS)
    expect(toggle).to_have_attribute("aria-expanded", "false")
    with page.expect_request(GAPS):
        toggle.click()
    with page.expect_response(GAPS):
        pending.pop(0).fulfill(json=report())
    expect(page.locator("body")).not_to_contain_text("未取得报告 ID")
    data["control"].update(csrf="different-session", note="新会话")
    page.clock.fast_forward(11000)
    expect(page.locator("#monitor")).to_contain_text("新会话")
    with page.expect_response(GAPS):
        pending.pop().fulfill(json=report())
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(page.locator("body")).not_to_contain_text("核验异常")


@pytest.mark.parametrize("code", [401, 403])
def test_gap_denial_clears_previous_admin_data_and_stays_hidden_on_legacy_overview(page, visit, code):
    visit(sample())
    page.route(GAPS, lambda route: route.fulfill(json=report()))
    toggle = page.get_by_role("button", name="遗留缺口")
    toggle.click()
    expect(page.locator("main")).to_contain_text("未取得报告 ID")
    page.route(GAPS, lambda route: route.fulfill(status=code, body="private"))
    page.get_by_role("button", name="重新查询").click()
    expect(page.locator("#message")).to_contain_text("重新登录")
    expect(toggle).not_to_be_visible()
    for text in ("管理员甲", "未取得报告 ID", "private"):
        expect(page.locator("body")).not_to_contain_text(text)
    page.route("**/api/scheduler/overview*", lambda route: route.fulfill(json=overview(TODAY)))
    page.get_by_role("button", name="刷新").click()
    expect(page.locator(".task")).to_have_count(6)
    expect(toggle).not_to_be_visible()
