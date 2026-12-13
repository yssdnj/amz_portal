from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace

import pytest


BASE = "/api/backfill"
ID = "00000000-0000-4000-8000-000000000001"
HEAD = {"Origin": "https://testserver", "X-Portal-Backfill": "1"}
SP = "ads-sp-us"
PROMO = "sp-api-promotions"
INFL = "sp-api-influencer-amazon"
DAYS = ["2026-10-31", "2026-11-02"]
CHECK = {"task_key": SP, "selected_dates": DAYS}
ROUTES = [
    ("GET", "/capabilities", None),
    ("GET", "/calendar?task_key=ads-sp-us&month=2026-11", None),
    ("POST", "/check", CHECK),
    ("POST", "/execute", {"plan_id": ID, "confirmation": "Confirm"}),
    ("GET", f"/runs/{ID}", None),
    ("POST", f"/runs/{ID}/cancel", {}),
]


class FakeService:
    def startup(self):
        pass

    def __getattr__(self, name):
        pytest.fail(f"unauthorized/unvalidated service call: {name}")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    import portal

    monkeypatch.setattr(portal.app.state, "backfill_service", FakeService(), raising=False)
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-4", "howgo05": "test-5"})


def send(client, method, path, body=None, headers=HEAD):
    return client.request(method, BASE + path, headers=headers, json=body)


def expect(response, status):
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


@pytest.mark.parametrize("method,path,body", ROUTES)
@pytest.mark.parametrize("account,status", [(None, 401), ("howgo05", 403), ("howgo04", 403)])
def test_session_matrix(client, method, path, body, account, status):
    if account:
        password = {"howgo05": "test-5", "howgo04": "test-4"}[account]
        assert client.post("/api/auth/login", json={"username": account, "password": password}).is_success
    expect(send(client, method, path, body), status)


@pytest.mark.parametrize("method,path,body", [ROUTES[3], ROUTES[5]])
def test_regular_user_cannot_mutate(client, method, path, body):
    assert client.post("/api/auth/login", json={"username": "howgo04", "password": "test-4"}).is_success
    expect(send(client, method, path, body), 403)


@pytest.mark.parametrize("headers", [
    {}, {"Origin": HEAD["Origin"]}, {"X-Portal-Backfill": "1"},
    {**HEAD, "Origin": "http://testserver", "X-Forwarded-Proto": "http"},
    {**HEAD, "Origin": "https://evil.example", "X-Forwarded-Host": "evil.example"},
    {**HEAD, "Origin": "https://testserver:8443"},
    {**HEAD, "Origin": "https://user@testserver"},
    {**HEAD, "Origin": "https://testserver/amazon/"},
    {**HEAD, "Origin": "null"}, {**HEAD, "Origin": "https://testserver:bogus"},
    {**HEAD, "Origin": "https://testserver?"},
    list(HEAD.items()) + [("Origin", "https://testserver")],
])
@pytest.mark.parametrize("method,path,body", [ROUTES[2], ROUTES[3], ROUTES[5]])
def test_post_origin_before_dispatch(authenticated_client, method, path, body, headers):
    expect(send(authenticated_client, method, path, body, headers), 403)


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/capabilities?profile=secret", None),
    ("GET", "/calendar?task_key=ads-sp-us&month=2026-11&month=2026-12", None),
    ("GET", "/runs/bad-id", None),
    ("POST", "/check", {**CHECK, "command": "<script>secret</script>"}),
    ("POST", "/execute", {**ROUTES[3][2], "private_scope": {}}),
    ("POST", "/execute", {"plan_id": ID, "confirmation": "confirm"}),
    ("POST", f"/runs/{ID}/cancel", {"force": True}),
])
def test_closed_requests(authenticated_client, method, path, body):
    result = expect(send(authenticated_client, method, path, body), 422)
    assert result == {"detail": "INVALID_REQUEST"}


