"""Exercise the real scheduler assets against an isolated, intercepted browser origin."""

from urllib.parse import urlsplit

import pytest

from test_portal_ui import expect, page
from test_scheduler_ui import overview, show


PREFIX = "/amazon"
NOW = "2026-12-13T14:20:10Z"
OP_ID = "ad" * 16
REASON = "例行维护"
API = f"https://portal.test{PREFIX}/api/scheduler/actions/"


def dashboard(mode="shadow"):
    data = overview("2026-12-13")
    data["control"] = dict(mode=mode, heartbeat="2026-12-13T14:19:59Z", stale=False,
                           csrf="session-test", note="每分钟采集一次", history=[])
    for group in data["groups"]:
        for task in group["tasks"]:
            parked = task["country"] == "UK"
            task["control"] = dict(
                owner="windows", version=3, matched_days=2, required_days=7, comparison="触发时间一致",
                forecast=[dict(at=f"2026-12-{n}T{task['schedule']}:00+08:00",
                               planned=f"2026-12-{n - int(task['kind'] == 'morning')}",
                               anchor=f"2026-12-{n - int(task['kind'] == 'morning')}")
                          for n in (14, 15, 16)],
                blockers=["英国站保持暂停"] if parked else [],
                actions=[] if parked else ["pause", "takeover"], last_decision="尚未派发")
    return data


@pytest.fixture
def visit(page):
    errors = []

    def start(data, width=1440, *, ticking=False):
        page.set_default_timeout(3500)
        page.set_viewport_size({"width": width, "height": 900})
        if ticking:
            page.clock.install(time="2026-12-13T14:19:00Z")
            page.clock.pause_at(NOW)
        else:
            page.clock.set_fixed_time(NOW)
        errors.append(show(page, PREFIX, **data))
        expect(page.get_by_text("美国站同步", exact=True)).to_have_count(2)

    yield start
    assert errors == [[]]


def open_task(page, name="跨站晨检", *, sb=False):
    tasks = page.get_by_role("button", name=name)
    (tasks.last if sb else tasks.first).click()
    return page.get_by_role("dialog")


def test_missing_source_is_not_replaced_by_archived_execution(page, visit):
    from test_scheduler_ui import cycle

    visit(dashboard(), width=360)
    sample = cycle("ads-sb-us","2026-12-13")
    sample.update(execution="待核实", data="证据不足", attempts=[], observation=dict(
        verdict="本轮中途开始观察，不计入完整对照日", archived_attempts=1,
        changes=[dict(at=NOW, code="0xC000013A", comparison="下次时间一致", decision="本轮已触发，不重复启动")]))
    page.route("**/api/scheduler/cycles/*", lambda route:route.fulfill(json=sample))
    panel = open_task(page, "美国站同步", sb=True)
    expect(panel.locator("#detail")).to_contain_text("本轮中途开始观察")
    expect(panel.locator("#detail")).to_contain_text("证据不足")
    expect(panel.locator("#detail")).to_contain_text("归档曾记录 1 次执行")
    panel.get_by_text("查看对照记录").click()
    expect(panel.locator(".audit-trail").get_by_text("0xC000013A")).to_be_visible()
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


def preview(**overrides):
    result = dict(id=OP_ID, key="ads-sp-morning", action="pause", reason=REASON,
                  allowed=True, blockers=[], impacts=["暂停本组补拉和早报，夜间同步照常执行"],
                  expires_at="2026-12-13T14:22:10Z", token="preview-only", version=3,
                  before_enabled=True, after_enabled=False, next_run=None)
    return {**result, **overrides}


def operation(status, **overrides):
    result = dict(id=OP_ID, key="ads-sp-morning", action="pause", reason=REASON, status=status,
                  created_at=NOW, actor="管理员甲", message="")
    return {**result, **overrides}


def intercept(page, **replies):
    calls = []

    def handle(route):
        request = route.request
        path = urlsplit(request.url).path.split("/")[-1]
        if request.method == "POST":
            assert request.headers["x-scheduler-csrf"] == "session-test"
            assert request.headers["content-type"] == "application/json"
        calls.append((request.method, path, request.post_data_json))
        response = replies[path]
        if callable(response):
            return response(route)
        route.fulfill(json=response)

    page.route(API + "**", handle)
    return calls


def begin(page):
    panel = open_task(page)
    panel.get_by_label("操作原因").fill(REASON)
    panel.get_by_role("button", name="预览暂停").click()
    return panel


