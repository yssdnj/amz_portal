from pathlib import Path

import pytest

from scheduled_tasks import build_snapshot
from test_portal_ui import page, setup_page, expect
import portal


def sample():
    projects = {key: {"name": service["name"], "root": "unused"} for key, service in portal.SERVICES.items()}
    records = []
    for product, country, enabled, result in (("SP", "US", True, 2), ("SB", "UK", False, 0xC000013A)):
        records.append({
            "name": f"Example-{product}-{country}", "path": "\\", "project_ids": ["amazon_official_ads"],
            "product": product, "country": country, "scripts": ["run_daily_sync.py"],
            "enabled": enabled, "state": "Ready" if enabled else "Disabled", "info_available": True,
            "last_run": "2026-11-18T21:00:00+08:00", "next_run": "2026-11-19T21:00:00+08:00", "last_result": result,
            "triggers": [{"type": "MSFT_TaskDailyTrigger", "enabled": True, "start": "2026-11-18T21:00:00+08:00"}],
        })
    return build_snapshot({"tasks": records, "time_zone": "China Standard Time"}, projects)


def show_schedules(page, data):
    expect(page.locator('#schedule-refresh')).to_be_enabled()
    page.route("**/api/schedules", lambda route: route.fulfill(json=data))
    page.evaluate("refreshSchedules()")
    expect(page.locator('[data-schedule-metric="total"]')).to_have_text(str(data['summary']['total']))


def test_panel_separates_project_scope_enabled_and_last_result(page):
    setup_page(page)
    data = sample()
    us_task = next(task for group in data["groups"] for task in group["tasks"] if task["country"] == "US")
    us_task["stages"] = [{"role": "D-1", "date": "2026-11-17", "status": "success"},
                         {"role": "D-8", "date": "2026-11-10", "status": "partial"}]
    show_schedules(page, data)
    expect(page.locator('[data-schedule-metric="total"]')).to_have_text("2")
    expect(page.locator('[data-schedule-metric="enabled"]')).to_have_text("1")
    expect(page.locator('[data-schedule-metric="disabled"]')).to_have_text("1")
    expect(page.locator('[data-schedule-metric="failed"]')).to_have_text("1")
    expect(page.locator('[data-schedule-metric="interrupted"]')).to_have_text("1")
    tasks = page.locator('.schedule-group[data-project="amazon_official_ads"] .schedule-task')
    us = tasks.filter(has_text="SP · US")
    uk = tasks.filter(has_text="SB · UK")
    expect(us).to_contain_text("已启用")
    expect(us).to_contain_text("上次结果：失败")
    expect(us).to_contain_text("D-1 日报 · 2026-11-17：完成")
    expect(us).to_contain_text("D-8 回刷 · 2026-11-10：部分完成")
    expect(uk).to_contain_text("已禁用")
    expect(uk).to_contain_text("上次结果：已中断")
    expect(uk.locator('.schedule-task-times dd').nth(1)).to_have_text("已禁用")
    assert page.locator('.schedule-task button').count() == 0


def test_read_error_does_not_show_stale_counts_or_false_zero(page):
    setup_page(page)
    show_schedules(page, sample())
    page.route("**/api/schedules", lambda route: route.fulfill(json={
        "available": False, "platform": "Windows", "summary": None, "groups": [], "error": "计划任务读取失败",
    }))
    page.get_by_role('button', name='刷新计划任务统计').click()
    expect(page.locator('[data-schedule-metric="total"]')).to_have_text("--")
    expect(page.locator('#schedule-message')).to_have_text("计划任务读取失败")
    assert page.locator('.schedule-task').count() == 0


def test_task_names_are_rendered_as_text_not_html(page):
    setup_page(page)
    data = sample()
    task = next(g for g in data['groups'] if g['tasks'])['tasks'][0]
    task.update(product=None, country=None, purpose='<img src=x onerror="window.injected=true">')
    show_schedules(page, data)
    assert page.locator('.schedule-task img').count() == 0
    assert page.evaluate('window.injected === undefined')
    expect(page.locator('.schedule-task-title').first).to_contain_text('<img')