class Bridge:
    def __init__(self):
        self.available = True
        self.probes = []
        self.previews = []
        self.change = lambda reply: None

    def check_protocol(self, task):
        self.probes.append(task.key)
        return self.available

    def preview(self, task, dates, *, now_utc):
        self.previews.append((task.key, dates))
        op = {"ads": "reports", "influencer": "influencer", "promotion": "promotions"}[task.kind]
        reply = {
            "protocol": 1, "task_key": task.key, "checked_at_utc": now_utc.isoformat(),
            "days": [{"date": day, "state": "missing"} for day in dates],
            "steps": [{"operation": op, "dates": list(batch)} for batch in
                      ([dates[i:i + 2] for i in range(0, len(dates), 2)] or [()])],
            "scope_digest": "a" * 64, "error_codes": [],
            "private_scope": {"record_ids": [ID]} if task.kind == "influencer" else {},
            "disclosure": [{"method": "GET", "path": "/reports", "query": {}, "region": "NA",
                            "marketplace": None, "environment": "sandbox", "purpose": "preview",
                            "dates": list(dates), "sensitive_fields": [], "storage": []}],
        }
        self.change(reply)
        return reply


@pytest.fixture
def rig(isolated, tmp_path, monkeypatch):
    import portal
    from backfill.catalog import task_for, task_keys
    from backfill.routes import BackfillService
    from backfill.store import PlanStore

    for directory in ("amazon_ads_api", "amazon_sp_api"):
        for file in (".venv/Scripts/python.exe", "scripts/portal_backfill.py"):
            marker = tmp_path / directory / file
            marker.parent.mkdir(parents=True)
            marker.touch()
    r = SimpleNamespace(now=datetime(2026, 11, 4, 0, 30, tzinfo=timezone.utc),
                        bridge=Bridge(), launches=[], keys=task_keys())
    path = tmp_path / "runtime" / "jobs.sqlite3"
    r.store = PlanStore(path, clock=lambda: r.now)

    def start(run_id):
        if r.store.reserve_launch(run_id):
            r.launches.append(run_id)
        return r.store.get_run(run_id)

    r.runtime = SimpleNamespace(bridge=r.bridge, store=r.store, start_once=start,
                                catalog=lambda key: task_for(key, tmp_path, {}))
    r.service = BackfillService(runtime_factory=lambda directory: r.runtime,
                                store_path=path, clock=lambda: r.now)
    monkeypatch.setattr(portal.app.state, "backfill_service", r.service)
    return r


@pytest.fixture
def api(rig, authenticated_client):
    return authenticated_client


def check(api, body=CHECK):
    return send(api, "POST", "/check", body)


def execute(api, plan):
    return send(api, "POST", "/execute", {"plan_id": plan, "confirmation": "Confirm"})


def test_primary_lifecycle_and_refresh(rig, api):
    caps = expect(send(api, "GET", "/capabilities"), 200)
    assert set(caps) == {"tasks", "can_execute", "active_run"}
    assert caps["can_execute"] and caps["active_run"] is None
    assert tuple(task["task_key"] for task in caps["tasks"]) == rig.keys
    assert all(task["available"] and set(task) == {
        "task_key", "task_id", "project_id", "kind", "country", "product", "profile_id",
        "timezone", "local_today", "available",
    } for task in caps["tasks"])
    assert not rig.bridge.previews
    plan = expect(check(api), 200)
    assert [item["date"] for item in plan["days"]] == DAYS
    assert rig.bridge.previews == [(SP, tuple(DAYS))]
    assert not rig.launches and "private_scope" not in plan
    run = expect(execute(api, plan["plan_id"]), 200)
    rid = run["run_id"]
    rig.now += timedelta(hours=1)
    assert expect(execute(api, plan["plan_id"]), 200) == run
    assert rig.launches == [rid]
    assert expect(send(api, "GET", "/capabilities"), 200)["active_run"] == run
    assert expect(send(api, "GET", f"/runs/{rid}"), 200) == run
    assert expect(send(api, "POST", f"/runs/{rid}/cancel"), 200)["cancel_requested"]
    assert not ({"owner", "child_pid", "worker_pid", "private_scope", "report_bindings"} & run.keys())