@pytest.mark.parametrize("width", [1440, 320])
def test_shadow_distinguishes_current_plan_from_selected_day_without_posting(page, visit, width):
    data = dashboard()
    visit(data, width)
    main = page.locator("main")
    expect(main).to_contain_text("对照观察")
    expect(main).to_contain_text("22:19:59")
    expect(main).to_contain_text("每分钟采集一次")
    expect(main.get_by_role("button", name="跨站晨检").last).to_contain_text("Windows")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel = open_task(page, sb=True)
    for text in ["对照 2 / 7 天", "触发时间一致", "尚未派发", "仅预览"]:
        expect(panel).to_contain_text(text)
    forecast = panel.get_by_role("table", name="未来三次计划")
    expect(forecast.get_by_role("row")).to_have_count(4)
    expect(forecast.get_by_role("row").nth(1)).to_contain_text("2026-12-14 07:00")
    expect(forecast.get_by_role("row").nth(1)).to_contain_text("2026-12-13")
    expect(forecast).to_contain_text("2026-12-16 07:00")
    panel.get_by_role("button", name="2026-12-11").click()
    expect(panel).to_contain_text("2026-12-11 计划批次")
    expect(forecast).to_contain_text("2026-12-16 07:00")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    page.keyboard.press("Escape")
    panel = open_task(page, "英国站同步")
    expect(panel).to_contain_text("英国站保持暂停")
    expect(panel).to_contain_text("仅供对照")
    expect(panel.get_by_role("button", name="预览", disabled=False)).to_have_count(0)
    page.keyboard.press("Escape")
    panel = open_task(page, "美国站同步", sb=True)
    for text in ["外层中断，业务仍在运行", "0xC000013A", "Python", "请勿重复拉取"]:
        expect(panel).to_contain_text(text)


@pytest.mark.parametrize("condition,reason", [
    ("offline", "离线"), ("stale", "心跳已过期"), ("missing", "未收到心跳"),
    ("windows", "采集结果已过期"), ("frozen", "已冻结"), ("empty", "等待核实上轮回执"),
])
def test_unavailable_control_disables_actions_even_if_the_server_lists_them(page, visit, condition, reason):
    data = dashboard("managed")
    control = data["control"]
    task = data["groups"][0]["tasks"][2]["control"]
    if condition == "offline":
        control["mode"] = "offline"
    elif condition == "stale":
        control["stale"] = True
    elif condition == "missing":
        control["heartbeat"] = None
    elif condition == "windows":
        data["stale"] = True
    elif condition == "frozen":
        task["owner"] = "frozen"
    else:
        task.update(actions=[], blockers=[reason])
    visit(data)
    panel = open_task(page)
    expect(panel).to_contain_text(reason)
    expect(panel.get_by_role("button", name="预览", disabled=False)).to_have_count(0)
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)


def test_shadow_never_exposes_confirm_even_for_a_positive_preview(page, visit):
    visit(dashboard())
    calls = intercept(page, preview=preview(reason=""))
    panel = open_task(page)
    panel.get_by_role("button", name="预览暂停").click()
    expect(panel).to_contain_text("暂停本组补拉和早报")
    expect(panel).to_contain_text("未执行")
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)
    assert calls == [("POST", "preview", {"key": "ads-sp-morning", "action": "pause", "reason": ""})]


@pytest.mark.parametrize("width", [1440, 320])
def test_management_requires_reason_preview_and_one_explicit_confirmation(page, visit, width):
    visit(dashboard("managed"), width)
    calls = intercept(page, preview=preview(), confirm=operation("queued"),
                      **{OP_ID: operation("succeeded", message="已回读任务开关")})
    panel = open_task(page)
    button = panel.get_by_role("button", name="预览暂停")
    reason = panel.get_by_label("操作原因")
    for invalid in ["", "  a ", "https://example.test/", "token=private", "账户 1234567890123"]:
        reason.fill(invalid)
        expect(button).to_be_disabled()
    reason.fill("  " + REASON + " ")
    assert calls == []
    button.click()
    expect(panel).to_contain_text("启用 → 暂停")
    expect(panel).to_contain_text("暂停本组补拉和早报")
    expect(panel).to_contain_text("22:22:10")
    expect(panel).not_to_contain_text("preview-only")
    assert calls == [("POST", "preview", {"key": "ads-sp-morning", "action": "pause", "reason": REASON})]
    confirm = panel.get_by_role("button", name="确认暂停")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    confirm.evaluate("b => { b.click(); b.click(); }")
    expect(panel).to_contain_text("已排队")
    expect(panel).not_to_contain_text("操作成功")
    expect(confirm).to_have_count(0)
    panel.get_by_role("button", name="查询结果").click()
    expect(panel).to_contain_text("已回读任务开关")
    assert calls[1:] == [("POST", "confirm", {"id": OP_ID, "token": "preview-only", "version": 3}),
                         ("GET", OP_ID, None)]
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


def test_cancel_and_reason_change_invalidate_preview_and_reject_old_task_response(page, visit):
    visit(dashboard("managed"))
    pending = []
    calls = intercept(page, preview=pending.append)
    panel = begin(page)
    panel.get_by_label("操作原因").fill("改了原因")
    pending.pop().fulfill(json=preview())
    expect(panel.get_by_role("button", name="确认暂停")).to_have_count(0)
    panel.get_by_role("button", name="预览暂停").click()
    page.keyboard.press("Escape")
    panel = open_task(page, sb=True)
    with page.expect_response(API + "preview"):
        pending.pop().fulfill(json=preview(reason="改了原因"))
    expect(panel).not_to_contain_text("暂停本组补拉和早报")
    expect(panel.get_by_role("button", name="确认暂停")).to_have_count(0)
    assert [call[1] for call in calls] == ["preview", "preview"]


