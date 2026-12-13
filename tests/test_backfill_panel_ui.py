"""Real Chromium, synthetic origin and JSON. No ASGI lifespan, server, session or bridge."""

import calendar
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

import portal


ORIGIN = "https://portal.invalid"
PLAN = "00000000-0000-4000-8000-000000000001"
RUN = "00000000-0000-4000-8000-000000000002"
IDS = {
    "ads-sp-us": r"\AmazonAdsApiDailySpSync",
    "ads-sp-uk": r"\AmazonAdsApiDailyUkSpReports",
    "ads-sb-us": r"\AmazonAdsApiDailySbSync",
    "ads-sb-uk": r"\AmazonAdsApiDailySbSyncUK",
    "sp-api-promotions": r"\AmazonPromotionDailySync",
    "sp-api-influencer-amazon": r"\AmazonInfluencerOrderDailySync",
}
US, UK, _, _, PROMO, INFL = IDS
STATES = ["complete", "partial", "complete", "missing", "blocked", "unknown"]
LABELS = ["完整", "部分", "缺失", "阻塞", "未知", "不可补"]


def task(key):
    ads, uk = key.startswith("ads"), key.endswith("-uk")
    return dict(task_key=key, task_id=IDS[key], project_id="amazon_official_ads" if ads else "amazon_official_sp",
                kind="ads" if ads else "promotion" if key == PROMO else "influencer",
                country="UK" if uk else "US", product=key[4:6].upper() if ads else None,
                timezone=("Europe/London" if uk else "America/Los_Angeles") if ads else "Asia/Shanghai",
                profile_id=("1933207301971003" if uk else "411773750468707") if ads else None,
                local_today="2024-02-29" if ads and not uk else "2024-03-01", available=True)


def month_data(key, month):
    t = task(key)
    days = []
    for i in range(1, calendar.monthrange(*map(int, month.split("-")))[1] + 1):
        date = f"{month}-{i:02}"
        state = STATES[i-1] if i <= 6 else "missing" if i == 31 else "complete"
        if key == PROMO:
            state = "missing" if date == t["local_today"] else "not_available"
        elif date >= t["local_today"]:
            state = "not_available"
        day = dict(date=date, state=state)
        if state == "partial":
            day["evidence"] = [dict(key="history", state="missing", counts={"durable": None})]
        if state == "blocked":
            day["error_codes"] = ["RECONCILE_REQUIRED"]
        days.append(day)
    return dict(task_key=key, month=month, timezone=t["timezone"], local_today=t["local_today"], days=days, error_codes=[])


def make_plan(body):
    now = datetime.now(timezone.utc)
    dates, key = body.get("selected_dates", []), body["task_key"]
    days = [dict(date=d, state="missing") for d in dates]
    if "start_date" in body:
        assert set(body) == {"task_key", "start_date", "end_date"}
        first, last = (date.fromisoformat(body[field]) for field in ("start_date", "end_date"))
        assert 0 <= (last-first).days < 31
        interval = [first + timedelta(days=i) for i in range((last-first).days+1)]
        days = [month_data(key, d.strftime("%Y-%m"))["days"][d.day-1] for d in interval]
        dates = [d["date"] for d in days if d["state"] in {"partial", "missing"}]
    disclosure = dict(method="GET", path="/reports", query={}, region="NA", marketplace="ATVPDKIKX0DER",
                      environment="production", purpose="report_sync", dates=dates, sensitive_fields=[],
                      storage=["local_reports"])
    if key == PROMO:
        disclosure.update(method="POST", path="/reports/2021-06-30/reports",
                          request_body=dict(reportType="GET_COUPON_PERFORMANCE_REPORT", marketplaceIds=["ATVPDKIKX0DER"],
                                            reportOptions=dict(couponStartDateFrom="2024-02-01T00:00:00Z",
                                                               couponStartDateTo="2024-03-01T00:00:00Z")))
    if key == INFL:
        disclosure["counts"] = {"records": 6, "order_time": 4, "tracking": 2}
    operation = {PROMO: "promotions", INFL: "influencer"}.get(key, "history")
    return dict(protocol=1, plan_id=PLAN, task_key=key, scope_digest="a"*64, checked_at_utc=now.isoformat(),
                created_at_utc=now.isoformat(), expires_at_utc=(now+timedelta(minutes=15)).isoformat(),
                days=days,
                steps=[dict(operation=operation, dates=dates[i:i+2]) for i in range(0, len(dates), 2)] or
                      ([dict(operation=operation, dates=[])] if key == INFL else []), disclosure=[disclosure], error_codes=[])


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