def test_regular_cannot_inspect_an_existing_run(rig, api):
    primary_plan = expect(check(api), 200)
    run = expect(execute(api, primary_plan["plan_id"]), 200)
    api.post("/api/auth/login", json={"username": "howgo04", "password": "test-4"}).raise_for_status()
    expect(send(api, "GET", "/capabilities"), 403)
    expect(send(api, "GET", ROUTES[1][1]), 403)
    expect(send(api, "GET", f"/runs/{run['run_id']}"), 403)
    expect(check(api), 403)


@pytest.mark.parametrize("spec", [
    {"task_key": "../ads"}, {"task_key": SP}, {"task_key": SP, "start_date": DAYS[0]},
    {**CHECK, "selected_dates": []}, {**CHECK, "selected_dates": None},
    {**CHECK, "selected_dates": [DAYS[0], DAYS[0]]}, {**CHECK, "selected_dates": DAYS[::-1]},
    {**CHECK, "selected_dates": ["2026-10-01", DAYS[-1]]},
    {**CHECK, "selected_dates": [DAYS[0], "2026-11-2", DAYS[1]]},
    {**CHECK, "selected_dates": ["2026-02-30"]}, {**CHECK, "selected_dates": [1]},
    {**CHECK, "start_date": None}, {**CHECK, "start_date": DAYS[0], "end_date": DAYS[-1]},
    {**CHECK, "end_date": DAYS[-1]}, {**CHECK, "task_key": INFL},
    {"task_key": INFL, "selected_dates": []}, {**CHECK, "task_key": PROMO},
    {"task_key": SP, "start_date": DAYS[0], "end_date": "2026-11-04"},
])
def test_invalid_selection_never_probes(rig, api, spec):
    expect(check(api, spec), 422)
    assert not rig.bridge.probes and not rig.bridge.previews


@pytest.mark.parametrize("key,last,count", [
    (SP, "2026-11-02", 2), ("ads-sp-uk", "2026-11-03", 3), (PROMO, "2026-11-04", 1),
])
def test_calendar_bounds_and_full_month(rig, api, key, last, count):
    result = expect(send(api, "GET", f"/calendar?task_key={key}&month=2026-11"), 200)
    assert len(result["days"]) == 30
    assert [d["date"] for d in result["days"]] == [f"2026-11-{i:02d}" for i in range(1, 31)]
    eligible = [d["date"] for d in result["days"] if d["state"] != "not_available"]
    assert len(eligible) == count and eligible[-1] == last
    assert rig.bridge.previews == [(key, tuple(eligible))]


def test_beijing_rollover_and_dateless_influencer(rig, api):
    rig.now = datetime(2026, 11, 4, 16, tzinfo=timezone.utc)
    expect(check(api, {"task_key": PROMO, "start_date": "2026-11-04", "end_date": "2026-11-04"}), 422)
    expect(check(api, {"task_key": PROMO, "selected_dates": ["2026-11-05"]}), 200)
    assert expect(send(api, "GET", f"/calendar?task_key={PROMO}&month=2026-10"), 200)["days"][0]["state"] == "not_available"
    expect(send(api, "GET", f"/calendar?task_key={INFL}&month=2026-11"), 422)
    plan = expect(check(api, {"task_key": INFL}), 200)
    assert plan["days"] == [] and ID not in str(plan)
    assert rig.bridge.previews == [(PROMO, ("2026-11-05",)), (INFL, ())]


