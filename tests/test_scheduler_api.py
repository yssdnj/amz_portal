"""Real HTTP middleware, fake local controller. Even a valid admin session carries no Windows privilege."""

import json
from datetime import timedelta

import pytest
import test_scheduler
from scheduler_samples import KEY, Sandbox
from test_scheduler_actions import setup

import portal

inventory = test_scheduler.inventory

BASE = "/api/scheduler"
PREVIEW, CONFIRM = BASE + "/actions/preview", BASE + "/actions/confirm"
BODY = dict(key=KEY, action="pause", reason="维护测试")


@pytest.fixture
def service(tmp_path, monkeypatch, inventory):
    env = Sandbox(tmp_path)
    engine, api = setup(env)
    monkeypatch.setattr(portal.app.state, "scheduler_actions", api)
    return env, engine, inventory


def headers(client):
    data = client.get(BASE + "/overview").json()
    return {"origin": "https://testserver", "x-scheduler-csrf": data["control"]["csrf"]}


def test_unauthenticated_and_missing_origin_rejected_before_native_reads(client, monkeypatch):
    for endpoint in (PREVIEW, CONFIRM):
        assert client.post(endpoint, json=BODY).status_code == 401
    assert client.get(BASE + "/actions/" + "0" * 32).status_code == 401
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "regular"})
    assert (
        client.post("/api/auth/login", json=dict(username="howgo04", password="regular")).status_code == 200
    )
    for url in (PREVIEW, CONFIRM):
        assert client.post(url, json=BODY).status_code == 403


def test_same_origin_only_csrf_and_strict_payload(service, authenticated_client):
    c = authenticated_client
    h = headers(c)
    for header in (
        {},
        {"origin": "https://testserver"},
        {**h, "x-scheduler-csrf": "x"},
        {**h, "origin": "http://testserver"},
        {**h, "origin": "https://testserver:8443"},
        {**h, "origin": "https://testserver.evil.test"},
        {**h, "origin": "https://testserver/"},
        {**h, "sec-fetch-site": "cross-site"},
        {**h, "origin": "null"},
    ):
        assert c.post(PREVIEW, json=BODY, headers=header).status_code == 403
    for bad in (
        {"exec": "PRIVATE_TEST"},
        {"key": "ads-unknown"},
        {"action": "dispatch"},
        {"reason": ""},
        {"reason": "https://private.invalid/hidden"},
        {"reason": "a" * 125},
    ):
        r = c.post(PREVIEW, json={**BODY, **bad}, headers=h)
        assert r.status_code in (409, 422) and "PRIVATE_TEST" not in r.text and "hidden" not in r.text
    raw = '{"action":"resume","action":"pause","key":"ads-sb-morning","reason":"test"}'
    assert c.post(PREVIEW, content=raw, headers={**h, "Content-Type": "application/json"}).status_code == 422
    assert c.post(PREVIEW, content="x" * 8193, headers=h).status_code == 422
    assert c.post(PREVIEW, content=json.dumps(BODY), headers=h).status_code == 422


def test_two_step_http_action_replay_and_admin_audit(service, authenticated_client):
    env, engine, inventory = service
    c = authenticated_client
    h = headers(c)
    preview = c.post(PREVIEW, json=BODY, headers=h)
    assert preview.status_code == 200 and preview.headers["cache-control"] == "no-store"
    data = preview.json()
    assert data["allowed"] and len(data["token"]) == 64
    assert not env.writes
    ticket = {k: data[k] for k in ("id", "token", "version")}
    for bad in ({"key": "ads-sp-us"}, {"version": True}, {"id": "../../"}, {"action": "resume"}):
        assert c.post(CONFIRM, json={**ticket, **bad}, headers=h).status_code == 422
    response = c.post(CONFIRM, json=ticket, headers=h)
    assert response.status_code == 200 and response.json()["status"] == "queued"
    assert "token" not in response.text
    engine.tick()
    again = c.post(CONFIRM, json=ticket, headers=h).json()
    assert again["status"] == "succeeded"
    assert c.get(BASE + "/actions/" + data["id"]).json() == again
    summary = c.get(BASE + "/overview?planned=2026-12-13").json()
    assert summary["control"]["history"] == []
    assert again["confirmed_at"] and again["planned"] == "2026-12-14"
    assert again["before_enabled"] is True and again["after_enabled"] is False
    assert again["before_owner"] == again["after_owner"] == "windows"
    assert again["after_version"] == again["version"] + 1
    inventory.now = inventory.stamp = env.now
    summary = c.get(BASE + "/overview?planned=2026-12-14").json()
    assert summary["control"]["history"][0] == again
    assert not any(
        private in json.dumps(summary)
        for private in (data["token"], "fingerprint", "session_hash", "signature")
    )
    assert env.writes == [(KEY, "pause")]
    assert c.get(BASE + "/actions/" + "a" * 32).status_code == 404