class Site:
    def __init__(self, context):
        self.context = context
        self.caps = dict(tasks=[task(k) for k in IDS], can_execute=True, active_run=None)
        self.calls, self.unexpected, self.errors = [], [], []
        self.plan = self.run = None
        self.prefix = "/"

    def schedules(self):
        groups = {}
        for key in IDS:
            t = task(key)
            group = groups.setdefault(t["project_id"], dict(id=t["project_id"], name=t["project_id"], tasks=[]))
            group["tasks"].append(dict(id=t["task_id"], name=t["task_id"][1:], country=t["country"], product=t["product"],
                                       enabled=key != UK, last_outcome="failed"))
        for other in [IDS[US].lower(), IDS[US]+"Copy", r"\folder"+IDS[US], r"\AmazonAdsApiWebService"]:
            groups["amazon_official_ads"]["tasks"].append(dict(id=other, name=IDS[US][1:], last_outcome="success"))
        return dict(platform="Windows", available=True, groups=list(groups.values()), summary={"total": 10})

    def handle(self, route):
        req = route.request
        url = urlsplit(req.url)
        base = self.prefix + "api/"
        if url.netloc == "portal.invalid" and url.path == self.prefix:
            page = portal.render_portal_page(portal.LOGIN_USERNAME)
            if self.prefix != "/":
                page = page.replace("/api/", "/amazon/api/")  # actual nginx HTML sub_filter
            return route.fulfill(content_type="text/html", body=page)
        if url.netloc == "portal.invalid" and url.path == self.prefix + "login":
            return route.fulfill(content_type="text/html", body="<title>Mock login</title>")
        if url.netloc == "portal.invalid" and url.path.startswith(base):
            path = url.path[len(base):]
            if path == "status":
                return route.fulfill(json=dict(services={k: {**s, "online": False} for k, s in portal.SERVICES.items()},
                                               controls={"enabled": True}))
            if path == "schedules":
                return route.fulfill(json=self.schedules())
            if path.startswith("backfill/"):
                path = path.removeprefix("backfill/")
                body = req.post_data_json if req.post_data else None
                self.calls.append((path, body))
                if req.method == "POST":
                    assert req.headers["x-portal-backfill"] == "1" and req.headers["origin"] == ORIGIN
                if path == "capabilities":
                    return route.fulfill(json=self.caps)
                if path == "calendar":
                    q = parse_qs(url.query)
                    assert set(q) == {"task_key", "month"} and q["task_key"][0] != INFL
                    return route.fulfill(json=month_data(q["task_key"][0], q["month"][0]))
                if path == "check":
                    self.plan = make_plan(body)
                    return route.fulfill(json=self.plan)
                if path == "execute":
                    assert body == {"plan_id": PLAN, "confirmation": "Confirm"}
                    self.run = self.run or dict(self.plan, run_id=RUN, status="running", updated_at_utc=self.plan["created_at_utc"],
                                                current_step=0, completed_dates=[], counts={}, cancel_requested=False,
                                                recovery_required=False, events=[])
                    self.caps["active_run"] = self.run
                    return route.fulfill(json=self.run)
                if path == "runs/"+RUN+"/cancel":
                    self.run["cancel_requested"] = True
                    return route.fulfill(json=self.run)
                if path == "runs/"+RUN and self.run:
                    return route.fulfill(json=self.run)
        self.unexpected.append(req.url)
        route.abort()

    def page(self, prefix=None, width=1440, height=1000, theme="dark"):
        if prefix:
            self.prefix = prefix
        page = self.context.new_page()
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        page.set_default_timeout(2500)
        page.set_viewport_size(dict(width=width, height=height))
        page.add_init_script(f"localStorage.setItem('amazon-portal-theme','{theme}')")
        page.add_init_script("""const realFetch = window.fetch;
            window.fetch = (url, opts) => {
              if (String(url).includes('backfill/') && !String(url).startsWith('api/backfill/'))
                throw Error('Non-relative backfill URL');
              return realFetch(url, opts);
            };""")
        page.goto(ORIGIN + self.prefix)
        if width <= 960:
            page.locator("#schedule-list-disclosure > summary").click()
        return page

    def bodies(self, path):
        return [body for name, body in self.calls if name == path]


@pytest.fixture
def site(chromium):
    context = chromium.new_context(service_workers="block")
    s = Site(context)
    context.route("**/*", s.handle)
    yield s
    context.close()
    assert not s.unexpected and not s.errors


def trigger(page, key):
    return page.locator(".schedule-task").filter(has=page.get_by_title(IDS[key], exact=True)).get_by_role("button", name="补齐数据")


def open_task(page, key):
    trigger(page, key).press("Enter")
    dialog = page.get_by_role("dialog", name="补齐数据")
    expect(dialog).to_be_visible()
    return dialog


def button(dialog, name):
    return dialog.get_by_role("button", name=name, exact=True)


def shot(page, name):
    if os.getenv("BACKFILL_UI_SHOTS") == "1":
        out = Path(__file__).resolve().parents[1] / ".test-runs" / "backfill-review"
        out.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=out / (name+".png"))


@pytest.mark.parametrize("prefix", ["/", "/amazon/"])
def test_exact_catalog_ids_and_sparse_calendar(site, prefix):
    page = site.page(prefix)
    expect(page.locator('.schedule-task button')).to_have_count(6, timeout=1500)
    page.evaluate("refreshSchedules()")
    expect(page.locator('.schedule-task button')).to_have_count(6)
    for key in IDS:
        expect(trigger(page, key)).to_have_attribute("title", "补齐数据")
    d = open_task(page, US)
    expect(d).to_contain_text("411773750468707")
    expect(d).to_contain_text("America/Los_Angeles")
    expect(d.locator("[data-date]")).to_have_count(29)
    for idx, label in zip([0, 1, 3, 4, 5, 28], LABELS):
        cell = d.locator("[data-date]").nth(idx)
        expect(cell).to_have_accessible_name(re.compile(label))
        assert cell.is_enabled() == (idx in [1, 3])
    button(d, "只选缺失").click()
    expect(d.locator('[aria-pressed="true"][data-date]')).to_have_count(2)
    d.locator("#bf-evidence > summary").click()
    d.get_by_label("查看日期依据").select_option("2024-02-02")
    expect(d.locator("#bf-detail")).to_contain_text("history")
    expect(d.locator("#bf-detail")).to_contain_text("durable: 未知")
    d.get_by_label("查看日期依据").select_option("2024-02-05")
    expect(d.locator("#bf-detail")).to_contain_text("RECONCILE_REQUIRED")
    button(d, "检查缺失").click()
    expect(d).to_contain_text("local_reports")
    assert site.bodies("check") == [{"task_key": US, "selected_dates": ["2024-02-02", "2024-02-04"]}]
    for text in ("production", "/reports", "history", "2024-02-04"):
        expect(d).to_contain_text(text)
    shot(page, "review")
    confirm = d.get_by_label("确认文本")
    for wrong in ["confirm", " Confirm", "Confirm "]:
        confirm.fill(wrong)
        expect(button(d, "确认执行")).to_be_disabled()
    confirm.fill("Confirm")
    button(d, "确认执行").press("Enter")
    expect(d).to_contain_text(RUN)
    shot(page, "running")
    page.keyboard.press("Escape")
    expect(trigger(page, US)).to_be_focused()
    assert not site.bodies("runs/"+RUN+"/cancel")
    d = open_task(page, US)
    button(d, "取消后续批次").click()
    expect(button(d, "取消后续批次")).to_be_disabled()
    assert len(site.bodies("execute")) == len(site.bodies("runs/"+RUN+"/cancel")) == 1


