"""Use real Chrome and the production static files. Intercept all network traffic."""
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from scheduler.repairs.catalog import describe
from test_portal_ui import expect, playwright
from test_scheduler_controls_ui import NOW, dashboard
from test_scheduler_ui import STATIC, cycle, detail


PLAN, RUN = "01" * 16, "ba" * 16


@pytest.fixture(scope="module")
def chrome():
    # Repeatedly creating the Windows driver process is slow and occasionally
    # closes its pipe during startup. Cookies and storage live in fresh contexts.
    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(chrome):
    context = chrome.new_context(service_workers="block")
    yield context.new_page()
    context.close()


def sample():
    now = datetime.fromisoformat(NOW)
    tasks = []

    def add(key, category, title, project, *sites, source="Windows", **changes):
        task = dict(key=key, category=category, title=title, name="RegisteredName" + key, project=project,
                    project_name=project, source=source, countries=list(sites), kind="scheduled",
                    enabled=True, execution="空闲", schedule="每日 15:00", content="仅按站点同步日报与变更历史。",
                    last_run="2026-12-13T06:52:00Z", next_run="2026-12-14T07:00:00Z", last_result="成功",
                    data_state="完整", data_date="2026-12-12", data_note="六层日报核验完成。",
                    retry_policy="Windows 失败后 1 小时 × 2", retry_note="本次尝试 2 次，重试 1 次。",
                    logs=[dict(at=NOW, result="成功", source="业务核对", note="仅保留结果与计数。")],
                    repair=describe(key, now))
        tasks.append({**task, **changes})
    for label in ("SP", "SB"):
        add("ads-" + label.lower() + "-us", "广告日报", "美国站 " + label + " 同步", "Amazon Ads API", "US",
            data_state="有缺口", last_result="失败", data_note="变更历史仍有缺口。")
        add("ads-" + label.lower() + "-uk", "广告日报", "英国站 " + label + " 同步", "Amazon Ads API", "UK",
            execution="外层中断，业务仍在运行" if label == "SB" else "空闲", last_result="中断" if label == "SB" else "成功")
        add("ads-" + label.lower() + "-morning", "广告核验", "美英 " + label + " 晨检", "Amazon Ads API", "US", "UK",
            schedule="每日 07:00", content="按前一计划日分站核对日报和变更历史。")
    for site, title in [("US", "美国站广告周报"), ("UK", "英国站广告周报")]:
        add("weekly-" + site.lower(), "广告周报", title, "广告漏斗", site, schedule="每周五 03:00、每 5 分钟",
            data_date="26W49", content="按整周核对周报目录。")
    add("sp-api-promotions", "促销与达人", "促销数据同步", "Amazon SP API", "US")
    add("sp-api-influencer-amazon", "促销与达人", "达人订单同步", "Amazon SP API", "US")
    add("tiktok-market", "市场与选品", "TikTok 市场采集", "TikTok", "US")
    add("selection-weekly", "市场与选品", "选品灵感周刊", "选品", "US")
    add("ads-web", "系统服务", "广告 API 网页服务", "Amazon Ads API", kind="on_demand", data_state="不适用",
        schedule="按需触发", content="启动网页。", logs=[], next_run=None, data_date="")
    add("product-refresh", "商品与监控", "商品目录检查", "商品目录", source="项目内", enabled=None, data_state="待核实")
    for i in range(3):
        add("paused-" + str(i), "商品与监控", "库存监控 " + str(i), "商品监控", "UK" if i else "US",
            source="Codex", enabled=False, execution="已暂停", data_state="待核实", logs=[])
    return dict(tasks=tasks, collected_at=NOW, as_of=NOW, sources=[
        dict(name="Windows", note="仅含已观察记录。", available=True),
        dict(name="Codex", note="部分记录不完整。", available=False)])


