from datetime import date, timedelta
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from test_portal_ui import expect, page


STATIC = Path(__file__).resolve().parents[1] / "scheduler" / "static"


def cycle(key, planned):
    paused, morning = key.endswith("uk"), key.endswith("morning")
    gap = key == "ads-sb-us" and planned == "2026-12-12"
    return dict(id=f"{key}.{planned}", planned=planned,
                execution="暂停" if paused else "已结束",
                data="已暂停" if paused else "有缺口" if gap else "完整",
                delivery="已送达" if morning else "—",
                issues=["变更历史 · 429"] if gap else [], attempts=[], days=[],
                recovery=[], delivered_at=None, countries={}, before=[], before_label=None)


def overview(planned):
    groups = []
    for product, hour in [("SP", 21), ("SB", 22)]:
        tasks = []
        for country, start in [("US", hour), ("UK", hour - 6), ("", 7)]:
            key = f"ads-{product.lower()}-{country.lower() or 'morning'}"
            tasks.append(dict(
                key=key, name=f"AmazonAdsApi{product}{country or 'MorningCheckAndRecovery'}",
                product=product, country=country, kind="sync" if country else "morning",
                schedule=f"{start:02}:00", enabled=country != "UK", registration="正常",
                last_run=None, last_code="0xC000013A" if key == "ads-sb-us" else None,
                next_run=f"2026-12-14T{start:02}:00:00+08:00",
                execution="外层中断，业务仍在运行" if key == "ads-sb-us" else "暂停" if country == "UK" else "已结束",
                retry="每小时重试，最多 2 次", cycle=cycle(key, planned)))
        groups.append(dict(product=product, tasks=tasks))
    return dict(planned=planned, today="2026-12-13", earliest="2026-09-15", collected_at="2026-12-13T14:20:00Z",
                stale=False, available=True, groups=groups)


def detail(key, planned):
    result = cycle(key, planned)
    if key == "ads-sb-us" and planned == "2026-12-12":
        stages = [
            dict(label="日报", status="完整", reason="", passed=6, total=6,
                 layers=[dict(label="投放", status="完整", reason="", source=12, saved=11, durable=10)]),
            dict(label="变更历史", status="有缺口", reason="429 限流", passed=None, total=None, layers=[])]
        result.update(
            attempts=[dict(started="2026-12-12T22:00:01+08:00", finished="2026-12-13T00:03:42+08:00", code=2)],
            days=[dict(country="US", role=role, date=day, status="有缺口", stages=stages)
                  for role, day in [("D-1", "2026-12-11"), ("D-8", "2026-12-04")]],
            recovery=["二次核验仍限流"])
    if key.endswith("morning"):
        result.update(delivered_at="2026-12-13T07:11:03+08:00", data="有缺口",
                      countries={"US": "有缺口", "UK": "已跳过"}, before_label="补拉前核验",
                      before=[dict(country="US", role="D-1", date="2026-12-11", status="待核验", stages=[])])
    return result


def show(page, prefix="", *, windows=None, **overrides):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        url = urlsplit(route.request.url)
        path = url.path.removeprefix(prefix)
        planned = parse_qs(url.query).get("planned", ["2026-12-13"])[0]
        if route.request.method != "GET" or url.netloc != "portal.test" or not url.path.startswith(prefix + "/"):
            errors.append(route.request.url)
        elif path in ("/scheduler/", "/scheduler/static/scheduler.js", "/scheduler/static/scheduler.css"):
            file = STATIC / (path.split("/")[-1] or "index.html")
            return route.fulfill(path=file) if file.is_file() else route.fulfill(status=404, body="Missing " + file.name)
        elif path == "/api/scheduler/overview":
            return route.fulfill(json={**overview(planned), **overrides})
        elif path == "/api/schedules" and "control" in overrides and "inventory" not in overrides:
            # Existing control-only fixtures exercise the unavailable inventory fallback.
            return route.fulfill(json=windows) if windows is not None else route.fulfill(status=404, body="")
        elif path.startswith("/api/scheduler/tasks/") and path.endswith("/cycles") and url.query:
            days = [date.fromisoformat(planned) - timedelta(days=n) for n in range(7)]
            return route.fulfill(json={"cycles": [cycle(path.split("/")[4], d.isoformat()) for d in days]})
        elif path.startswith("/api/scheduler/cycles/"):
            return route.fulfill(json=detail(*path.split("/")[-1].split(".")))
        else:
            errors.append(route.request.url)
        route.abort()

    page.route("**/*", serve)
    assert page.goto(f"https://portal.test{prefix}/scheduler/").ok
    return errors