def test_range_across_months_limits_and_disabled_windows_task(site):
    page = site.page()
    d = open_task(page, UK)
    expect(d).to_contain_text("Europe/London")
    expect(d).to_contain_text("1933207301971003")
    button(d, "上个月").click()
    expect(d.locator("[data-date]").first).to_have_attribute("data-date", "2024-02-01")
    button(d, "下个月").click()
    expect(d.locator("[data-date]").first).to_have_attribute("data-date", "2024-03-01")
    d.get_by_label("开始日期").fill("2024-01-03")
    d.get_by_label("结束日期").fill("2024-02-03")
    expect(d).to_contain_text("31")
    expect(button(d, "检查缺失")).to_be_disabled()
    d.get_by_label("开始日期").fill("2024-01-04")
    button(d, "只选缺失").click()
    button(d, "检查缺失").click()
    expect(d.get_by_label("确认文本")).to_be_visible()
    assert site.bodies("check") == [{"task_key": UK, "selected_dates": ["2024-01-04","2024-01-31","2024-02-02"]}]
    d.get_by_label("确认文本").fill("Confirm")
    button(d, "确认执行").click()
    expect(d).to_contain_text(RUN)


def test_viewer_can_check_not_execute_or_cancel(site):
    site.caps["can_execute"] = False
    page = site.page()
    d = open_task(page, INFL)
    expect(d).to_contain_text("不查询 TikTok")
    expect(d.locator("input[type=date]:visible, [data-date]:visible")).to_have_count(0)
    button(d, "检查缺失").click()
    expect(d).to_contain_text("tracking")
    assert site.bodies("check") == [{"task_key": INFL}]
    assert not site.bodies("calendar")
    expect(d.get_by_label("确认文本")).to_have_count(0)
    expect(button(d, "确认执行")).to_have_count(0)
    expect(d).to_contain_text("主账号")


def test_promotion_observation_not_historical_query_bounds(site):
    page = site.page(width=320, height=720, theme="light")
    d = open_task(page, PROMO)
    expect(d).to_contain_text("观察")
    expect(d.locator("[data-date]:enabled")).to_have_count(1)
    button(d, "只选缺失").click()
    button(d, "检查缺失").click()
    expect(d).to_contain_text("couponStartDateFrom")
    expect(d).to_contain_text("2024-02-01T00:00:00Z")
    expect(d).to_contain_text("GET_COUPON_PERFORMANCE_REPORT")
    assert site.bodies("check") == [{"task_key": PROMO, "selected_dates": ["2024-03-01"]}]
    d.get_by_label("确认文本").scroll_into_view_if_needed()
    assert d.evaluate("e=>e.scrollWidth<=e.clientWidth && e.querySelector('.bf-main').scrollWidth<=e.querySelector('.bf-main').clientWidth")
    shot(page, "promotion-scope-320")


def test_bridge_not_available_and_read_failure_not_no_missing(site):
    site.caps["tasks"][0]["available"] = False
    page = site.page()
    d = open_task(page, US)
    expect(d).to_contain_text("业务桥接不可用")
    expect(d).to_contain_text("无法判断缺失")
    expect(button(d, "检查缺失")).to_be_disabled()
    shot(page, "unavailable")
    page.keyboard.press("Escape")
    def broken(route):
        data = month_data(UK, "2024-03")
        data.update(error_codes=["PREVIEW_UNAVAILABLE"])
        route.fulfill(json=data)
    page.route("**/backfill/calendar?*", broken)
    d = open_task(page, UK)
    expect(d).to_contain_text("PREVIEW_UNAVAILABLE")
    expect(button(d, "检查缺失")).to_be_disabled()
    assert not site.bodies("execute")


@pytest.mark.parametrize("width,height,theme", [(1440,1000,"dark"), (1024,900,"light"), (390,844,"dark"), (320,720,"light")])
def test_modal_keyboard_and_geometry(site, width, height, theme):
    page = site.page(width=width, height=height, theme=theme)
    d = open_task(page, US)
    cells = d.locator("[data-date]")
    expect(cells).to_have_count(29)
    expect(cells.nth(1)).to_be_enabled()
    assert page.locator("html").get_attribute("data-theme") == theme
    boxes = [cells.nth(i).bounding_box() for i in range(29)]
    assert len({round(b["x"]) for b in boxes}) == 7
    assert len({round(b["width"]) for b in boxes}) <= 2
    assert d.evaluate("(e)=>e.scrollWidth <= e.clientWidth && e.getBoundingClientRect().right <= innerWidth")
    assert cells.evaluate_all("es=>es.every(e=>e.scrollWidth<=e.clientWidth && e.scrollHeight<=e.clientHeight)")
    assert cells.first.evaluate("e=>Number(getComputedStyle(e).opacity) === 1")
    assert cells.first.locator(".bf-symbol").is_visible()
    for name in ["只选缺失", "检查缺失"]:
        assert button(d, name).evaluate("""e=>{
            const r=e.getBoundingClientRect();
            return e.contains(document.elementFromPoint(r.x+r.width/2,r.bottom-2));
        }""")
    shot(page, f"calendar-{width}-{theme}")
    for key in ["Shift+Tab"]*3 + ["Tab"]*18:
        page.keyboard.press(key)
        assert d.evaluate("e=>e.contains(document.activeElement)")
    page.evaluate("refreshSchedules()")  # original opener is detached
    page.keyboard.press("Escape")
    expect(trigger(page, US)).to_be_focused()