def plan(selection):
    items = [dict(date=d, content=c, state="ready", note="仅补缺失项目。")
             for d in selection["dates"] or [""] for c in selection["contents"]]
    if len(items) > 1:
        items[-1].update(state="skip", note="已有完整数据。")
    return dict(plan_id=PLAN, selection=selection, items=items, disclosure=["仅对选中的内容发起生产查询。"],
                can_execute=True, ready=sum(i["state"] == "ready" for i in items), skipped=int(len(items) > 1),
                blocked=0, reason="", expires_at="2026-12-13T14:30:10Z")


@pytest.fixture
def start(page):
    state = SimpleNamespace(tasks=sample(), history=dict(runs=[], active=None), posts=[], handlers={},
                            overview=dict(dashboard(), workspace_version=1,
                                          inventory=dict(tasks=[], scheduled=12, on_demand=1, project_count=5,
                                                         enabled=12, running=1, paused=0)), errors=[])
    page.set_default_timeout(3000)
    page.clock.set_fixed_time(NOW)
    page.on("pageerror", lambda e: state.errors.append(str(e)))

    def serve(route):
        req = route.request
        url = urlsplit(req.url)
        if url.netloc != "portal.test" or not url.path.startswith(state.prefix + "/"):
            state.errors.append(req.url)
            return route.abort()
        path = url.path.removeprefix(state.prefix)
        if path == "/scheduler/":
            return route.fulfill(path=STATIC / "index.html")
        if path.startswith("/scheduler/static/") and path.split("/")[-1] in {
                "scheduler.css", "scheduler.js", "workspace.css", "workspace.js"}:
            return route.fulfill(path=STATIC / path.split("/")[-1])
        endpoint = path.removeprefix("/api/scheduler/")
        if req.method == "POST":
            state.posts.append((endpoint, req.post_data_json, req.headers.get("x-scheduler-csrf")))
        if endpoint in state.handlers:
            return state.handlers[endpoint](route)
        if endpoint == "overview":
            return route.fulfill(json=state.overview)
        if endpoint == "workspace":
            return route.fulfill(json=state.tasks)
        if endpoint == "repairs":
            return route.fulfill(json=state.history)
        if endpoint == "repairs/preview":
            state.plan = plan(req.post_data_json)
            return route.fulfill(json=state.plan)
        if endpoint == "repairs/confirm":
            record = dict(run_id=RUN, status="queued", key=state.plan["selection"]["key"],
                          selection=state.plan["selection"], items=state.plan["items"],
                          created_at=NOW, updated_at=NOW, can_cancel=True, cancel_requested=False, note="已确认，等待执行。",
                          disclosure=state.plan["disclosure"])
            state.history.update(active=RUN, runs=[record])
            return route.fulfill(json=record)
        if endpoint == "repairs/cancel":
            run = state.history["runs"][0]
            run.update(cancel_requested=True)
            return route.fulfill(json=run)
        if endpoint.startswith("cycles/"):
            return route.fulfill(json=detail(*endpoint.split("/")[-1].split(".")))
        if endpoint.startswith("tasks/"):
            return route.fulfill(json=dict(cycles=[cycle(endpoint.split("/")[1], "2026-12-13")]))
        if endpoint == "gaps":
            gap = dict(planned="2026-12-11", product="SB", country="UK", role="D-8", date="2026-12-03",
                       stage="变更历史", layer="", reason="出现缺口", advice="请检查", archived=False)
            return route.fulfill(json={"available": True, "partial": False, "expected": 2, "reviewed": 2,
                                       "from": "2026-09-15", "through": "2026-12-12", "gaps": [gap]})
        state.errors.append(req.url)
        return route.abort()

    def visit(width=1440, theme="light", prefix="/amazon", before=None):
        state.prefix = prefix
        if before:
            before(state)
        page.set_viewport_size({"width": width, "height": 940})
        page.add_init_script(f"localStorage.setItem('amazon-portal-theme','{theme}')")
        page.route("**/*", serve)
        assert page.goto(f"https://portal.test{prefix}/scheduler/").ok
        return state

    yield visit
    assert not state.errors