@pytest.mark.parametrize("changes,expected", [
    ({"allowed": False, "blockers": ["本轮尚未结束"]}, "本轮尚未结束"),
    ({"version": 4}, "已变化"),
    ({"key": "ads-sb-morning"}, "不符"),
    ({"before_enabled": False}, "已变化"),
    ({"after_enabled": True}, "不符"),
    ({"expires_at": "2026-12-13T14:20:00Z"}, "已过期"),
])
def test_invalid_or_blocked_preview_does_not_enable_confirmation(page, visit, changes, expected):
    visit(dashboard("managed"))
    calls = intercept(page, preview=preview(**changes))
    panel = begin(page)
    expect(panel).to_contain_text(expected)
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)
    assert len(calls) == 1


def test_timeout_queries_same_operation_without_repeating_confirmation(page, visit):
    visit(dashboard("managed"))
    calls = intercept(page, preview=preview(), confirm=lambda r: r.abort("timedout"),
                      **{OP_ID: operation("uncertain", message="回读失败，已冻结")})
    panel = begin(page)
    panel.get_by_role("button", name="确认暂停").click()
    expect(panel).to_contain_text("回读失败，已冻结")
    expect(panel).to_contain_text("待核实")
    expect(panel.get_by_role("button", name="确认暂停")).to_have_count(0)
    assert [c[:2] for c in calls] == [("POST", "preview"), ("POST", "confirm"), ("GET", OP_ID)]


def test_precondition_conflict_is_sanitized_and_never_retried(page, visit):
    visit(dashboard("managed"))
    calls = intercept(page, preview=preview(), confirm=lambda r: r.fulfill(
        status=409, json={"detail": "private backend diagnostic"}))
    panel = begin(page)
    panel.get_by_role("button", name="确认暂停").click()
    expect(panel).to_contain_text("冲突")
    expect(panel).not_to_contain_text("private")
    expect(panel.get_by_role("button", name="确认暂停")).to_have_count(0)
    assert [c[1] for c in calls] == ["preview", "confirm"]
    page.keyboard.press("Escape")
    page.get_by_role("button", name="刷新").click()
    # A rejected local request must not permanently mask a freshly authorized plan.
    panel = open_task(page)
    expect(panel.get_by_label("操作原因")).to_be_visible()


def test_preview_permission_errors_never_display_unsanitized_server_text(page, visit):
    visit(dashboard("managed"))
    calls = intercept(page, preview=lambda r: r.fulfill(status=403, json={"detail": "<private details>"}))
    panel = begin(page)
    expect(panel).to_contain_text("无权操作")
    expect(panel).not_to_contain_text("private")
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)
    assert len(calls) == 1


def test_observed_running_task_cannot_be_changed_by_a_conflicting_preview(page, visit):
    data = dashboard("managed")
    data["groups"][0]["tasks"][2]["execution"] = "运行中"
    visit(data)
    calls = intercept(page, preview=preview())
    panel = begin(page)
    expect(panel).to_contain_text("运行状态")
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)
    assert len(calls) == 1


def test_audit_matches_visible_tasks_and_rejects_other_operation_ids(page, visit):
    data = dashboard()
    data["control"]["history"] = [
        operation("queued", reason='<img src="x">'),
        operation("rejected", id="b" * 32, key="ads-sb-us", action="takeover", message="变更窗口已关闭"),
    ]
    visit(data, width=320)
    calls = intercept(page, **{OP_ID: operation("succeeded", id="b" * 32, message="错误的成功信息")})
    audit = page.get_by_role("region", name="操作记录")
    for text in ["管理员甲", '<img src="x">', "SP · 跨站晨检", "已排队", "变更窗口已关闭", "已拒绝", "22:20:10"]:
        expect(audit).to_contain_text(text)
    expect(audit.locator("img")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="SP", exact=True).click()
    expect(audit).not_to_contain_text("变更窗口已关闭")
    audit.get_by_role("button", name="查询结果").click()
    expect(audit).to_contain_text("查询失败")
    expect(audit).not_to_contain_text("错误的成功信息")
    expect(audit).to_contain_text("已排队")
    page.get_by_role("button", name="全部任务组", exact=True).click()
    for country, count in [("US", 2), ("UK", 1), ("", 2)]:
        page.get_by_label("站点", exact=True).select_option(country)
        expect(audit.locator("article")).to_have_count(count)
        expect(audit.locator("article").filter(has_text="跨站晨检")).to_have_count(1)
        expect(audit).to_contain_text("美英共用")
        if country == "UK":
            expect(audit).not_to_contain_text("变更窗口已关闭")
    assert calls == [("GET", OP_ID, None)]


def test_uk_filter_previews_the_shared_morning_key_and_both_sites(page, visit):
    visit(dashboard("managed"), width=320)
    calls = intercept(page, preview=preview(impacts=["影响本组跨站核验、美国站补拉和飞书早报。"]))
    page.locator("#country").select_option("UK")
    panel = begin(page)
    expect(panel.locator("#task-title")).to_contain_text("SP · 跨站晨检（美英共用）")
    expect(panel.locator(".preview")).to_contain_text("美国站和英国站")
    expect(panel.locator(".preview")).to_contain_text("两站自动补拉")
    expect(panel.get_by_role("button", name="确认暂停")).to_contain_text("美英两站")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")
    assert calls == [("POST", "preview", {"key": "ads-sp-morning", "action": "pause", "reason": REASON})]