def test_stale_calendar_and_check_do_not_cross_task_or_month(site):
    page = site.page()
    held = []
    page.route("**/calendar?*month=2024-02*", lambda r: held.append(r))
    d = open_task(page, US)
    button(d, "上个月").click()
    expect(d.locator("[data-date]").first).to_have_attribute("data-date", "2024-01-01")
    assert held
    held.pop().fulfill(json=month_data(US, "2024-02"))
    button(d, "只选缺失").click()
    page.route("**/backfill/check", lambda r: held.append(r))
    with page.expect_request("**/backfill/check"):
        button(d, "检查缺失").click()
    page.keyboard.press("Escape")
    d = open_task(page, UK)
    expect(d.locator("[data-date]").first).to_have_attribute("data-date", "2024-03-01")
    held.pop().fulfill(json=make_plan({"task_key": US, "selected_dates":["2024-01-04"]}))
    expect(d).to_contain_text("Europe/London")
    expect(d.get_by_label("确认文本")).to_have_count(0)
    assert not site.bodies("execute")


def test_uncertain_execute_never_reposts_and_server_errors_are_text(site):
    page = site.page()
    d = open_task(page, INFL)
    button(d, "检查缺失").click()
    confirm = d.get_by_label("确认文本")
    confirm.fill("Confirm")
    attempts = []
    def uncertain(route):
        attempts.append(route.request.post_data_json)
        route.abort()
    page.route("**/backfill/execute", uncertain)
    button(d, "确认执行").click()
    expect(d).to_contain_text("核查")
    expect(d).to_contain_text(PLAN)
    page.clock.fast_forward(9000)
    assert len(attempts) == 1
    page.keyboard.press("Escape")
    d = open_task(page, INFL)
    payload = "<b>OFFLINE_TEST</b>"
    page.route("**/backfill/check", lambda r: r.fulfill(status=409, json={"detail":payload}))
    button(d, "检查缺失").click()
    expect(d).to_contain_text(payload)
    assert d.locator("b").filter(has_text="OFFLINE_TEST").count() == 0
    expect(d.get_by_label("确认文本")).to_have_count(0)


def test_two_tabs_same_plan_show_same_run_and_poll_without_resubmit(site):
    tabs = [site.page(), site.page()]
    dialogs = [open_task(page, INFL) for page in tabs]
    for d in dialogs:
        button(d, "检查缺失").click()
        d.get_by_label("确认文本").fill("Confirm")
    for d in dialogs:
        button(d, "确认执行").click()
        expect(d).to_contain_text(RUN)
    assert site.bodies("execute") == [dict(plan_id=PLAN, confirmation="Confirm")]*2
    site.run.update(status="partial", error_codes=["SCOPE_CHANGED"],
                    events=[dict(code="<i>SAFE_LOG</i>", counts={"saved":2}, created_at_utc=site.plan["created_at_utc"])])
    for d in dialogs:
        expect(d).to_contain_text("SCOPE_CHANGED", timeout=6000)
        expect(d).to_contain_text("<i>SAFE_LOG</i>")
        assert not d.locator("i").count()
    assert len(site.bodies("execute")) == 2


def test_login_redirect_preserves_gateway_prefix(site):
    page = site.page("/amazon/")
    d = open_task(page, INFL)
    page.route("**/backfill/check", lambda r: r.fulfill(status=401, json={"detail":"LOGIN_REQUIRED"}))
    button(d, "检查缺失").click()
    page.wait_for_url("**/amazon/login?next=%2Famazon%2F")


def test_late_catalog_and_catalog_read_error(site):
    held = []
    site.context.route("**/backfill/capabilities", lambda r: held.append(r))
    page = site.page()
    expect(page.locator(".schedule-task")).to_have_count(10)
    expect(page.locator(".bf-trigger")).to_have_count(0)
    held.pop().fulfill(status=503, json={"detail":"BACKFILL_UNAVAILABLE"})
    expect(page.locator("#backfill-notice")).to_contain_text("无法判断缺失")
    with page.expect_request("**/capabilities"):
        page.locator("#backfill-notice").get_by_role("button", name="重试").click()
    held.pop().fulfill(json=site.caps)
    expect(page.locator(".bf-trigger")).to_have_count(6)
    page.evaluate("refreshSchedules()")
    expect(page.locator(".bf-trigger")).to_have_count(6)


def test_manual_deselection_sends_exact_subset_and_disabled_task_is_not_authority(site):
    site.caps["can_execute"] = False
    page = site.page()
    d = open_task(page, UK)
    button(d, "上个月").click()
    button(d, "只选缺失").click()
    d.locator('[data-date="2024-02-02"]').click()
    button(d, "检查缺失").click()
    expect(d).to_contain_text("local_reports")
    assert site.bodies("check") == [{"task_key":UK, "selected_dates":["2024-02-04"]}]
    expect(button(d, "确认执行")).to_have_count(0)
    site.run = dict(site.plan, run_id=RUN, status="waiting", updated_at_utc=site.plan["created_at_utc"],
                    current_step=0, completed_dates=[], counts={}, cancel_requested=False, recovery_required=False,
                    events=[])
    site.caps["active_run"] = site.run
    page.keyboard.press("Escape")
    d = open_task(page, UK)
    expect(d).to_contain_text(RUN)
    expect(button(d, "取消后续批次")).to_have_count(0)
    assert not site.bodies("execute")