def button(scope, title):
    return scope.get_by_role("button", name=title, exact=True)


def row(page, title):
    return page.locator("#desk-tasks [data-task]").filter(has=page.get_by_text(title, exact=True))


def compact(scope):
    assert scope.evaluate("el => el.scrollWidth <= el.clientWidth + 1")


def test_schedule_enablement_and_last_wakeup_are_separate_from_data(page, start):
    def prepare(state):
        tasks = {task["key"]: task for task in state.tasks["tasks"]}
        tasks["ads-sp-us"].update(execution="待核实")
        tasks["weekly-uk"].update(data_state="待生成", data_date="")
    start(before=prepare)
    schedule = row(page, "美国站 SP 同步").locator('[data-label="执行计划"]')
    expect(schedule).to_contain_text("已启用")
    expect(schedule).to_contain_text("待核实")
    weekly = row(page, "英国站广告周报")
    expect(weekly.locator('[data-label="上次执行"]')).to_contain_text("唤醒成功")
    expect(weekly.locator('[data-label="最新数据"]')).to_contain_text("待生成")
    button(weekly, "详情").click()
    expect(page.get_by_role("dialog")).to_contain_text("上次唤醒")


@pytest.mark.parametrize("width,theme,prefix", [(1440, "light", "/amazon"), (320, "dark", "")])
def test_all_sources_filters_detail_and_original_ads(page, start, tmp_path, width, theme, prefix):
    state = start(width, theme, prefix)
    tasks = page.locator("#desk-tasks [data-task]")
    expect(tasks).to_have_count(17, timeout=2500)
    compact(page.locator("html"))
    page.screenshot(path=tmp_path / f"tasks-{width}.png")
    expect(page.locator("#planned")).to_be_hidden()
    expect(page.locator("#desk-tasks")).to_contain_text("外层中断，业务仍在运行")
    button(page, "数据来源").click()
    expect(page.get_by_role("dialog")).to_contain_text("部分记录不完整")
    page.keyboard.press("Escape")
    filters = page.locator("#desk-filters")
    filters.get_by_label("站点", exact=True).select_option("UK")
    expect(tasks).to_have_count(7)
    filters.get_by_label("分类", exact=True).select_option(label="广告日报")
    expect(tasks).to_have_count(2)
    filters.get_by_label("项目", exact=True).select_option(label="Amazon Ads API")
    filters.get_by_label("搜索任务").fill("SP")
    expect(tasks).to_have_count(1)
    button(row(page, "英国站 SP 同步"), "详情").click()
    panel = page.get_by_role("dialog")
    for item in ("业务核对", "仅保留结果与计数", "重试 1 次", "15:00", "完整", "RegisteredNameads-sp-uk"):
        expect(panel).to_contain_text(item)
    compact(panel)
    page.screenshot(path=tmp_path / f"detail-{width}.png")
    page.keyboard.press("Escape")
    button(page, "重置").click()
    filters.get_by_label("来源", exact=True).select_option("Codex")
    expect(tasks).to_have_count(3)
    expect(button(page.locator("#desk-tasks"), "补拉")).to_have_count(0)
    filters.get_by_label("状态", exact=True).select_option(label="运行中")
    expect(tasks).to_have_count(0)
    button(page, "重置").click()
    button(page, "广告批次").click()
    expect(page.locator("#planned")).to_be_visible()
    expect(page.locator(".task")).to_have_count(6)
    page.get_by_role("button", name="美国站同步").first.click()
    expect(panel).to_contain_text("近 7 个计划日")
    page.keyboard.press("Escape")
    button(page, "全部任务").click()
    expect(tasks).to_have_count(17)
    assert not state.posts