def test_enabled_uk_sync_is_read_only_without_claiming_a_pause(page, visit):
    data = dashboard("managed")
    uk = data["groups"][0]["tasks"][1]
    uk.update(enabled=True, execution="空闲")
    uk["cycle"].update(execution="已结束", data="完整")
    # During rollout the old worker may still return the previous policy label.
    uk["control"].update(actions=["pause"], blockers=["英国站保持暂停"])
    visit(data, width=320)
    page.locator("#country").select_option("UK")
    row = page.locator(".SP").get_by_role("button", name="英国站同步")
    expect(row).to_contain_text("启用")
    expect(row).not_to_contain_text("暂停")
    panel = open_task(page, "英国站同步")
    expect(panel).to_contain_text("英国站同步只读")
    expect(panel.locator("#projection")).not_to_contain_text("暂停")
    expect(panel.locator("#management")).not_to_contain_text("暂停")
    expect(panel.locator("#management button")).to_have_count(0)
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


def test_in_flight_confirmation_survives_closing_detail_and_blocks_resubmit(page, visit):
    visit(dashboard("managed"))
    pending = []
    calls = intercept(page, preview=preview(), confirm=pending.append)
    panel = begin(page)
    with page.expect_request(API + "confirm"):
        panel.get_by_role("button", name="确认暂停").click()
    page.keyboard.press("Escape")
    audit = page.get_by_role("region", name="操作记录")
    expect(audit).to_contain_text(OP_ID)
    panel = open_task(page)
    expect(panel.get_by_role("button", name="预览暂停")).to_have_count(0)
    pending.pop().fulfill(json=operation("executing"))
    expect(audit).to_contain_text("处理中")
    expect(panel).to_contain_text("处理中")
    assert len(calls) == 2


def test_late_result_from_a_previous_session_does_not_appear_in_the_new_dashboard(page, visit):
    data = dashboard("managed")
    visit(data)
    pending = []
    calls = intercept(page, preview=preview(), confirm=pending.append)
    panel = begin(page)
    with page.expect_request(API + "confirm"):
        panel.get_by_role("button", name="确认暂停").click()
    page.keyboard.press("Escape")
    data["control"].update(csrf="another-session", note="会话已更新")
    page.get_by_role("button", name="刷新").click()
    expect(page.locator("main")).to_contain_text("会话已更新")
    with page.expect_response(API + "confirm"):
        pending.pop().fulfill(json=operation("succeeded", message="前一会话回执"))
    panel = open_task(page)
    expect(panel.get_by_label("操作原因")).to_be_visible()
    expect(page.locator("body")).not_to_contain_text("前一会话回执")
    assert len(calls) == 2


def test_expiring_preview_and_heartbeat_disable_controls_in_open_detail(page, visit):
    visit(dashboard("managed"), ticking=True)
    calls = intercept(page, preview=preview())
    panel = begin(page)
    expect(panel.get_by_role("button", name="确认暂停")).to_be_enabled()
    page.clock.fast_forward(121000)
    expect(panel).to_contain_text("预览已过期")
    expect(panel.get_by_role("button", name="确认暂停")).to_have_count(0)
    page.clock.fast_forward(61000)
    expect(panel).to_contain_text("心跳已过期")
    expect(panel.get_by_role("button", name="预览", disabled=False)).to_have_count(0)
    assert len(calls) == 1


def test_live_overview_keeps_the_selected_day_product_and_site(page, visit):
    visit(dashboard(), ticking=True)
    seen = []
    data = dashboard()
    data["planned"] = "2026-12-12"

    def respond(route):
        seen.append((route.request.method, urlsplit(route.request.url).query))
        route.fulfill(json=data)

    page.route("**/api/scheduler/overview*", respond)
    page.get_by_role("button", name="SP", exact=True).click()
    page.get_by_label("站点", exact=True).select_option("US")
    page.get_by_label("计划日", exact=True).fill("2026-12-12")
    expect(page.locator("main")).to_contain_text("2026-12-12 计划")
    data["control"]["heartbeat"] = "2026-12-13T14:20:59Z"
    page.clock.fast_forward(61000)
    expect(page.get_by_role("region", name="调度监控")).to_contain_text("22:20:59")
    expect(page.get_by_label("计划日", exact=True)).to_have_value("2026-12-12")
    expect(page.get_by_text("美国站同步", exact=True)).to_have_count(1)
    expect(page.get_by_text("英国站同步", exact=True)).to_have_count(0)
    assert seen == [("GET", "planned=2026-12-12")] * 2


def test_background_refresh_clears_admin_data_when_permission_expires(page, visit):
    data = dashboard()
    data["control"]["history"] = [operation("queued")]
    visit(data, ticking=True)
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(status=403, body="private diagnostic"))
    page.clock.fast_forward(61000)
    expect(page.locator("main")).to_contain_text("重新登录")
    expect(page.locator("main")).not_to_contain_text("管理员甲")
    expect(page.locator("main")).not_to_contain_text("private")
    expect(page.get_by_text("美国站同步", exact=True)).to_have_count(0)