@pytest.mark.parametrize("change", ["blocked", "expired", "missing_id", "changed_scope"])
def test_bad_or_expired_plan_cannot_confirm(site, change):
    page = site.page()
    d = open_task(page, US)
    button(d, "只选缺失").click()
    def bad(route):
        plan = make_plan(route.request.post_data_json)
        if change == "expired":
            plan["expires_at_utc"] = "2024-01-01T00:00:00Z"
        elif change == "blocked":
            plan["days"][0]["state"] = "blocked"
        elif change == "missing_id":
            plan["plan_id"] = None
        else:
            plan["steps"][0]["dates"].append("2024-02-03")
        route.fulfill(json=plan)
    page.route("**/backfill/check", bad)
    button(d, "检查缺失").click()
    expect(d).to_contain_text("过期" if change == "expired" else "不能执行")
    if d.get_by_label("确认文本").count():
        d.get_by_label("确认文本").fill("Confirm")
        expect(button(d,"确认执行")).to_be_disabled()
    else:
        expect(button(d,"确认执行")).to_have_count(0)
    assert not site.bodies("execute")


def test_status_error_retains_run_and_manual_read_restores_controls(site):
    page = site.page()
    d = open_task(page, INFL)
    button(d,"检查缺失").click()
    d.get_by_label("确认文本").fill("Confirm")
    button(d,"确认执行").click()
    expect(d).to_contain_text(RUN)
    page.route("**/runs/"+RUN, lambda r: r.fulfill(status=503, json={"detail":"STORE_UNAVAILABLE"}), times=1)
    expect(d).to_contain_text("STORE_UNAVAILABLE", timeout=6000)
    expect(d).to_contain_text(RUN)
    button(d,"重读状态").click()
    expect(button(d,"取消后续批次")).to_be_enabled(timeout=1500)
    expect(d).not_to_contain_text("STORE_UNAVAILABLE")
    assert len(site.bodies("execute")) == 1


def test_uncertain_receipt_discovered_by_read_only_then_late_poll_is_isolated(site):
    page = site.page()
    d = open_task(page, INFL)
    button(d,"检查缺失").click()
    d.get_by_label("确认文本").fill("Confirm")
    attempts, held = [], []
    def lost_receipt(route):
        attempts.append(route.request.post_data_json)
        site.run = dict(site.plan, run_id=RUN, status="running", updated_at_utc=site.plan["created_at_utc"],
                        current_step=0, completed_dates=[], counts={}, cancel_requested=False, recovery_required=False,
                        events=[])
        site.caps["active_run"] = site.run
        route.abort()
    page.route("**/backfill/execute", lost_receipt)
    page.route("**/runs/"+RUN, lambda r: held.append(r))
    button(d,"确认执行").click()
    button(d,"核查作业状态").click()
    expect(d).to_contain_text(RUN)
    page.wait_for_event("request", predicate=lambda req: req.url.endswith(RUN), timeout=5500)
    page.keyboard.press("Escape")
    d = open_task(page, US)
    expect(d.locator('[data-date="2024-02-04"]')).to_be_enabled()
    with page.expect_request_finished(predicate=lambda req: req.url.endswith(RUN)):
        held.pop().fulfill(json=dict(site.run,status="failed",error_codes=["OLD_RUN"]))
    page.evaluate("new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
    expect(d).not_to_contain_text("OLD_RUN")
    expect(d.locator('[data-date="2024-02-04"]')).to_be_enabled()
    assert attempts == [dict(plan_id=PLAN, confirmation="Confirm")]


def run_for(plan, status, **fields):
    return dict(plan, run_id=RUN, status=status, updated_at_utc=plan["created_at_utc"],
                current_step=None, completed_dates=[], counts={}, cancel_requested=False,
                recovery_required=False, events=[], **fields)


def pause_mock_reply(page, suffix):
    """Capture one routed JSON response; let the test settle its fetch promise."""
    page.evaluate("""suffix => {
        const upstream = window.fetch;
        let resume;
        const gate = new Promise(resolve => { resume = resolve; });
        const slot = (window.mockReplies ??= {})[suffix] = {resume};
        window.fetch = async (...args) => {
            if (slot.used || args[0] !== 'api/backfill/'+suffix) return upstream(...args);
            slot.used = true;
            const res = await upstream(...args), data = await res.json();
            slot.ready = true;
            if (await gate) throw TypeError('mock response lost');
            return {ok:res.ok, status:res.status, json:async () => data};
        };
    }""", suffix)


def await_mock_reply(page, suffix):
    page.wait_for_function("s => window.mockReplies[s].ready", arg=suffix, timeout=5500)


def settle_mock_reply(page, suffix, *, lost=False):
    page.evaluate("""async ([s,lost]) => {
        window.mockReplies[s].resume(lost);
        await new Promise(done => setTimeout(done,0));
    }""", [suffix, lost])


def close_before_keyboard_switch(page, key):
    # The native close event restores sidebar focus; don't race it with the next Enter.
    page.evaluate("""() => { window.mockClosed = new Promise(done =>
        document.getElementById('bf-dialog').addEventListener('close', () => done(), {once:true})); }""")
    page.keyboard.press("Escape")
    page.evaluate("() => window.mockClosed")
    expect(trigger(page, key)).to_be_focused()


def submit_with_paused_reply(site, *, terminal=False):
    page = site.page("/amazon/")
    pause_mock_reply(page, "execute")
    d = open_task(page, INFL)
    button(d, "检查缺失").click()
    d.get_by_label("确认文本").fill("Confirm")
    if terminal:
        site.run = run_for(site.plan, "failed", error_codes=["SCOPE_CHANGED"])
    button(d, "确认执行").click()
    await_mock_reply(page, "execute")
    page.keyboard.press("Escape")
    expect(trigger(page, INFL)).to_be_focused()
    return page


@pytest.mark.parametrize("post_first", [True, False])
def test_closed_discovery_retains_matching_id_in_either_order(site, post_first):
    page = submit_with_paused_reply(site)
    pause_mock_reply(page, "capabilities")
    d = open_task(page, INFL)
    await_mock_reply(page, "capabilities")
    page.keyboard.press("Escape")
    expect(d).not_to_be_visible()
    site.run.update(status="failed", error_codes=["SCOPE_CHANGED"])
    site.caps["active_run"] = None
    order = ["execute","capabilities"] if post_first else ["capabilities","execute"]
    for suffix in order:
        settle_mock_reply(page, suffix, lost=suffix == "execute")
        expect(d).not_to_be_visible()
    assert not site.bodies("runs/"+RUN)
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN, timeout=1500)
    expect(d).to_contain_text("SCOPE_CHANGED", timeout=5500)
    assert site.bodies("runs/"+RUN)
    assert site.bodies("execute") == [dict(plan_id=PLAN, confirmation="Confirm")]
    assert not site.bodies("runs/"+RUN+"/cancel")


