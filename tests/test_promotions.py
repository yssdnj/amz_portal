"""Tests for Promotions Management (Brand Tailored Promotions) store, API, and console UI."""

from __future__ import annotations

import csv
from pathlib import Path

import openpyxl

import portal
from promotions import PromotionsStore


def _seed_btp_workspace(root: Path) -> None:
    wb = openpyxl.Workbook()
    ws_us = wb.active
    ws_us.title = "US"
    ws_us.append([
        "批次", "目标", "商品", "受众群体", "促销活动名称",
        "浏览量", "应用次数", "兑换次数", "销售额", "已用金额",
        "转化率", "客单价", "追踪编码", "折扣", "预算",
        "促销日期", "使用者", "商品", "文件夹", "ASIN报告",
    ])
    # Row 2: Batch 9 with formula in Col L (no cached value) + CSV
    ws_us.append([
        9, "新客获取", "All", "高意向客户", "9-新客获取-All-高意向客户",
        500, 80, 40, 1000.0, 150.0,
        0.08, "=I2/H2", "uuid-b9-1", 0.15, 500,
        "2026/04/09 - 2026/04/30", "高意向客户 (4,401)", None, 2604, "part-001",
    ])
    # Row 3: Batch 10 without CSV
    ws_us.append([
        10, "交叉销售", "SL", "互补商品再营销", "10-交叉销售-SL-互补商品再营销",
        200, 30, 10, 300.0, 30.0,
        0.05, "=I3/H3", "uuid-b10-1", 0.10, 500,
        "2026/05/01 - 2026/06/30", "互补商品再营销 (100,000~200,000)", None, 2605, None,
    ])

    ws_uk = wb.create_sheet("UK")
    ws_uk.append([
        "批次", "目标", "商品", "受众群体", "促销",
        "浏览量", "应用次数", "兑换次数", "销售额", "已用金额",
        "转化率", "客单价", "追踪编码", "折扣", "预算",
        "促销日期", "使用者", "商品", "文件夹", "ASIN报告",
    ])
    ws_uk.append([
        1, "新客获取", "All", "高意向客户", "1-新客获取-All-高意向客户",
        None, None, None, None, None,
        None, None, None, 0.10, 100,
        None, None, None, None, None,
    ])

    wb.save(root / "品牌定制促销.xlsx")

    folder_2604 = root / "US" / "2604"
    folder_2604.mkdir(parents=True, exist_ok=True)
    with (folder_2604 / "part-001.csv").open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow([
            "Brand ID", "Promotion Name", "Country", "ASIN Number", "ASIN Name",
            "Promotion Start Date", "Promotion End Date", "Redemptions", "Spend",
            "Sales", "Glance Views", "Conversion Rate",
        ])
        writer.writerow([
            "1495239", "9-新客获取-All-高意向客户", "US", "B0TESTASIN1", "HOWGO Test Leash",
            "2026-04-09", "2026-04-30", 30, 110.0, 750.0, 350, 8.57,
        ])
        writer.writerow([
            "1495239", "9-新客获取-All-高意向客户", "US", "B0TESTASIN2", "HOWGO Test Toy",
            "2026-04-09", "2026-04-30", 10, 40.0, 250.0, 150, 6.67,
        ])


class _DummyCatalogStore:
    def query_skus(self, *, marketplace: str = "US", limit: int = 5000):
        return {
            "items": [
                {"asin": "B0TESTASIN1", "msku": "SL-M1", "local_sku": "SL-LOC-1", "local_name": "SL 牵引绳 6FT", "product_line": "SL"},
                {"asin": "B0TESTASIN2", "msku": "TOY-M2", "local_sku": "TOY-LOC-2", "local_name": "Toy 羊皮球", "product_line": "Toy"},
            ]
        }