@pytest.mark.parametrize("state", ["unknown", "blocked", "not_available"])
def test_mixed_days_require_new_narrowed_check(rig, api, state):
    rig.now += timedelta(days=1)
    def block(reply):
        if len(reply["days"]) > 1:
            reply["days"][0]["state"] = state
    rig.bridge.change = block
    expect(check(api, {"task_key": SP, "start_date": DAYS[0], "end_date": DAYS[-1]}), 409)
    plan = expect(check(api, {"task_key": SP, "selected_dates": [DAYS[-1]]}), 200)
    assert [item["date"] for item in plan["days"]] == DAYS[-1:]
    assert not rig.launches


def test_no_environment_and_bad_preview_do_not_leak(rig, api):
    rig.bridge.available = False
    caps = expect(send(api, "GET", "/capabilities"), 200)
    assert not any(task["available"] for task in caps["tasks"])
    summary = expect(send(api, "GET", ROUTES[1][1]), 200)
    assert summary["days"][0]["state"] == "unknown" and summary["error_codes"]
    expect(check(api, {"task_key": SP, "selected_dates": DAYS[:1]}), 503)
    assert not rig.bridge.previews
    rig.bridge.available = True
    rig.bridge.change = lambda r: r.update(error_codes=["<script>private</script>"])
    response = check(api, {"task_key": SP, "selected_dates": DAYS[:1]})
    expect(response, 503)
    assert "private" not in response.text and "<script>" not in response.text


def test_expiry_and_changed_scope(rig, api):
    rig.now += timedelta(days=1)
    stale = expect(check(api), 200)
    rig.now += timedelta(minutes=15)
    expect(execute(api, stale["plan_id"]), 409)
    def changed(reply):
        reply["days"].pop()
        reply["steps"][0]["dates"].pop()
        reply["disclosure"][0]["dates"].pop()
    rig.bridge.change = changed
    expect(check(api), 409)
    assert not rig.launches


@pytest.mark.parametrize("base,origin,extra", [
    ("http://127.0.0.1:5000", "http://127.0.0.1:5000", {}),
    ("http://192.168.1.12:5000", "http://192.168.1.12:5000", {}),
    ("https://portal.example", "https://PORTAL.example:443", {"X-Forwarded-Prefix": "/amazon"}),
])
def test_ingress_preserved_host_and_effective_scheme(rig, api, base, origin, extra):
    # The gateway strips /amazon before forwarding. Explicit cookie simulates an
    # authenticated direct HTTP installation despite conftest's Secure test cookie.
    headers = {**HEAD, **extra, "Origin": origin,
               "Cookie": "amazon_portal_session=" + api.cookies["amazon_portal_session"]}
    expect(api.post(base + BASE + "/check", headers=headers, json=CHECK), 200)


def test_startup_only_quarantines_once(rig, api):
    from backfill.routes import BackfillService

    plan = expect(check(api), 200)
    run = expect(execute(api, plan["plan_id"]), 200)
    calls = []
    def store_factory(path, *, clock):
        calls.append(path)
        return rig.store
    restarted = BackfillService(store_factory=store_factory, store_path=rig.store.path,
                                runtime_factory=lambda _: pytest.fail("startup built a runtime"))
    assert not calls
    restarted.startup()
    restarted.startup()
    assert calls == [rig.store.path]
    active = rig.store.active_run()
    assert active["run_id"] == run["run_id"] and active["status"] == "needs_review"
    assert active["recovery_required"] and active["cancel_requested"]
    assert rig.launches == [run["run_id"]]


def test_failed_startup_denies_all_work_without_retry(rig, api, monkeypatch):
    import portal
    from backfill.routes import BackfillService
    calls = []
    def unavailable(path, **kwargs):
        calls.append(path)
        raise RuntimeError("<script>private SQL fault</script>")
    broken = BackfillService(store_factory=unavailable, store_path=rig.store.path,
                             runtime_factory=lambda _: pytest.fail("startup failure bypassed"))
    monkeypatch.setattr(portal.app.state, "backfill_service", broken)
    broken.startup()
    broken.startup()
    for method, path, body in ROUTES:
        assert expect(send(api, method, path, body), 503) == {"detail": "BACKFILL_UNAVAILABLE"}
    assert calls == [rig.store.path]