@pytest.mark.parametrize("error_first", [True, False])
def test_terminal_receipt_outranks_status_error_in_either_order(site, error_first):
    page = submit_with_paused_reply(site, terminal=True)
    site.caps["active_run"] = run_for(site.plan, "running")
    status = "runs/"+RUN
    pause_mock_reply(page, status)
    page.route("**/"+status, lambda r: r.fulfill(status=503, json={"detail":"STORE_UNAVAILABLE"}), times=1)
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN)
    await_mock_reply(page, status)
    site.caps["active_run"] = None
    if error_first:
        settle_mock_reply(page, status)
        expect(d).to_contain_text("STORE_UNAVAILABLE")
        expect(button(d,"重读状态")).to_be_visible()
    settle_mock_reply(page, "execute")
    expect(d).to_contain_text("SCOPE_CHANGED", timeout=1500)
    if not error_first:
        settle_mock_reply(page, status)
    expect(d).to_contain_text(RUN)
    expect(d).not_to_contain_text("STORE_UNAVAILABLE")
    expect(button(d,"重读状态")).to_have_count(0)
    expect(button(d,"取消后续批次")).to_have_count(0)
    expect(button(d,"返回检查")).to_be_visible()
    assert site.bodies("execute") == [dict(plan_id=PLAN, confirmation="Confirm")]
    assert not site.bodies(status+"/cancel")


def test_closed_manual_discovery_retains_receipt_without_repainting_another_task(site):
    page = submit_with_paused_reply(site)
    running = site.caps["active_run"]
    site.caps["active_run"] = None
    d = open_task(page, INFL)
    expect(d).to_contain_text(PLAN)
    settle_mock_reply(page, "execute", lost=True)
    site.caps["active_run"] = running
    pause_mock_reply(page, "capabilities")
    button(d,"核查作业状态").click()
    await_mock_reply(page, "capabilities")
    close_before_keyboard_switch(page, INFL)
    site.caps["active_run"] = None
    site.run = dict(running, status="failed", error_codes=["SCOPE_CHANGED"])
    uk = open_task(page, UK)
    expect(uk.locator('[data-date="2024-03-01"]')).to_be_visible()
    settle_mock_reply(page, "capabilities")
    expect(uk).not_to_contain_text(RUN)
    expect(uk).to_contain_text("Europe/London")
    close_before_keyboard_switch(page, UK)
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN)
    expect(d).to_contain_text("SCOPE_CHANGED", timeout=5500)
    assert site.bodies("execute") == [dict(plan_id=PLAN, confirmation="Confirm")]
    assert not site.bodies("runs/"+RUN+"/cancel")


@pytest.mark.parametrize("retired", ["dismissed", "superseded"])
def test_retired_plan_ignores_late_discovery(site, retired):
    page = submit_with_paused_reply(site, terminal=retired == "dismissed")
    site.caps["active_run"] = run_for(site.plan, "running")
    pause_mock_reply(page, "capabilities")
    open_task(page, INFL)
    await_mock_reply(page, "capabilities")
    page.keyboard.press("Escape")
    site.caps["active_run"] = None
    settle_mock_reply(page, "execute", lost=retired == "superseded")
    d = open_task(page, INFL)
    if retired == "dismissed":
        expect(d).to_contain_text("SCOPE_CHANGED")
        button(d, "返回检查").click()
        expect(button(d, "检查缺失")).to_be_enabled()
    else:
        second_plan = dict(site.plan, plan_id="00000000-0000-4000-8000-000000000003")
        second_run = run_for(second_plan,"succeeded") | {"run_id":"00000000-0000-4000-8000-000000000004"}
        second_posts = []
        def accept_second(route):
            second_posts.append(route.request.post_data_json)
            route.fulfill(json=second_run)
        page.route("**/backfill/check", lambda r: r.fulfill(json=second_plan), times=1)
        page.route("**/backfill/execute", accept_second)
        button(d,"检查缺失").click()
        d.get_by_label("确认文本").fill("Confirm")
        button(d,"确认执行").click()
        expect(d).to_contain_text(second_run["run_id"])
    page.keyboard.press("Escape")
    settle_mock_reply(page, "capabilities")
    d = open_task(page, INFL)
    if retired == "dismissed":
        expect(button(d, "检查缺失")).to_be_enabled()
    else:
        expect(d).to_contain_text(second_run["run_id"])
        assert second_posts == [dict(plan_id=second_plan["plan_id"], confirmation="Confirm")]
    expect(d).not_to_contain_text(RUN)
    assert site.bodies("execute") == [dict(plan_id=PLAN, confirmation="Confirm")]
    assert not site.bodies("runs/"+RUN) and not site.bodies("runs/"+RUN+"/cancel")


def close_with_execute_in_flight(site):
    page = site.page("/amazon/")
    held = []
    page.route("**/backfill/execute", lambda route: held.append(route))
    d = open_task(page, INFL)
    button(d, "检查缺失").click()
    d.get_by_label("确认文本").fill("Confirm")
    with page.expect_request("**/backfill/execute"):
        button(d, "确认执行").click()
    page.keyboard.press("Escape")
    expect(trigger(page, INFL)).to_be_focused()
    return page, held