@pytest.mark.parametrize("width,theme", [(1440, "dark"), (360, "light")])
def test_site_dates_contents_preview_confirm_and_cancel(page, start, tmp_path, width, theme):
    state = start(width, theme)
    button(row(page, "美国站 SP 同步"), "补拉").click()
    panel = page.get_by_role("dialog")
    panel.get_by_label("补拉站点").select_option("UK")
    button(panel, "连续日期").click()
    panel.get_by_label("开始日期").fill("2026-12-11")
    panel.get_by_label("结束日期").fill("2026-12-12")
    panel.get_by_label("变更历史").check()
    compact(panel)
    page.screenshot(path=tmp_path / f"scope-{width}.png")
    button(panel, "预览补拉").click()
    expect(panel).to_contain_text("已有完整数据")
    expect(panel).to_contain_text("生产查询")
    compact(panel)
    assert state.posts == [("repairs/preview", dict(key="ads-sp-uk", country="UK", dates=["2026-12-11", "2026-12-12"],
                                                contents=["history", "reports"], budget=0), "session-test")]
    verify = panel.get_by_label("确认文本")
    submit = button(panel, "确认执行")
    verify.fill("confirm")
    expect(submit).to_be_disabled()
    verify.fill("Confirm")
    expect(submit).to_be_enabled()
    page.screenshot(path=tmp_path / f"preview-{width}.png")
    submit.evaluate("el => { el.click(); el.click() }")
    expect(panel).to_contain_text("已确认，等待执行")
    assert [e[1] for e in state.posts[1:]] == [dict(plan_id=PLAN, confirmation="Confirm")]
    button(panel, "取消剩余").click()
    button(panel, "确认取消").click()
    expect(panel).to_contain_text("已申请取消")
    assert state.posts[-1] == ("repairs/cancel", {"run_id": RUN}, "session-test")
    page.keyboard.press("Escape")
    button(page, "补拉记录").click()
    expect(page.locator("#desk-records")).to_contain_text("英国站")
    compact(page.locator("html"))
    page.screenshot(path=tmp_path / f"records-{width}.png")
    state.history["active"] = None
    state.history["runs"][0].update(status="cancelled", note="已取消剩余内容。")
    button(page, "刷新").click()
    expect(page.locator("#desk-records")).to_contain_text("已取消")
    button(page.locator("#desk-records"), "详情").click()
    expect(panel).to_contain_text("已取消剩余内容")
    compact(panel)


@pytest.mark.parametrize("legacy", [False, True])
def test_other_login_can_view_work_in_progress_without_cancel_button(page, start, legacy):
    state = start()
    selection = dict(key="ads-sp-us", country="US", contents=["reports"], dates=["2026-12-10"], budget=0)
    record = dict(run_id=RUN, key=selection["key"], selection=selection, status="running", can_cancel=False,
                  items=plan(selection)["items"], updated_at=NOW, created_at=NOW,
                  cancel_requested=False, note="正在处理", disclosure=[])
    if legacy:
        record.pop("can_cancel")
    state.history.update(active=RUN, runs=[record])
    button(page, "补拉记录").click()
    button(page.locator("#desk-records"), "详情").click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("原登录会话")
    expect(button(panel, "取消剩余")).to_have_count(0)
    assert not state.posts


def test_discrete_dates_never_expand_or_duplicate_and_back_invalidates(page, start):
    state = start()
    button(row(page, "英国站 SP 同步"), "补拉").click()
    panel = page.get_by_role("dialog")
    button(panel, "指定日期").click()
    button(panel, "添加日期").click()
    date2 = panel.get_by_label("日期 2")
    date2.fill("2026-12-12")
    button(panel, "预览补拉").click()
    expect(panel).to_contain_text("重复")
    assert not state.posts
    date2.fill("2026-12-08")
    button(panel, "预览补拉").click()
    expect(panel).to_contain_text("已有完整数据")
    assert state.posts[-1][1]["dates"] == ["2026-12-08", "2026-12-12"]
    button(panel, "调整范围").click()
    expect(panel.get_by_label("日期 2")).to_have_value("2026-12-08")
    expect(panel.get_by_label("确认文本")).to_have_count(0)
    assert len(state.posts) == 1