def test_uncertain_launch_cannot_be_retried(rig, api):
    plan = expect(check(api), 200)
    def uncertain(rid):
        rig.launches.append(rid)
        raise RuntimeError("<script>private process error</script>")
    rig.runtime.start_once = uncertain
    response = execute(api, plan["plan_id"])
    expect(response, 503)
    assert "private" not in response.text
    run = expect(execute(api, plan["plan_id"]), 200)
    assert run["status"] == "needs_review" and run["recovery_required"]
    assert rig.launches == [run["run_id"]]


@pytest.mark.parametrize("noop", [False, True])
def test_midnight_rejects_first_promotion_without_consuming_slot(rig, api, noop):
    rig.now = datetime(2026, 11, 4, 15, 59, tzinfo=timezone.utc)
    if noop:
        def complete(reply):
            reply["days"][0]["state"] = "complete"
            reply["steps"].clear()
        rig.bridge.change = complete
    plan = expect(check(api, {"task_key": PROMO, "start_date": "2026-11-04",
                              "end_date": "2026-11-04"}), 200)
    rig.now += timedelta(minutes=1)
    assert expect(execute(api, plan["plan_id"]), 409) == {"detail": "SCOPE_CHANGED"}
    assert not rig.launches
    assert rig.store.active_run() is None
    rig.bridge.change = lambda reply: None
    fresh = expect(check(api, {"task_key": PROMO, "selected_dates": ["2026-11-05"]}), 200)
    run = expect(execute(api, fresh["plan_id"]), 200)
    assert rig.launches == [run["run_id"]]


def test_replay_returns_saved_async_scope_changed_run(rig, api):
    plan = expect(check(api), 200)
    run = expect(execute(api, plan["plan_id"]), 200)
    rid = run["run_id"]
    assert rig.store.transition_run(rid, expected_statuses=("queued",), status="needs_review",
                                    updates={"error_codes": ["SCOPE_CHANGED"]})
    rig.now += timedelta(hours=1)
    saved = rig.store.get_run(rid)
    assert expect(execute(api, plan["plan_id"]), 200) == saved
    assert rig.launches == [rid]


def test_replay_of_accepted_queued_promotion_does_not_resubmit(rig, api):
    rig.now = datetime(2026, 11, 4, 15, 59, tzinfo=timezone.utc)
    plan = expect(check(api, {"task_key": PROMO, "selected_dates": ["2026-11-04"]}), 200)
    run = expect(execute(api, plan["plan_id"]), 200)
    rig.runtime.start_once = lambda _: pytest.fail("replay resubmitted an accepted run")
    rig.now += timedelta(minutes=1)
    assert expect(execute(api, plan["plan_id"]), 200) == run


@pytest.fixture
def conflicting_history(rig):
    def conflict(reply):
        for day in reply["days"]:
            history = "missing" if day["date"] == "2026-11-01" else "complete"
            day.update(state="complete", evidence=[{"key": "history", "state": history}])
        reply["steps"].clear()
    rig.bridge.change = conflict


def test_conflicting_history_calendar_not_green(rig, api, conflicting_history):
    days = expect(send(api, "GET", ROUTES[1][1]), 200)["days"]
    assert days[0]["state"] in {"unknown", "blocked"}
    assert days[1]["state"] == "complete"


def test_conflicting_history_check_issues_no_plan(rig, api, conflicting_history):
    assert expect(check(api, {"task_key": SP, "selected_dates": ["2026-11-01"]}), 409) == {"detail": "SCOPE_BLOCKED"}


