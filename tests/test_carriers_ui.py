"""Exercise the inventory sidebar and the Jinlian view using synthetic shipment data."""
import csv
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from console.page import render_console_page

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
STATIC = Path(__file__).resolve().parents[1] / "console" / "static"
CONSOLE = "https://example.test/amazon/console/"
CARRIERS = CONSOLE + "?inventory=carriers"
STAMP = "2026-12-18T01:30:00Z"


def shipment(n):
    country = ["US", "GB", "US", "DE"][n % 4]
    market = {"US": "美国", "GB": "英国", "DE": "德国"}[country]
    items = [
        ("ALREADY_DEPARTED_PORT", "上海", "货物已离开起运港，预计 12 月 21 日抵达长滩"),
        ("ALREADY_SIGNED", "伦敦", "货件已签收"),
        ("ALREADY_PICKED_UP", "洛杉矶", "已提货，正在安排送仓"),
        ("ALREADY_OUT_OF_WAREHOUSE", "义乌", "货物已出库"),
    ]
    status, location, event = items[n % 4]
    if n == 3:
        status, location, event = "PENDING", "义乌", "等待交仓确认"
    return {
        "order_number": f"FBADEMO{n:05}", "service_number": f"JDEMO{n:07}", "transfer_number": "",
        "country": country, "country_name": market, "warehouse": ["ONT8", "BHX4", "LGB8", "DTM2"][n % 4],
        "created_at": "2026-12-07T17:10:11Z", "order_status": "SHIPPED", "waybill_status": status,
        "has_waybill": True, "quantity": 1, "weight": 16.45, "charge_weight": 18,
        "product": "JL-" + market + "亚马逊快递派", "product_code": "JL-01",
        "latest": {"content": event, "time": "2026-12-14T16:42:00.000Z", "location": location},
        "fba": {"units_received": 48 if n % 4 == 1 else 0, "units_shipped": 60,
                "shipment_status": "RECEIVING" if n % 4 == 1 else "SHIPPED", "synced_at": STAMP},
        "boxes": [{"box": "DEMO-001", "length": 50, "width": 48, "height": 44, "weight": 16.45,
                   "volume_weight": 17.6, "charge_weight": 17.6}],
    }


def api_result(path, data):
    if path == "overview":
        return {"layers": [], "platforms": [], "projects": [], "audit": [], "user": {"admin": False}}
    if path == "shipments":
        rows = [shipment(n) for n in range(11)]
        country = "GB" if data.get("marketplace") == "UK" else data.get("marketplace")
        items = [r for r in rows if (not country or r["country"] == country) and
                 (not data.get("order_numbers") or r["order_number"] in data["order_numbers"])]
    elif path == "tracking":
        items = [
            {"time": "2026-12-15 00:42:00", "content": "货物离开起运港", "location": "上海"},
            {"time": "2026-12-11 09:00:00", "content": "货物进入集运仓", "location": "义乌"},
        ]
    elif path == "pickup-points":
        items = [{"name": "义乌锦联", "id": 3}]
    elif path == "rates":
        items = [] if data["weight"] == "1" else [
            {"code": "JL-02", "name": "空派", "fuel": 0, "total": 250, "currency": "CNY", "min_days": None,
             "max_days": None, "charge_weight": 10},
            {"code": "JL-01", "name": "海派", "fuel": 2.5, "total": 120, "currency": "CNY", "min_days": 9,
             "max_days": 13, "charge_weight": 10},
        ]
    elif path == "products":
        items = [{"name": f"测试运输渠道 {n}", "code": f"PK{n:03}"} for n in range(34)]
    else:
        return {}
    return {"queried_at": STAMP, "items": items, "warnings": []}


@pytest.fixture
def browser_page():
    calls = []
    errors = []

    def respond(route):
        req = route.request
        path = urlsplit(req.url).path
        if path == "/amazon/console/":
            return route.fulfill(body=render_console_page("示例账号", is_admin=False), content_type="text/html")
        if path.startswith("/amazon/console/static/"):
            return route.fulfill(path=str(STATIC / Path(path).name))
        if path.startswith("/amazon/api/"):
            action = path.split("/")[-1]
            data = req.post_data_json if req.post_data else {}
            if "/carriers/" in path:
                calls.append((action, data, req.headers.get("x-portal-control")))
            return route.fulfill(json=api_result(action, data))
        return route.fulfill(status=404)

    with playwright.sync_playwright() as engine:
        try:
            browser = engine.chromium.launch(channel="chrome", headless=True)
        except playwright.Error as exc:
            pytest.skip(f"Chrome unavailable: {exc}")
        page = browser.new_page(viewport={"width": 1440, "height": 900}, timezone_id="America/Los_Angeles")
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", respond)
        yield page, calls
        browser.close()
    assert not errors