@pytest.mark.parametrize("action,owner,enabled,label,target", [
    ("resume", "windows", False, "恢复", "暂停 → 启用"),
    ("takeover", "windows", True, "接管", "Windows 定时 → Portal 定时"),
    ("rollback", "portal", True, "回退", "Portal 定时 → Windows 定时"),
])
def test_allowed_actions_show_their_actual_transition_and_can_be_cancelled(
    page, visit, action, owner, enabled, label, target
):
    data = dashboard("managed")
    task = data["groups"][0]["tasks"][2]
    task["enabled"] = enabled
    task["control"].update(owner=owner, actions=[action])
    visit(data)
    calls = intercept(page, preview=preview(
        action=action, before_enabled=enabled, after_enabled=True, impacts=["重试保持原计划"],
        next_run="2026-12-14T07:00:00+08:00"))
    panel = open_task(page)
    panel.get_by_label("操作原因").fill(REASON)
    panel.get_by_role("button", name="预览" + label).click()
    expect(panel).to_contain_text(target)
    expect(panel).to_contain_text("重试保持原计划")
    panel.get_by_role("button", name="取消").click()
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)
    assert calls == [("POST", "preview", {"key": "ads-sp-morning", "action": action, "reason": REASON})]


@pytest.mark.parametrize("owner,mode,stale,expected", [
    ("unknown", "offline", True, "2026-12-14 07:15:00"),
    ("unknown", "managed", False, "2026-12-14 07:15:00"),
    ("portal", "managed", True, "—"),
    ("frozen", "managed", False, "—"),
])
def test_calendar_preview_does_not_replace_windows_evidence_or_claim_a_stale_dispatch(
    page, visit, owner, mode, stale, expected
):
    data = dashboard(mode)
    data["control"]["stale"] = stale
    task = data["groups"][0]["tasks"][2]
    task["control"]["owner"] = owner
    task["next_run"] = "2026-12-14T07:15:00+08:00"
    visit(data)
    panel = open_task(page)
    expect(panel.locator("dt", has_text="下次执行").locator("+ dd")).to_contain_text(expected)
    if owner == "unknown":
        expect(panel).to_contain_text("归属待核实")
        expect(panel).not_to_contain_text("已冻结")
    expect(panel.get_by_role("table", name="未来三次计划")).to_contain_text("2026-12-14 07:00")
    expect(panel).to_contain_text("仅供对照")
    expect(panel.get_by_role("button", name="预览")).to_have_count(0)


def test_portal_next_execution_is_withdrawn_when_open_snapshot_expires(page, visit):
    data = dashboard("managed")
    data["groups"][0]["tasks"][2]["control"]["owner"] = "portal"
    visit(data, ticking=True)
    panel = open_task(page)
    next_time = panel.locator("dt", has_text="下次执行").locator("+ dd")
    expect(next_time).to_contain_text("2026-12-14 07:00")
    page.clock.fast_forward(181000)
    expect(next_time).to_have_text("—")
    expect(panel).to_contain_text("仅供对照")


def test_refresh_uses_server_default_date_until_pinned_and_can_return_to_it(page, visit):
    visit(dashboard(), width=320, ticking=True)
    day = page.get_by_label("计划日", exact=True)
    queries = []

    def respond(route):
        query = urlsplit(route.request.url).query
        queries.append(query)
        data = dashboard()
        data["today"] = "2026-12-15"
        data["planned"] = query.removeprefix("planned=") if query else (
            "2026-12-14" if len(queries) == 1 else "2026-12-15")
        route.fulfill(json=data)

    page.route("**/api/scheduler/overview*", respond)
    page.clock.fast_forward(61000)
    expect(day).to_have_value("2026-12-14")
    page.get_by_role("button", name="刷新").click()
    expect(day).to_have_value("2026-12-15")
    day.fill("2026-12-12")
    back = page.get_by_role("button", name="回到当前")
    expect(back).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    with page.expect_response("**/api/scheduler/overview*"):
        page.get_by_role("button", name="刷新").click()
    back.click()
    expect(day).to_have_value("2026-12-15")
    expect(back).to_be_hidden()
    assert queries == ["", "", "planned=2026-12-12", "planned=2026-12-12", ""]


@pytest.mark.parametrize("endpoint,code", [
    ("preview", 403), ("confirm", 401), ("result", 403), ("cycle", 401), ("history", 403),
])
def test_permission_loss_in_detail_destroys_private_content_and_invalidates_forms(page, visit, endpoint, code):
    data = dashboard("managed")
    data["control"]["history"] = [operation("succeeded", id="bc" * 16)]
    visit(data)

    def deny(route):
        route.fulfill(status=code, json={"detail": "private diagnostic"})

    if endpoint in ("cycle", "history"):
        pattern = "**/api/scheduler/cycles/*" if endpoint == "cycle" else "**/tasks/*/cycles?*"
        page.route(pattern, deny)
        open_task(page)
    else:
        handlers = {"preview": preview(), "confirm": operation("queued"), OP_ID: deny}
        if endpoint != "result":
            handlers[endpoint] = deny
        intercept(page, **handlers)
        panel = begin(page)
        if endpoint != "preview":
            panel.get_by_role("button", name="确认暂停").click()
        if endpoint == "result":
            panel.get_by_role("button", name="查询结果").click()
    expect(page.locator("main")).to_contain_text("重新登录")
    for text in ["private diagnostic", "AmazonAdsApi", "管理员甲", "例行维护", "美国站同步", "计划批次"]:
        expect(page.locator("body")).not_to_contain_text(text)
    expect(page.locator("dialog input, dialog table, dialog article, dialog dl, #history button")).to_have_count(0)