@pytest.mark.parametrize("title,content,dates,budget", [
    ("促销数据同步", "promotions", ["2026-12-13"], 0),
    ("达人订单同步", "order_time", [], 0),
    ("TikTok 市场采集", "products", ["2026-12-12"], 0),
    ("选品灵感周刊", "missing_nodes", [], 200),
    ("英国站广告周报", "weekly", ["2026-11-30"], 0),
])
def test_only_allowed_schedule_specific_scopes(page, start, title, content, dates, budget):
    state = start()
    button(row(page, title), "补拉").click()
    panel = page.get_by_role("dialog")
    if budget:
        field = panel.get_by_label("积分上限")
        for value in ("", "5001", "1.5"):
            field.fill(value)
            button(panel, "预览补拉").click()
            assert not state.posts
        field.fill(str(budget))
    if content == "weekly":
        panel.get_by_label("周一日期").fill("2026-12-11")
        button(panel, "预览补拉").click()
        assert not state.posts
        panel.get_by_label("周一日期").fill("2026-11-30")
    button(panel, "预览补拉").click()
    expect(panel.get_by_label("确认文本")).to_be_visible()
    assert state.posts[0][1] == dict(key={"promotions": "sp-api-promotions", "order_time": "sp-api-influencer-amazon",
                                        "products": "tiktok-market", "missing_nodes": "selection-weekly",
                                        "weekly": "weekly-uk"}[content], country="UK" if content == "weekly" else "US",
                                   dates=dates, contents=[content], budget=budget)


def test_shared_morning_check_filters_results_and_counts_without_changing_the_job(page, start):
    def prepare(state):
        morning = next(t for t in state.tasks["tasks"] if t["key"] == "ads-sp-morning")
        morning.update(data_state="有缺口", site_data={
            site: dict(data_state=result, data_note=site + " 单站结果", data_date="2026-12-12",
                       logs=[dict(at=NOW, source="晨检", result=result, note=site + " 单站明细")])
            for site, result in [("US", "有缺口"), ("UK", "完整")]})
    state = start(before=prepare)
    filters = page.locator("#desk-filters")
    filters.get_by_label("分类", exact=True).select_option(label="广告核验")
    uk = filters.get_by_label("站点", exact=True)
    gap_count = page.locator('#desk-metrics button[value="有缺口"] b')
    expect(gap_count).to_have_text("1")
    uk.select_option("UK")
    expect(gap_count).to_have_text("0")
    morning = row(page, "美英 SP 晨检")
    expect(morning.locator('[data-label="最新数据"]')).to_contain_text("完整")
    button(morning, "详情").click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("UK 单站明细")
    expect(panel).to_contain_text("UK 单站结果")
    expect(panel).not_to_contain_text("US 单站明细")
    page.keyboard.press("Escape")
    filters.get_by_label("状态", exact=True).select_option(label="有缺口")
    expect(morning).to_have_count(0)
    uk.select_option("US")
    expect(morning).to_have_count(1)
    button(page, "手动补拉").click()
    expect(panel.get_by_label("补拉站点")).to_have_value("US")
    assert not state.posts


