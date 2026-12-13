from pathlib import Path

import portal
from service_control import PROJECT_CONFIG
from test_amazon_nginx_config import location_block


ROOT = Path(__file__).resolve().parents[1]


def test_project_registration(client, authenticated_client, monkeypatch):
    assert PROJECT_CONFIG["sorftime"] == {"project": "sorftime_api", "command": ["app.py"]}
    assert portal.SERVICES["sorftime"] == {"name": "Sorftime API", "port": 5005}
    monkeypatch.setattr(portal, "is_port_open", lambda port: port == 5005)
    assert authenticated_client.get("/api/status").json()["services"]["sorftime"]["online"]
    calls = []
    monkeypatch.setattr(portal.controller, "submit", lambda *args: calls.append(args))
    for action in ("start", "stop"):
        assert client.post(f"/api/services/sorftime/{action}", headers={"X-Portal-Control": "1"}).status_code == 202
    assert calls == [("sorftime", "start"), ("sorftime", "stop")]


def test_gateway_mapping():
    config = (ROOT / "amazon.conf").read_text(encoding="utf-8")
    assert "location = /amazon/sorftime { return 308 /amazon/3rd/sorftime/$is_args$args; }" in config
    for suffix in ("", "api/"):
        block = location_block(config, f"location ^~ /amazon/3rd/sorftime/view/{suffix} {{")
        assert "auth_request /_amazon_session;" in block
        assert f"proxy_pass http://127.0.0.1:5005/reference/{suffix};" in block
        assert ("error_page 401" in block) == (not suffix)
    assert "rewrite ^/amazon/sorftime/(.*)$ /amazon/3rd/sorftime/view/$1 last;" in config


def test_standalone_sorftime_is_not_an_anonymous_live_proxy():
    config = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    for suffix in ("", "api/"):
        block = location_block(config, f"location /3rd/sorftime/view/{suffix} {{")
        assert "auth_request /_portal_session;" in block
        assert f"proxy_pass http://127.0.0.1:5005/reference/{suffix};" in block
