import os
from pathlib import Path

import portal
from service_control import PROJECT_CONFIG
from test_amazon_nginx_config import location_block


ROOT = Path(__file__).resolve().parents[1]


def test_selection_is_an_active_local_and_gateway_card(authenticated_client):
    port = portal.SERVICES["selection"]["port"]
    page = authenticated_client.get("/").text
    assert page.count('data-service="selection"') == 1
    assert 'href="/selection/"' in page
    assert f'data-local-url="http://127.0.0.1:{port}/"' in page
    assert PROJECT_CONFIG["selection"]["project"] == "selection_platform"


def test_selection_start_launches_only_the_web_service(monkeypatch):
    from service_control import ServiceController
    config = {**portal.SERVICES["selection"], **PROJECT_CONFIG["selection"]}
    controller = ServiceController({"selection": config}, ROOT.parent, ROOT / ".portal-runtime")
    calls = []
    monkeypatch.setattr(controller, "online", lambda key: False)
    monkeypatch.setattr(controller, "_unit", lambda key: None)
    monkeypatch.setattr(controller, "_wait_online", lambda *args: None)
    monkeypatch.setattr(controller, "_spawn", lambda k, cmd, cwd: calls.append((cmd, cwd)))
    controller.start("selection")
    cmd, cwd = calls[0]
    assert cwd == controller.project_dir("selection")
    assert cmd[1:] == (["-3.12", "start.py"] if os.name == "nt" else ["start.py"])
    assert Path(cmd[0]).name.lower() in {"py.exe", "python3.12"}


def test_selection_proxies_require_auth_and_preserve_relative_assets():
    port = portal.SERVICES["selection"]["port"]
    for filename, prefix, modifier, auth in (
        ("amazon.conf", "/amazon/selection", "^~ ", "/_amazon_project_session"),
        ("nginx.conf", "/selection", "", "/_portal_project_session"),
    ):
        conf = (ROOT / filename).read_text(encoding="utf-8")
        for suffix in ("", "api/"):
            block = location_block(conf, f"location {modifier}{prefix}/{suffix} {{").split("\n    }")[0]
            assert f"auth_request {auth};" in block
            assert f"proxy_pass http://127.0.0.1:{port}/{suffix};" in block
            assert ("error_page 401" in block) == (not suffix)