def test_promotions_store_overview_detail_and_ranking(tmp_path):
    _seed_btp_workspace(tmp_path)
    store = PromotionsStore(tmp_path, catalog_store=_DummyCatalogStore())

    ov = store.get_overview(marketplace="US")
    assert ov["meta"]["available"] is True
    assert ov["summary"]["count"] == 2
    assert ov["summary"]["batch_count"] == 2
    assert ov["summary"]["sales"] == 1300.0
    assert ov["summary"]["spend"] == 180.0
    assert ov["summary"]["redemptions"] == 50
    assert ov["summary"]["aov"] == 26.0  # 1300 / 50 (computed even when Excel formula has no cached value)
    assert ov["summary"]["csv_count"] == 1
    assert len(ov["batch_trend"]) == 2
    # Monthly even-split: Batch 9 (2026-04) = 1000.0; Batch 10 (2026-05, 2026-06) = 150.0 each
    assert [m["month"] for m in ov["monthly_trend"]] == ["2026-04", "2026-05", "2026-06"]
    assert ov["monthly_trend"][0]["sales"] == 1000.0
    assert ov["monthly_trend"][0]["is_split"] is False
    assert ov["monthly_trend"][1]["sales"] == 150.0
    assert ov["monthly_trend"][1]["is_split"] is True
    assert ov["monthly_trend"][2]["sales"] == 150.0
    assert len(ov["by_goal"]) == 2
    assert len(ov["by_audience"]) == 2
    assert ov["by_audience"][0]["goal"] in ("新客获取", "交叉销售")

    filtered = store.get_overview(marketplace="US", batch=9)
    assert filtered["summary"]["count"] == 1
    assert filtered["rows"][0]["aov"] == 25.0
    assert filtered["rows"][0]["has_csv"] is True

    detail = store.get_asin_detail("2604", "part-001")
    assert detail["totals"]["asin_count"] == 2
    assert detail["asins"][0]["asin"] == "B0TESTASIN1"
    assert detail["asins"][0]["sku"] == "SL-LOC-1"
    assert detail["asins"][0]["local_name"] == "SL 牵引绳 6FT"
    assert detail["asins"][0]["aov"] == 25.0

    ranking = store.get_asin_ranking(marketplace="US")
    assert ranking["totals"]["asin_count"] == 2
    assert ranking["totals"]["promo_csv_count"] == 1
    assert ranking["asins"][0]["asin"] == "B0TESTASIN1"
    assert ranking["asins"][0]["product_line"] == "SL"
    assert ranking["asins"][0]["sku"] == "SL-LOC-1"
    assert ranking["asins"][0]["local_name"] == "SL 牵引绳 6FT"

    prod_summary = store.get_product_summary(marketplace="US")
    assert prod_summary["totals"]["product_count"] == 2
    assert prod_summary["products"][0]["product_line"] == "SL"
    assert prod_summary["products"][0]["sales"] == 750.0
    assert prod_summary["products"][0]["asins"][0]["asin"] == "B0TESTASIN1"
    assert prod_summary["products"][0]["asins"][0]["sku"] == "SL-LOC-1"
    assert prod_summary["products"][0]["asins"][0]["local_name"] == "SL 牵引绳 6FT"
    assert prod_summary["products"][0]["asins"][0]["sales"] == 750.0
    assert prod_summary["products"][1]["product_line"] == "Toy"
    assert prod_summary["products"][1]["sales"] == 250.0


def test_promotions_unauth(client):
    r_unauth = client.get("/api/promotions/btp/overview")
    assert r_unauth.status_code == 401


def test_promotions_routes_and_security(authenticated_client, tmp_path, monkeypatch):
    _seed_btp_workspace(tmp_path)
    test_store = PromotionsStore(tmp_path, catalog_store=_DummyCatalogStore())
    monkeypatch.setattr(portal.app.state, "promotions_store", test_store)

    # Overview
    r_ov = authenticated_client.get("/api/promotions/btp/overview?marketplace=US")
    assert r_ov.status_code == 200
    assert r_ov.json()["summary"]["sales"] == 1300.0

    # ASIN detail
    r_det = authenticated_client.get("/api/promotions/btp/asin-detail?folder=2604&report=part-001&marketplace=US")
    assert r_det.status_code == 200
    assert r_det.json()["totals"]["asin_count"] == 2

    # Path traversal blocked -> 400
    r_bad = authenticated_client.get("/api/promotions/btp/asin-detail?folder=..&report=secret")
    assert r_bad.status_code == 400

    # ASIN ranking
    r_rank = authenticated_client.get("/api/promotions/btp/asin-ranking?marketplace=US")
    assert r_rank.status_code == 200
    assert r_rank.json()["totals"]["asin_count"] == 2

    # Product summary
    r_prod = authenticated_client.get("/api/promotions/btp/product-summary?marketplace=US")
    assert r_prod.status_code == 200
    assert r_prod.json()["totals"]["product_count"] == 2
    assert r_prod.json()["products"][0]["product_line"] == "SL"

    # Reload
    r_rel = authenticated_client.post("/api/promotions/btp/reload")
    assert r_rel.status_code == 200
    assert r_rel.json() == {"reloaded": True}

    # Console page includes new menu
    r_page = authenticated_client.get("/console/")
    assert r_page.status_code == 200
    assert "促销管理" in r_page.text
    assert "品牌定制" in r_page.text
    assert "Standard Coupon" in r_page.text
    assert "Best Deal" in r_page.text
    assert "Lightning Deal" in r_page.text
    assert "Fixed Price Discount" in r_page.text
    assert "Buy X, Get Y" in r_page.text
    assert "promotions_catalog.js" in r_page.text
    assert "promotions.js" in r_page.text
    assert "promotions.css" in r_page.text