def test_sidebar_tracking_marketplace_and_export(browser_page):
    page, calls = browser_page
    page.goto(CONSOLE)
    page.get_by_role("button", name="库存管理").click()
    page.get_by_role("button", name="物流商").click()
    expect(page).to_have_url(CARRIERS)
    expect(page.locator("#view-title")).to_have_text("库存管理 · 物流商")
    expect(page.locator(".carrier-row")).to_have_count(11)
    expect(page.locator(".carrier-status").get_by_text("待处理", exact=True)).to_have_class("inv-badge inv-badge-warn")
    expect(page.locator(".carrier-status").first).to_contain_text("预报 12-08")
    expect(page.locator(".carrier-event").first).to_contain_text("2026-12-15 00:42")
    assert len(calls) == 1 and calls[0][0] == "shipments" and calls[0][2] == "1"
    page.get_by_role("button", name="查看轨迹 FBADEMO00000").click()
    expect(page.get_by_text("货物进入集运仓")).to_be_visible()
    expect(page.locator(".carrier-timeline li").first).to_contain_text("2026-12-15 00:42:00")
    expect(page.get_by_text("DEMO-001")).to_be_visible()
    assert calls[-1] == ("tracking", {"order_number": "FBADEMO00000"}, "1")
    page.get_by_label("搜索运单明细").fill("BHX4")
    expect(page.locator(".carrier-row")).to_have_count(3)
    with page.expect_download() as result:
        page.get_by_text("导出 CSV").click()
    csv = result.value.path().read_text(encoding="utf-8-sig")
    assert "BHX4" in csv and "ONT8" not in csv and len(csv.splitlines()) == 4
    assert "2026-12-08 01:10:11" in csv and "2026-12-15 00:42:00" in csv
    for market, count in (("US", 6), ("全部", 11), ("UK", 3), ("DE", 2)):
        page.locator("#global-marketplace-filter").get_by_text(market, exact=True).click()
        expect(page.locator(".carrier-row")).to_have_count(count)
        assert calls[-1][1]["marketplace"] == ("" if market == "全部" else market)
    page.get_by_text("按单号", exact=True).click()
    page.get_by_label("客户单号", exact=True).fill("FBADEMO00003，FBADEMO00007")
    page.get_by_text("查询运单", exact=True).click()
    expect(page.locator(".carrier-row")).to_have_count(2)
    assert calls[-1][1] == {"marketplace": "DE", "order_numbers": ["FBADEMO00003", "FBADEMO00007"]}
    page.get_by_text("库存全景与库龄预警", exact=True).click()
    expect(page).to_have_url(CONSOLE)
    expect(page.locator(".inv-carriers")).to_have_count(0)


