from pathlib import Path

import pytest

import portal

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect


@pytest.fixture
def page():
    with playwright.sync_playwright() as engine:
        try:
            browser = engine.chromium.launch(channel="chrome", headless=True)
        except playwright.Error as exc:
            pytest.skip(f"Chrome unavailable: {exc}")
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        yield page
        browser.close()


def setup_page(page, system="Windows", username="test-user"):
    state = {"services": {
        key: {**service, "online": key == "ads", "busy": False, "error": None,
              "action": None, "can_start": True, "can_restart": system == "Linux",
              "restart_warning": True}
        for key, service in portal.SERVICES.items()
    }, "controls": {"platform": system, "enabled": True, "can_restart": username == portal.LOGIN_USERNAME}}
    requests = []
    page.route("http://127.0.0.1:5000/", lambda route: route.fulfill(body=portal.render_portal_page(username), content_type="text/html"))
    page.route("**/api/status", lambda route: route.fulfill(json=state))
    page.route("**/api/backfill/capabilities", lambda route: route.fulfill(json={
        "tasks": [], "can_execute": False, "active_run": None,
    }))
    page.route("**/api/schedules", lambda route: route.fulfill(json={
        "available": True, "supported": True, "platform": system,
        "time_zone": "China Standard Time", "collected_at": "2026-11-19T14:00:00+08:00",
        "summary": {"total": 0, "enabled": 0, "disabled": 0, "running": 0,
                    "failed": 0, "interrupted": 0, "unknown": 0},
        "groups": [{"id": key, "name": service["name"], "tasks": []}
                   for key, service in portal.SERVICES.items()],
    }))

    def operate(route):
        key, action = route.request.url.split("/")[-2:]
        requests.append((key, action, route.request.headers.get("authorization")))
        state["services"][key]["online"] = action != "stop"
        route.fulfill(status=202, json={"accepted": True})

    page.route("**/api/services/**", operate)
    page.goto("http://127.0.0.1:5000/")
    expect(page.locator('.service-card[data-service="ads"] .service-switch')).to_be_enabled()
    return state, requests


def test_single_switch_starts_and_pauses_without_opening_project(page):
    _, requests = setup_page(page)
    toggle = page.locator('.service-card[data-service="ads"] .service-switch')
    expect(toggle).to_have_attribute("aria-checked", "true")
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "false")
    expect(toggle).to_be_enabled()
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "true")
    assert requests == [("ads", "stop", None), ("ads", "start", None)]
    assert page.locator("#auth-dialog").count() == 0
    assert len(page.context.pages) == 1
    expect(page.locator('a[data-local-url="http://127.0.0.1:5001/"]')).to_have_attribute("href", "http://127.0.0.1:5001/")
    assert page.get_by_role("switch").count() == len(portal.SERVICES)
    for button in page.locator(".restart-button").all():
        expect(button).to_be_disabled()


def test_howgo04_only_has_the_switch_even_on_linux(page):
    _, requests = setup_page(page, system="Linux", username="howgo04")
    card = page.locator('.service-card[data-service="ads"]')
    expect(card.locator(".restart-button")).to_be_disabled()
    toggle = card.get_by_role("switch")
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "true")
    assert requests == [("ads", "stop", None), ("ads", "start", None)]
    expect(page.locator("#schedule-list-disclosure")).to_have_count(0)


def test_tiktok_card_uses_existing_switch_and_correct_local_link(page):
    _, requests = setup_page(page)
    cards = page.locator(".service-card")
    assert cards.nth(5).get_attribute("data-service") == "amazon_official_ads"
    card = cards.nth(6)
    assert card.get_attribute("data-service") == "tiktok"
    expect(card.locator(".card-name")).to_have_text("TikTok Shop OpenAPI")
    expect(card.locator(".card-link")).to_have_attribute("href", "http://127.0.0.1:5009/reference/")
    toggle = card.get_by_role("switch")
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "true")
    expect(toggle).to_be_enabled()
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "false")
    assert requests == [("tiktok", "start", None), ("tiktok", "stop", None)]
    assert len(page.context.pages) == 1


def test_sources_share_one_card_with_independent_controls(page):
    _, calls = setup_page(page)
    cards = page.locator(".grid > .service-card")
    card = cards.nth(3)
    expect(card.locator(".card-name")).to_have_text("第三方数据源")
    expect(card.locator(".card-link")).to_have_attribute("href", "3rd/xiyou/")
    expect(card.get_by_role("switch")).to_have_count(2)
    for key in ("sorftime", "xiyou"):
        toggle = card.locator(f'[data-service="{key}"]').get_by_role("switch")
        toggle.click()
        expect(toggle).to_have_attribute("aria-checked", "true")
    assert calls == [("sorftime", "start", None), ("xiyou", "start", None)]


def test_linux_restart_requires_confirmation_and_cancel_sends_nothing(page):
    _, requests = setup_page(page, system="Linux")
    button = page.locator('.service-card[data-service="ads"] .restart-button')
    button.click()
    expect(page.locator("#restart-dialog")).to_be_visible()
    page.locator('#restart-dialog button[value="cancel"]').click()
    assert requests == []
    button.click()
    with page.expect_response("**/api/services/ads/restart") as response:
        page.locator('#restart-dialog button[value="confirm"]').click()
    assert response.value.status == 202
    expect(page.locator("#restart-dialog")).not_to_be_visible()
    expect(button).to_be_enabled()
    assert requests == [("ads", "restart", None)]


def test_busy_and_unknown_status_disable_controls(page):
    state, _ = setup_page(page)
    state["services"]["ads"].update(busy=True, action="stop")
    page.evaluate("refreshStatuses()")
    card = page.locator('.service-card[data-service="ads"]')
    expect(card.get_by_role("switch")).to_be_disabled()
    expect(card.locator("[data-status-badge]")).to_contain_text("暂停中")
    page.route("**/api/status", lambda route: route.fulfill(status=503, body="unavailable"))
    page.evaluate("refreshStatuses()")
    expect(card.locator("[data-status-badge]")).to_contain_text("状态未知")
    expect(card.get_by_role("switch")).to_be_disabled()


@pytest.mark.parametrize("width,height", [(1440, 1000), (390, 844), (320, 720)])
def test_controls_fit_desktop_and_mobile(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    setup_page(page)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    for card in page.locator(".service-card").all():
        bounds = card.bounding_box()
        toggle = card.locator(".service-switch").first.bounding_box()
        restart = card.locator(".restart-button").first.bounding_box()
        link = card.locator(".card-link").bounding_box()
        assert bounds["x"] <= toggle["x"] < restart["x"]
        assert toggle["x"] + toggle["width"] <= restart["x"]
        assert restart["x"] + restart["width"] <= bounds["x"] + bounds["width"]
        assert link["y"] + link["height"] <= toggle["y"]
    assert not errors
    output = Path(__file__).resolve().parents[1] / ".test-runs" / "screenshots"
    output.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(output / f"portal-{width}.png"), full_page=True)