@pytest.mark.parametrize("prefix,width", [("", 1440), ("/amazon", 320)])
def test_readonly_schedule_filters_and_seven_day_drill_down(page, prefix, width):
    page.set_viewport_size({"width": width, "height": 900})
    errors = show(page, prefix)
    expect(page.get_by_label("计划日", exact=True)).to_have_value("2026-12-13")
    assert page.get_by_role("link", name="返回控制台").evaluate("a => a.pathname") == prefix + "/console/"
    expect(page.get_by_text("美国站同步", exact=True)).to_have_count(2)
    expect(page.get_by_text("英国站同步", exact=True)).to_have_count(2)
    expect(page.get_by_role("button", name="跨站晨检")).to_have_count(2)
    expect(page.locator(".task")).to_have_count(6)
    country = page.get_by_label("站点", exact=True)
    assert country.locator("option").all_text_contents() == ["全部站点", "美国站", "英国站"]
    expect(page.locator("body")).to_contain_text("22:20:00")
    expect(page.locator("body")).to_contain_text("外层中断，业务仍在运行")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for code, site in [("US", "美国站"), ("UK", "英国站")]:
        country.select_option(code)
        expect(page.locator(".task")).to_have_count(4)
        for product in ("SP", "SB"):
            group = page.locator("." + product)
            expect(group.locator("h3")).to_contain_text("2 项任务")
            expect(group.locator(".task")).to_have_count(2)
            expect(group.get_by_role("button", name=site + "同步")).to_have_count(1)
            expect(group.get_by_role("button", name="跨站晨检")).to_contain_text("美英共用")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="SB", exact=True).click()
    expect(page.locator(".task")).to_have_count(2)
    expect(page.locator(".SB").get_by_role("button", name="英国站同步")).to_have_count(1)
    country.select_option("US")
    expect(page.locator(".task")).to_have_count(2)
    expect(page.get_by_text("美国站同步", exact=True)).to_have_count(1)
    expect(page.get_by_text("英国站同步", exact=True)).to_have_count(0)
    page.get_by_text("美国站同步", exact=True).click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("0xC000013A")
    expect(panel.get_by_role("group", name="近 7 个计划日").get_by_role("button")).to_have_count(7)
    panel.get_by_role("button", name="2026-12-12").click()
    for value in ("D-1", "2026-12-11", "D-8", "2026-12-04", "00:03:42", "二次核验仍限流"):
        expect(panel).to_contain_text(value)
    assert panel.inner_text().count("6/6") == panel.inner_text().count("429 限流") == 2
    panel.get_by_text("日报", exact=True).first.click()
    expect(panel.get_by_text("投放", exact=True).first).to_be_visible()
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    page.keyboard.press("Escape")
    page.get_by_label("计划日", exact=True).fill("2026-12-12")
    expect(page.locator("main")).to_contain_text("变更历史 · 429")
    country.select_option("")
    expect(page.locator(".SB .task")).to_have_count(3)
    page.get_by_role("button", name="跨站晨检").click()
    expect(panel.locator("#task-title")).to_contain_text("美英共用")
    expect(panel.locator("#windows")).to_contain_text("美国站和英国站")
    expect(panel.locator("#windows")).to_contain_text("自动补拉")
    expect(panel).to_contain_text("07:11:03")
    expect(panel).to_contain_text("已送达")
    expect(panel).to_contain_text("有缺口")
    expect(panel).to_contain_text("补拉前核验")
    expect(panel).to_contain_text("已跳过")
    assert errors == []


