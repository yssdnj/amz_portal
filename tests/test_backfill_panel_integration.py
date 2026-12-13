"""Chromium -> in-process portal ASGI -> temporary SQLite -> in-process worker.

External dependencies and the clock are simulated. No HTTP listener or
production project is needed.
"""
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from backfill.catalog import task_for
from backfill.routes import BackfillService
from test_backfill_routes import Bridge as PreviewBridge
from test_backfill_runtime import DAY, RECORD, rig as runtime_rig  # pytest fixture


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.mark.parametrize("key,prefix,outcome", [
    ("ads-sp-us", "/", "succeeded"),
    ("ads-sp-uk", "/amazon/", "succeeded"),
    ("ads-sb-us", "/amazon/", "succeeded"),
    ("ads-sb-uk", "/", "succeeded"),
    ("sp-api-promotions", "/amazon/", "succeeded"),
    ("sp-api-influencer-amazon", "/", "succeeded"),
    ("ads-sp-us", "/amazon/", "failed"),
    ("ads-sb-us", "/amazon/", "unavailable"),
    ("ads-sp-us", "/", "no_panel"),
])
def test_signed_browser_backfill_through_worker(browser, runtime_rig, tmp_path, monkeypatch, key, prefix, outcome):
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: False)
    import portal
    from test_backfill_panel_ui import Site, ORIGIN, open_task, button

    rig = runtime_rig
    rig.runtime.catalog = lambda name: task_for(name, tmp_path, {})
    task = rig.runtime.catalog(key)
    rig.scheduler.task = rig.bridge.task = task
    for marker in (task.python_executable, task.bridge_script):
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()  # existence check only; launch_worker is an in-memory double
    rig.bridge.protocol = outcome != "unavailable"
    rig.bridge.execute_state = "failed" if outcome == "failed" else "succeeded"
    previews = PreviewBridge()

    def preview(spec, dates, *, now_utc):
        assert spec.key == key
        reply = previews.preview(spec, dates, now_utc=now_utc)
        if spec.kind == "ads":
            reply["private_scope"] = {"identities": [
                dict(product=spec.product, country=spec.country, profile_id=spec.profile_id,
                     date=day, report_key="campaigns", report_id="synthetic-" + day)
                for day in dates]}
        else:
            reply["private_scope"] = {"record_ids": [RECORD]}
        return reply

    rig.bridge.preview = preview
    service = BackfillService(runtime_factory=lambda directory: rig.runtime,
                              store_path=rig.store.path, clock=rig.clock)
    monkeypatch.setattr(portal.app.state, "backfill_service", service)
    monkeypatch.setattr(portal, "EXTRA_USERS", {"test-viewer": "test-password"})
    responses = []
    with TestClient(portal.app, base_url=ORIGIN) as client, browser.new_context(service_workers="block") as context:
        username = "test-viewer" if outcome == "no_panel" else "test-user"
        login = client.post("/api/auth/login", json={"username": username, "password": "test-password"})
        login.raise_for_status()
        context.add_cookies([dict(name="amazon_portal_session", url=ORIGIN,
                                  value=client.cookies["amazon_portal_session"], httpOnly=True, secure=True)])
        site = Site(context)
        site.prefix = prefix

        def dispatch(route):
            req = route.request
            url = urlsplit(req.url)
            if url.scheme != "https" or url.netloc != urlsplit(ORIGIN).netloc or not url.path.startswith(prefix):
                site.unexpected.append(req.url)
                return route.abort()
            inner = "/" + url.path[len(prefix):]
            if inner in ("/api/schedules", "/api/status"):
                return site.handle(route)  # no Windows inspection or service port probes
            if inner != "/" and not inner.startswith("/api/backfill/"):
                site.unexpected.append(req.url)
                return route.abort()
            headers = {k: v for k, v in req.all_headers().items()
                       if k in {"origin", "x-portal-backfill", "content-type", "cookie"}}
            client.cookies.clear()  # use the browser's signed session; no implicit test-client login
            reply = client.request(req.method, inner + ("?" + url.query if url.query else ""),
                                   headers=headers, content=req.post_data_buffer, follow_redirects=False)
            if inner == "/":
                assert reply.status_code == 200
                html = reply.text.replace("/api/", "/amazon/api/") if prefix != "/" else reply.text
                return route.fulfill(status=200, body=html, content_type="text/html; charset=utf-8")
            responses.append((inner, req.post_data_json if req.post_data else None, reply.status_code, reply.json()))
            return route.fulfill(status=reply.status_code, body=reply.content, content_type="application/json")

        context.route("**/*", dispatch)
        page = site.page(prefix)
        page.clock.set_fixed_time(rig.clock())
        if outcome == "no_panel":
            expect(page.locator(".grid")).to_be_visible()
            expect(page.locator("#schedule-list-disclosure, #bf-dialog, .bf-trigger")).to_have_count(0)
            assert not responses and not rig.launches and rig.store.active_run() is None
            assert not site.unexpected and not site.errors
            return
        dialog = open_task(page, key)
        if outcome == "unavailable":
            expect(dialog).to_contain_text("业务桥接不可用")
            expect(button(dialog, "检查缺失")).to_be_disabled()
            assert not previews.previews and not rig.launches and rig.store.active_run() is None
            assert not site.unexpected and not site.errors
            return
        selected = []
        if task.kind != "influencer":
            selected = [DAY if task.kind == "ads" else rig.clock().date().isoformat()]
            dialog.locator(f'[data-date="{selected[0]}"]').click()
        button(dialog, "检查缺失").click()
        confirm = dialog.get_by_label("确认文本")
        expect(dialog).to_contain_text("sandbox")  # the actual plan's disclosed environment
        assert not rig.launches
        plan_route, body, code, plan = responses[-1]
        assert (plan_route, code, body) == ("/api/backfill/check", 200, {
            "task_key": key, **({"selected_dates": selected} if selected else {})})
        assert "private_scope" not in plan
        confirm.fill("confirm")
        expect(button(dialog, "确认执行")).to_be_disabled()
        confirm.fill("Confirm")
        button(dialog, "确认执行").click()
        expect(button(dialog, "取消后续批次")).to_be_visible()
        [(payload, receipt)] = [(body, data) for path, body, _, data in responses if path.endswith("/execute")]
        rid = receipt["run_id"]
        assert payload == {"plan_id": plan["plan_id"], "confirmation": "Confirm"}
        assert receipt["plan_id"] == plan["plan_id"] and len(rig.launches) == 1
        expect(dialog).to_contain_text(rid)
        rig.runtime.run_queue(rid)  # explicit fake worker hand-off; real state machine and store
        expect(dialog.locator("#bf-summary")).to_have_text("成功" if outcome == "succeeded" else "失败", timeout=9000)
        saved = rig.store.get_run(rid)
        assert saved["status"] == outcome and saved["completed_dates"] == (selected if outcome == "succeeded" else [])
        assert any(path.endswith("/runs/" + rid) and data == saved for path, _, _, data in responses)
        assert len([c for c in rig.bridge.calls if c[0] == "execute"]) == 1
        assert all(code == 200 for _, _, code, _ in responses)
        assert not site.unexpected and not site.errors
