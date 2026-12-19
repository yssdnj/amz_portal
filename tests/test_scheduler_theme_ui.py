"""Both scheduler entry paths use the existing Portal preference without re-fetching tasks."""
from login_page import render_login_page
from test_portal_ui import expect, page
from test_portal_theme_ui import KEY, theme_button
from test_scheduler_controls_ui import REASON, begin, dashboard, intercept, open_task, preview, visit
from test_scheduler_ui import show


def check_theme(page, theme):
    label = "切换到浅色" if theme == "dark" else "切换到深色"
    expect(page.locator("html")).to_have_attribute("data-theme", theme, timeout=2000)
    expect(page.locator("html")).to_have_css("color-scheme", theme)
    expect(theme_button(page)).to_have_attribute("aria-label", label)
    expect(theme_button(page)).to_have_attribute("title", label)
    expect(theme_button(page).locator("svg:visible")).to_have_count(1)
    expect(theme_button(page).locator(".theme-sun" if theme == "dark" else ".theme-moon")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_theme_keeps_active_day_filters_and_requests_intact(page):
    requests = []
    page.on("request", lambda req: requests.append(req.url))
    errors = show(page)
    check_theme(page, "dark")
    page.locator("#planned").fill("2026-12-12")
    page.get_by_role("button", name="SB", exact=True).click()
    page.locator("#country").select_option("US")
    expect(page.locator(".task")).to_have_count(2)
    expect(page.get_by_role("button", name="美国站同步")).to_contain_text("429")
    requests.clear()
    theme_button(page).focus()
    page.keyboard.press("Enter")
    check_theme(page, "light")
    assert theme_button(page).evaluate("b => getComputedStyle(b).outlineStyle") != "none"
    assert page.evaluate("key => localStorage.getItem(key)", KEY) == "light"
    expect(page.locator("#planned")).to_have_value("2026-12-12")
    expect(page.locator("#country")).to_have_value("US")
    expect(page.locator(".SB").get_by_role("button", name="美国站同步")).to_contain_text("429")
    expect(page.locator(".SB").get_by_role("button", name="跨站晨检")).to_have_count(1)
    expect(page.locator(".SP .task")).to_have_count(0)
    assert requests == []
    page.reload()
    check_theme(page, "light")
    theme_button(page).locator(".theme-moon path").click()
    check_theme(page, "dark")
    assert errors == []


def test_mobile_theme_inherits_portal_and_syncs_open_details(page, visit):
    page.add_init_script(f"localStorage.setItem('{KEY}', 'light')")
    visit(dashboard(), width=320)
    check_theme(page, "light")
    expect(page.locator("#refresh")).to_be_in_viewport()
    expect(theme_button(page)).to_be_in_viewport()
    panel = open_task(page, "美国站同步", sb=True)
    expect(panel.locator("#detail")).to_contain_text("计划批次")
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
    old = panel.evaluate("el => getComputedStyle(el).backgroundColor")
    second = page.context.new_page()
    try:
        errors = show(second)
        check_theme(second, "light")
        theme_button(second).click()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        expect(panel).to_be_visible()
        assert panel.evaluate("el => getComputedStyle(el).backgroundColor") != old
        page.keyboard.press("Escape")
        check_theme(page, "dark")
        theme_button(second).click()
        check_theme(page, "light")
        second.evaluate("key => localStorage.removeItem(key)", KEY)
        check_theme(page, "dark")
        assert errors == []
    finally:
        second.close()


def test_theme_with_storage_blocked_still_switches_on_this_page(page, visit):
    page.add_init_script("""Object.defineProperty(window, 'localStorage', {
        get() { throw new Error('Storage blocked'); }
    })""")
    visit(dashboard("managed"), width=320)
    check_theme(page, "dark")
    theme_button(page).click()
    check_theme(page, "light")
    expect(page.locator(".task")).to_have_count(6)
    expect(page.locator("#mode")).to_have_text("单项管理")


def test_portal_login_and_scheduler_sync_without_sending_or_resetting_preview(page, visit):
    login = page.context.new_page()
    try:
        login.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body=render_login_page("/amazon/scheduler/", "/amazon")))
        login.goto("https://portal.test/amazon/login")
        theme_button(login).click()
        visit(dashboard("managed"), width=390)
        check_theme(page, "light")
        calls = intercept(page, preview=preview())
        panel = begin(page)
        confirm = panel.get_by_role("button", name="确认暂停")
        expect(confirm).to_be_visible()
        theme_button(login).click()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        expect(confirm).to_be_visible()
        expect(confirm).not_to_be_focused()
        expect(panel.get_by_label("操作原因")).to_have_value(REASON)
        assert [call[1] for call in calls] == ["preview"]
        page.keyboard.press("Escape")
        theme_button(page).click()
        expect(login.locator("html")).to_have_attribute("data-theme", "light")
        login.evaluate("key => localStorage.setItem(key, 'invalid')", KEY)
        check_theme(page, "dark")
    finally:
        login.close()
