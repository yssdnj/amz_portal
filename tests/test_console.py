import json
import os
from pathlib import Path
import socket
import time

import pytest

import portal
from registry import REGISTRY, load_registry, project_config, web_services
import service_control


LEGACY_SERVICES = {
    "products": {"name": "产品列表", "port": 5003},
    "ads": {"name": "广告漏斗分析", "port": 5001},
    "toolkit": {"name": "运营工具箱", "port": 5002},
    "xiyou": {"name": "西柚关键词", "port": 5004},
    "amazon_official_sp": {"name": "亚马逊官方SP API", "port": 5007},
    "amazon_official_ads": {"name": "亚马逊官方广告API", "port": 5008},
    "tiktok": {"name": "TikTok Shop OpenAPI", "port": 5009},
    "sorftime": {"name": "Sorftime API", "port": 5005},
    "selection": {"name": "选品开发", "port": 5006},
}

LEGACY_PROJECT_CONFIG = {
    "products": {"project": "product_catalog", "command": ["start.py"]},
    "ads": {
        "project": "ads_dashboard",
        "cwd": "ads_funnel",
        "command": ["-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "5001"],
    },
    "toolkit": {"project": "amazon_toolkit", "command": ["app.py"]},
    "xiyou": {"project": "xiyou_api", "command": ["start.py"]},
    "amazon_official_sp": {"project": "amazon_sp_api", "command": ["start.py"]},
    "amazon_official_ads": {
        "project": "amazon_ads_api",
        "command": ["-m", "flask", "--app", "app", "run", "--host", "127.0.0.1", "--port", "5008"],
    },
    "tiktok": {"project": "tiktok-dev-api", "command": ["app.py"]},
    "sorftime": {"project": "sorftime_api", "command": ["app.py"]},
    "selection": {
        "project": "selection_platform",
        "command": ["start.py"],
        "python_version": "3.12",
        "port_env": "SELECTION_PORT",
    },
}


def test_registry_matches_legacy_services_and_project_config():
    assert web_services(REGISTRY) == LEGACY_SERVICES
    assert list(web_services(REGISTRY).keys()) == list(LEGACY_SERVICES.keys())
    assert portal.SERVICES == LEGACY_SERVICES
    assert project_config(REGISTRY) == LEGACY_PROJECT_CONFIG
    assert service_control.PROJECT_CONFIG == LEGACY_PROJECT_CONFIG


def _write_registry(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "projects.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_load_registry_rejects_invalid_configs(tmp_path):
    base = {
        "layers": [{"id": "data", "no": "01", "name": "数据层"}],
        "platforms": [{"id": "amazon", "name": "Amazon"}],
        "projects": [
            {
                "id": "a",
                "name": "A",
                "platform": "amazon",
                "layer": "data",
                "type": "web",
                "port": 5001,
                "project": "proj_a",
                "command": ["start.py"],
            }
        ],
    }

    dup_id = json.loads(json.dumps(base))
    dup_id["projects"].append({**base["projects"][0], "port": 5002})
    with pytest.raises(RuntimeError, match="duplicate project id"):
        load_registry(_write_registry(tmp_path, dup_id))

    dup_port = json.loads(json.dumps(base))
    dup_port["projects"].append({**base["projects"][0], "id": "b"})
    with pytest.raises(RuntimeError, match="duplicate port"):
        load_registry(_write_registry(tmp_path, dup_port))

    bad_platform = json.loads(json.dumps(base))
    bad_platform["projects"][0]["platform"] = "unknown"
    with pytest.raises(RuntimeError, match="unknown platform"):
        load_registry(_write_registry(tmp_path, bad_platform))

    missing_port = json.loads(json.dumps(base))
    del missing_port["projects"][0]["port"]
    with pytest.raises(RuntimeError, match="valid integer port"):
        load_registry(_write_registry(tmp_path, missing_port))

    missing_mcp = json.loads(json.dumps(base))
    missing_mcp["projects"].append({
        "id": "sif",
        "name": "SIF",
        "platform": "amazon",
        "layer": "data",
        "type": "mcp",
    })
    with pytest.raises(RuntimeError, match="missing mcp_server"):
        load_registry(_write_registry(tmp_path, missing_mcp))


def test_console_routes_auth_and_static(client, monkeypatch):
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")

    res_no_slash = client.get("/console", headers={"X-Forwarded-Prefix": "/amazon"}, follow_redirects=False)
    assert res_no_slash.status_code == 308
    assert res_no_slash.headers["location"] == "/amazon/console/"

    res_unauth = client.get("/console/", headers={"X-Forwarded-Prefix": "/amazon"}, follow_redirects=False)
    assert res_unauth.status_code == 302
    assert "/amazon/login?next=/amazon/console/" in res_unauth.headers["location"]

    assert client.get("/console/static/console.css").status_code == 200
    assert client.get("/console/static/console.js").status_code == 200

    # Limited account is redirected to /
    assert client.post("/api/auth/login", json={"username": "howgo05", "password": "test-limited"}).status_code == 200
    res_limited = client.get("/console/", follow_redirects=False)
    assert res_limited.status_code == 302
    assert res_limited.headers["location"] == "/"
    assert 'href="console/"' not in client.get("/").text

    # Admin login
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    res_ok = client.get("/console/")
    assert res_ok.status_code == 200
    assert "static/console.js" in res_ok.text
    assert "test-user" in res_ok.text
    assert 'href="console/"' in client.get("/").text


def test_console_overview_data_and_permissions(client, monkeypatch, tmp_path):
    assert client.get("/api/console/overview").status_code == 401

    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-regular"})
    assert client.post("/api/auth/login", json={"username": "howgo05", "password": "test-limited"}).status_code == 200
    assert client.get("/api/console/overview").status_code == 403

    lx_dir = tmp_path / "lingxing_api"
    out_dir = lx_dir / "outputs" / "sub"
    out_dir.mkdir(parents=True)
    old_file = lx_dir / "outputs" / "old.xlsx"
    new_file = out_dir / "new.xlsx"
    hidden_file = lx_dir / "outputs" / ".secret.txt"
    old_file.write_bytes(b"123")
    new_file.write_bytes(b"123456")
    hidden_file.write_text("do-not-leak", encoding="utf-8")
    now = time.time()
    os.utime(old_file, (now - 100, now - 100))
    os.utime(new_file, (now, now))
    monkeypatch.setenv("PORTAL_LINGXING_DIR", str(lx_dir))

    class DummySocket:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    def fake_connect(address, timeout=0.2):
        if address[1] == 5001:
            return DummySocket()
        raise OSError("refused")

    monkeypatch.setattr(socket, "create_connection", fake_connect)
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: {
        "supported": True, "available": True, "summary": {"total": 1, "failed": 0}, "groups": [],
    })

    # Admin sees schedules and all audit logs
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    res = client.get("/api/console/overview")
    assert res.status_code == 200
    body = res.json()
    assert [l["id"] for l in body["layers"]] == ["store_data", "public_data", "apps", "harness_agent"]
    assert {p["id"] for p in body["platforms"] if p.get("planned")} == {"shopify", "instagram"}
    assert len(body["projects"]) == 12
    assert body["summary"]["mcp_total"] == 2
    assert body["schedules"] is not None

    by_id = {p["id"]: p for p in body["projects"]}
    assert by_id["ads"]["online"] is True
    assert by_id["ads"]["data_sources"] == ["Amazon Ads API"]
    assert by_id["toolkit"]["online"] is False
    assert by_id["sorftime"]["platform"] == "multi"
    assert by_id["sorftime"]["mcp_servers"] == [
        "sorftime_amazon",
        "sorftime_tiktok",
        "sorftime_1688",
        "sorftime_social",
    ]
    assert by_id["lingxing"]["type"] == "client"
    assert by_id["lingxing"]["dir_exists"] is True
    assert [o["name"] for o in by_id["lingxing"]["outputs"]] == ["sub/new.xlsx", "old.xlsx"]
    assert by_id["sif"]["type"] == "mcp"
    assert by_id["sif"]["mcp_server"] == "sif-mcp"
    assert "MCP" in by_id["sif"]["usage_hint"]

    # Non-admin sees schedules=None and only own audit records
    portal.app.state.audit_log.record("test-user", "ads", "start", "submitted")
    portal.app.state.audit_log.record("howgo04", "toolkit", "start", "submitted")
    assert client.post("/api/auth/login", json={"username": "howgo04", "password": "test-regular"}).status_code == 200
    res_op = client.get("/api/console/overview").json()
    assert res_op["schedules"] is None
    assert [a["username"] for a in res_op["audit"]] == ["howgo04"]


def test_service_control_records_audit(authenticated_client, monkeypatch):
    monkeypatch.setattr(portal.controller, "submit", lambda key, action: None)
    ok = authenticated_client.post("/api/services/ads/start", headers={"X-Portal-Control": "1"})
    assert ok.status_code == 202

    def fail_submit(key, action):
        raise RuntimeError("项目正在执行操作")

    monkeypatch.setattr(portal.controller, "submit", fail_submit)
    err = authenticated_client.post("/api/services/ads/stop", headers={"X-Portal-Control": "1"})
    assert err.status_code == 409

    recent = portal.app.state.audit_log.recent(10)
    assert len(recent) == 2
    assert recent[0]["action"] == "stop"
    assert recent[0]["result"] == "rejected"
    assert "正在执行" in recent[0]["detail"]
    assert recent[1]["action"] == "start"
    assert recent[1]["result"] == "submitted"