@pytest.mark.parametrize("site, name, result, gap", [
    ("US", "美国站", "已补齐", "0"),
    ("UK", "英国站", "有缺口", "1"),
])
def test_shared_morning_results_follow_site_in_summary_history_and_details(page, site, name, result, gap):
    page.set_viewport_size({"width": 320, "height": 850})
    data = overview("2026-12-13")
    us, uk, check = data["groups"][0]["tasks"]
    uk.update(enabled=True, execution="空闲")
    for task in (us, uk):
        task["cycle"].update(data="有缺口", execution="已结束")
    c = check["cycle"]
    c.update(data="有缺口", countries={"US": "已补齐", "UK": "有缺口"},
             issues=["UK 补拉异常，限流", "飞书回执异常"], delivery="发送失败",
             recovery=["UK D-1 日报 · 尝试补拉", "US D-1 设置 · 尝试补拉"],
             before_label="补拉前核验与原始结果",
             before_labels={"US": "补拉前核验", "UK": "夜间原始结果"},
             before=[dict(country=code, role="D-1", date="2026-12-12", status="有缺口") for code in ("UK", "US")])
    c["days"] = [dict(country=code, role="D-1", date="2026-12-12", status=state)
                 for code, state in c["countries"].items()]
    data["groups"][1]["tasks"][2]["cycle"]["countries"] = {"US": "完整", "UK": "完整"}
    errors = show(page, **data)
    page.route("**/tasks/ads-sp-morning/cycles?*", lambda r: r.fulfill(json={"cycles": [c]}))
    page.route("**/cycles/ads-sp-morning.2026-12-13", lambda r: r.fulfill(json=c))
    metrics = page.locator("#metrics b")
    expect(metrics).to_have_text(["5", "1", "1", "1", "1"])
    page.locator("#country").select_option(site)
    page.get_by_role("button", name="SP", exact=True).click()
    expect(metrics).to_have_text(["2", "0", "0", gap, "1"])
    row = page.get_by_role("button", name="跨站晨检")
    expect(row).to_contain_text(result)
    expect(row).to_have_accessible_name(re.compile(name + "数据 " + result))
    expect(row).to_contain_text("限流" if site == "UK" else "飞书回执异常")
    if site == "US":
        expect(row).not_to_contain_text("有缺口")
        expect(row).not_to_contain_text("限流")
    row.click()
    panel = page.get_by_role("dialog")
    expect(panel.locator("#history button")).to_contain_text(result)
    expect(panel.locator("#detail")).to_contain_text(name + "数据")
    expect(panel.get_by_role("heading", name=c["before_labels"][site], exact=True)).to_be_visible()
    expect(panel.locator("#detail .day")).to_have_count(2)
    expect(panel.locator("#detail .day").filter(has_text=name)).to_have_count(2)
    expect(panel.locator("#detail")).to_contain_text("日报" if site == "UK" else "设置")
    expect(panel.locator("#detail")).not_to_contain_text("设置" if site == "UK" else "日报")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    page.keyboard.press("Escape")
    page.locator("#country").select_option("")
    expect(metrics).to_have_text(["3", "0", "0", "1", "1"])
    expect(page.locator(".task")).to_have_count(3)
    expect(row).to_contain_text("美国站 已补齐")
    expect(row).to_contain_text("英国站 有缺口")
    row.click()
    expect(panel.locator(".day")).to_have_count(4)
    for label in c["before_labels"].values():
        expect(panel.get_by_role("heading", name=label, exact=True)).to_be_visible()
    expect(panel.locator("#detail")).to_contain_text("设置")
    expect(panel.locator("#detail")).to_contain_text("日报")
    assert errors == []


def test_legacy_cycle_shows_only_explicitly_verified_uk_repairs(page):
    check = detail("ads-sb-morning", "2026-12-13")
    check["countries"]["UK"] = "有缺口"
    check.update(recovery=["US D-1 变更历史 · 尝试补拉"], days=[
        dict(country="UK", role="D-8", date="2026-12-05", status="有缺口", stages=[
            dict(label="日报", status="已补齐"), dict(label="变更历史", status="未通过")])])
    errors = show(page)
    page.route("**/cycles/ads-sb-morning.2026-12-13", lambda r: r.fulfill(json=check))
    page.locator("#country").select_option("UK")
    page.locator(".SB").get_by_role("button", name="跨站晨检").click()
    panel = page.locator("#detail")
    expect(panel).to_contain_text("UK D-8 日报 · 已补齐")
    expect(panel).not_to_contain_text("变更历史 · 已补齐")
    expect(panel).not_to_contain_text("尝试补拉")
    assert errors == []