@pytest.mark.parametrize("late_post", ["network_failure", "stale_queued"])
def test_reopen_pending_tracks_matching_active_receipt_to_terminal(site, late_post):
    page, held = close_with_execute_in_flight(site)
    running = run_for(site.plan, "running")
    site.caps["active_run"] = site.run = running
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN, timeout=1500)
    expect(d).to_contain_text(PLAN)

    site.caps["active_run"] = None
    site.run = dict(running, status="failed", error_codes=["SCOPE_CHANGED"])
    if late_post == "network_failure":
        held[0].abort()
    expect(d).to_contain_text("SCOPE_CHANGED", timeout=5500)
    assert site.bodies("runs/"+RUN)
    expect(button(d, "核查作业状态")).to_have_count(0)
    page.keyboard.press("Escape")
    if late_post == "stale_queued":
        # Reopen with no active slot while the original POST is still pending.
        d = open_task(page, INFL)
        expect(d).to_contain_text("SCOPE_CHANGED", timeout=1500)
        page.keyboard.press("Escape")
        with page.expect_request_finished(predicate=lambda req: req.url.endswith("/execute")):
            held[0].fulfill(json=dict(running, status="queued"))
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN)
    expect(d).to_contain_text("SCOPE_CHANGED")
    expect(button(d, "取消后续批次")).to_have_count(0)
    assert [r.request.post_data_json for r in held] == [dict(plan_id=PLAN, confirmation="Confirm")]
    assert not site.bodies("runs/"+RUN+"/cancel")


@pytest.mark.parametrize("mismatch", [{"task_key":UK}, {"plan_id":RUN}, {"run_id":"invalid"}])
def test_reopen_pending_does_not_adopt_unmatched_active_receipt(site, mismatch):
    page, held = close_with_execute_in_flight(site)
    site.caps["active_run"] = run_for(site.plan, "running") | mismatch
    d = open_task(page, INFL)
    expect(d).to_contain_text(PLAN)
    expect(d).not_to_contain_text(RUN)
    expect(button(d, "取消后续批次")).to_have_count(0)
    page.clock.fast_forward(4000)
    assert not any(name.startswith("runs/") for name, _ in site.calls)
    held[0].abort()
    expect(button(d, "核查作业状态")).to_be_visible()
    assert len(held) == 1


@pytest.mark.parametrize("match", [True, False])
def test_reopen_pending_matches_original_plan_if_post_fails_before_capabilities(site, match):
    page, held = close_with_execute_in_flight(site)
    reads = []
    page.route("**/backfill/capabilities", lambda route: reads.append(route), times=1)
    with page.expect_request("**/backfill/capabilities"):
        d = open_task(page, INFL)
    with page.expect_event("requestfailed", predicate=lambda req: req.url.endswith("/execute")):
        held[0].abort()
    page.evaluate("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
    active = run_for(site.plan, "running")
    reads.pop().fulfill(json=dict(site.caps, active_run=active if match else dict(active, plan_id=RUN)))
    if match:
        expect(d).to_contain_text(RUN)
        site.run = dict(active, status="failed", error_codes=["SCOPE_CHANGED"])
        expect(d).to_contain_text("SCOPE_CHANGED", timeout=5500)
    else:
        expect(d).to_contain_text(PLAN)
        expect(d).not_to_contain_text(RUN)
        expect(button(d, "核查作业状态")).to_be_visible()
        assert not site.bodies("runs/"+RUN)
    assert len(held) == 1


def test_reopen_pending_older_post_cannot_resurrect_dismissed_terminal_run(site):
    page, held = close_with_execute_in_flight(site)
    active = run_for(site.plan, "running")
    site.caps["active_run"] = active
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN)
    site.caps["active_run"] = None
    site.run = dict(active, status="succeeded")
    button(d, "返回检查").click(timeout=5500)
    expect(button(d, "检查缺失")).to_be_enabled()
    with page.expect_request_finished(predicate=lambda req: req.url.endswith("/execute")):
        held[0].fulfill(json=active)
    page.keyboard.press("Escape")
    d = open_task(page, INFL)
    expect(button(d, "检查缺失")).to_be_enabled()
    expect(d).not_to_contain_text(RUN)
    assert len(held) == 1 and not site.bodies("runs/"+RUN+"/cancel")