@pytest.mark.parametrize("bad_date,expected", [(False, "完整"), (True, "待核实")])
def test_original_workspace_uses_scoped_morning_logs_during_rollout(page, start, bad_date, expected):
    def prepare(state):
        morning = next(t for t in state.tasks["tasks"] if t["key"] == "ads-sp-morning")
        morning.update(data_state="有缺口", data_date="2026-12-11",
                       data_note="计划日 2026-12-12，D-1 2026-12-11、D-8 2026-12-04。晨检 US 有缺口、UK 完整。",
                       logs=[dict(at=NOW, source="晨检", result=r, note=n) for r, n in [
                           ("已结束", "投递已送达"), ("有缺口", "US D-1 2026-12-11，日报 5/6"),
                           ("完整", "UK D-1 2026-12-11，日报 6/6"),
                           ("完整", "UK D-8 " + ("2026-12-03" if bad_date else "2026-12-04") + "，日报 6/6")]])
    state = start(before=prepare)
    site = page.locator("#desk-filters").get_by_label("站点", exact=True)
    site.select_option("UK")
    morning = row(page, "美英 SP 晨检")
    expect(morning.locator('[data-label="最新数据"]')).to_contain_text(expected)
    button(morning, "详情").click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("UK D-1")
    expect(panel).to_contain_text("投递已送达")
    expect(panel).not_to_contain_text("US D-1")
    page.keyboard.press("Escape")
    site.select_option("US")
    expect(morning.locator('[data-label="最新数据"]')).to_contain_text("有缺口")
    assert not state.posts


def test_morning_site_and_gap_use_business_day_and_stage(page, start):
    state = start()
    page.locator("#desk-filters").get_by_label("站点", exact=True).select_option("UK")
    button(row(page, "美英 SP 晨检"), "分站补拉").click()
    panel = page.get_by_role("dialog")
    expect(panel.get_by_label("补拉站点")).to_have_value("UK")
    expect(panel).to_contain_text("不重发")
    page.keyboard.press("Escape")
    button(page, "广告批次").click()
    page.get_by_role("button", name="遗留缺口").click()
    button(page.locator("#gap-list"), "补拉").click()
    expect(panel.get_by_label("业务日期")).to_have_value("2026-12-03")
    expect(panel.get_by_label("变更历史")).to_be_checked()
    button(panel, "预览补拉").click()
    expect(panel.get_by_label("确认文本")).to_be_visible()
    assert state.posts[-1][1] == dict(key="ads-sb-uk", country="UK", contents=["history"],
                                     dates=["2026-12-03"], budget=0)


@pytest.mark.parametrize("failure", ["skip", "blocked", "drift", "expired", "no-auth", "rejected"])
def test_unavailable_or_untrusted_preview_has_no_confirm_action(page, start, failure):
    state = start()
    def respond(route):
        if failure == "no-auth":
            return route.fulfill(status=403, json={"detail": "restricted"})
        if failure == "rejected":
            return route.fulfill(status=409, json={"detail": "项目正在执行。"})
        data = plan(route.request.post_data_json)
        if failure == "drift":
            data["selection"]["country"] = "UK"
        if failure == "expired":
            data["expires_at"] = "2026-12-13T14:19:59Z"
        if failure in {"skip", "blocked"}:
            data.update(ready=0, can_execute=False, reason="只读核对完成。", plan_id=None, expires_at=None,
                        skipped=int(failure == "skip"), blocked=int(failure == "blocked"))
            data["items"][0]["state"] = failure
        return route.fulfill(json=data)
    state.handlers["repairs/preview"] = respond
    button(row(page, "美国站 SP 同步"), "补拉").click()
    panel = page.get_by_role("dialog")
    button(panel, "预览补拉").click()
    wanted = {"skip": "只读核对完成", "blocked": "只读核对完成", "drift": "不一致", "expired": "过期",
              "rejected": "项目正在执行"}
    if failure == "no-auth":
        expect(page.locator("#message")).to_contain_text("无权")
        expect(page.locator("#desk-tasks")).to_have_count(0)
        expect(panel).to_have_count(0)
    else:
        expect(panel).to_contain_text(wanted[failure])
        expect(button(panel, "确认执行")).to_have_count(0)
    assert len(state.posts) == 1