def test_missing_country_evidence_never_uses_the_other_country_result(page):
    data = overview("2026-12-13")
    _, uk, morning = data["groups"][0]["tasks"]
    uk["cycle"].update(data="待核验")
    morning["cycle"].update(data="有缺口", countries={"US": "有缺口"})
    errors = show(page, **data)
    page.locator("#country").select_option("UK")
    page.get_by_role("button", name="SP", exact=True).click()
    expect(page.get_by_role("button", name="跨站晨检")).to_contain_text("待核验")
    expect(page.locator("#metrics .gap b")).to_have_text("—")
    expect(page.locator("#scope")).to_contain_text("1 组待核验")
    assert errors == []


def test_stale_snapshot_conflict_and_failed_refresh_do_not_imply_healthy_tasks(page):
    data = overview("2026-12-12")
    task = data["groups"][0]["tasks"][0]
    task.update(registration="冲突", enabled=None, name='<img src="x">')
    errors = show(page, stale=True, groups=data["groups"], planned=data["planned"])
    expect(page.locator("main")).to_contain_text("过期")
    expect(page.locator("main")).to_contain_text("冲突")
    page.get_by_text("美国站同步", exact=True).first.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text('<img src="x">')
    expect(panel.locator("img")).to_have_count(0)
    page.keyboard.press("Escape")
    page.get_by_text("英国站同步", exact=True).first.click()
    expect(panel).not_to_contain_text("15:00:00")
    page.keyboard.press("Escape")
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(status=503, body="private error"))
    page.get_by_role("button", name="刷新").click()
    expect(page.locator("main")).to_contain_text("读取失败")
    expect(page.locator("main")).not_to_contain_text("private error")
    expect(page.get_by_text("美国站同步", exact=True)).to_have_count(0)
    assert errors == []


def test_missing_windows_evidence_and_empty_groups(page):
    errors = show(page, available=False, collected_at=None, groups=[])
    expect(page.locator("main")).to_contain_text("未能采集")
    expect(page.locator("main")).not_to_contain_text("null")
    assert errors == []


def test_history_failure_keeps_available_evidence_in_the_selected_cycle(page):
    errors = show(page, **overview("2026-12-12"))
    page.route("**/tasks/ads-sb-us/cycles?*", lambda r: r.fulfill(status=503, body="private error"))
    page.get_by_text("美国站同步", exact=True).last.click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text("历史读取失败")
    expect(panel).to_contain_text("二次核验仍限流")
    expect(panel).not_to_contain_text("private error")
    assert panel.locator("dl:empty").count() == 0
    assert errors == []


def test_detail_never_presents_a_different_task_or_day_as_the_selected_cycle(page):
    errors = show(page)
    page.get_by_text("美国站同步", exact=True).first.click()
    panel = page.get_by_role("dialog")
    page.route("**/cycles/ads-sp-us.2026-12-11", lambda r: r.fulfill(json=detail("ads-sb-us", "2026-12-12")))
    panel.get_by_role("button", name="2026-12-11").click()
    expect(panel).to_contain_text("批次详情读取失败")
    expect(panel).not_to_contain_text("二次核验仍限流")
    assert errors == []


@pytest.mark.parametrize("night,morning,expected", [
    ("有缺口", "有缺口", "1"),
    ("有缺口", "已补齐", "0"),
    ("有缺口", "完整", "0"),
    ("有缺口", "待核验", "1"),
    ("待核验", "证据不足", "—"),
])
def test_gap_count_deduplicates_groups_and_prefers_final_morning_evidence(page, night, morning, expected):
    data = overview("2026-12-12")
    us, _, check = data["groups"][1]["tasks"]
    us["cycle"].update(data=night, issues=[])
    check["cycle"].update(data=morning)
    errors = show(page, **data)
    metric = page.get_by_role("region", name="项目概览").locator(".gap")
    expect(metric).to_be_visible()
    assert metric.locator("b").inner_text() == expected
    expect(metric).to_contain_text("缺口组数")
    if expected == "—":
        expect(page.locator("main")).to_contain_text("1 组待核验")
    assert errors == []
