"""Tests for Full-Funnel Campaigns (FFC) API, store, parent-ASIN grouping, and UI."""

from __future__ import annotations

import sqlite3

import portal


def _seed_ffc_and_catalog(ffc_store, catalog_store):
    catalog_store.upsert_sp_rows(
        "US",
        [
            {
                "msku": "SL-PRO-BLK",
                "asin": "B0CHILD_SL1",
                "parent_asin": "B0PARENT_SL",
                "title": "SL Pro Black",
            },
            {
                "msku": "SL-PRO-WHT",
                "asin": "B0CHILD_SL2",
                "parent_asin": "B0PARENT_SL",
                "title": "SL Pro White",
            },
            {
                "msku": "TOY-MINI-RED",
                "asin": "B0CHILD_TOY1",
                "parent_asin": "B0PARENT_TOY",
                "title": "Toy Mini Red",
            },
        ],
    )
    catalog_store.update_manual_meta("US", "SL-PRO-BLK", {"product_line": "SL"}, updated_by="test")
    catalog_store.update_manual_meta("US", "SL-PRO-WHT", {"product_line": "SL"}, updated_by="test")
    catalog_store.update_manual_meta("US", "TOY-MINI-RED", {"product_line": "Toy"}, updated_by="test")

    with sqlite3.connect(ffc_store.sqlite_path) as conn:
        conn.execute(
            """
            INSERT INTO ffc_campaign_settings (
                country_code, profile_id, ads_account_id, campaign_id, campaign_name,
                state, budget_amount, budget_currency, goal, bidding_strategy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign", "ENABLED", 150.0, "USD", "DRIVE_SALES", "AUTO"),
        )
        conn.execute(
            """
            INSERT INTO ffc_daily_campaign_reports (
                report_date, country_code, profile_id, ads_account_id, campaign_id, campaign_name,
                impressions, viewable_impressions, clicks, total_cost, sales, long_term_sales,
                purchases, units_sold, detail_page_views, add_to_cart, new_to_brand_purchases, new_to_brand_sales,
                row_identity_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign",
             1000, 600, 50, 100.0, 400.0, 450.0, 10, 12, 80, 20, 4, 160.0, "k-camp-1"),
        )
        conn.executemany(
            """
            INSERT INTO ffc_daily_advertised_product_reports (
                report_date, country_code, profile_id, ads_account_id, campaign_id, campaign_name,
                advertised_asin, advertised_sku, is_brand_or_multi, impressions, clicks, total_cost, sales, purchases,
                row_identity_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign", "B0CHILD_SL1", "SL-PRO-BLK", 0, 400, 20, 40.0, 180.0, 4, "k-adv-1"),
                ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign", "B0CHILD_SL2", "SL-PRO-WHT", 0, 300, 15, 30.0, 120.0, 3, "k-adv-2"),
                ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign", "B0CHILD_TOY1", "TOY-MINI-RED", 0, 200, 10, 20.0, 80.0, 2, "k-adv-3"),
                ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign", "", "", 1, 100, 5, 10.0, 20.0, 1, "k-adv-brand"),
            ],
        )
        conn.execute(
            """
            INSERT INTO ffc_daily_converted_product_reports (
                report_date, country_code, profile_id, ads_account_id, campaign_id, campaign_name,
                converted_asin, product_relevance, sales, sales_from_clicks, purchases, purchases_from_clicks,
                units_sold, new_to_brand_purchases, new_to_brand_sales, row_identity_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign",
             "B0CHILD_SL1", "SAME_ASIN", 200.0, 150.0, 5, 4, 5, 2, 80.0, "k-conv-1"),
        )
        conn.commit()


def test_ffc_console_html_and_assets(authenticated_client):
    res = authenticated_client.get("/console/")
    assert res.status_code == 200
    html = res.text
    assert 'data-subtab="funnel"' in html
    assert 'data-subtab="ffc"' in html
    assert "全流域广告FFC" in html
    assert "static/ffc.css?v=" in html
    assert "static/ffc.js?v=" in html

    assert authenticated_client.get("/console/static/ffc.css").status_code == 200
    js = authenticated_client.get("/console/static/ffc.js")
    assert js.status_code == 200
    assert "window.FfcView" in js.text


def test_ffc_routes_require_auth(client):
    assert client.get("/api/ffc/summary").status_code == 401
    assert client.get("/api/ffc/campaigns").status_code == 401
    assert client.get("/api/ffc/parent-asins").status_code == 401