def test_tasks_show_actual_names_and_unknown_purpose_uses_the_name(page):
    setup_page(page)
    data = sample()
    tasks = next(g for g in data['groups'] if g['tasks'])['tasks']
    tasks[1].update(purpose='其他任务', product=None, country=None,
                    name='Custom daily collection')
    show_schedules(page, data)
    rows = page.locator('.schedule-group[data-project="amazon_official_ads"] .schedule-task')
    expect(rows.first.locator('.schedule-task-name')).to_have_text(tasks[0]['name'])
    expect(rows.first.locator('.schedule-task-title')).to_contain_text(tasks[0]['purpose'])
    expect(rows.nth(1).locator('.schedule-task-title')).to_have_text('Custom daily collection')
    expect(rows.nth(1)).not_to_contain_text('其他任务')


def test_whole_sidebar_collapses_expands_and_remembers_choice(page):
    setup_page(page)
    show_schedules(page, sample())
    main = page.locator('.tool-modules')
    original_width = main.bounding_box()['width']
    button = page.get_by_role('button', name='收起计划任务', exact=True)
    expect(button).to_have_attribute('aria-expanded', 'true')
    button.click()
    expect(page.locator('#schedule-body')).to_be_hidden()
    expect(page.get_by_role('button', name='展开计划任务', exact=True)).to_have_attribute('aria-expanded', 'false')
    assert main.bounding_box()['width'] > original_width + 150
    page.reload()
    expect(page.locator('#schedule-body')).to_be_hidden()
    page.get_by_role('button', name='展开计划任务', exact=True).press('Enter')
    expect(page.locator('#schedule-body')).to_be_visible()
    expect(page.get_by_role('button', name='收起计划任务', exact=True)).to_have_attribute('aria-expanded', 'true')


def test_refresh_does_not_expand_a_collapsed_sidebar(page):
    setup_page(page)
    page.get_by_role('button', name='收起计划任务', exact=True).click()
    page.evaluate('refreshSchedules()')
    expect(page.locator('#schedule-body')).to_be_hidden()
    assert page.evaluate("localStorage.getItem('amazon-portal-schedules-collapsed')") == 'true'


def test_collapse_works_if_browser_storage_is_blocked(page):
    page.add_init_script("Storage.prototype.getItem=()=>{throw new Error('blocked')};Storage.prototype.setItem=()=>{throw new Error('blocked')};")
    setup_page(page)
    page.get_by_role('button', name='收起计划任务', exact=True).click()
    expect(page.locator('#schedule-body')).to_be_hidden()
    page.get_by_role('button', name='展开计划任务', exact=True).click()
    expect(page.locator('#schedule-body')).to_be_visible()


@pytest.mark.parametrize('width,height', [(1440, 1000), (1024, 900), (390, 844), (320, 720)])
def test_collapsed_panel_keeps_toggle_reachable_and_layout_fits(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    setup_page(page)
    page.get_by_role('button', name='收起计划任务', exact=True).click()
    toggle = page.get_by_role('button', name='展开计划任务', exact=True)
    expect(toggle).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    bounds = toggle.bounding_box()
    assert bounds['width'] >= 34 and bounds['x'] >= 0
    if width <= 960:
        expect(page.locator('#schedule-title')).to_be_visible()
    output = Path(__file__).resolve().parents[1] / '.test-runs/screenshots'
    output.mkdir(parents=True, exist_ok=True)
    page.evaluate('scrollTo(0,0)')
    page.screenshot(path=str(output / f'schedule-collapsed-{width}.png'), full_page=True)


@pytest.mark.parametrize('width,height', [(1440, 1000), (1024, 900), (768, 1024), (390, 844), (320, 720)])
def test_panel_fits_and_adapts_without_overlapping_modules(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    setup_page(page)
    show_schedules(page, sample())
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    side = page.locator('.schedule-sidebar').bounding_box()
    main = page.locator('.tool-modules').bounding_box()
    if width > 960:
        assert side['x'] + side['width'] <= main['x']
    else:
        assert not page.locator('#schedule-list-disclosure').evaluate('(e)=>e.open')
        assert side['y'] + side['height'] <= main['y']
        page.locator('#schedule-list-disclosure > summary').click()
        group = page.locator('.schedule-group[data-project="amazon_official_ads"]')
        if not group.evaluate('(e)=>e.open'):
            group.locator('summary').click()
        expect(page.locator('.schedule-task').first).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    output = Path(__file__).resolve().parents[1] / '.test-runs/screenshots'
    output.mkdir(parents=True, exist_ok=True)
    page.evaluate('scrollTo(0,0)')
    page.screenshot(path=str(output / f'schedule-panel-{width}.png'), full_page=True)