def test_quote_and_product_filters_on_narrow_screen(browser_page):
    page, calls = browser_page
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(CARRIERS)
    expect(page.locator(".carrier-row")).to_have_count(11)
    expect(page.locator("#submenu-inventory [data-subtab='carriers']")).to_have_class("side-nav-subitem active")
    assert page.get_by_text("近 30 天", exact=True).bounding_box()["height"] < 40
    assert page.get_by_label("发货结束日期").bounding_box()["width"] > 120
    assert page.locator(".inv-carriers .inv-topbar-right").bounding_box()["height"] < 40
    shortcuts = page.locator(".carrier-query .inv-age-pill")
    expect(shortcuts).to_have_text(["近 7 天", "近 30 天", "近 90 天", "本月", "上月"])
    assert len({round(btn.bounding_box()["y"]) for btn in shortcuts.all()}) == 1
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator("[data-theme-toggle]").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.get_by_text("运费试算", exact=True).click()
    expect(page.get_by_label("收货点")).to_have_value("3")
    page.get_by_label("含电池").check()
    weight = page.get_by_role("spinbutton")
    weight.fill("10")
    page.get_by_text("试算运费", exact=True).click()
    expect(page.get_by_text("CNY 120.00")).to_be_visible()
    expect(page.locator(".carrier-list tbody tr").first).to_contain_text("JL-01")
    assert calls[-1][0] == "rates" and calls[-1][1]["has_battery"] and calls[-1][1]["weight"] == "10"
    weight.fill("1")
    expect(page.get_by_text("CNY 120.00")).to_have_count(0)
    weight.press("Enter")
    expect(page.get_by_text("当前条件下锦联未返回报价", exact=False)).to_be_visible()
    page.get_by_text("可用渠道", exact=True).click()
    page.get_by_text("下一页", exact=True).click()
    expect(page.get_by_text("PK020", exact=True)).to_be_in_viewport(timeout=1500)
    page.route("**/jinlian/products", lambda route: route.fulfill(json={
        "queried_at": STAMP, "items": [{"name": "新快线", "code": "PK002"}],
    }), times=1)
    page.get_by_text("刷新渠道", exact=True).click()
    expect(page.get_by_text("新快线", exact=True)).to_be_visible()
    page.get_by_label("搜索渠道", exact=True).fill("pk002")
    expect(page.locator(".carrier-list tbody tr")).to_have_count(1)
    expect(page.get_by_text("PK002", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.reload()
    expect(page.locator(".carrier-row")).to_have_count(11)


@pytest.mark.parametrize("now, today, previous_start, previous_end", [
    ("2026-12-31T16:30:00Z", "2027-01-01", "2026-12-01", "2026-12-31"),
    ("2024-03-06T16:30:00Z", "2024-03-07", "2024-02-01", "2024-02-29"),
    ("2026-03-29T16:30:00Z", "2026-03-30", "2026-02-01", "2026-02-28"),
])
def test_month_presets_follow_beijing_calendar(browser_page, now, today, previous_start, previous_end):
    page, calls = browser_page
    page.clock.set_fixed_time(now)
    page.goto(CARRIERS)
    expect(page.locator(".carrier-row")).to_have_count(11)
    selected = page.locator(".carrier-query .inv-age-pill.active")
    expect(selected).to_have_text(["近 30 天"])

    def check_period(label, start, end):
        count = len(calls)
        button = page.get_by_role("button", name=label, exact=True)
        button.click(timeout=2500)
        expect(page.get_by_text(f"{start} 至 {end}", exact=True)).to_be_visible()
        expect(page.get_by_label("发货开始日期")).to_have_value(start)
        expect(page.get_by_label("发货结束日期")).to_have_value(end)
        expect(selected).to_have_text([label])
        expect(button).to_have_attribute("aria-pressed", "true")
        assert calls[count:] == [("shipments", {"marketplace": "", "date_start": start, "date_end": end}, "1")]

    check_period("上月", previous_start, previous_end)
    page.get_by_label("发货开始日期").fill(previous_start[:-2] + "02")
    expect(selected).to_have_count(0)
    check_period("本月", today[:-2] + "01", today)
    if today.endswith(("07", "30")):
        check_period(f"近 {int(today[-2:])} 天", today[:-2] + "01", today)


def test_error_retry_and_invalid_date(browser_page):
    page, calls = browser_page
    page.route("**/jinlian/shipments", lambda route: route.fulfill(
        status=504, json={"detail": "锦联响应超时，请稍后重试"}), times=1)
    page.goto(CARRIERS)
    expect(page.get_by_role("alert")).to_contain_text("锦联响应超时")
    page.get_by_text("重试", exact=True).click()
    expect(page.locator(".carrier-row")).to_have_count(11)
    preset = page.get_by_text("近 30 天", exact=True)
    expect(preset).to_have_attribute("aria-pressed", "true")
    page.get_by_label("发货开始日期").fill("2026-12-10")
    page.get_by_label("发货结束日期").fill("2026-12-01")
    expect(preset).to_have_attribute("aria-pressed", "false")
    expect(page.locator(".carrier-query .inv-age-pill.active")).to_have_count(0)
    page.get_by_text("查询运单", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("按先后顺序")
    assert len(calls) == 1


def test_paginated_export_and_search_use_displayed_warehouse(browser_page):
    page, _ = browser_page
    rows = [shipment(n) for n in range(42)]
    rows[0]["warehouse"] = ""
    rows[0]["fba"]["destination_fc"] = "LAS1"
    rows[0]["product"] = "=SUM(1,2)"
    rows[-1].update(order_status="DELETED", waybill_status="", has_waybill=False, fba=None)
    page.route("**/jinlian/shipments", lambda route: route.fulfill(json={
        "queried_at": STAMP, "items": rows, "warnings": [],
    }))
    page.goto(CARRIERS)
    expect(page.locator(".carrier-row")).to_have_count(20)
    expect(page.locator(".carrier-destination").first).to_contain_text("US · LAS1")
    expect(page.locator(".inv-kpi-val").first).to_have_text("41 票")
    page.get_by_text("下一页", exact=True).click()
    expect(page.get_by_text("FBADEMO00020", exact=True)).to_be_in_viewport(timeout=1500)
    page.get_by_text("下一页", exact=True).click()
    expect(page.locator(".carrier-row")).to_have_count(2)
    expect(page.locator(".carrier-row").last).to_contain_text("已作废")
    expect(page.locator(".carrier-row").last.get_by_role("button")).to_have_count(0)
    with page.expect_download() as result:
        page.get_by_text("导出 CSV").click()
    with result.value.path().open(encoding="utf-8-sig", newline="") as file:
        exported = list(csv.DictReader(file))
    assert len(exported) == 42 and exported[0]["FBA 仓"] == "LAS1"
    assert exported[0]["运输渠道"] == "'=SUM(1,2)"
    page.get_by_label("搜索运单明细").fill("las1")
    expect(page.locator(".carrier-row")).to_have_count(1)
    expect(page.locator(".carrier-row")).to_contain_text("FBADEMO00000")