def test_ffc_summary_campaigns_parent_asin_grouping_and_detail(authenticated_client):
    _seed_ffc_and_catalog(portal.app.state.ffc_store, portal.app.state.catalog_service.store)

    summary = authenticated_client.get("/api/ffc/summary?country_code=US&start_date=2026-12-16&end_date=2026-12-16")
    assert summary.status_code == 200
    s_data = summary.json()
    assert s_data["campaign_count"] == 1
    assert s_data["totals"]["total_cost"] == 100.0
    assert s_data["totals"]["sales"] == 400.0
    assert s_data["totals"]["roas"] == 4.0
    assert len(s_data["countries"]) == 3

    camps = authenticated_client.get("/api/ffc/campaigns?country_code=US&start_date=2026-12-16&end_date=2026-12-16&product_line=SL")
    assert camps.status_code == 200
    assert camps.json()["total"] == 1

    parents = authenticated_client.get("/api/ffc/parent-asins?country_code=US&start_date=2026-12-16&end_date=2026-12-16")
    assert parents.status_code == 200
    p_items = parents.json()["items"]
    assert len(p_items) == 3  # B0PARENT_SL, B0PARENT_TOY, __BRAND_OR_MULTI__
    sl_grp = next(x for x in p_items if x["parent_asin"] == "B0PARENT_SL")
    assert sl_grp["product_line"] == "SL"
    assert sl_grp["child_count"] == 2
    assert sl_grp["total_cost"] == 70.0
    assert sl_grp["sales"] == 300.0
    bm_grp = next(x for x in p_items if x["is_brand_or_multi"])
    assert bm_grp["parent_label"] == "— 品牌/多产品广告"
    assert bm_grp["total_cost"] == 10.0

    detail = authenticated_client.get("/api/ffc/campaigns/camp-1?country_code=US&start_date=2026-12-16&end_date=2026-12-16")
    assert detail.status_code == 200
    d_json = detail.json()
    assert d_json["advertised_products_total"] == 4
    assert d_json["converted_products_total"] == 1

    adv_full = authenticated_client.get("/api/ffc/campaigns/camp-1/advertised-products?country_code=US&start_date=2026-12-16&end_date=2026-12-16")
    assert adv_full.status_code == 200
    assert any(r["display_asin"] == "—" and r["is_brand_or_multi"] for r in adv_full.json()["items"])

    exp = authenticated_client.get("/api/ffc/export?view=parent_asins&country_code=US&start_date=2026-12-16&end_date=2026-12-16")
    assert exp.status_code == 200
    assert "B0PARENT_SL" in exp.text
    assert "— 品牌/多产品广告" in exp.text


def test_ffc_column_preferences_persist(authenticated_client):
    init_res = authenticated_client.get("/api/ffc/preferences/columns")
    assert init_res.status_code == 200
    assert init_res.json()["columns"] is None

    custom_order = ["roas", "sales", "total_cost", "impressions"]
    put_res = authenticated_client.put("/api/ffc/preferences/columns", json={"columns": custom_order})
    assert put_res.status_code == 200
    assert put_res.json()["columns"] == custom_order

    get_res = authenticated_client.get("/api/ffc/preferences/columns")
    assert get_res.status_code == 200
    assert get_res.json()["columns"] == custom_order