def test_late_response_does_not_replace_the_new_selection(page, start):
    waiting = []
    state = start()
    state.handlers["repairs/preview"] = lambda route: waiting.append(route)
    button(row(page, "美国站 SP 同步"), "补拉").click()
    panel = page.get_by_role("dialog")
    with page.expect_request("**/repairs/preview"):
        button(panel, "预览补拉").click()
    page.keyboard.press("Escape")
    button(row(page, "英国站广告周报"), "补拉").click()
    waiting[0].fulfill(json=plan(state.posts[0][1]))
    with page.expect_request("**/repairs/preview"):
        button(panel, "预览补拉").click()
    expect(panel.get_by_label("补拉站点")).to_have_value("UK")
    expect(panel).not_to_contain_text("生产查询")
    waiting[1].fulfill(json=plan(state.posts[1][1]))
    expect(panel.get_by_label("确认文本")).to_be_visible()


def test_manual_entry_respects_filters_and_never_falls_back_to_another_project(page, start):
    state = start()
    filters = page.locator("#desk-filters")
    filters.get_by_label("来源", exact=True).select_option("Codex")
    manual = button(page, "手动补拉")
    expect(manual).to_be_disabled()
    button(page, "重置").click()
    filters.get_by_label("搜索任务").fill("美国站SP")
    expect(page.locator("#desk-tasks [data-task]")).to_have_count(1)
    manual.click()
    panel = page.get_by_role("dialog")
    expect(panel.get_by_label("补拉站点")).to_have_value("US")
    expect(panel.get_by_label("补拉任务")).to_have_value("ads-sp")
    panel.get_by_label("补拉任务").select_option("weekly")
    button(panel, "连续周").click()
    panel.get_by_label("开始日期").fill("2026-09-07")
    button(panel, "预览补拉").click()
    expect(panel).to_contain_text("最多 8 周")
    assert not state.posts
    panel.get_by_label("开始日期").fill("2026-11-23")
    button(panel, "预览补拉").click()
    expect(panel.get_by_label("确认文本")).to_be_visible()
    assert state.posts[0][1]["dates"] == ["2026-11-23", "2026-11-30"]


def test_refresh_failure_suspends_manual_entries_and_does_not_expose_private_errors(page, start):
    state = start()
    filters = page.locator("#desk-filters")
    filters.get_by_label("状态", exact=True).select_option(label="有缺口")
    state.handlers["workspace"] = lambda route: route.fulfill(status=503, json=dict(detail="private-do-not-render"))
    button(page, "刷新").click()
    expect(page.locator("#desk-results")).to_contain_text("失败")
    expect(page.locator("#desk-tasks [data-task]")).to_have_count(2)
    expect(button(page, "手动补拉")).to_be_disabled()
    expect(page.locator("#desk")).not_to_contain_text("private-do-not-render")
    del state.handlers["workspace"]
    button(page, "刷新").click()
    expect(button(page, "手动补拉")).to_be_enabled()
    assert not state.posts


def test_overview_auth_change_drops_existing_plan_and_filters(page, start):
    state = start()
    panel = page.get_by_role("dialog")
    page.locator("#desk-query").fill("SP")
    button(row(page, "美国站 SP 同步"), "补拉").click()
    button(panel, "预览补拉").click()
    expect(panel.get_by_label("确认文本")).to_be_visible()
    state.overview["control"]["csrf"] = "another-session"
    page.evaluate("window.load(true)")
    expect(panel).to_have_count(0)
    expect(page.locator("#desk-query")).to_have_value("")
    expect(page.locator("#desk-tasks [data-task]")).to_have_count(17)
    assert len(state.posts) == 1


def test_known_cycle_gap_selects_exact_business_day_instead_of_plan_day(page, start):
    state = start()
    state.handlers["cycles/ads-sb-us.2026-12-13"] = lambda route: route.fulfill(json={
        **detail("ads-sb-us", "2026-12-12"), "id": "ads-sb-us.2026-12-13", "planned": "2026-12-13"})
    button(page, "广告批次").click()
    page.get_by_role("button", name="美国站同步").last.click()
    panel = page.get_by_role("dialog")
    button(panel, "补拉变更历史").last.click()
    expect(panel.get_by_label("业务日期")).to_have_value("2026-12-04")
    expect(panel.get_by_label("变更历史")).to_be_checked()
    assert not state.posts