def test_conflicting_history_saved_plan_cannot_confirm(rig, api, conflicting_history):
    preview = rig.bridge.preview(rig.runtime.catalog(SP), ("2026-11-01",), now_utc=rig.now)
    legacy = rig.store.create_plan("test-user", SP, preview)
    assert expect(execute(api, legacy["plan_id"]), 409) == {"detail": "SCOPE_BLOCKED"}
    assert rig.store.active_run() is None and not rig.launches
    good = expect(check(api, {"task_key": SP, "selected_dates": ["2026-11-02"]}), 200)
    assert expect(execute(api, good["plan_id"]), 200)["status"] == "succeeded"


def test_empty_plan_noop_and_structured_events(rig, api):
    from backfill.store import StoreError

    def complete(reply):
        for day in reply["days"]:
            day["state"] = "complete"
        reply["steps"].clear()
    rig.bridge.change = complete
    run = expect(execute(api, expect(check(api), 200)["plan_id"]), 200)
    assert run["status"] == "succeeded" and not rig.launches
    rid = run["run_id"]
    with pytest.raises(StoreError):
        rig.store.append_event(rid, code="<script>private</script>")
    rig.store.append_event(rid, code="SAFE_TEST", counts={"matching": 0})
    result = expect(send(api, "GET", f"/runs/{rid}"), 200)
    assert result["events"] == [{"code": "SAFE_TEST", "counts": {"matching": 0},
                                 "created_at_utc": run["created_at_utc"]}]


def test_bridge_exception_never_exposes_text(rig, api):
    def broken(*args, **kwargs):
        raise RuntimeError("raw stderr <script>private</script>")
    rig.bridge.preview = broken
    calendar = expect(send(api, "GET", ROUTES[1][1]), 200)
    assert calendar["days"][0]["state"] == "unknown"
    assert calendar["error_codes"] and "private" not in str(calendar)
    assert "private" not in str(expect(check(api), 503))


@pytest.mark.parametrize("change", [
    lambda r: r.update(error_codes=["DB_UNCERTAIN"]),
    lambda r: r["steps"].clear(),
    lambda r: r["disclosure"].clear(),
    lambda r: r["steps"][0].update(state="needs_review"),
    lambda r: r["days"][0].update(evidence=[{"key": "history", "state": "unknown"}]),
])
def test_conflicting_evidence_no_plan(rig, api, change):
    rig.bridge.change = change
    assert expect(check(api), 409) == {"detail": "SCOPE_BLOCKED"}
    assert not rig.launches


def test_month_cache_never_authorizes_check(rig, api):
    first = expect(send(api, "GET", ROUTES[1][1]), 200)
    rig.bridge.change = lambda r: r["days"][0].update(state="blocked")
    assert expect(send(api, "GET", ROUTES[1][1]), 200) == first
    expect(check(api, {"task_key": SP, "selected_dates": ["2026-11-01"]}), 409)
    assert len(rig.bridge.previews) == 2


def test_unknown_keys_and_invalid_month_never_probe(rig, api):
    for query in ("task_key=../command&month=2026-11", "task_key=ads-sp-us&month=2026-2",
                  "task_key=ads-sp-us&month=2026-13"):
        expect(send(api, "GET", "/calendar?" + query), 422)
    assert not rig.bridge.probes


@pytest.mark.parametrize("method,path,content", [
    ("POST", "/check", b'{"task_key":"ads-sp-us","task_key":"sp-api-promotions"}'),
    ("POST", "/check", b"[]"), ("POST", "/check", b"{"),
    ("POST", f"/runs/{ID}/cancel", b"null"), ("POST", "/execute", b"x" * 8193),
    ("GET", "/capabilities", b"{}"),
])
def test_ambiguous_or_unexpected_body(authenticated_client, method, path, content):
    response = authenticated_client.request(method, BASE + path, content=content,
                                            headers={**HEAD, "Content-Type": "application/json"})
    expect(response, 422)


def test_confirmed_legacy_blocked_plan_never_starts(rig, api):
    preview = rig.bridge.preview(rig.runtime.catalog(SP), tuple(DAYS), now_utc=rig.now)
    preview["days"][0]["state"] = "unknown"
    plan = rig.store.create_plan("test-user", SP, preview)
    expect(execute(api, plan["plan_id"]), 409)
    assert not rig.launches