def test_ffc_campaign_unified_products_and_types(authenticated_client):
    _seed_ffc_and_catalog(portal.app.state.ffc_store, portal.app.state.catalog_service.store)
    with sqlite3.connect(portal.app.state.ffc_store.sqlite_path) as conn:
        conn.execute(
            """
            INSERT INTO ffc_campaign_product_assets (
                country_code, profile_id, campaign_id, asin, marketplace_code, asset_id, asset_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("US", 411773750468707, "camp-1", "B0CHILD_SL1", "ATVPDKIKX0DER", "asset-1", "v1"),
        )
        conn.execute(
            """
            INSERT INTO ffc_daily_converted_product_reports (
                report_date, country_code, profile_id, ads_account_id, campaign_id, campaign_name,
                converted_asin, product_relevance, sales, sales_from_clicks, purchases, purchases_from_clicks,
                units_sold, new_to_brand_purchases, new_to_brand_sales, row_identity_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("2026-12-16", "US", 411773750468707, "acc1", "camp-1", "FFC Mixed Campaign",
             "B0CONV_ONLY", "SAME_BRAND", 99.0, 50.0, 2, 1, 2, 1, 45.0, "k-conv-2"),
        )
        conn.commit()

    all_res = authenticated_client.get(
        "/api/ffc/campaigns/camp-1/products?scope=all&country_code=US&start_date=2026-12-16&end_date=2026-12-16"
    )
    assert all_res.status_code == 200
    assert all_res.json()["active_advertised_total"] == 1
    items = all_res.json()["items"]
    by_disp = {x["display_asin"]: x for x in items}
    assert by_disp["B0CHILD_SL1"]["product_type"] == "推广+转化"
    assert by_disp["B0CHILD_SL1"]["promotion_status"] == "在投"
    assert by_disp["B0CHILD_SL2"]["product_type"] == "推广"
    assert by_disp["B0CHILD_SL2"]["promotion_status"] == "已暂停/移除"
    assert by_disp["B0CONV_ONLY"]["product_type"] == "转化"
    assert by_disp["—"]["product_type"] == "推广"

    active_only = authenticated_client.get(
        "/api/ffc/campaigns/camp-1/products?scope=advertised&promo_status=active&country_code=US&start_date=2026-12-16&end_date=2026-12-16"
    )
    assert active_only.status_code == 200
    assert [x["display_asin"] for x in active_only.json()["items"]] == ["B0CHILD_SL1"]

    sl_only = authenticated_client.get(
        "/api/ffc/campaigns/camp-1/products?scope=all&country_code=US&start_date=2026-12-16&end_date=2026-12-16&product_line=SL"
    )
    assert sl_only.status_code == 200
    assert {x["display_asin"] for x in sl_only.json()["items"]} == {"B0CHILD_SL1", "B0CHILD_SL2"}

    exp_prod = authenticated_client.get(
        "/api/ffc/export?campaign_id=camp-1&view=products&scope=all&country_code=US&start_date=2026-12-16&end_date=2026-12-16"
    )
    assert exp_prod.status_code == 200
    assert "推广+转化" in exp_prod.text
    assert "B0CONV_ONLY" in exp_prod.text

    exp_pa = authenticated_client.get(
        "/api/ffc/export?campaign_id=camp-1&view=parent_asins&scope=all&country_code=US&start_date=2026-12-16&end_date=2026-12-16"
    )
    assert exp_pa.status_code == 200
    assert "B0PARENT_SL" in exp_pa.text


def test_ffc_update_campaign_endpoint_and_validation(authenticated_client, monkeypatch):
    _seed_ffc_and_catalog(portal.app.state.ffc_store, portal.app.state.catalog_service.store)
    calls = []

    def _fake_updater(**kwargs):
        calls.append(kwargs)
        return {
            "campaign_id": kwargs["campaign_id"],
            "before": {"campaign_name": "FFC Mixed Campaign", "state": "ENABLED", "budget_amount": 150.0},
            "after": {"campaign_name": kwargs.get("name") or "FFC Mixed Campaign", "state": kwargs.get("state") or "ENABLED", "budget_amount": kwargs.get("budget_amount") or 150.0},
        }

    monkeypatch.setattr(portal.app.state, "ffc_campaign_updater", _fake_updater, raising=False)

    bad_empty = authenticated_client.patch("/api/ffc/campaigns/camp-1", json={"country_code": "US"})
    assert bad_empty.status_code == 400

    bad_budget = authenticated_client.patch("/api/ffc/campaigns/camp-1", json={"country_code": "US", "budget_amount": 99999})
    assert bad_budget.status_code == 400

    ok_res = authenticated_client.patch(
        "/api/ffc/campaigns/camp-1",
        json={"country_code": "US", "state": "PAUSED", "budget_amount": 180.0, "reason": "test", "add_asins": ["B0NEW1"]},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["after"]["state"] == "PAUSED"
    assert len(calls) == 1
    assert calls[0]["budget_amount"] == 180.0
    assert calls[0]["add_asins"] == ["B0NEW1"]

    cat_res = authenticated_client.get("/api/ffc/catalog-asins?country_code=US&q=SL")
    assert cat_res.status_code == 200
    assert len(cat_res.json()["items"]) >= 2

    neg_calls = []

    def _fake_target_mgr(**kwargs):
        neg_calls.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(portal.app.state, "ffc_target_manager", _fake_target_mgr, raising=False)
    add_neg = authenticated_client.post(
        "/api/ffc/campaigns/camp-1/negatives",
        json={"country_code": "US", "keywords": [{"keyword": "cheap", "match_type": "EXACT"}]},
    )
    assert add_neg.status_code == 200
    del_neg = authenticated_client.delete("/api/ffc/campaigns/camp-1/negatives/t1?country_code=US")
    assert del_neg.status_code == 200
    assert [c["action"] for c in neg_calls] == ["add", "delete"]