def audited(status, **overrides):
    result = operation(status, planned="2026-12-13", confirmed_at="2026-12-13T14:20:30Z",
                       updated_at="2026-12-13T14:21:20Z", before_owner="windows", before_enabled=True,
                       version=3, after_version=None, after_owner=None, after_enabled=None)
    return {**result, **overrides}


def test_audit_only_shows_selected_day_and_verified_changes(page, visit):
    data = dashboard()
    data["control"]["history"] = [
        audited("succeeded", action="takeover", after_enabled=True, after_owner="portal", after_version=4),
        audited("uncertain", id="ab" * 16, confirmed_at=None, message="回读中断"),
        audited("succeeded", id="ac" * 16, planned="2026-12-11", message="其他日期回执"),
    ]
    visit(data, width=320)
    audit = page.get_by_role("region", name="操作记录")
    expect(audit.get_by_role("article")).to_have_count(2)
    expect(audit).not_to_contain_text("其他日期回执")
    completed = audit.get_by_role("article").filter(has_text="接管定时")
    for text in ["确认", "22:20:30", "更新", "22:21:20", "Windows 定时 → Portal 定时", "启用 → 启用", "3 → 4"]:
        expect(completed).to_contain_text(text)
    uncertain = audit.get_by_role("article").filter(has_text="回读中断")
    expect(uncertain).to_contain_text("启用 → 待核实")
    expect(uncertain).not_to_contain_text("启用 → 暂停")
    expect(uncertain).not_to_contain_text("22:20:30")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_current_action_from_history_stays_out_of_the_past_day_audit(page, visit):
    data = dashboard("managed")
    data["planned"] = "2026-12-12"
    data["control"]["history"] = [audited(
        "succeeded", planned="2026-12-12", id="ac" * 16, reason="历史操作", key="ads-sb-us")]
    visit(data)
    calls = intercept(page, preview=preview(planned="2026-12-13"), confirm=audited("queued"),
                      **{OP_ID: audited("succeeded", after_owner="windows", after_enabled=False, after_version=4)})
    panel = begin(page)
    action = panel.get_by_role("region", name="单项操作")
    expect(action).to_contain_text("当前任务")
    expect(action).to_contain_text("2026-12-13")
    panel.get_by_role("button", name="确认暂停").click()
    expect(action).to_contain_text("已排队")
    expect(action).not_to_contain_text("启用 → 暂停")
    panel.get_by_role("button", name="查询结果").click()
    expect(action).to_contain_text("启用 → 暂停")
    page.keyboard.press("Escape")
    audit = page.get_by_role("region", name="操作记录")
    expect(audit).to_contain_text("历史操作")
    expect(audit).not_to_contain_text(REASON)
    expect(audit).not_to_contain_text(OP_ID)
    assert len(calls) == 3


def test_pending_operation_is_not_carried_into_other_dates_or_undated_records(page, visit):
    visit(dashboard("managed"))
    intercept(page, preview=preview(planned="2026-12-13"), confirm=audited("queued"))
    panel = begin(page)
    panel.get_by_role("button", name="确认暂停").click()
    expect(panel).to_contain_text("已排队")
    page.keyboard.press("Escape")
    audit = page.get_by_role("region", name="操作记录")
    expect(audit).to_contain_text(OP_ID)
    other = dashboard("managed")
    other["planned"] = "2026-12-12"
    other["control"]["history"] = [operation("succeeded", id="ff" * 16, message="缺少日期")]
    page.route("**/api/scheduler/overview*", lambda r: r.fulfill(json=other))
    page.get_by_label("计划日", exact=True).fill("2026-12-12")
    expect(audit).to_contain_text("2026-12-12")
    expect(audit).not_to_contain_text(OP_ID)
    expect(audit).not_to_contain_text("缺少日期")


def test_legacy_history_explicitly_marks_unknown_registration_day(page, visit):
    data = dashboard()
    data["control"]["history"] = [operation("rejected")]
    visit(data)
    expect(page.get_by_role("article")).to_contain_text("计划日待核实")


def retry_dashboard(at="2026-12-13T15:00:00Z", *, owner="portal", suspended=False):
    data = dashboard("managed")
    task = data["groups"][0]["tasks"][0]
    task.update(execution="等待重试", next_run=at, last_run="2026-12-13T22:00:00+08:00")
    task["control"].update(owner=owner, retry_at=at, suspended=suspended,
                           actions=["rollback"] if owner == "portal" else ["pause"],
                           last_decision="等待 Windows 自身重试")
    return data