def test_explicit_signed_tiktok_only_scope(client):
    import base64
    import json
    from itsdangerous import TimestampSigner
    import portal

    session = {"user_id": portal.LOGIN_USER_ID, "authenticated": True, "scope": "tiktok_only"}
    cookie = TimestampSigner(portal.SESSION_SECRET).sign(base64.b64encode(json.dumps(session).encode()))
    expect(send(client, "GET", "/capabilities", headers={
        "Cookie": "amazon_portal_session=" + cookie.decode(), "X-Portal-Scope": "full",
    }), 403)


@pytest.mark.parametrize("uncertain", [False, True])
def test_only_saved_status_reconciles_once_without_blocking_polls(rig, api, monkeypatch, uncertain):
    import portal
    from backfill.routes import BackfillService
    from backfill.runtime import BackfillRuntime

    plan = expect(check(api), 200)
    run = expect(execute(api, plan["plan_id"]), 200)
    rid = run["run_id"]
    expect(send(api, "GET", f"/runs/{rid}"), 200)
    rig.store.transition_run(rid, expected_statuses=("queued",), status="running", updates={
        "worker_pid": 42, "worker_created_at_utc": run["created_at_utc"]})
    entered, release, finished = Event(), Event(), Event()
    verifies, builds = [], []
    def verify(task, step, *, run_id, private_scope):
        verifies.append((run_id, step["dates"]))
        entered.set()
        if not release.wait(3):
            raise RuntimeError("test guard timed out")
        if uncertain:
            raise RuntimeError("private business diagnostic")
        return {"protocol": 1, "task_key": SP, "days": plan["days"],
                "scope_digest": plan["scope_digest"], "checked_at_utc": plan["checked_at_utc"],
                "steps": [{"operation": "reports", "dates": step["dates"], "state": "succeeded"}],
                "disclosure": [], "private_scope": {}, "error_codes": []}

    class ObservedRuntime(BackfillRuntime):
        def reconcile(self):
            try:
                super().reconcile()
            finally:
                finished.set()

    task = rig.runtime.catalog(SP)
    snapshot = {"available": True, "supported": True, "groups": [{"tasks": [{
        "id": task.task_id, "state": "Ready", "running": False, "info_available": True,
    }]}]}
    def factory(directory):
        builds.append(directory)
        return ObservedRuntime(store=rig.store, catalog=rig.runtime.catalog,
                               bridge=SimpleNamespace(check_protocol=lambda _: True, verify=verify),
                               process_inspector=SimpleNamespace(inspect=lambda _: None, sync_busy=lambda _: False),
                               scheduler=SimpleNamespace(snapshot=lambda: snapshot),
                               launch_worker=lambda *a, **kw: pytest.fail("reconciliation launched a worker"))
    restarted = BackfillService(runtime_factory=factory, store_path=rig.store.path, clock=lambda: rig.now)
    monkeypatch.setattr(portal.app.state, "backfill_service", restarted)
    restarted.startup()
    assert not builds and not verifies
    for _ in range(3):
        active = expect(send(api, "GET", "/capabilities"), 200)["active_run"]
        assert active["run_id"] == rid and active["status"] == "needs_review"
        expect(send(api, "GET", f"/runs/{ID}"), 404)
    assert not verifies
    api.post("/api/auth/login", json={"username": "howgo04", "password": "test-4"}).raise_for_status()
    expect(send(api, "GET", f"/runs/{rid}"), 403)
    assert not verifies
    api.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).raise_for_status()
    try:
        expect(send(api, "GET", f"/runs/{rid}"), 200)
        assert entered.wait(1)
        for _ in range(6):
            assert expect(send(api, "GET", f"/runs/{rid}"), 200)["status"] == "needs_review"
    finally:
        release.set()
    assert finished.wait(2)
    for _ in range(3):
        final = expect(send(api, "GET", f"/runs/{rid}"), 200)
        assert final["status"] == ("needs_review" if uncertain else "succeeded")
        assert "private business diagnostic" not in str(final)
    assert verifies == [(rid, DAYS)] and rig.launches == [rid]
    assert (rig.store.active_run() is not None) == uncertain


