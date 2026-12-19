"""Run the actual session middleware but replace every provider and persistence path."""
import json

import pytest

import portal
from test_scheduler import inventory
from test_scheduler_api import headers
from test_scheduler_repairs import ADS, env


BASE = "/api/scheduler"
RUNS = BASE + "/repairs"
PREVIEW, CONFIRM, CANCEL = [RUNS + "/" + k for k in ("preview", "confirm", "cancel")]


@pytest.fixture
def app_env(inventory, env, tmp_path, monkeypatch):
    monkeypatch.setattr(portal.app.state, "scheduler_repairs", env.api, raising=False)
    monkeypatch.setattr(portal.app.state, "scheduler_codex_home", tmp_path, raising=False)
    return env


def test_admin_only_workspace(client, app_env, monkeypatch):
    for status in [401, 403]:
        assert client.get(BASE + "/workspace").status_code == status
        assert client.get(RUNS).status_code == status
        for url in (PREVIEW, CONFIRM, CANCEL):
            assert client.post(url, json=ADS).status_code == status
        if status == 401:
            monkeypatch.setattr(portal, "EXTRA_USERS", {"reader": "secondary-test"})
            assert client.post("/api/auth/login", json=dict(username="reader", password="secondary-test")).status_code == 200
    assert not app_env.queue


def test_capabilities_from_windows_registry(authenticated_client, app_env):
    client = authenticated_client
    assert client.get(BASE + "/overview").json()["workspace_version"] == 1
    r = client.get(BASE + "/workspace")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    tasks = {v["key"]: v for v in r.json()["tasks"]}
    assert tasks["ads-sp-us"]["repair"]["country"] == "US"
    assert [c["id"] for c in tasks["ads-sp-us"]["repair"]["contents"]] == ["reports", "history"]
    assert tasks["ads-sp-morning"]["repair"] is None
    assert "分站" in tasks["ads-sp-morning"]["repair_note"]
    assert not tasks["ads-sb-uk"]["repair"] and "暂停" in tasks["ads-sb-uk"]["repair_note"]
    assert all(not t["repair"] for t in tasks.values() if t["kind"] == "on_demand")
    for t in tasks.values():
        assert {"content", "logs", "retry_note", "data_note"} <= set(t)


def test_require_origin_and_exact_body(authenticated_client, app_env):
    c = authenticated_client
    ok = headers(c)
    for h in ({}, dict(ok, origin="null"), dict(ok, origin="https://other.test"),
              {**ok, "x-scheduler-csrf": "bad"}, {**ok, "sec-fetch-site": "cross-site"}):
        for url in (PREVIEW, CONFIRM, CANCEL):
            assert c.post(url, headers=h, json=ADS).status_code == 403
    for url, payload in [(PREVIEW, dict(ADS, script="private")), (PREVIEW, dict(ADS, country="UK")),
                         (CONFIRM, dict(plan_id="0"*32, confirmation="Confirm", extra="private")),
                         (CANCEL, dict(run_id=[]))]:
        r = c.post(url, json=payload, headers=ok)
        assert r.status_code == 422 and "private" not in r.text
    for raw in (json.dumps(ADS)[:-1] + ', "budget":0}', 'x' * 5000, "[]", "[invalid", None):
        r = c.post(PREVIEW, content=raw, headers={**ok, "content-type": "application/json"})
        assert r.status_code == 422
    assert not app_env.queue


def test_login_preview_confirm_once_and_cancel(authenticated_client, app_env):
    c = authenticated_client
    h = headers(c)
    r = c.post(PREVIEW, headers=h, json=ADS)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "digest" not in r.text and app_env.backend.scope not in r.text
    assert not app_env.queue
    body = dict(plan_id=r.json()["plan_id"], confirmation="Confirm")
    assert c.post(CONFIRM, headers=h, json=dict(body, confirmation="confirm")).status_code == 422
    first = c.post(CONFIRM, headers=h, json=body)
    assert first.status_code == 200 and len(app_env.queue) == 1
    assert c.post(CONFIRM, headers=h, json=body).json()["run_id"] == first.json()["run_id"]
    assert len(app_env.queue) == 1
    current = c.get(RUNS).json()
    assert current["active"] == first.json()["run_id"]
    assert c.post(CANCEL, headers=h, json={"run_id": current["active"]}).json()["cancel_requested"]
    app_env.queue.pop()()
    assert c.get(RUNS).json()["runs"][0]["status"] == "cancelled" and not app_env.backend.executed