def test_promotion_catalog_unauth(client):
    for path in (
        "/api/promotions/catalog/summary",
        "/api/promotions/catalog/list?activity_type=STANDARD_COUPON",
        "/api/promotions/catalog/1",
        "/api/promotions/catalog/1/items?snapshot_date=2026-12-18",
        "/api/promotions/catalog/1/sales-traffic",
        "/api/promotions/catalog/1/export.xlsx?snapshot_date=2026-12-18",
        "/api/promotions/catalog/1/sales-traffic/export.xlsx",
    ):
        assert client.get(path).status_code == 401


def _seed_catalog_sqlite(db_path: Path) -> None:
    import json
    import sqlite3

    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE promotion_activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_account_key TEXT NOT NULL,
                marketplace_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                external_activity_id TEXT NOT NULL,
                api_promotion_id TEXT,
                api_tracking_id TEXT,
                promotions_api_mapping_id TEXT,
                activity_name TEXT NOT NULL,
                activity_type TEXT NOT NULL,
                source_start_at_utc TEXT,
                source_end_at_utc TEXT
            );
            CREATE TABLE promotion_config_daily_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_id INTEGER NOT NULL,
                snapshot_date TEXT NOT NULL,
                observed_at_utc TEXT NOT NULL,
                category TEXT NOT NULL,
                api_type TEXT NOT NULL,
                status TEXT NOT NULL,
                items_complete INTEGER NOT NULL,
                raw_configuration TEXT NOT NULL,
                item_issues TEXT NOT NULL
            );
            CREATE TABLE promotion_item_config_daily_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                config_snapshot_id INTEGER NOT NULL,
                selection_id TEXT NOT NULL,
                selection_role TEXT NOT NULL,
                asin TEXT NOT NULL,
                sku TEXT NOT NULL,
                promotion_price REAL,
                currency_code TEXT,
                benefit_type TEXT,
                budget_type TEXT,
                budget_value REAL,
                raw_item TEXT NOT NULL
            );
            CREATE TABLE promotion_daily_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_id INTEGER NOT NULL,
                snapshot_date TEXT NOT NULL,
                observed_at_utc TEXT NOT NULL,
                status TEXT NOT NULL,
                glance_views INTEGER,
                units_sold INTEGER,
                revenue REAL,
                revenue_currency_code TEXT,
                clips INTEGER,
                redemptions INTEGER,
                budget REAL,
                budget_spent REAL,
                budget_remaining REAL,
                budget_percentage_used REAL,
                sales REAL,
                sales_currency_code TEXT
            );
            CREATE TABLE promotion_asin_daily_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_snapshot_id INTEGER NOT NULL,
                asin TEXT NOT NULL,
                product_name TEXT,
                metrics_available INTEGER NOT NULL,
                glance_views INTEGER,
                units_sold INTEGER,
                revenue REAL,
                revenue_currency_code TEXT
            );
            CREATE TABLE promotion_asin_latest_offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_account_key TEXT NOT NULL,
                marketplace_id TEXT NOT NULL,
                asin TEXT NOT NULL,
                featured_offer_price REAL,
                currency_code TEXT,
                last_success_at_utc TEXT
            );
            CREATE TABLE asin_sales_traffic_period_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_id INTEGER NOT NULL,
                report_id TEXT NOT NULL,
                asin TEXT NOT NULL,
                sku TEXT,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                observed_at_utc TEXT NOT NULL,
                metrics_available INTEGER NOT NULL,
                units_ordered INTEGER,
                ordered_product_sales REAL,
                currency_code TEXT,
                page_views INTEGER,
                sessions INTEGER,
                unit_session_percentage REAL,
                buy_box_percentage REAL
            );
            CREATE TABLE promotion_order_attribution_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_id INTEGER NOT NULL,
                activity_type TEXT NOT NULL,
                amazon_order_id TEXT NOT NULL,
                purchase_date_utc TEXT,
                order_status TEXT NOT NULL,
                asin TEXT NOT NULL,
                sku TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                item_price REAL NOT NULL,
                item_promo_discount REAL NOT NULL,
                allocated_discount REAL NOT NULL,
                net_sales REAL NOT NULL,
                is_stacked INTEGER NOT NULL,
                promotion_ids_raw TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            """
        )

        # 1..5: one activity per supported type
        types = [
            ("STANDARD_COUPON", "COUPON", "RUNNING", {"type": "PERCENT_OFF", "percentage": 15}),
            ("BEST_DEAL", "DEAL", "ENDED", {"type": "FIXED_PRICE"}),
            ("LIGHTNING_DEAL", "DEAL", "SCHEDULED", {"type": "FIXED_PRICE"}),
            ("FIXED_PRICE_DISCOUNT", "PRICE_DISCOUNT", "RUNNING", {"type": "FIXED_PRICE"}),
            ("BUY_X_GET_Y", "BASKET_BUILDING", "RUNNING", {"type": "FREE_ITEMS", "quantity": 1}),
        ]
        for idx, (cat, api_type, status, benefit) in enumerate(types, start=1):
            pid = f"promo-uuid-{idx}"
            conn.execute(
                """
                INSERT INTO promotion_activities (
                    id, seller_account_key, marketplace_id, source_type,
                    external_activity_id, api_promotion_id, activity_name, activity_type,
                    source_start_at_utc, source_end_at_utc
                ) VALUES (?, 'seller', 'ATVPDKIKX0DER', 'CATALOG', ?, ?, ?, ?, '2026-12-01 08:00:00', '2026-12-20 08:00:00')
                """,
                (idx, pid, pid, f"Demo {cat}", cat),
            )
            raw_cfg = json.dumps({
                "promotionTitle": f"Demo {cat}",
                "schedule": {"startDate": "2026-12-01T08:00:00Z", "endDate": "2026-12-20T08:00:00Z"},
                "benefit": benefit,
                "feeSnapshot": {
                    "previewedFeeRates": {
                        "upfrontFee": {"rate": {"amount": 5.0, "currencyCode": "USD"}, "frequency": "ONE_TIME"},
                        "variableFee": {"feeCapAmount": {"amount": 2000.0, "currencyCode": "USD"}, "salesPercentage": 0.025},
                    }
                },
                "selection": {"type": "ITEMS", "selectionId": f"sel-{idx}"},
            })
            conn.execute(
                """
                INSERT INTO promotion_config_daily_snapshots (
                    id, activity_id, snapshot_date, observed_at_utc, category,
                    api_type, status, items_complete, raw_configuration, item_issues
                ) VALUES (?, ?, '2026-12-18', '2026-12-18 09:00:00', ?, ?, ?, 1, ?, '[]')
                """,
                (idx, idx, cat, api_type, status, raw_cfg),
            )
            # Two SKUs sharing same ASIN on activity 1 to verify no double counting
            conn.execute(
                """
                INSERT INTO promotion_item_config_daily_snapshots (
                    config_snapshot_id, selection_id, selection_role, asin, sku,
                    promotion_price, currency_code, benefit_type, budget_type, budget_value, raw_item
                ) VALUES (?, ?, 'BENEFIT', 'B0TESTASIN1', ?, 19.99, 'USD', ?, 'UNITS', 100, ?)
                """,
                (idx, f"sel-{idx}", f"SKU-{idx}-A", benefit["type"], json.dumps({"benefit": benefit})),
            )
            if idx == 1:
                conn.execute(
                    """
                    INSERT INTO promotion_item_config_daily_snapshots (
                        config_snapshot_id, selection_id, selection_role, asin, sku,
                        promotion_price, currency_code, benefit_type, budget_type, budget_value, raw_item
                    ) VALUES (?, ?, 'BENEFIT', 'B0TESTASIN1', 'SKU-1-B', 19.99, 'USD', 'PERCENT_OFF', 'UNITS', 100, '{}')
                    """,
                    (idx, f"sel-{idx}"),
                )

        # Report snapshots for activity 1 (with 0 sales preserved!) & activity 2
        conn.execute(
            """
            INSERT INTO promotion_daily_snapshots (
                id, activity_id, snapshot_date, observed_at_utc, status,
                glance_views, units_sold, revenue, revenue_currency_code,
                clips, redemptions, budget, budget_spent, sales, sales_currency_code
            ) VALUES (1, 1, '2026-12-18', '2026-12-18 09:00:00', 'RUNNING', 0, 0, 0.0, 'USD', 12, 0, 500.0, 0.0, 0.0, 'USD')
            """
        )
        conn.execute(
            """
            INSERT INTO promotion_asin_daily_snapshots (
                activity_snapshot_id, asin, product_name, metrics_available,
                glance_views, units_sold, revenue, revenue_currency_code
            ) VALUES (1, 'B0TESTASIN1', 'HOWGO Test Leash', 1, 100, 10, 199.9, 'USD')
            """
        )
        conn.execute(
            """
            INSERT INTO promotion_asin_latest_offers (
                seller_account_key, marketplace_id, asin, featured_offer_price, currency_code, last_success_at_utc
            ) VALUES ('seller', 'ATVPDKIKX0DER', 'B0TESTASIN1', 24.99, 'USD', '2026-12-18 08:30:00')
            """
        )
        conn.execute(
            """
            INSERT INTO asin_sales_traffic_period_snapshots (
                activity_id, report_id, asin, sku, period_start, period_end,
                observed_at_utc, metrics_available, units_ordered, ordered_product_sales,
                currency_code, page_views, sessions, unit_session_percentage, buy_box_percentage
            ) VALUES (4, 'rep-st-1', 'B0TESTASIN1', 'SKU-4-A', '2026-12-01', '2026-12-17',
                      '2026-12-18 08:00:00', 1, 25, 499.75, 'USD', 400, 250, 10.0, 98.5)
            """
        )
        conn.execute(
            """
            INSERT INTO promotion_order_attribution_orders (
                activity_id, activity_type, amazon_order_id, purchase_date_utc,
                order_status, asin, sku, quantity, item_price, item_promo_discount,
                allocated_discount, net_sales, is_stacked, promotion_ids_raw, updated_at_utc
            ) VALUES (1, 'STANDARD_COUPON', '111-0001-0001', '2026-12-17 18:00:00',
                      'Shipped', 'B0TESTASIN1', 'SKU-1-A', 2, 49.98, 5.00, 5.00, 44.98, 0,
                      'PLM-promo-uuid-1', '2026-12-18 09:00:00')
            """
        )


def test_promotion_catalog_direct_db_routes(authenticated_client, tmp_path, monkeypatch):
    from promotions import SUPPORTED_CATALOG_TYPES, PromotionCatalogStore

    db_path = tmp_path / "amazon_center.sqlite3"
    _seed_catalog_sqlite(db_path)

    class _RichCatalogStore:
        def query_skus(self, *, marketplace: str = "US", limit: int = 10000):
            return {
                "items": [
                    {
                        "asin": "B0TESTASIN1",
                        "msku": "SKU-1-A",
                        "product_line": "SL",
                        "title": "HOWGO Test Leash",
                        "model_code": "SL",
                        "color": "Black",
                        "size": "M",
                    }
                ]
            }

    store = PromotionCatalogStore(sqlite_path=db_path, catalog_store=_RichCatalogStore())
    monkeypatch.setattr(portal.app.state, "promotion_catalog_store", store)

    r_sum = authenticated_client.get("/api/promotions/catalog/summary")
    assert r_sum.status_code == 200
    assert r_sum.json()["online"] is True
    assert r_sum.json()["total"] == 5

    for t in SUPPORTED_CATALOG_TYPES:
        r_list = authenticated_client.get(f"/api/promotions/catalog/list?activity_type={t}")
        assert r_list.status_code == 200
        body = r_list.json()
        assert body["total"] == 1
        assert body["items"][0]["activity_type"] == t

    # Real zero values are preserved on activity 1 & status normalized to Seller Central labels
    r_coupon = authenticated_client.get("/api/promotions/catalog/list?activity_type=STANDARD_COUPON").json()
    assert r_coupon["items"][0]["sales"] == 0.0
    assert r_coupon["items"][0]["clips"] == 12
    assert r_coupon["items"][0]["status"] == "Running"
    assert r_coupon["items"][0]["raw_status"] == "RUNNING"
    assert r_coupon["items"][0]["products"] == [{"product": "SL", "count": 1}]
    assert r_coupon["items"][0]["redemption_rate"] == 0.0
    assert r_coupon["items"][0]["daily_units"] == 0.0
    assert r_coupon["items"][0]["estimated_fee"] == 5.0

    # Status normalization & filter unit check
    from datetime import UTC, datetime
    from promotions.catalog_store import _normalize_status
    ref = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    assert _normalize_status("APPROVED", "2025-06-29T02:55:00Z", now_utc=ref) == "Ended"
    assert _normalize_status("APPROVED", "2026-12-28T02:55:00Z", now_utc=ref) == "Upcoming"
    assert _normalize_status("EXPIRED") == "Ended"
    assert _normalize_status("CANCELLED") == "Canceled"
    assert _normalize_status("NEEDS_YOUR_ATTENTION") == "Has Issues"
    assert authenticated_client.get("/api/promotions/catalog/list?activity_type=BEST_DEAL&status=Ended").json()["total"] == 1

    assert authenticated_client.get("/api/promotions/catalog/list?activity_type=BAD_TYPE").status_code == 422
    assert authenticated_client.get("/api/promotions/catalog/1").status_code == 200
    assert authenticated_client.get("/api/promotions/catalog/999").status_code == 404

    # Items: 2 SKUs for B0TESTASIN1 -> metrics attributed only once
    r_items = authenticated_client.get("/api/promotions/catalog/1/items?snapshot_date=2026-12-18")
    assert r_items.status_code == 200
    items = r_items.json()["items"]
    assert len(items) == 2
    assert items[0]["units_sold"] == 10
    assert items[0]["featured_offer"] == 24.99
    assert items[0]["style_code"] == "SL"
    assert items[1]["units_sold"] is None

    # Sales traffic period performance on activity 4
    assert authenticated_client.get("/api/promotions/catalog/1/sales-traffic").json()["available"] is False
    r_st = authenticated_client.get("/api/promotions/catalog/4/sales-traffic")
    assert r_st.status_code == 200
    assert r_st.json()["available"] is True
    assert r_st.json()["summary"]["units_ordered"] == 25

    # XLSX exports
    r_xlsx = authenticated_client.get("/api/promotions/catalog/1/export.xlsx?snapshot_date=2026-12-18")
    assert r_xlsx.status_code == 200
    assert r_xlsx.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert r_xlsx.content.startswith(b"PK")

    r_st_xlsx = authenticated_client.get("/api/promotions/catalog/4/sales-traffic/export.xlsx")
    assert r_st_xlsx.status_code == 200
    assert r_st_xlsx.content.startswith(b"PK")

    # Orders & daily_trend
    r_ord = authenticated_client.get("/api/promotions/catalog/1/orders")
    assert r_ord.status_code == 200
    ord_json = r_ord.json()
    assert ord_json["available"] is True
    assert ord_json["total"] == 1
    assert ord_json["daily_trend"] == [
        {"date": "2026-12-17", "orders": 1, "units": 2, "sales": 44.98, "discount": 5.0}
    ]
    r_ord_xlsx = authenticated_client.get("/api/promotions/catalog/1/orders/export.xlsx")
    assert r_ord_xlsx.status_code == 200
    assert r_ord_xlsx.content.startswith(b"PK")

    # Missing database -> summary online=False, list -> 503
    offline_store = PromotionCatalogStore(sqlite_path=tmp_path / "missing.sqlite3")
    monkeypatch.setattr(portal.app.state, "promotion_catalog_store", offline_store)
    assert authenticated_client.get("/api/promotions/catalog/summary").json()["online"] is False
    assert authenticated_client.get("/api/promotions/catalog/list?activity_type=STANDARD_COUPON").status_code == 503