def test_confirm_unconfirmed_response_does_not_offer_resubmit(page, start):
    state = start()
    state.handlers["repairs/confirm"] = lambda route: route.abort()
    button(row(page, "美国站 SP 同步"), "补拉").click()
    panel = page.get_by_role("dialog")
    button(panel, "预览补拉").click()
    panel.get_by_label("确认文本").fill("Confirm")
    button(panel, "确认执行").click()
    expect(panel).to_contain_text("未确认执行结果")
    expect(button(panel, "确认执行")).to_have_count(0)
    button(panel, "查看记录").click()
    expect(page.locator("#desk-records")).to_contain_text("暂无")
    assert len(state.posts) == 2


def test_disabled_morning_and_unregistered_tasks_never_start_a_different_job(page, start):
    def setup(state):
        for task in state.tasks["tasks"]:
            if task["key"] == "ads-sp-morning":
                task.update(enabled=False, execution="已暂停", repair_note="请核实晨检登记信息。")
            if task["key"] == "ads-sb-uk":
                task.update(repair=None, repair_note="仅供查看。")
    state = start(before=setup)
    expect(button(row(page, "美英 SP 晨检"), "详情")).to_be_visible()
    expect(button(row(page, "美英 SP 晨检"), "分站补拉")).to_have_count(0)
    button(row(page, "美英 SP 晨检"), "详情").click()
    expect(page.get_by_role("dialog")).to_contain_text("请核实晨检登记信息")
    page.keyboard.press("Escape")
    expect(button(row(page, "英国站 SB 同步"), "补拉")).to_have_count(0)
    assert not state.posts


def test_missing_desk_endpoint_during_rolling_deploy_keeps_existing_inventory(page, start):
    def setup(state):
        state.handlers["workspace"] = lambda route: route.fulfill(status=404, json={})
    start(before=setup)
    expect(page.locator("#message")).to_contain_text("原调度页面")
    expect(page.locator("#headline")).to_be_visible()
    expect(page.locator("#project")).to_be_visible()
    expect(button(page, "手动补拉")).to_have_count(0)


def test_replaced_scope_on_empty_rows_or_extra_dates_is_not_executable(page, start):
    state = start()
    def respond(route):
        data = plan(route.request.post_data_json)
        data["items"].append(dict(data["items"][0], date="2026-12-03"))
        data["ready"] = 2
        return route.fulfill(json=data)
    state.handlers["repairs/preview"] = respond
    button(row(page, "美国站 SP 同步"), "补拉").click()
    dialog = page.get_by_role("dialog")
    button(dialog, "预览补拉").click()
    expect(dialog).to_contain_text("不一致")
    expect(button(dialog, "确认执行")).to_have_count(0)
    assert len(state.posts) == 1


def test_task_disappearance_after_preview_revokes_submit(page, start):
    state = start()
    button(row(page, "美国站 SP 同步"), "补拉").click()
    dialog = page.get_by_role("dialog")
    button(dialog, "预览补拉").click()
    dialog.get_by_label("确认文本").fill("Confirm")
    expect(button(dialog, "确认执行")).to_be_enabled()
    state.tasks["tasks"] = [t for t in state.tasks["tasks"] if t["key"] != "ads-sp-us"]
    page.evaluate("window.load(true)")
    expect(dialog).to_contain_text("现场已变化")
    expect(button(dialog, "确认执行")).to_have_count(0)
    assert len(state.posts) == 1


def test_records_cannot_start_a_repair_until_the_manifest_arrives(page, start):
    waiting = []
    def delayed(state):
        state.handlers["workspace"] = lambda route: waiting.append(route)
    state = start(before=delayed)
    button(page, "补拉记录").click()
    manual = button(page, "手动补拉")
    assert manual.is_disabled()
    waiting[0].fulfill(json=state.tasks)
    expect(manual).to_be_enabled()
    assert not state.posts
