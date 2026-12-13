import re
from pathlib import Path

import pytest

import portal


@pytest.fixture
def users(monkeypatch):
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-regular", "viewer": "test-viewer"})
    monkeypatch.setattr(portal, "get_service_statuses", lambda: {})


def login(client, username, password):
    response = client.post("/api/auth/login", json={
        "username": username, "password": password, "next": "/amazon/toolkit/"
    }, headers={"X-Forwarded-Prefix": "/amazon"})
    assert response.status_code == 200
    return response.json()["redirect"]


def test_limited_account_home_and_auth_boundaries(client, users):
    assert client.get("/api/auth/check-projects").status_code == 401
    assert login(client, "howgo05", "test-limited") == "/amazon/"
    html = client.get("/").text
    assert set(re.findall(r'<a [^>]*href="([^"]+)"', html)) == {"tiktok/", "market/", "selection/"}
    assert 'id="schedule-list-disclosure"' not in html and 'id="bf-dialog"' not in html
    assert client.get("/api/auth/check-projects").status_code == 204
    assert client.get("/api/auth/user").status_code == 200
    for path in ("/api/auth/check", "/api/status", "/api/schedules",
                 "/3rd/xiyou/", "/3rd/sorftime/", "/api/backfill/capabilities"):
        assert client.get(path).status_code == 403, path
    for service in ("selection", "tiktok", "ads"):
        assert client.post(f"/api/services/{service}/start", headers={"X-Portal-Control": "1"}).status_code == 403
    assert client.post("/api/auth/logout").is_success
    assert client.get("/api/auth/check-projects").status_code == 401


@pytest.mark.parametrize("username,password,admin,can_toggle", [
    ("test-user", "test-password", True, True), ("howgo04", "test-regular", False, True),
    ("viewer", "test-viewer", False, False),
])
def test_management_role(client, users, monkeypatch, username, password, admin, can_toggle):
    calls = []
    monkeypatch.setattr(portal.controller, "submit", lambda *args: calls.append(args))
    assert login(client, username, password) == "/amazon/toolkit/"
    assert client.get("/api/auth/check").status_code == 204
    controls = client.get("/api/status").json()["controls"]
    assert controls["enabled"] is can_toggle and controls["can_restart"] is admin
    assert ('class="account-role">管理员' in client.get("/").text) is admin
    assert ('id="schedule-list-disclosure"' in client.get("/").text) is admin
    if not admin:
        assert client.get("/api/schedules").status_code == 403
        assert client.get("/api/backfill/capabilities").status_code == 403
    permitted = []
    for action, allowed in (("start", can_toggle), ("stop", can_toggle), ("restart", admin)):
        res = client.post(f"/api/services/ads/{action}", headers={"X-Portal-Control": "1"})
        assert res.status_code == (202 if allowed else 403)
        if allowed:
            permitted.append(("ads", action))
    assert calls == permitted


def test_gateway_limited_allowlist():
    root = Path(__file__).resolve().parents[1]
    for filename, session, prefix in [
        ("amazon.conf", "_amazon_project_session", "/amazon"),
        ("nginx.conf", "_portal_project_session", ""),
    ]:
        conf = (root / filename).read_text(encoding="utf-8")
        allowed = set()
        for path, body in re.findall(r"location\s+(?:=\s+|\^~\s+)?(/\S*)\s*\{([^}]*)\}", conf):
            if f"auth_request /{session};" in body:
                allowed.add(path)
            if "proxy_pass http://127.0.0.1:" in body and any(
                f":{port}/" in body for port in (5001, 5002, 5003, 5004, 5005, 5007, 5008)
            ):
                assert f"auth_request /{session.replace('_project', '')};" in body, path
        names = {"tiktok/", "selection/", "market/", "selection/api/"}
        if prefix:
            names.update({"", "tiktok/api/", "market/api/"})
        assert allowed == {prefix + "/" + name for name in names}