@pytest.mark.parametrize("width,owner", [(1440, "windows"), (320, "portal")])
def test_native_retry_precedes_the_next_three_first_launches(page, visit, width, owner):
    visit(retry_dashboard(owner=owner), width)
    row = page.get_by_role("button", name="美国站同步").first
    expect(row).to_contain_text("等待 Windows 自身重试")
    expect(row).to_contain_text("2026-12-13 23:00:00")
    retry_time = row.get_by_text("2026-12-13 23:00:00", exact=True)
    expect(retry_time).to_be_visible()
    assert retry_time.evaluate("t => t.getClientRects().length === 1")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel = open_task(page, "美国站同步")
    current = panel.locator("#windows")
    expect(current).to_contain_text("等待 Windows 自身重试")
    expect(current.locator("dt", has_text="下次执行").locator("+ dd")).to_contain_text("2026-12-13 23:00:00")
    expect(current).not_to_contain_text("2026-12-14 21:00")
    calendar = panel.get_by_role("table", name="未来三次计划")
    expect(calendar).to_contain_text("首发")
    expect(calendar.get_by_role("row")).to_have_count(4)
    for day in ("14", "15", "16"):
        expect(calendar).to_contain_text("2026-12-" + day + " 21:00")
    expect(calendar).not_to_contain_text("23:00")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


@pytest.mark.parametrize("at,stale,owner", [
    ("2026-12-13T15:00:00Z", True, "windows"),
    ("2026-12-13T15:00:00Z", True, "portal"),
    ("2026-12-13T22:19:00+08:00", False, "portal"),
    ("2026-12-13T22:20:10+08:00", False, "windows"),
    ("2026-12-13T23:00:00", False, "portal"),
])
def test_unverified_retry_does_not_promote_a_calendar_prediction_or_an_old_next_run(page, visit, at, stale, owner):
    data = retry_dashboard(at, owner=owner)
    data["control"]["stale"] = stale
    visit(data)
    row = page.get_by_role("button", name="美国站同步").first
    expect(row).to_contain_text("重试时间待核实")
    panel = open_task(page, "美国站同步")
    expect(panel.locator("dt", has_text="下次执行").locator("+ dd")).to_have_text("—")
    expect(panel).not_to_contain_text("等待 Windows 自身重试")
    expect(panel.get_by_role("table", name="未来三次计划")).to_contain_text("2026-12-14 21:00")


@pytest.mark.parametrize("advance_ms", [30000, 181000])
def test_visible_retry_is_withdrawn_when_the_time_or_heartbeat_expires(page, visit, advance_ms):
    at = "2026-12-13T22:20:40+08:00" if advance_ms == 30000 else "2026-12-13T23:00:00+08:00"
    visit(retry_dashboard(at), width=320, ticking=True)
    panel = open_task(page, "美国站同步")
    next_time = panel.locator("dt", has_text="下次执行").locator("+ dd")
    expect(next_time).to_contain_text(at[11:19])
    page.clock.fast_forward(advance_ms)
    expect(next_time).to_have_text("—")
    expect(panel).to_contain_text("重试时间待核实")
    page.keyboard.press("Escape")
    row = page.get_by_role("button", name="美国站同步").first
    expect(row).not_to_contain_text(at[11:19])
    expect(row).to_contain_text("重试时间待核实")


def test_suspended_owner_keeps_calendar_preview_and_only_authorized_rollback(page, visit):
    data = dashboard("managed")
    task = data["groups"][0]["tasks"][2]
    task["control"].update(owner="portal", suspended=True, retry_at=None,
                           actions=["rollback", "resume", "takeover", "pause"])
    visit(data, width=320)
    calls = intercept(page, preview=preview(
        action="rollback", after_enabled=True, next_run="2026-12-14T07:00:00+08:00",
        impacts=["恢复原生日历"]))
    row = page.get_by_role("button", name="跨站晨检").first
    expect(row).to_contain_text("接管授权已到期")
    expect(row).to_contain_text("停发")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel = open_task(page)
    expect(panel.locator("#windows")).to_contain_text("接管授权已到期")
    expect(panel.locator("dt", has_text="下次执行").locator("+ dd")).to_have_text("—")
    expect(panel).to_contain_text("仅供对照")
    expect(panel.get_by_role("table", name="未来三次计划").get_by_role("row")).to_have_count(4)
    expect(panel.get_by_role("button", name="预览")).to_have_count(1)
    panel.get_by_label("操作原因").fill(REASON)
    panel.get_by_role("button", name="预览回退").click()
    expect(panel).to_contain_text("Portal 定时 → Windows 定时")
    expect(panel).to_contain_text("恢复原生日历")
    expect(panel.get_by_role("button", name="确认回退")).to_be_enabled()
    assert calls == [("POST", "preview", {"key": "ads-sp-morning", "action": "rollback", "reason": REASON})]
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


def test_suspension_does_not_hide_a_native_retry_or_allow_conflicting_confirmation(page, visit):
    data = retry_dashboard(suspended=True)
    data["groups"][0]["tasks"][0]["execution"] = "空闲"
    visit(data)
    calls = intercept(page, preview=preview(key="ads-sp-us", action="rollback", after_enabled=True,
                                          impacts=["回退影响范围"], next_run="2026-12-14T21:00:00+08:00"))
    panel = open_task(page, "美国站同步")
    expect(panel).to_contain_text("接管授权已到期")
    expect(panel.locator("#windows")).to_contain_text("等待 Windows 自身重试")
    expect(panel.locator("dt", has_text="下次执行").locator("+ dd")).to_contain_text("2026-12-13 23:00:00")
    panel.get_by_label("操作原因").fill(REASON)
    panel.get_by_role("button", name="预览回退").click()
    expect(panel).to_contain_text("回退影响范围")
    expect(panel.get_by_role("button", name="确认回退")).to_have_count(0)
    assert len(calls) == 1