def test_delayed_recovery_never_quarantines_replacement_run(rig, api, monkeypatch):
    import portal
    from backfill.routes import BackfillService
    from backfill.runtime import BackfillRuntime

    first, second = [expect(check(api), 200)["plan_id"] for _ in range(2)]
    rid = expect(execute(api, first), 200)["run_id"]
    entered, release, done = Event(), Event(), Event()
    class Delayed(BackfillRuntime):
        def reconcile(self):
            entered.set()
            try:
                if release.wait(3):
                    super().reconcile()
            finally:
                done.set()

    def factory(_):
        return Delayed(store=rig.store, catalog=rig.runtime.catalog, bridge=rig.bridge,
                       scheduler=None, process_inspector=None)
    service = BackfillService(runtime_factory=factory, store_path=rig.store.path)
    service.startup()
    monkeypatch.setattr(portal.app.state, "backfill_service", service)
    try:
        expect(send(api, "GET", f"/runs/{rid}"), 200)
        assert entered.wait(1)
        rig.store.transition_run(rid, expected_statuses=("needs_review",), status="cancelled")
        new = rig.store.confirm(second, owner="test-user", text="Confirm")
    finally:
        release.set()
    assert done.wait(2)
    assert rig.store.active_run() == new
    assert expect(send(api, "GET", f"/runs/{new['run_id']}"), 200) == new


def test_recovery_claim_outlives_public_event_window(rig, api, monkeypatch):
    import portal
    from backfill.routes import BackfillService

    rid = expect(execute(api, expect(check(api), 200)["plan_id"]), 200)["run_id"]
    entered, release, done = Event(), Event(), Event()
    class UncertainRuntime:
        def reconcile(self):
            entered.set()
            release.wait(3)
            done.set()
    def restart():
        return BackfillService(runtime_factory=lambda _: UncertainRuntime(), store_path=rig.store.path)
    service = restart()
    service.startup()
    # A second instance has observed startup before the first one claims recovery.
    another = BackfillService(store_path=rig.store.path,
                              runtime_factory=lambda _: pytest.fail("retried uncertain recovery"))
    another.startup()
    monkeypatch.setattr(portal.app.state, "backfill_service", service)
    try:
        expect(send(api, "GET", f"/runs/{rid}"), 200)
        assert entered.wait(1)
        for _ in range(101):
            rig.store.append_event(rid, code="WORKER_HEARTBEAT")
        monkeypatch.setattr(portal.app.state, "backfill_service", another)
        before = rig.store.get_run(rid)
        expect(send(api, "GET", f"/runs/{rid}"), 200)
        assert rig.store.get_run(rid) == before
    finally:
        release.set()
        assert done.wait(2)


def test_whole_preview_error_does_not_paint_complete_days(rig, api):
    def unreliable(reply):
        reply["error_codes"] = ["EVIDENCE_UNAVAILABLE"]
        for day in reply["days"]:
            day["state"] = "complete"
    rig.bridge.change = unreliable
    month = expect(send(api, "GET", ROUTES[1][1]), 200)
    assert month["days"][0]["state"] == "unknown" and month["error_codes"]
    expect(check(api), 409)


def test_service_http_exception_never_reflects_details(rig, api, monkeypatch):
    from fastapi import HTTPException
    def failed(*args):
        raise HTTPException(500, {"password": "private"})
    monkeypatch.setattr(rig.service, "get_run", failed)
    assert expect(send(api, "GET", f"/runs/{ID}"), 503) == {"detail": "BACKFILL_UNAVAILABLE"}
