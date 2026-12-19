from pathlib import Path

import pytest

import portal
from ads import AdsSubappManager


def _fake_amazon_reports(data_source="lingxing"):
    if data_source != "amazon_ads_api":
        return [{"id": 99, "country": "DE", "title": "LX DE", "weeks": ["W15"]}]
    return [
        {"id": 1, "country": "US", "title": "US W15-W19", "weeks": ["W15"]},
        {"id": 2, "country": "UK", "title": "UK W15-W19", "weeks": ["W15"]},
    ]


def test_ads_console_html_and_static_assets(authenticated_client):
    res = authenticated_client.get("/console/")
    assert res.status_code == 200
    html = res.text
    assert 'data-branch="ads"' in html
    assert 'data-view="ads"' in html
    assert 'id="submenu-ads"' in html
    assert 'data-subtab="funnel"' in html
    assert "广告管理" in html
    assert "广告漏斗分析" in html
    assert "static/ads.css?v=" in html
    assert "static/ads.js?v=" in html
    assert 'id="ads-open-new-tab"' in html
    assert "新窗口打开" in html

    css_res = authenticated_client.get("/console/static/ads.css")
    assert css_res.status_code == 200
    assert ".ads-frame-wrap" in css_res.text

    js_res = authenticated_client.get("/console/static/ads.js")
    assert js_res.status_code == 200
    assert "window.AdsView" in js_res.text
    assert "amazon_ads_api" in js_res.text
    assert "onMarketplaceChange" in js_res.text
    assert "lingxing" not in js_res.text


def test_ads_routes_require_auth_and_full_access(client, monkeypatch):
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")

    # Summary API requires login
    assert client.get("/api/ads/summary").status_code == 401

    # No-trailing-slash redirects to trailing slash (prefix-aware)
    no_slash = client.get(
        "/ads-funnel?country=UK",
        headers={"X-Forwarded-Prefix": "/amazon"},
        follow_redirects=False,
    )
    assert no_slash.status_code == 308
    assert no_slash.headers["location"] == "/amazon/ads-funnel/?country=UK"

    # Page root redirects unauthenticated users to login
    page_unauth = client.get(
        "/ads-funnel/",
        headers={"X-Forwarded-Prefix": "/amazon"},
        follow_redirects=False,
    )
    assert page_unauth.status_code == 302
    assert page_unauth.headers["location"] == "/amazon/login?next=/amazon/ads-funnel/"

    # Sub-app API & static assets reject unauthenticated requests with 401
    assert client.get("/ads-funnel/api/health").status_code == 401
    assert client.get("/ads-funnel/static/report-week-store.js").status_code == 401

    # Limited user (howgo05) is forbidden
    assert client.post(
        "/api/auth/login",
        json={"username": "howgo05", "password": "test-limited"},
    ).status_code == 200
    assert client.get("/api/ads/summary").status_code == 403
    assert client.get("/ads-funnel/", follow_redirects=False).status_code == 403
    assert client.get("/ads-funnel/api/health").status_code == 403


def test_ads_subapp_amazon_ads_only_and_summary(authenticated_client, monkeypatch):
    manager = portal.app.state.ads_manager
    if manager.subapp is None:
        pytest.skip("Requires sibling ads_dashboard/ads_funnel checkout")

    monkeypatch.setattr(manager.api_main.db, "init_db", lambda: None)
    monkeypatch.setattr(
        manager.api_main.market_monitor_repository,
        "init_market_db",
        lambda seed_defaults=True: None,
    )
    monkeypatch.setattr(manager.api_main.db, "list_reports", _fake_amazon_reports)
    monkeypatch.setattr(manager, "_initialized", False)

    # Summary queries only amazon_ads_api reports
    summary = authenticated_client.get("/api/ads/summary")
    assert summary.status_code == 200
    body = summary.json()
    assert body["available"] is True
    assert body["data_source"] == "amazon_ads_api"
    assert body["mounted_path"] == "../ads-funnel/"
    assert body["report_count"] == 2
    assert body["reports_by_country"] == {"US": 1, "UK": 1}
    assert body["db_ready"] is True

    # Non-Amazon Ads sources & Lingxing import are blocked on portal mount
    assert authenticated_client.get("/ads-funnel/?source=lingxing").status_code == 422
    assert authenticated_client.get("/ads-funnel/?id=99").status_code == 422
    assert authenticated_client.get("/ads-funnel/api/reports?source=lingxing").status_code == 422
    assert authenticated_client.post("/ads-funnel/api/import").status_code == 403

    # /api/reports/sources filters out lingxing and keeps only amazon_ads_api
    monkeypatch.setattr(
        manager.api_main,
        "source_capabilities",
        lambda country, include_coverage=True: [
            {"id": "lingxing", "label": "领星", "enabled": True},
            {"id": "amazon_ads_api", "label": "Amazon Ads API", "enabled": True},
        ],
    )
    sources_res = authenticated_client.get("/ads-funnel/api/reports/sources?country=US")
    assert sources_res.status_code == 200
    assert [s["id"] for s in sources_res.json()["sources"]] == ["amazon_ads_api"]

    # Root HTML filters REPORT_SOURCE_CAPABILITIES to amazon_ads_api only
    monkeypatch.setattr(
        manager.api_main,
        "_site_catalog",
        lambda country, source: {
            "id": 1,
            "country": "US",
            "title": "US reports",
            "weeks": [],
            "wk_dates": {},
            "wk_iso_dates": {},
        },
    )
    monkeypatch.setattr(manager.api_main.db, "get_config", lambda key, default=None: default)
    page_res = authenticated_client.get("/ads-funnel/")
    assert page_res.status_code == 200
    assert '"amazon_ads_api"' in page_res.text
    assert '"id": "lingxing"' not in page_res.text
    assert '"id":"lingxing"' not in page_res.text

    health = authenticated_client.get("/ads-funnel/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "report_count": 1}

    static_js = authenticated_client.get("/ads-funnel/static/report-week-store.js")
    assert static_js.status_code == 200
    assert "ReportWeekStore" in static_js.text


def test_ads_missing_checkout_degrades_gracefully(authenticated_client, monkeypatch, tmp_path: Path):
    missing_manager = AdsSubappManager(tmp_path / "nonexistent-ads-funnel")
    assert missing_manager.subapp is None
    assert missing_manager.load_error

    monkeypatch.setattr(portal.app.state, "ads_manager", missing_manager)

    summary = authenticated_client.get("/api/ads/summary")
    assert summary.status_code == 200
    assert summary.json()["available"] is False

    res = authenticated_client.get("/ads-funnel/")
    assert res.status_code == 503