def test_no_log_leak_when_child_fails(authenticated_client, app_env, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("SUPPRESSED-PRIVATE-DETAIL")
    monkeypatch.setattr(app_env.api, "invoke", broken)
    r = authenticated_client.post(PREVIEW, headers=headers(authenticated_client), json=ADS)
    assert r.status_code == 503 and "SUPPRESSED" not in r.text and not app_env.queue


def test_only_originating_login_can_cancel_and_other_sessions_can_follow_progress(authenticated_client, app_env):
    c = authenticated_client
    original = headers(c)
    preview = c.post(PREVIEW, headers=original, json=ADS).json()
    r = c.post(CONFIRM, headers=original, json=dict(plan_id=preview["plan_id"], confirmation="Confirm"))
    assert r.json()["can_cancel"] is True
    assert c.get(RUNS).json()["runs"][0]["can_cancel"] is True
    c.cookies.clear()
    c.post("/api/auth/login", json=dict(username="test-user", password="test-password"))
    another = headers(c)
    record = c.get(RUNS).json()["runs"][0]
    assert record["can_cancel"] is False and record["status"] == "queued"
    assert c.post(CANCEL, headers=another, json={"run_id": record["run_id"]}).status_code == 403
    assert not c.get(RUNS).json()["runs"][0]["cancel_requested"]


def test_history_read_does_not_create_ledger(authenticated_client, inventory):
    path = portal.app.state.backfill_service._path
    assert not path.exists()
    reply = authenticated_client.get(RUNS)
    assert reply.json() == {"runs": [], "active": None}
    assert not path.exists()


def test_workspace_attaches_readonly_product_evidence(authenticated_client, app_env, inventory, tmp_path, monkeypatch):
    from scheduler.product_evidence import ProductEvidence
    from scheduler.project_index import ProjectIndex

    (tmp_path / "core").mkdir()
    (tmp_path / "core/scheduler.py").write_text(
        'def start_scheduler():\n    scheduler.add_job(_refresh_job, "interval", hours=1, id="listing_refresh")\n')
    (tmp_path / "start.py").write_text('def lifespan():\n    start_scheduler()\n')
    original = ProductEvidence.attach
    def offline(self, table, root, now):
        assert root == tmp_path
        monkeypatch.setattr(self, "index", ProjectIndex(lambda path: [0, [None] * 3, []]))
        original(self, table, root, now)
    monkeypatch.setattr(ProductEvidence, "attach", offline)
    body = authenticated_client.get(BASE + "/workspace").json()
    product, = [t for t in body["tasks"] if t["key"] == "product-refresh"]
    assert product["data_state"] == "无启用商品" and product["last_result"] == "待核实"
    assert product["repair"] is None and product["logs"] == []
    assert not app_env.queue


def test_manual_events_on_matching_task_do_not_replace_windows_evidence(authenticated_client, app_env, inventory):
    c = authenticated_client
    inventory.stamp = inventory.now = app_env.clock[0]
    def rows():
        return {t["key"]: t for t in c.get(BASE + "/workspace").json()["tasks"]}
    before = rows()[ADS["key"]]
    h = headers(c)
    plan = c.post(PREVIEW, json=ADS, headers=h).json()["plan_id"]
    c.post(CONFIRM, json=dict(plan_id=plan, confirmation="Confirm"), headers=h)
    app_env.queue.pop()()
    after = rows()
    target = after[ADS["key"]]
    assert all(before[k] == target[k] for k in ("last_run", "last_result", "retry_note", "data_state", "data_date"))
    manual, = [event for event in target["logs"] if event["source"] == "手动补拉"]
    assert manual["result"] == "已核验" and "2026-12-13" in manual["note"] and "广告日报" in manual["note"]
    assert app_env.backend.scope not in str(target)
    assert not [event for event in after["ads-sp-uk"]["logs"] if event["source"] == "手动补拉"]


def test_damaged_ledger_does_not_block_business_inventory(inventory, tmp_path, authenticated_client, monkeypatch):
    monkeypatch.setattr(portal.app.state, "scheduler_codex_home", tmp_path, raising=False)
    path = portal.app.state.backfill_service._path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"invalid db")
    reply = authenticated_client.get(BASE + "/workspace")
    assert reply.status_code == 200 and len(reply.json()["tasks"]) >= 6
    assert any(s["name"] == "手动补拉" and not s["available"] for s in reply.json()["sources"])