def test_control_offline_and_observer_does_not_grant_admin_mutation(service, authenticated_client):
    env, engine, _ = service
    engine, api = setup(env, managed=False)
    c = authenticated_client
    h = headers(c)
    d = c.get(BASE + "/overview").json()
    assert d["control"]["mode"] == "shadow" and not d["control"]["stale"]
    assert len(d["groups"][1]["tasks"][2]["control"]["forecast"]) == 3
    preview = c.post(PREVIEW, json={**BODY, "reason": ""}, headers=h).json()
    assert not preview["allowed"] and not preview["token"]
    assert c.get(BASE + "/overview").json()["control"]["history"] == []
    env.now += timedelta(seconds=181)
    assert c.get(BASE + "/overview").json()["control"]["stale"]
    assert not env.writes


def test_login_rotates_preview_identity(service, authenticated_client):
    c = authenticated_client
    h = headers(c)
    data = c.post(PREVIEW, json=BODY, headers=h).json()
    token = {k: data[k] for k in ("id", "token", "version")}
    c.post("/api/auth/login", json=dict(username="test-user", password="test-password"))
    assert c.post(CONFIRM, json=token, headers=h).status_code == 403
    fresh = headers(c)
    assert h != fresh
    assert c.post(CONFIRM, json=token, headers=fresh).status_code == 409


def test_absent_collector_does_not_claim_a_task_is_frozen(inventory, authenticated_client):
    data = authenticated_client.get(BASE + "/overview").json()
    assert data["control"]["mode"] == "offline"
    entry = data["groups"][0]["tasks"][0]
    assert entry["control"]["owner"] == "unknown" and entry["next_run"]


def test_managed_trigger_only_accepted_with_current_projection(service, inventory, authenticated_client):
    env, engine, _ = service
    from scheduler.store import encode

    inventory.tasks[5]["triggers"][0]["enabled"] = False

    def task():
        return authenticated_client.get(BASE + "/overview").json()["groups"][1]["tasks"][2]

    assert task()["registration"] == "定义异常"
    with env.store.db(write=True) as tx:
        payload = json.loads(tx.execute("SELECT payload FROM worker").fetchone()[0])
        payload[KEY]["owner"] = "portal"
        tx.execute("UPDATE worker SET payload=?", (encode(payload),))
        tx.execute("UPDATE bindings SET owner='portal' WHERE key=?", (KEY,))
    assert task()["registration"] == "正常"
    env.now += timedelta(seconds=181)
    assert task()["registration"] != "正常"


def test_observation_timeline_is_separate_from_live_evidence(service, authenticated_client):
    from dataclasses import replace

    env, engine, _ = service
    key = "ads-sb-us"
    path = BASE + "/cycles/" + key + ".2026-12-13"
    env.now += timedelta(minutes=1)
    engine.tick()
    original = authenticated_client.get(path).json()
    assert original["observation"]["archived_attempts"] == 1
    assert original["attempts"] == [] and original["data"] != "完整"
    assert len(original["observation"]["changes"]) == 1
    assert "中途" in original["observation"]["verdict"]
    for code in (0xC000013A, 0xC000013A, 0):
        env.now += timedelta(minutes=1)
        env.rows[key] = replace(env.rows[key], result=code)
        engine.tick()
    data = authenticated_client.get(path).json()["observation"]
    assert [r["code"] for r in data["changes"]] == ["0x00000000", "0xC000013A", "0x00000000"]
    assert "fingerprint" not in json.dumps(data)
    with env.store.db(write=True) as tx:
        env.store.prune(tx, env.now + timedelta(days=95))
    assert "observation" not in authenticated_client.get(path).json()