@pytest.mark.parametrize("verified", [True,False])
def test_final_failed_run_needs_fresh_server_proof_to_rollback(page, visit, verified):
    data = dashboard("managed")
    task=data["groups"][0]["tasks"][0]
    task.update(execution="待核实",last_code="0x00000001")
    task["control"].update(owner="portal",retry_at=None,actions=["rollback"])
    visit(data)
    intercept(page,preview=preview(key="ads-sp-us",action="rollback",after_enabled=True,
          rollback_verified=verified,impacts=["回退影响范围"],next_run="2026-12-14T21:00:00+08:00"))
    panel=open_task(page,"美国站同步")
    panel.get_by_label("操作原因").fill(REASON)
    panel.get_by_role("button", name="预览回退").click()
    expect(panel).to_contain_text("回退影响范围")
    expect(panel.get_by_role("button", name="确认回退")).to_have_count(int(verified))


def test_shadow_suspension_is_not_evidence_of_an_expired_approval(page, visit):
    data = dashboard("shadow")
    task = data["groups"][0]["tasks"][2]
    task["control"].update(owner="portal", suspended=True, retry_at=None, actions=["rollback"],
                           comparison="观察进程无权派发", last_decision="仅观察")
    visit(data, width=320)
    row = page.get_by_role("button", name="跨站晨检").first
    expect(row).to_contain_text("观察进程无权派发")
    expect(row).not_to_contain_text("授权已到期")
    panel = open_task(page)
    expect(panel.locator("#windows")).to_contain_text("观察进程无权派发")
    expect(panel).not_to_contain_text("授权已到期")
    expect(panel.locator("dt", has_text="下次执行").locator("+ dd")).to_have_text("—")
    expect(panel.get_by_role("button", name="确认")).to_have_count(0)


def test_suspended_plan_still_respects_independent_rollback_blockers(page, visit):
    data = dashboard("managed")
    data["groups"][0]["tasks"][2]["control"].update(
        owner="portal", suspended=True, retry_at=None, actions=["rollback"],
        comparison="接管授权已到期，停止派发", blockers=["同组任务待核实"])
    visit(data)
    calls = intercept(page, preview=preview(
        action="rollback", after_enabled=True, impacts=["恢复 Windows 原生日历"]))
    panel = open_task(page)
    panel.get_by_label("操作原因").fill(REASON)
    panel.get_by_role("button", name="预览回退").click()
    expect(panel).to_contain_text("恢复 Windows 原生日历")
    expect(panel).to_contain_text("同组任务待核实")
    expect(panel.get_by_role("button", name="确认回退")).to_have_count(0)
    assert len(calls) == 1


def test_morning_decision_keeps_its_own_plan_day_when_browsing_another_cycle(page, visit):
    data = dashboard()
    data["groups"][0]["tasks"][2]["control"].update(
        comparison_planned="2026-12-12", last_decision="本轮已触发，不重复启动")
    visit(data)
    panel = open_task(page)
    decision = panel.get_by_text("最近判断")
    expect(decision).to_contain_text("2026-12-12")
    expect(decision).to_contain_text("本轮已触发")
    panel.get_by_role("button", name="2026-12-11").click()
    expect(panel).to_contain_text("2026-12-11 计划批次")
    expect(decision).to_contain_text("2026-12-12")
    page.keyboard.press("Escape")
    panel = open_task(page, sb=True)
    expect(panel.get_by_text("最近判断")).not_to_contain_text("2026-12-13")


def test_uk_rows_and_detail_verify_the_pause_without_a_migration_countdown(page, visit):
    data = dashboard()
    for group in data["groups"]:
        group["tasks"][1]["control"]["matched_days"] = 0
    visit(data, width=320)
    rows = page.get_by_role("button", name="英国站同步")
    expect(rows.filter(has_text="仅核对暂停状态")).to_have_count(2)
    expect(rows.filter(has_text="0 / 7 天")).to_have_count(0)
    expect(page.get_by_role("button", name="美国站同步").first).to_contain_text("对照 2 / 7 天")
    panel = open_task(page, "英国站同步")
    expect(panel).to_contain_text("仅核对暂停状态")
    expect(panel).not_to_contain_text("0 / 7 天")
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth")


@pytest.mark.parametrize("mode", ["shadow", "managed"])
def test_preview_is_visible_below_the_sticky_header_without_focusing_confirm(page, visit, mode):
    visit(dashboard(mode))
    page.set_viewport_size({"width": 1440, "height": 860})
    calls = intercept(page, preview=preview(
        allowed=mode == "managed", blockers=["本次仅作对照"] if mode == "shadow" else []))
    panel = begin(page)
    heading = panel.get_by_text("影响预览")
    expect(heading).to_be_in_viewport(ratio=1)
    expect(panel.get_by_text("变更后首发")).to_be_in_viewport(ratio=1)
    header = panel.locator(".panel-head").bounding_box()
    assert heading.bounding_box()["y"] >= header["y"] + header["height"]
    if mode == "managed":
        expect(panel.get_by_role("button", name="确认暂停")).not_to_be_focused()
    assert len(calls) == 1