@pytest.mark.parametrize("reopen_before_receipt", [None, UK, US])
def test_delivered_terminal_receipt_survives_escape(site, reopen_before_receipt):
    page = site.page("/amazon/")
    held, submissions = [], []
    def hold(route):
        held.append(route)
        submissions.append(route.request.post_data_json)
    page.route("**/backfill/execute", hold)
    d = open_task(page, US)
    d.locator('[data-date="2024-02-04"]').click()
    button(d, "检查缺失").click()
    d.get_by_label("确认文本").fill("Confirm")
    with page.expect_request("**/backfill/execute"):
        button(d, "确认执行").click()
    page.keyboard.press("Escape")
    expect(trigger(page, US)).to_be_focused()
    if reopen_before_receipt:
        d = open_task(page, reopen_before_receipt)
        if reopen_before_receipt == UK:
            expect(d.locator('[data-date="2024-03-01"]')).to_be_visible()
        else:
            expect(d).to_contain_text(PLAN)
            expect(button(d, "确认执行")).to_have_count(0)
    with page.expect_request_finished(predicate=lambda req: req.url.endswith("/execute")):
        held.pop().fulfill(json=run_for(site.plan, "failed", error_codes=["SCOPE_CHANGED"]))
    page.evaluate("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
    if reopen_before_receipt == UK:
        expect(d).to_contain_text("Europe/London")
        expect(d).not_to_contain_text(RUN)
        close_before_keyboard_switch(page, UK)
    elif reopen_before_receipt == US:
        expect(d).to_contain_text(RUN)
        page.keyboard.press("Escape")
    else:
        expect(d).not_to_be_visible()
    assert site.caps["active_run"] is None
    d = open_task(page, US)
    expect(d).to_contain_text(RUN, timeout=1500)
    expect(d).to_contain_text(PLAN)
    expect(d).to_contain_text("SCOPE_CHANGED")
    expect(d).to_contain_text("America/Los_Angeles")
    expect(button(d, "确认执行")).to_have_count(0)
    assert submissions == [dict(plan_id=PLAN, confirmation="Confirm")]
    assert not site.bodies("runs/"+RUN+"/cancel")


@pytest.mark.parametrize("wrong", [{"plan_id":RUN}, {"task_key":UK}])
def test_closed_dialog_ignores_mismatched_receipt(site, wrong):
    page = site.page()
    held = []
    page.route("**/backfill/execute", lambda r: held.append(r))
    d = open_task(page, INFL)
    button(d, "检查缺失").click()
    d.get_by_label("确认文本").fill("Confirm")
    with page.expect_request("**/backfill/execute"):
        button(d, "确认执行").click()
    page.keyboard.press("Escape")
    expect(trigger(page, INFL)).to_be_focused()
    with page.expect_request_finished(predicate=lambda req: req.url.endswith("/execute")):
        held.pop().fulfill(json=run_for(site.plan, "failed") | wrong)
    for key in (INFL, UK):
        d = open_task(page, key)
        expect(button(d, "检查缺失")).to_be_visible()
        expect(d).not_to_contain_text(RUN)
        page.keyboard.press("Escape")


def test_contiguous_range_and_explicit_sparse_subset_are_distinct(site):
    page = site.page()
    d = open_task(page, UK)
    check = button(d, "检查缺失")
    first, last = d.get_by_label("开始日期"), d.get_by_label("结束日期")
    first.fill("2024-01-30")
    expect(check).to_be_disabled()
    last.fill("2024-02-03")
    expect(check).to_be_enabled(timeout=1500)
    check.click()
    expect(d.get_by_label("确认文本")).to_be_visible()
    dates = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02", "2024-02-03"]
    for day in dates:
        expect(d).to_contain_text(day)
    assert site.bodies("check") == [{"task_key":UK, "start_date":dates[0], "end_date":dates[-1]}]
    assert site.plan["steps"][0]["dates"] == ["2024-01-31", "2024-02-02"]
    button(d, "返回检查").click()
    first.fill(dates[0])
    last.fill(dates[-1])
    button(d, "只选缺失").click()
    check.click()
    expect(d.get_by_label("确认文本")).to_be_visible()
    assert site.bodies("check")[1] == {"task_key":UK, "selected_dates":["2024-01-31", "2024-02-02"]}
    button(d, "返回检查").click()
    first.fill("2024-01-07")
    last.fill("2024-01-08")
    expect(check).to_be_enabled()
    button(d, "只选缺失").click()
    expect(d.locator("#bf-summary")).to_contain_text("已选 0 日")
    expect(check).to_be_disabled()
    last.fill("2024-01-09")  # only a new explicit edit re-enters continuous mode
    expect(check).to_be_enabled()
    assert len(site.bodies("check")) == 2 and not site.bodies("execute")


@pytest.mark.parametrize("change", ["expand", "omit_complete", "blocked"])
def test_contiguous_range_cannot_confirm_changed_or_blocked_preview(site, change):
    page = site.page()
    d = open_task(page, UK)
    checks = []
    def changed(route):
        body = route.request.post_data_json
        checks.append(body)
        plan = make_plan(body)
        if change == "blocked":
            return route.fulfill(status=409, json={"detail":"SCOPE_BLOCKED"})
        if change == "expand":
            plan["days"].append({"date":"2024-02-04", "state":"complete"})
        else:
            plan["days"].pop(2)
        route.fulfill(json=plan)
    page.route("**/backfill/check", changed)
    d.get_by_label("开始日期").fill("2024-01-30")
    d.get_by_label("结束日期").fill("2024-02-03")
    button(d, "检查缺失").click()
    expect(d).to_contain_text("SCOPE_BLOCKED" if change == "blocked" else "不能执行")
    expect(button(d, "确认执行")).to_have_count(0)
    assert checks == [{"task_key":UK, "start_date":"2024-01-30", "end_date":"2024-02-03"}]
    assert not site.bodies("execute")


def test_rejected_date_click_keeps_pending_check(site):
    page = site.page()
    d = open_task(page, US)
    d.locator('[data-date="2024-02-04"]').click()
    button(d, "上个月").click()
    held = []
    page.route("**/backfill/check", lambda route: held.append(route))
    with page.expect_request("**/backfill/check"):
        button(d, "检查缺失").click()
    d.locator('[data-date="2024-01-02"]').click()
    expect(d.locator("#bf-message")).to_contain_text("31")
    route = held.pop()
    assert route.request.post_data_json == {"task_key":US, "selected_dates":["2024-02-04"]}
    route.fulfill(json=make_plan(route.request.post_data_json))
    expect(d.get_by_label("确认文本")).to_be_visible(timeout=1500)
    expect(d).to_contain_text("2024-02-04")
    button(d, "返回检查").click()
    expect(button(d, "只选缺失")).to_be_enabled()
    assert not site.bodies("execute")


def test_occupying_run_navigation_preserves_original_focus(site):
    site.run = run_for(make_plan({"task_key":INFL}), "running")
    site.caps["active_run"] = site.run
    page = site.page(width=320, height=720)
    d = open_task(page, US)
    button(d, "查看占用中的作业 · "+INFL).press("Enter")
    expect(d).to_contain_text(RUN)
    page.evaluate("refreshSchedules()")  # resolve replacement trigger after close
    page.keyboard.press("Escape")
    expect(trigger(page, US)).to_be_focused(timeout=1500)
    d = open_task(page, INFL)
    expect(d).to_contain_text(RUN)
    page.keyboard.press("Escape")
    expect(trigger(page, INFL)).to_be_focused()
