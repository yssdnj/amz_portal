from pathlib import Path

import portal
from service_control import PROJECT_CONFIG
from test_amazon_nginx_config import location_block


ROOT = Path(__file__).resolve().parents[1]


def test_tiktok_card_follows_amazon_ads_and_uses_reference_entry():
    html = portal.HTML
    ads = html.index('data-service="amazon_official_ads"')
    tiktok = html.index('data-service="tiktok"')

    assert ads < tiktok < html.index("<!-- 选品开发 -->")
    assert "TikTok Shop OpenAPI" in html
    assert 'href="/tiktok/"' in html
    assert 'data-local-url="http://127.0.0.1:5009/reference/"' in html


def test_tiktok_registers_existing_project_and_port():
    assert portal.SERVICES["tiktok"] == {"name": "TikTok Shop OpenAPI", "port": 5009}
    assert PROJECT_CONFIG["tiktok"] == {
        "project": "tiktok-dev-api", "command": ["app.py"],
    }
    assert portal.controller.project_dir("tiktok").name == "tiktok-dev-api"


def test_tiktok_status_uses_the_same_live_port_check(monkeypatch):
    monkeypatch.setattr(portal, "is_port_open", lambda port: port == 5009)
    status = portal.get_service_statuses()["tiktok"]
    assert status["online"] is True
    assert status["port"] == 5009


def test_tiktok_control_delegates_without_running_order_pulls(authenticated_client, monkeypatch):
    operations = []
    monkeypatch.setattr(portal.controller, "submit", lambda key, action: operations.append((key, action)))
    for action in ("start", "stop"):
        response = authenticated_client.post(
            f"/api/services/tiktok/{action}", headers={"X-Portal-Control": "1"},
        )
        assert response.status_code == 202
    assert operations == [("tiktok", "start"), ("tiktok", "stop")]


def test_tiktok_gateway_protects_pages_and_preserves_api_401():
    config = (ROOT / "amazon.conf").read_text(encoding="utf-8")
    api = location_block(config, "location ^~ /amazon/tiktok/api/ {")
    page = location_block(config, "location ^~ /amazon/tiktok/ {")
    assert "location = /amazon/tiktok { return 308 /amazon/tiktok/; }" in config
    for block in (api, page):
        assert "auth_request /_amazon_project_session;" in block
        assert "include snippets/proxy-common.conf;" in block
        assert "http://127.0.0.1:5009/reference/" in block
    assert "error_page 401" not in api
    assert "proxy_pass http://127.0.0.1:5009/reference/api/;" in api
    assert "error_page 401 = @amazon_login_required;" in page
    assert "proxy_pass http://127.0.0.1:5009/reference/;" in page
    assert "sub_filter 'href=\"/tiktok/\"' 'href=\"/amazon/tiktok/\"';" in config


def test_tiktok_cloud_proxy_maps_only_the_reference_routes():
    config = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    assert "location = /tiktok {" in config
    assert "return 301 /tiktok/;" in config
    assert "location /tiktok/ {" in config
    assert "proxy_pass http://127.0.0.1:5009/reference/;" in config
    assert "proxy_pass http://127.0.0.1:5009/;" not in config
    assert "tiktok/callback" not in config


def test_tiktok_market_gateway_protects_pages_api_and_reference_navigation():
    config = (ROOT / "amazon.conf").read_text(encoding="utf-8")
    assert "location = /amazon/market { return 308 /amazon/market/; }" in config
    api = location_block(config, "location ^~ /amazon/market/api/ {")
    page = location_block(config, "location ^~ /amazon/market/ {")
    for block in (api, page):
        assert "auth_request /_amazon_project_session;" in block
        assert "include snippets/proxy-common.conf;" in block
        assert "proxy_set_header X-Forwarded-Prefix /amazon/market;" in block
    assert "proxy_pass http://127.0.0.1:5009/market/api/;" in api
    assert "error_page 401" not in api
    assert "proxy_pass http://127.0.0.1:5009/market/;" in page
    assert "error_page 401 = @amazon_login_required;" in page
    assert 'sub_filter \'href="../reference/"\' \'href="/amazon/tiktok/"\';' in page
    assert config.index("location ^~ /amazon/market/ {") < config.index("location ^~ /amazon/ {")


def test_tiktok_cloud_market_route_preserves_relative_api_and_reference_links():
    config = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    page = location_block(config, "location /market/ {")
    assert "location = /market {" in config
    assert "return 301 /market/;" in config
    assert "proxy_pass http://127.0.0.1:5009/market/;" in page
    assert 'sub_filter \'href="../reference/"\' \'href="/tiktok/"\';' in page

