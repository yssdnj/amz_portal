import sqlite3

import pytest

from catalog import CatalogService, CatalogStore
from catalog.sync_lingxing import merge_lingxing_data, sync_marketplace_lingxing
from catalog.sync_sp import (
    merge_sp_reports,
    parse_fba_inventory_tsv,
    parse_listings_tsv,
    sync_marketplace_sp,
)
import portal


def test_parse_and_merge_sp_reports():
    listings_tsv = (
        "item-name\tseller-sku\tprice\tasin1\tstatus\tfulfillment-channel\topen-date\n"
        "Dog Harness Black M\tHG-BLK-M\t24.99\tB000TEST01\tActive\tAMAZON_NA\t2025-05-01\n"
    )
    inv_tsv = (
        "sku\tfnsku\tasin\tafn-fulfillable-quantity\tafn-inbound-working-quantity\t"
        "afn-inbound-shipped-quantity\tafn-inbound-receiving-quantity\tafn-reserved-quantity\n"
        "HG-BLK-M\tX001TEST\tB000TEST01\t120\t20\t30\t10\t5\n"
    )
    listings = parse_listings_tsv(
        listings_tsv,
        marketplace="US",
        marketplace_id="ATVPDKIKX0DER",
        default_currency="USD",
    )
    inv = parse_fba_inventory_tsv(inv_tsv)
    merged = merge_sp_reports(
        listings,
        inv,
        marketplace="US",
        marketplace_id="ATVPDKIKX0DER",
        default_currency="USD",
    )
    assert len(merged) == 1
    row = merged[0]
    assert row["msku"] == "HG-BLK-M"
    assert row["asin"] == "B000TEST01"
    assert row["fnsku"] == "X001TEST"
    assert row["price"] == 24.99
    assert row["fba_available"] == 120
    assert row["fba_inbound"] == 60
    assert row["fba_reserved"] == 5


def test_store_sync_merge_and_manual_meta_preserved(tmp_path):
    store = CatalogStore(sqlite_path=tmp_path / "catalog.sqlite3")

    class FakeSpClient:
        def download_report(self, report_type, marketplace_id):
            if report_type == "GET_MERCHANT_LISTINGS_ALL_DATA":
                return "seller-sku\tasin1\titem-name\tprice\tstatus\nSKU-1\tB001AAA111\tTest Item\t19.9\tActive\n"
            return "sku\tfnsku\tasin\tafn-fulfillable-quantity\nSKU-1\tX001\tB001AAA111\t35\n"

    class FakeLxClient:
        def post(self, path, body):
            if "mws/listing" in path:
                return {"data": [{"seller_sku": "SKU-1", "asin": "B001AAA111", "local_sku": "LOC-1", "cg_price": 22.5}]}
            return {"data": [{"sku": "LOC-1", "product_name": "本地测试品", "cg_transport_costs": 2.4}]}

    assert sync_marketplace_sp(store, "US", client=FakeSpClient()) == 1
    assert sync_marketplace_lingxing(store, "US", client=FakeLxClient()) == 1

    store.update_manual_meta(
        "US",
        "SKU-1",
        {"product_line": "牵引绳", "model_code": "HG-01", "lifecycle": "mature", "owner": "howgo", "note": "主力"},
        "howgo",
    )
    # Re-sync SP & Lingxing: manual meta must remain intact
    sync_marketplace_sp(store, "US", client=FakeSpClient())
    sync_marketplace_lingxing(store, "US", client=FakeLxClient())

    res = store.query_skus(marketplace="US")
    assert res["total"] == 1
    item = res["items"][0]
    assert item["cost_rmb"] == 22.5
    assert item["freight_usd"] == 2.4
    assert item["model_code"] == "HG-01"
    assert item["lifecycle"] == "mature"
    assert item["owner"] == "howgo"
    assert res["summary"]["low_stock"] == 1


def test_derived_metrics_and_schema_migration(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    # Simulate an older schema before new columns were added
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE sku_master_sp (
                marketplace TEXT NOT NULL, msku TEXT NOT NULL,
                marketplace_id TEXT NOT NULL DEFAULT '', asin TEXT NOT NULL DEFAULT '',
                parent_asin TEXT NOT NULL DEFAULT '', fnsku TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '', listing_status TEXT NOT NULL DEFAULT '',
                fulfillment_channel TEXT NOT NULL DEFAULT '', price REAL,
                currency TEXT NOT NULL DEFAULT '', fba_available INTEGER NOT NULL DEFAULT 0,
                fba_inbound INTEGER NOT NULL DEFAULT 0, fba_reserved INTEGER NOT NULL DEFAULT 0,
                open_date TEXT NOT NULL DEFAULT '', sp_synced_at TEXT NOT NULL,
                PRIMARY KEY (marketplace, msku)
            );
            CREATE TABLE sku_master_lingxing (
                marketplace TEXT NOT NULL, msku TEXT NOT NULL, sid INTEGER,
                asin TEXT NOT NULL DEFAULT '', local_sku TEXT NOT NULL DEFAULT '',
                local_name TEXT NOT NULL DEFAULT '', cost_rmb REAL, freight_usd REAL,
                lx_available INTEGER, lx_synced_at TEXT NOT NULL,
                PRIMARY KEY (marketplace, msku)
            );
            """
        )
        conn.commit()

    store = CatalogStore(sqlite_path=db_path)
    store.upsert_sp_rows("US", [{
        "msku": "SKU-CALC",
        "asin": "B0CALC1234",
        "price": 30.0,
        "currency": "USD",
        "fba_available": 90,
        "fba_inbound": 30,
        "fba_reserved": 10,
        "fba_fee": 4.5,
        "listing_status": "Active",
        "open_date": "2026-01-01",
    }])
    store.upsert_lingxing_rows("US", [{
        "msku": "SKU-CALC",
        "sid": 26619,
        "cost_rmb": 36.0,   # 36 / 6.8 = $5.29
        "freight_usd": 2.0,
        "sales_30d": 90,    # 3.0 / day -> DOS = 30.0 days
        "revenue_30d": 2700.0,
    }])
    # SKU without lingxing data must leave sales/profit as None, never 0
    store.upsert_sp_rows("UK", [{
        "msku": "SKU-NODATA",
        "asin": "B0UK123456",
        "price": 20.0,
        "currency": "GBP",
        "fba_available": 10,
        "listing_status": "Active",
    }])

    res = store.query_skus()
    by_msku = {i["msku"]: i for i in res["items"]}

    calc = by_msku["SKU-CALC"]
    assert calc["total_inventory"] == 130
    assert calc["daily_sales_30d"] == 3.0
    assert calc["dos_days"] == 30.0
    assert calc["referral_fee"] == 4.5   # 15% of 30
    assert calc["est_profit"] == 13.71   # 30 - 5.29 - 2.0 - 4.5 - 4.5
    assert calc["est_margin_pct"] == 45.7
    assert calc["storefront_url"] == "https://www.amazon.com/dp/B0CALC1234"
    assert calc["age_days"] is not None

    nodata = by_msku["SKU-NODATA"]
    assert nodata["est_profit"] is None
    assert nodata["dos_days"] is None
    assert nodata["storefront_url"] == "https://www.amazon.co.uk/dp/B0UK123456"


def test_migrate_from_legacy_products_info(tmp_path):
    db_path = tmp_path / "catalog.sqlite3"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE products_info (product TEXT, model TEXT, asin TEXT, msku TEXT, color TEXT, size TEXT)"
        )
        conn.execute(
            "INSERT INTO products_info VALUES ('背带', 'HG-09', 'B009999999', 'SKU-9', 'Black', 'L')"
        )
        conn.execute(
            "INSERT INTO products_info VALUES ('背带', 'HG-10', 'B009999998', 'SKU-10', 'Red', 'M')"
        )
        conn.commit()

    store = CatalogStore(sqlite_path=db_path)
    store.update_manual_meta("US", "SKU-9", {"model_code": "KEEP-ME"}, "admin")
    migrated = store.migrate_from_legacy_products_info("US")
    assert migrated == 1

    res = store.query_skus()
    by_msku = {i["msku"]: i for i in res["items"]}
    assert by_msku["SKU-9"]["model_code"] == "KEEP-ME"
    assert by_msku["SKU-10"]["model_code"] == "HG-10"
    assert by_msku["SKU-10"]["color"] == "Red"


def test_catalog_api_permissions_edit_export_and_sync(client, monkeypatch):
    assert client.get("/api/catalog/skus").status_code == 401

    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-regular", "viewer": "test-viewer"})
    assert client.post("/api/auth/login", json={"username": "howgo05", "password": "test-limited"}).status_code == 200
    assert client.get("/api/catalog/skus").status_code == 403

    store = portal.app.state.catalog_service.store
    store.upsert_sp_rows("US", [{"msku": "M-US-1", "asin": "B01", "title": "US Item", "listing_status": "Active", "price": 29.9, "currency": "USD", "fba_available": 20}])
    store.upsert_sp_rows("DE", [{"msku": "M-DE-1", "asin": "B02", "title": "DE Item", "listing_status": "Inactive", "price": 25.0, "currency": "EUR", "fba_available": 80}])
    store.upsert_lingxing_rows("US", [{"msku": "M-US-1", "sid": 26619, "cost_rmb": 18.0, "freight_usd": 1.5}])

    # Regular operator can query, export, and edit manual meta, but cannot trigger sync
    assert client.post("/api/auth/login", json={"username": "howgo04", "password": "test-regular"}).status_code == 200
    res_us = client.get("/api/catalog/skus?marketplace=US&low_stock=true")
    assert res_us.status_code == 200
    body = res_us.json()
    assert body["total"] == 1
    assert body["summary"]["by_marketplace"] == {"US": 1, "UK": 0, "DE": 1}

    patch_res = client.patch(
        "/api/catalog/skus/US/M-US-1",
        json={"model_code": "HG-US-1", "lifecycle": "new", "owner": "howgo04"},
        headers={"X-Portal-Control": "1"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["model_code"] == "HG-US-1"

    exp = client.get("/api/catalog/export?marketplace=US")
    assert exp.status_code == 200
    assert exp.content.startswith(b"\xef\xbb\xbf")
    assert "M-US-1" in exp.content.decode("utf-8")

    assert client.post("/api/catalog/sync", json={}, headers={"X-Portal-Control": "1"}).status_code == 403

    # Admin can trigger sync
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    called = []
    monkeypatch.setattr(
        portal.app.state.catalog_service,
        "start_sync",
        lambda **kw: called.append(kw) or {"accepted": True, "marketplaces": ["US"], "sources": ["sp_api"]},
    )
    sync_res = client.post(
        "/api/catalog/sync",
        json={"marketplaces": ["US"], "sources": ["sp_api"]},
        headers={"X-Portal-Control": "1"},
    )
    assert sync_res.status_code == 202
    assert called
    assert any(a["action"] == "edit_sku" for a in portal.app.state.audit_log.recent(10))


def test_catalog_user_presets_isolation(client, monkeypatch):
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-regular"})

    # Admin saves personal core preset
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    assert client.get("/api/catalog/presets").json()["core"] is None

    admin_payload = {
        "visible_cols": ["title", "price", "fba_available", "sales"],
        "layout": {
            "groupOrder": ["finance", "spec", "inventory", "ops"],
            "colOrderByGroup": {"finance": ["price", "cost_rmb"]},
        },
    }
    put_admin = client.put("/api/catalog/presets/core", json=admin_payload, headers={"X-Portal-Control": "1"})
    assert put_admin.status_code == 200
    assert put_admin.json()["core"]["visible_cols"] == admin_payload["visible_cols"]

    got_admin = client.get("/api/catalog/presets").json()
    assert got_admin["username"] == "test-user"
    assert got_admin["core"]["layout"]["groupOrder"][0] == "finance"

    # Regular user howgo04 has independent preset storage
    assert client.post("/api/auth/login", json={"username": "howgo04", "password": "test-regular"}).status_code == 200
    got_op = client.get("/api/catalog/presets").json()
    assert got_op["username"] == "howgo04"
    assert got_op["core"] is None

    op_payload = {
        "visible_cols": ["title", "ads_30d"],
        "layout": {"groupOrder": ["ops", "spec", "finance", "inventory"]},
    }
    assert client.put("/api/catalog/presets/core", json=op_payload, headers={"X-Portal-Control": "1"}).status_code == 200
    assert client.get("/api/catalog/presets").json()["core"]["visible_cols"] == ["title", "ads_30d"]

    # Admin's preset remains intact
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    assert client.get("/api/catalog/presets").json()["core"]["visible_cols"] == admin_payload["visible_cols"]


def test_sync_filters_and_auto_enrichment(tmp_path):
    from catalog.sync_lingxing import extract_sp_backfill_rows, infer_manual_meta_rows, merge_lingxing_data
    from catalog.sync_sp import merge_sp_reports, parse_fba_inventory_tsv, parse_listings_tsv

    tsv_listings = "\n".join([
        "seller-sku\tasin1\titem-name\tstatus\tfulfillment-channel\tprice",
        "HG00033BK\tB0BMQQ74H2\tSL Black 5.0FT\tActive\tAMAZON_NA\t24.89",
        "amzn.gr.HG00033BK-123\tB0BMQQ74H2\tUsed Resale\tActive\tAMAZON_NA\t19.99",
        "DHL-Parent\tB0HTV2Z6KL\tParent Shell\tIncomplete\tDEFAULT\t",
    ])
    tsv_inv = "\n".join([
        "sku\tfnsku\tasin\tafn-fulfillable-quantity",
        "HG00033BK\tX001\tB0BMQQ74H2\t50",
        "amzn.gr.HG00033BK-123\tX002\tB0BMQQ74H2\t1",
    ])
    listings = parse_listings_tsv(tsv_listings, marketplace="US", marketplace_id="ATVPDKIKX0DER", default_currency="USD")
    inv = parse_fba_inventory_tsv(tsv_inv)
    merged_sp = merge_sp_reports(listings, inv, marketplace="US", marketplace_id="ATVPDKIKX0DER", default_currency="USD")
    assert [r["msku"] for r in merged_sp] == ["HG00033BK"]

    db_path = tmp_path / "sync_clean.sqlite3"
    store = CatalogStore(sqlite_path=db_path)
    store.upsert_sp_rows("US", merged_sp)
    # Pre-existing manual note should never be overwritten by auto_sync
    store.update_manual_meta("US", "HG00033BK", {"note": "Keep my note"}, "howgo")

    lx_listings = [
        {
            "seller_sku": "HG00033BK",
            "asin": "B0BMQQ74H2",
            "parent_asin": "B0HNJNSBDW",
            "local_sku": "HG00033BK",
            "local_name": "SL Black 5.0FT",
            "small_image_url": "https://img.example/sl.jpg",
            "fba_fee": 4.2,
            "estimated_referral_fee": 3.73,
            "thirty_volume": 100,
            "thirty_amount": 2000.0,
            "thirty_spend": 300.0,
            "rank": 7568,
            "category_rank": {"category": "Pet Supplies", "rank": "7568"},
            "small_rank": '[{"category": "Standard Dog Leashes", "rank": 45}]',
            "status": 1,
            "is_delete": 0,
        },
        {"seller_sku": "amzn.gr.HG00033BK-123", "status": 1, "is_delete": 0},
        {"seller_sku": "GHOST-DEL", "status": 2, "is_delete": 1},
    ]
    lx_merged = merge_lingxing_data(lx_listings, [{"sku": "HG00033BK", "cg_price": 15.0}], marketplace="US", sid=26619)
    assert len(lx_merged) == 1
    assert lx_merged[0]["ad_spend_30d"] == 300.0
    assert lx_merged[0]["acos_30d"] == 0.15

    # Record a previous-day BSR snapshot so today's sync computes day-over-day delta
    store.record_bsr_snapshots(
        "US",
        [{"msku": "HG00033BK", "bsr_rank": 7600, "bsr_category": "Pet Supplies", "sub_bsr_rank": 50, "sub_bsr_category": "Standard Dog Leashes"}],
        snapshot_date="2020-01-01",
    )

    store.upsert_lingxing_rows("US", lx_merged)
    store.backfill_sp_metadata("US", extract_sp_backfill_rows(lx_listings))
    store.fill_blank_manual_meta("US", infer_manual_meta_rows(lx_listings), updated_by="auto_sync")

    row = store.query_skus(marketplace="US")["items"][0]
    assert row["parent_asin"] == "B0HNJNSBDW"
    assert row["image_url"] == "https://img.example/sl.jpg"
    assert row["fba_fee"] == 4.2
    assert row["bsr_rank"] == 7568
    assert row["bsr_category"] == "Pet Supplies"
    assert row["bsr_rank_delta"] == 32      # 7600 -> 7568 (improved by 32)
    assert row["sub_bsr_rank"] == 45
    assert row["sub_bsr_category"] == "Standard Dog Leashes"
    assert row["sub_bsr_rank_delta"] == 5   # 50 -> 45 (improved by 5)
    assert row["product_line"] == "SL"
    assert row["lifecycle"] == "mature"
    assert row["color"] == "Black"
    assert row["size"] == "5.0FT"
    assert row["note"] == "Keep my note"


def test_sp_catalog_items_attributes_parse_and_prefer_official(tmp_path):
    from catalog.sync_sp import parse_catalog_item_attributes

    std_item = {
        "asin": "B0H7B3TXM6",
        "attributes": {
            "color": [{"value": "MintGreen"}],
            "size": [{"value": "S"}],
            "set_name": [{"value": "Standard"}],
        },
        "relationships": [{"relationships": [{"type": "VARIATION", "parentAsins": ["B0H797KB7W"], "variationTheme": {"attributes": ["color", "set_name", "size"]}}]}],
    }
    pro_item = {
        "asin": "B0HMW9VGYK",
        "attributes": {
            "color": [{"value": "Black"}],
            "size": [{"value": "L"}],
            "set_name": [{"value": "Pro"}],
        },
        "relationships": [{"relationships": [{"type": "VARIATION", "parentAsins": ["B0H797KB7W"], "variationTheme": {"attributes": ["color", "set_name", "size"]}}]}],
    }
    two_dim_item = {
        "asin": "B0D6G27DNH",
        "attributes": {
            "color": [{"value": "Black"}],
            "size": [{"value": "5.5FT"}],
            "pattern": [{"value": "Solid"}],
        },
        "relationships": [{"relationships": [{"type": "VARIATION", "parentAsins": ["B0HNJNSBDW"], "variationTheme": {"attributes": ["color", "size"]}}]}],
    }
    parsed_std = parse_catalog_item_attributes(std_item)
    parsed_pro = parse_catalog_item_attributes(pro_item)
    parsed_2d = parse_catalog_item_attributes(two_dim_item)
    assert parsed_std == {"parent_asin": "B0H797KB7W", "sp_color": "MintGreen", "sp_size": "S", "sp_style": "Standard", "bullet_points": ""}
    assert parsed_pro == {"parent_asin": "B0H797KB7W", "sp_color": "Black", "sp_size": "L", "sp_style": "Pro", "bullet_points": ""}
    assert parsed_2d == {"parent_asin": "B0HNJNSBDW", "sp_color": "Black", "sp_size": "5.5FT", "sp_style": "", "bullet_points": ""}

    store = CatalogStore(sqlite_path=tmp_path / "attrs.sqlite3")
    store.upsert_sp_rows("US", [
        {"msku": "VHAN-MintGreen-S", "asin": "B0H7B3TXM6", "listing_status": "Active"},
        {"msku": "VHAN-BlackPro-L", "asin": "B0HMW9VGYK", "listing_status": "Active"},
    ])
    store.update_manual_meta("US", "VHAN-BlackPro-L", {"color": "OldColor", "size": "L Pro"}, "auto_sync")
    updated = store.update_sp_catalog_attributes("US", {"B0H7B3TXM6": parsed_std, "B0HMW9VGYK": parsed_pro})
    assert updated == 2

    items = {r["msku"]: r for r in store.query_skus(marketplace="US")["items"]}
    assert items["VHAN-MintGreen-S"]["color"] == "MintGreen"
    assert items["VHAN-MintGreen-S"]["size"] == "S"
    assert items["VHAN-MintGreen-S"]["style"] == "Standard"
    assert items["VHAN-BlackPro-L"]["color"] == "Black"
    assert items["VHAN-BlackPro-L"]["size"] == "L"
    assert items["VHAN-BlackPro-L"]["style"] == "Pro"


def test_parse_fba_fees_tsv_and_merge():
    from catalog.sync_sp import merge_sp_reports, parse_fba_fees_tsv, parse_listings_tsv

    listings = parse_listings_tsv(
        "seller-sku\tasin1\titem-name\tstatus\tfulfillment-channel\tprice\n"
        "SKU-FEE-1\tB0FEE001\tTest Leash\tActive\tAMAZON_NA\t25.89\n",
        marketplace="US",
        marketplace_id="ATVPDKIKX0DER",
        default_currency="USD",
    )
    fees = parse_fba_fees_tsv(
        "sku\tyour-price\tsales-price\texpected-fulfillment-fee-per-unit\testimated-referral-fee-per-unit\n"
        "SKU-FEE-1\t25.89\t21.99\t4.36\t3.88\n"
        "amzn.gr.SKU-FEE-1-1\t15.00\t15.00\t4.36\t2.25\n"
    )
    assert list(fees.keys()) == ["SKU-FEE-1"]
    merged = merge_sp_reports(
        listings,
        {},
        marketplace="US",
        marketplace_id="ATVPDKIKX0DER",
        default_currency="USD",
        fees=fees,
    )
    assert merged[0]["fba_fee"] == 4.36
    assert merged[0]["referral_fee"] == 3.88
    assert merged[0]["sale_price"] == 21.99


def test_parse_listings_item_pricing_and_update(tmp_path):
    from catalog.sync_sp import parse_listings_item_pricing

    item = {
        "sku": "HG00033BK-N",
        "attributes": {
            "list_price": [{"value": 28.99}],
            "purchasable_offer": [
                {"audience": "B2B", "our_price": [{"schedule": [{"value_with_tax": 25.89}]}]},
                {
                    "audience": "ALL",
                    "our_price": [{"schedule": [{"value_with_tax": 25.89}]}],
                    "discounted_price": [{
                        "schedule": [{
                            "value_with_tax": 21.99,
                            "start_at": "2026-12-10T08:00:00Z",
                            "end_at": "2026-12-20T08:00:00Z",
                        }]
                    }],
                },
            ],
        },
    }
    parsed = parse_listings_item_pricing(item)
    assert parsed == {
        "original_price": 28.99,
        "price": 25.89,
        "sale_price": 21.99,
        "sale_start_date": "2026-12-10T08:00:00Z",
        "sale_end_date": "2026-12-20T08:00:00Z",
    }
    store = CatalogStore(sqlite_path=tmp_path / "pricing.sqlite3")
    store.upsert_sp_rows("US", [{"msku": "HG00033BK-N", "asin": "B0D6G27DNH", "listing_status": "Active", "price": 25.89}])
    assert store.update_sp_pricing("US", {"HG00033BK-N": parsed}) == 1
    row = store.query_skus(marketplace="US")["items"][0]
    assert row["original_price"] == 28.99
    assert row["sale_price"] == 21.99
    assert row["sale_start_date"] == "2026-12-10T08:00:00Z"
    assert row["sale_end_date"] == "2026-12-20T08:00:00Z"


def _make_launch_workbook(path, *, include_copy=True, include_pat=True):
    import openpyxl

    wb = openpyxl.Workbook()
    ws_sku = wb.active
    ws_sku.title = "SKU"
    ws_sku.append(["MSKU", "品名", "售价", "采购成本"])
    ws_sku.append(["DHL-BLK-M", "双手柄牵引绳", 24.99, 18.0])

    ws_comp = wb.create_sheet("竞品")
    comp_headers = ["ASIN", "品牌", "来源"] + (["PAT投放策略"] if include_pat else [])
    ws_comp.append(comp_headers)
    ws_comp.append(["B0COMP0001", "BrandA", "AI"] + (["首批主力"] if include_pat else []))

    ws_kw = wb.create_sheet("关键词")
    ws_kw.append(["关键词", "来源"])
    ws_kw.append(["double handle dog leash", "SIF"])

    ws_neg = wb.create_sheet("否词")
    ws_neg.append(["否词", "匹配方式"])
    ws_neg.append(["cat", "Phrase"])

    if include_copy:
        for title, header in (
            ("标题和亮点", ["MSKU", "标题", "亮点"]),
            ("五点", ["MSKU", "五点1"]),
            ("长描述", ["MSKU", "长描述"]),
            ("ST", ["MSKU", "ST"]),
        ):
            ws = wb.create_sheet(title)
            ws.append(header)
            ws.append(["DHL-BLK-M"] + ["sample"] * (len(header) - 1))

    wb.save(path)
    wb.close()


def test_scan_launch_projects_evaluates_steps_and_cache(tmp_path):
    from catalog.launch import scan_launch_projects

    root = tmp_path / "products"
    dhl_dir = root / "12. 双手柄牵引绳"
    (dhl_dir / "图片" / "主图").mkdir(parents=True)
    (dhl_dir / "图片" / "副图").mkdir(parents=True)
    (dhl_dir / "图片" / "高级A+").mkdir(parents=True)
    (dhl_dir / "批量上传").mkdir(parents=True)
    (root / "领星文档").mkdir(parents=True)

    _make_launch_workbook(dhl_dir / "DHL.xlsx", include_copy=True, include_pat=True)
    (dhl_dir / "图片" / "主图" / "main.jpg").write_bytes(b"jpg")
    (dhl_dir / "图片" / "副图" / "sub.jpg").write_bytes(b"jpg")
    (dhl_dir / "图片" / "高级A+" / "aplus.png").write_bytes(b"png")
    (dhl_dir / "批量上传" / "LEASH.xlsm").write_bytes(b"xlsm")
    (root / "领星文档" / "DHL新增产品.xlsx").write_bytes(b"xlsx")

    # Partial project (SC2) with workbook missing copy & A+ images
    sc2_dir = root / "20. P型项圈粗"
    (sc2_dir / "图片" / "主图").mkdir(parents=True)
    _make_launch_workbook(sc2_dir / "SC2.xlsx", include_copy=False, include_pat=False)
    (sc2_dir / "图片" / "主图" / "sc2.jpg").write_bytes(b"jpg")

    store = CatalogStore(sqlite_path=tmp_path / "launch.sqlite3")
    store.upsert_sp_rows("US", [
        {"msku": "DHL-BLK-M", "asin": "B0DHL001", "listing_status": "Active"},
        {"msku": "DHL-RED-L", "asin": "B0DHL002", "listing_status": "Inactive"},
    ])
    store.upsert_lingxing_rows("US", [
        {"msku": "DHL-BLK-M", "sid": 1, "local_sku": "LOC-DHL-1"},
    ])
    store.update_manual_meta("US", "DHL-BLK-M", {"product_line": "DHL"}, "admin")

    res = scan_launch_projects(store, root_dir=root, force_refresh=True)
    assert res["root_exists"] is True
    assert res["summary"]["total"] == 6
    assert res["summary"]["pending_launch"] == 3
    assert res["summary"]["completed"] == 1
    assert res["summary"]["live_linked"] == 1

    by_code = {p["code"]: p for p in res["projects"]}
    dhl = by_code["DHL"]
    assert dhl["done_steps"] == 9
    assert dhl["total_steps"] == 9
    assert dhl["current_step"] == "全部完成"
    assert dhl["gap_count"] == 0
    assert dhl["live"] == {"total": 2, "active": 1, "paired": 1}
    assert all(s["status"] == "done" for s in dhl["steps"])

    sc2 = by_code["SC2"]
    sc2_steps = {s["id"]: s for s in sc2["steps"]}
    assert sc2_steps["step1"]["status"] == "done"
    assert sc2_steps["step5"]["status"] == "pending"
    assert sc2_steps["step7"]["status"] == "in_progress"
    assert sc2_steps["step8"]["status"] == "pending"

    dhl2 = by_code["DHL2"]
    assert dhl2["folder_exists"] is False
    assert dhl2["done_steps"] == 0
    assert dhl2["current_step"] == "Step 1"

    # Cache hit returns previous snapshot until force_refresh=True
    (sc2_dir / "图片" / "副图").mkdir(parents=True)
    (sc2_dir / "图片" / "副图" / "pt02.jpg").write_bytes(b"jpg")
    cached = scan_launch_projects(store, root_dir=root, force_refresh=False)
    assert {p["code"]: p for p in cached["projects"]}["SC2"]["media"]["sub_images"] == 0
    refreshed = scan_launch_projects(store, root_dir=root, force_refresh=True)
    assert {p["code"]: p for p in refreshed["projects"]}["SC2"]["media"]["sub_images"] == 1


def test_catalog_launch_api_permissions_and_refresh(client, monkeypatch, tmp_path):
    assert client.get("/api/catalog/launch").status_code == 401

    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-regular"})
    assert client.post("/api/auth/login", json={"username": "howgo05", "password": "test-limited"}).status_code == 200
    assert client.get("/api/catalog/launch").status_code == 403

    root = tmp_path / "launch_api_root"
    vhan1_dir = root / "16. 胸背1"
    (vhan1_dir / "图片" / "主图").mkdir(parents=True)
    _make_launch_workbook(vhan1_dir / "VHAN1.xlsx", include_copy=True, include_pat=True)
    (vhan1_dir / "图片" / "主图" / "v1.jpg").write_bytes(b"jpg")
    # Numbered product dirs are included and sorted numerically; non-digit utility dirs and -DE/-UK workbooks are excluded
    toy_dir = root / "2. 羊毛球玩具"
    toy_dir.mkdir(parents=True)
    (toy_dir / "TOY-DE.xlsx").write_bytes(b"placeholder")
    _make_launch_workbook(toy_dir / "TOY.xlsx", include_copy=False, include_pat=False)
    (root / "22. 拉扯玩具").mkdir(parents=True)
    (root / "品牌专区").mkdir(parents=True)
    (root / "product_info").mkdir(parents=True)

    monkeypatch.setenv("PORTAL_LAUNCH_PRODUCTS_ROOT", str(root))

    assert client.post("/api/auth/login", json={"username": "howgo04", "password": "test-regular"}).status_code == 200
    res = client.get("/api/catalog/launch?refresh=true")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert body["root"] == str(root)
    assert body["root_exists"] is True
    assert len(body["step_defs"]) == 9
    assert body["projects"] == []
    assert [f["code"] for f in body["candidates"]["folders"]] == ["TOY", "VHAN1", "P22"]
    assert body["candidates"]["folders"][0]["workbook_hint"] == "TOY.xlsx"
    assert body["candidates"]["folders"][2]["name"] == "拉扯玩具"

    # Import VHAN1 into workflow without overwriting existing workbook
    imp = client.post(
        "/api/catalog/launch/projects",
        json={
            "code": "VHAN1",
            "name": "胸背1",
            "mode": "optimize_existing",
            "folder": "16. 胸背1",
            "workbook_hint": "VHAN1.xlsx",
            "init_workspace": False,
        },
        headers={"X-Portal-Control": "1"},
    )
    assert imp.status_code == 201
    wb_after = client.get("/api/catalog/launch?refresh=true").json()
    assert wb_after["summary"]["total"] == 1
    assert wb_after["summary"]["optimize_existing"] == 1
    vhan1 = wb_after["projects"][0]
    assert vhan1["workbook"] == "VHAN1.xlsx"
    assert vhan1["auto_done_steps"] >= 5
    assert vhan1["current_step_id"] == "step1"


def test_launch_workflow_full_lifecycle_chat_finalize_and_media(client, monkeypatch, tmp_path):
    root = tmp_path / "launch_lifecycle_root"
    root.mkdir(parents=True)
    monkeypatch.setenv("PORTAL_LAUNCH_PRODUCTS_ROOT", str(root))
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200

    # 1. Path traversal folder name rejected
    bad_proj = client.post(
        "/api/catalog/launch/projects",
        json={"code": "BAD1", "name": "Bad", "folder": "../evil", "init_workspace": True},
        headers={"X-Portal-Control": "1"},
    )
    assert bad_proj.status_code == 400

    # 2. Create brand-new project with workspace scaffolding
    created = client.post(
        "/api/catalog/launch/projects",
        json={
            "code": "NEWX",
            "name": "新款防爆冲牵引绳",
            "mode": "new_launch",
            "folder": "22. 新款防爆冲牵引绳",
            "init_workspace": True,
        },
        headers={"X-Portal-Control": "1"},
    )
    assert created.status_code == 201
    proj_dir = root / "22. 新款防爆冲牵引绳"
    assert (proj_dir / "图片" / "原图").is_dir()
    assert (proj_dir / "图片" / "主图").is_dir()
    assert (proj_dir / "图片" / "副图").is_dir()
    assert (proj_dir / "图片" / "A+").is_dir()
    assert (proj_dir / "图片" / "A+" / "高清图片").is_dir()
    assert (proj_dir / "批量上传").is_dir()
    assert (proj_dir / "NEWX.xlsx").is_file()

    import openpyxl
    wb_newx = openpyxl.load_workbook(proj_dir / "NEWX.xlsx", read_only=True, data_only=True)
    assert wb_newx.sheetnames == ["上新资料表", "SKU"]
    sku_hdr = [v for v in next(wb_newx["SKU"].iter_rows(min_row=1, max_row=1, values_only=True)) if v]
    assert len(sku_hdr) == 26
    assert sku_hdr[0] == "ASIN" and sku_hdr[-1] == "毛利率"
    intake_rows = list(wb_newx["上新资料表"].iter_rows(values_only=True))
    assert intake_rows[3][6] == "新款防爆冲牵引绳"
    assert intake_rows[4][6] == "NEWX"
    assert intake_rows[6][6] == "全新"
    wb_newx.close()

    # Save intake on NEWX -> syncs directly back into NEWX.xlsx (上新资料表) while keeping SKU
    newx_put = client.put(
        "/api/catalog/launch/projects/NEWX/intake",
        json={"values": {"f10": "¥12.5"}},
        headers={"X-Portal-Control": "1"},
    )
    assert newx_put.status_code == 200
    assert newx_put.json()["synced_file"] == "NEWX.xlsx (上新资料表)"
    wb_newx2 = openpyxl.load_workbook(proj_dir / "NEWX.xlsx", read_only=True, data_only=True)
    assert wb_newx2.sheetnames == ["上新资料表", "SKU"]
    assert list(wb_newx2["上新资料表"].iter_rows(values_only=True))[12][6] == "¥12.5"
    wb_newx2.close()

    # Save 8 SKU rows (4 colors x 2 sizes) via PUT /skus
    sku_batch = [
        {"MSKU": f"NEWX-{c}-{s}", "品名": f"NEWX {c} {s}", "颜色": c, "尺寸": s, "成本RMB": "22.5"}
        for c in ("Black", "Orange", "Green", "Purple")
        for s in ("2.5FT", "5.0FT")
    ]
    sku_put = client.put(
        "/api/catalog/launch/projects/NEWX/skus",
        json={"rows": sku_batch},
        headers={"X-Portal-Control": "1"},
    )
    assert sku_put.status_code == 200
    assert sku_put.json()["saved_rows"] == 8
    assert sku_put.json()["step1"]["tables"][0]["total_rows"] == 8

    # Duplicate MSKU rejected
    dup_sku = client.put(
        "/api/catalog/launch/projects/NEWX/skus",
        json={"rows": [{"MSKU": "NEWX-BLK", "品名": "A"}, {"MSKU": "newx-blk", "品名": "B"}]},
        headers={"X-Portal-Control": "1"},
    )
    assert dup_sku.status_code == 400

    # Upload workbook replaces NEWX.xlsx and creates backup in 99_归档/
    import io as _io
    wb_up = openpyxl.Workbook()
    ws_up = wb_up.active
    ws_up.title = "SKU"
    ws_up.append(["ASIN", "MSKU", "品名", "颜色", "尺寸"])
    ws_up.append(["", "NEWX-UP-1", "NEWX Uploaded", "Blue", "M"])
    buf_up = _io.BytesIO()
    wb_up.save(buf_up)
    wb_up.close()
    up_wb_res = client.post(
        "/api/catalog/launch/projects/NEWX/upload/workbook",
        content=buf_up.getvalue(),
        headers={"X-Portal-Control": "1", "Content-Type": "application/octet-stream"},
    )
    assert up_wb_res.status_code == 200
    assert up_wb_res.json()["workbook"] == "NEWX.xlsx"
    assert up_wb_res.json()["backup_file"].startswith("99_归档/NEWX_backup_")
    assert (proj_dir / up_wb_res.json()["backup_file"]).is_file()
    assert up_wb_res.json()["step1"]["tables"][0]["total_rows"] == 1

    bad_wb_up = client.post(
        "/api/catalog/launch/projects/NEWX/upload/workbook",
        content=b"not-an-xlsx",
        headers={"X-Portal-Control": "1", "Content-Type": "application/octet-stream"},
    )
    assert bad_wb_up.status_code == 400

    # Duplicate code returns 409
    dup = client.post(
        "/api/catalog/launch/projects",
        json={"code": "NEWX", "name": "Duplicate"},
        headers={"X-Portal-Control": "1"},
    )
    assert dup.status_code == 409

    # Re-running init-workspace must not overwrite existing workbook
    sentinel_file = proj_dir / "NEWX.xlsx"
    original_mtime = sentinel_file.stat().st_mtime_ns
    reinit = client.post("/api/catalog/launch/projects/NEWX/init-workspace", headers={"X-Portal-Control": "1"})
    assert reinit.status_code == 200
    assert reinit.json()["scaffold"]["created_workbook"] is False
    assert sentinel_file.stat().st_mtime_ns == original_mtime

    # 3. Media endpoint serves confined images and blocks traversal
    img_path = proj_dir / "图片" / "主图" / "main.jpg"
    img_path.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
    (root / "secret.jpg").write_bytes(b"secret")
    assert client.get("/api/catalog/launch/projects/NEWX/media?path=主图/main.jpg").content == b"\xff\xd8\xff\xe0fake-jpeg"
    assert client.get("/api/catalog/launch/projects/NEWX/media?path=../secret.jpg").status_code == 400
    assert client.get("/api/catalog/launch/projects/NEWX/media?path=主图/note.txt").status_code == 400

    # 4. Multi-turn chat + version finalization on Step 5
    m_user = client.post(
        "/api/catalog/launch/projects/NEWX/steps/step5/chat",
        json={"content": "标题需要突出双手柄和防爆冲，控制75字符内", "mode": "user_note"},
        headers={"X-Portal-Control": "1"},
    )
    assert m_user.status_code == 200
    assert m_user.json()["user_message"]["role"] == "user"

    d1 = client.post(
        "/api/catalog/launch/projects/NEWX/steps/step5/chat",
        json={"content": "v1 标题：HowGo Dual Handle Dog Leash...", "mode": "assistant_draft"},
        headers={"X-Portal-Control": "1"},
    )
    assert d1.status_code == 200
    v1_id = d1.json()["assistant_message"]["id"]
    assert d1.json()["assistant_message"]["version_label"] == "v1"

    d2 = client.post(
        "/api/catalog/launch/projects/NEWX/steps/step5/chat",
        json={"content": "v2 标题：HowGo Heavy Duty Double Handle Dog Leash 6FT", "mode": "assistant_draft"},
        headers={"X-Portal-Control": "1"},
    )
    assert d2.status_code == 200
    v2_id = d2.json()["assistant_message"]["id"]
    assert d2.json()["assistant_message"]["version_label"] == "v2"

    # Mocked live LLM turn produces v3
    import launch.routes as launch_routes
    monkeypatch.setattr(launch_routes, "get_launch_llm_config", lambda: {"configured": True, "model": "mock-gpt"})
    monkeypatch.setattr(
        launch_routes,
        "generate_launch_step_reply",
        lambda proj, step, hist, msg: "v3 标题：HowGo Double Handle Dog Leash, Reflective Heavy Duty",
    )
    d3 = client.post(
        "/api/catalog/launch/projects/NEWX/steps/step5/chat",
        json={"content": "再精简一点并加上反光", "mode": "ai"},
        headers={"X-Portal-Control": "1"},
    )
    assert d3.status_code == 200
    v3_id = d3.json()["assistant_message"]["id"]
    assert d3.json()["assistant_message"]["version_label"] == "v3"

    # Finalize v2 -> only v2 has is_final=True, step record output_summary synced
    fin = client.post(
        f"/api/catalog/launch/projects/NEWX/steps/step5/messages/{v2_id}/finalize",
        headers={"X-Portal-Control": "1"},
    )
    assert fin.status_code == 200
    assert fin.json()["message"]["is_final"] is True
    assert fin.json()["record"]["final_message_id"] == v2_id
    assert "[v2]" in fin.json()["record"]["output_summary"]

    # 5. Save Step 1 in_progress, then approve & advance -> current_step_id becomes step2
    s1_save = client.put(
        "/api/catalog/launch/projects/NEWX/steps/step1",
        json={"status": "in_progress", "checked_items": ["msku_mapped"], "input_version": "r1"},
        headers={"X-Portal-Control": "1"},
    )
    assert s1_save.status_code == 200
    assert s1_save.json()["record"]["status"] == "in_progress"

    s1_adv = client.put(
        "/api/catalog/launch/projects/NEWX/steps/step1",
        json={"checked_items": ["msku_mapped", "main_pics_ready"], "advance": True},
        headers={"X-Portal-Control": "1"},
    )
    assert s1_adv.status_code == 200
    assert s1_adv.json()["record"]["status"] == "approved"
    assert s1_adv.json()["current_step_id"] == "step2"

    # Revisit Step 1 and mark needs_revision
    s1_rev = client.put(
        "/api/catalog/launch/projects/NEWX/steps/step1",
        json={"status": "needs_revision", "decision_note": "主图需重拍"},
        headers={"X-Portal-Control": "1"},
    )
    assert s1_rev.status_code == 200
    assert s1_rev.json()["record"]["status"] == "needs_revision"

    # 6. Link live CatalogStore product line (SL) for optimize_existing mode
    cstore = portal.app.state.catalog_service.store
    cstore.upsert_sp_rows("US", [{"msku": "HG00033BK", "asin": "B0SL001", "listing_status": "Active"}])
    cstore.upsert_lingxing_rows("US", [{"msku": "HG00033BK", "sid": 26619, "local_sku": "HG00033BK"}])
    cstore.update_manual_meta("US", "HG00033BK", {"product_line": "SL", "lifecycle": "mature"}, "admin")

    opt = client.post(
        "/api/catalog/launch/projects",
        json={"code": "SL", "name": "经典单手柄牵引绳", "mode": "optimize_existing", "linked_line": "SL", "init_workspace": False},
        headers={"X-Portal-Control": "1"},
    )
    assert opt.status_code == 201
    wb_final = client.get("/api/catalog/launch?refresh=true").json()
    by_code = {p["code"]: p for p in wb_final["projects"]}
    assert by_code["SL"]["live"] == {"total": 1, "active": 1, "paired": 1}
    assert any(c["code"] == "SL" and c["already_registered"] for c in wb_final["candidates"]["catalog_lines"])
    assert any(m["id"] == v1_id and not m["is_final"] for m in by_code["NEWX"]["steps"][4]["messages"])
    assert any(m["id"] == v3_id and not m["is_final"] for m in by_code["NEWX"]["steps"][4]["messages"])

    # 7. Archive and restore project
    assert client.patch(
        "/api/catalog/launch/projects/SL",
        json={"archived": True},
        headers={"X-Portal-Control": "1"},
    ).status_code == 200
    wb_arch = client.get("/api/catalog/launch?refresh=true").json()
    assert "SL" not in {p["code"] for p in wb_arch["projects"]}
    assert "SL" in {p["code"] for p in wb_arch["archived_projects"]}

    assert client.patch(
        "/api/catalog/launch/projects/SL",
        json={"archived": False},
        headers={"X-Portal-Control": "1"},
    ).status_code == 200
    wb_rest = client.get("/api/catalog/launch?refresh=true").json()
    assert "SL" in {p["code"] for p in wb_rest["projects"]}
    assert "SL" not in {p["code"] for p in wb_rest["archived_projects"]}

    audit_actions = {a["action"] for a in portal.app.state.audit_log.recent(30)}
    assert {"create_launch_project", "update_launch_step", "launch_step_chat", "finalize_launch_step_version"}.issubset(audit_actions)


def test_launch_project_downloads_and_zip_export(client, monkeypatch, tmp_path):
    import io
    import zipfile

    root = tmp_path / "launch_export_root"
    proj_dir = root / "30. 导出测试品"
    (proj_dir / "图片" / "主图").mkdir(parents=True)
    (proj_dir / "图片" / "副图").mkdir(parents=True)
    (proj_dir / "批量上传").mkdir(parents=True)
    (root / "领星文档").mkdir(parents=True)

    _make_launch_workbook(proj_dir / "EXP1.xlsx", include_copy=True, include_pat=True)
    (proj_dir / "图片" / "主图" / "main.jpg").write_bytes(b"main-jpg-bytes")
    (proj_dir / "图片" / "副图" / "sub.png").write_bytes(b"sub-png-bytes")
    (proj_dir / "批量上传" / "LEASH.xlsm").write_bytes(b"xlsm-bytes")
    (root / "领星文档" / "EXP1新增.xlsx").write_bytes(b"lx-xlsx-bytes")
    (root / "领星文档" / "OTHER新增.xlsx").write_bytes(b"other-lx-bytes")

    monkeypatch.setenv("PORTAL_LAUNCH_PRODUCTS_ROOT", str(root))
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")

    # Unauthenticated -> 401
    assert client.get("/api/catalog/launch/projects/EXP1/download/workbook").status_code == 401
    assert client.get("/api/catalog/launch/projects/EXP1/export?scope=all").status_code == 401

    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    assert client.post(
        "/api/catalog/launch/projects",
        json={"code": "EXP1", "name": "导出测试品", "folder": "30. 导出测试品", "init_workspace": False},
        headers={"X-Portal-Control": "1"},
    ).status_code == 201

    d_msg = client.post(
        "/api/catalog/launch/projects/EXP1/steps/step5/chat",
        json={"content": "定稿测试标题 HowGo EXP1", "mode": "assistant_draft"},
        headers={"X-Portal-Control": "1"},
    ).json()["assistant_message"]
    assert client.post(
        f"/api/catalog/launch/projects/EXP1/steps/step5/messages/{d_msg['id']}/finalize",
        headers={"X-Portal-Control": "1"},
    ).status_code == 200

    # Workbook download
    wb_res = client.get("/api/catalog/launch/projects/EXP1/download/workbook")
    assert wb_res.status_code == 200
    assert "attachment" in wb_res.headers.get("content-disposition", "")
    assert wb_res.content[:2] == b"PK"

    # Media download=true
    m_res = client.get("/api/catalog/launch/projects/EXP1/media?path=主图/main.jpg&download=true")
    assert m_res.status_code == 200
    assert "attachment" in m_res.headers.get("content-disposition", "")
    assert m_res.content == b"main-jpg-bytes"

    # Artifact downloads & path traversal / code mismatch guards
    up_res = client.get("/api/catalog/launch/projects/EXP1/download/artifact?kind=upload&name=LEASH.xlsm")
    assert up_res.status_code == 200
    assert up_res.content == b"xlsm-bytes"

    lx_res = client.get("/api/catalog/launch/projects/EXP1/download/artifact?kind=lingxing&name=EXP1新增.xlsx")
    assert lx_res.status_code == 200
    assert lx_res.content == b"lx-xlsx-bytes"

    assert client.get("/api/catalog/launch/projects/EXP1/download/artifact?kind=lingxing&name=OTHER新增.xlsx").status_code == 400
    assert client.get("/api/catalog/launch/projects/EXP1/download/artifact?kind=upload&name=../EXP1.xlsx").status_code == 400

    # Markdown report export
    rpt_res = client.get("/api/catalog/launch/projects/EXP1/export?scope=report")
    assert rpt_res.status_code == 200
    assert "text/markdown" in rpt_res.headers.get("content-type", "")
    rpt_text = rpt_res.content.decode("utf-8")
    assert "EXP1 · 导出测试品" in rpt_text
    assert "最终定稿" in rpt_text
    assert "定稿测试标题 HowGo EXP1" in rpt_text

    # Full ZIP bundle export
    zip_res = client.get("/api/catalog/launch/projects/EXP1/export?scope=all")
    assert zip_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_res.content)) as zf:
        names = set(zf.namelist())
        assert "工作流验收报告_EXP1.md" in names
        assert "workflow_state_EXP1.json" in names
        assert "EXP1.xlsx" in names
        assert "批量上传/LEASH.xlsm" in names
        assert "领星文档/EXP1新增.xlsx" in names
        assert "图片/主图/main.jpg" in names
        assert "图片/副图/sub.png" in names
        assert "领星文档/OTHER新增.xlsx" not in names

    # Media-group ZIP export (main only)
    mzip_res = client.get("/api/catalog/launch/projects/EXP1/export?scope=media&group=main")
    assert mzip_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(mzip_res.content)) as zf:
        assert set(zf.namelist()) == {"图片/主图/main.jpg"}

    # Limited account howgo05 -> 403
    assert client.post("/api/auth/login", json={"username": "howgo05", "password": "test-limited"}).status_code == 200
    assert client.get("/api/catalog/launch/projects/EXP1/export?scope=report").status_code == 403


def test_launch_step_content_viewer_api(client, monkeypatch, tmp_path):
    root = tmp_path / "launch_content_root"
    proj_dir = root / "12. 双手柄牵引绳"
    (proj_dir / "图片" / "主图").mkdir(parents=True)
    (proj_dir / "批量上传").mkdir(parents=True)
    _make_launch_workbook(proj_dir / "DHL.xlsx", include_copy=True, include_pat=True)
    (proj_dir / "批量上传" / "LEASH.xlsm").write_bytes(b"xlsm")
    (proj_dir / "图片" / "主图" / "dhl.jpg").write_bytes(b"jpg")

    monkeypatch.setenv("PORTAL_LAUNCH_PRODUCTS_ROOT", str(root))
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    assert client.post(
        "/api/catalog/launch/projects",
        json={"code": "DHL", "name": "双手柄牵引绳", "folder": "12. 双手柄牵引绳", "init_workspace": False},
        headers={"X-Portal-Control": "1"},
    ).status_code == 201

    cstore = portal.app.state.catalog_service.store
    cstore.upsert_sp_rows("US", [{"msku": "DHL-BLK-M", "asin": "B0DHL001", "listing_status": "Active", "price": 24.99}])

    s2 = client.get("/api/catalog/launch/projects/DHL/steps/step2/content")
    assert s2.status_code == 200
    assert s2.json()["tables"][0]["name"] == "竞品"
    assert "B0COMP0001" in s2.json()["tables"][0]["rows"][0]

    s5 = client.get("/api/catalog/launch/projects/DHL/steps/step5/content")
    assert s5.status_code == 200
    assert [t["name"] for t in s5.json()["tables"]] == ["标题和亮点", "五点", "长描述", "ST"]

    s61 = client.get("/api/catalog/launch/projects/DHL/steps/step6_1/content")
    assert s61.status_code == 200
    assert s61.json()["tables"][0]["total_rows"] == 1
    assert s61.json()["files"] == [{"name": "LEASH.xlsm", "kind": "upload"}]

    assert client.get("/api/catalog/launch/projects/DHL/steps/bad_step/content").status_code == 400
    assert client.get("/api/catalog/launch/projects/NOPE/steps/step2/content").status_code == 404


def test_launch_step1_intake_sku_filter_and_step8_aplus(client, monkeypatch, tmp_path):
    import io
    import openpyxl
    root = tmp_path / "launch_s1_s8_root"
    proj_dir = root / "20. P型项圈粗"
    aplus_hq = proj_dir / "图片" / "A+" / "高清图片"
    aplus_hq.mkdir(parents=True)
    (proj_dir / "antigravity").mkdir(parents=True)

    # Workbook with trailing non-SKU notes below the SKU rows
    wb = openpyxl.Workbook()
    ws_sku = wb.active
    ws_sku.title = "SKU"
    ws_sku.append(["ASIN", "MSKU", "品名", "颜色", "尺寸"])
    ws_sku.append(["B0SC200001", "SC2-Orange-M", "SC2 Orange M", "Orange", "M"])
    ws_sku.append(["B0SC200002", "SC2-Green-L", "SC2 Green L", "Green", "L"])
    ws_sku.append([None, None, None, None, None])
    ws_sku.append([None, None, "尺寸", "内径最大cm", "多余部分cm"])
    ws_sku.append([None, None, "M", 56, 6])
    wb.save(proj_dir / "SC2.xlsx")
    wb.close()

    # Pre-filled Step 1 intake Excel
    wb_in = openpyxl.Workbook()
    ws_in = wb_in.active
    ws_in.title = "资料表"
    ws_in.append(["上新资料表（第 1 步，一次收齐）"])
    ws_in.append(["提示"])
    ws_in.append(["序号", "类别", "项", "级别", "说明 / 条件", "用在第几步", "填写", "核对提示（不用填）"])
    ws_in.append([1, "A 身份", "产品中文名 / 英文名", "必填", "", "全部", "P型项圈粗 / Rope Slip Collar", "已预填"])
    ws_in.append([10, "C 成本", "采购价", "必填", "", "4", "¥8.26", "来自 SC2.xlsx"])
    wb_in.save(proj_dir / "antigravity" / "第1步_上新资料表_SC2.xlsx")
    wb_in.close()

    # Step 8 A+ artifacts
    aplus_root = proj_dir / "图片" / "A+"
    (aplus_root / "_preview_desktop_waterfall.jpg").write_bytes(b"wf-pc")
    (aplus_root / "_preview_mobile_grid.jpg").write_bytes(b"wf-ph")
    (aplus_hq / "M1-Overview-pc.jpg").write_bytes(b"m1-pc")
    (aplus_hq / "M1-Overview-phone.jpg").write_bytes(b"m1-ph")
    (aplus_hq / "M4-01-Stopper-pc.jpg").write_bytes(b"m4-pc")
    (aplus_hq / "M4-01-Stopper-phone.jpg").write_bytes(b"m4-ph")
    (aplus_root / "上传清单.csv").write_text(
        "项目,模块顺序,类型,轮播标签,PC 2928×1200,手机 2400×1800,Alt Text（双端）,演示颜色,拟关联子 ASIN\n"
        "SC2 US,1,Premium Full Image,,M1-Overview-pc.jpg,M1-Overview-phone.jpg,Labrador wearing thick rope collar.,Green,B0SC200001 B0SC200002\n"
        "SC2 US,4,Premium Navigation Carousel,Stopper,M4-01-Stopper-pc.jpg,M4-01-Stopper-phone.jpg,Orange stopper detail.,Orange,B0SC200001\n"
        "SC2 US,7,Premium Q&A,,,,,见问答,\n",
        encoding="utf-8-sig",
    )
    (aplus_root / "模块与问答.md").write_text("# SC2 A+\n\nQ1: Is it reflective?\nA1: Yes.\n", encoding="utf-8")

    monkeypatch.setenv("PORTAL_LAUNCH_PRODUCTS_ROOT", str(root))
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    assert client.post(
        "/api/catalog/launch/projects",
        json={"code": "SC2", "name": "P型项圈粗", "folder": "20. P型项圈粗", "init_workspace": False},
        headers={"X-Portal-Control": "1"},
    ).status_code == 201

    # Step 1: SKU trailing rows filtered + intake preloaded from Excel + f01-f05 auto-prefill
    s1 = client.get("/api/catalog/launch/projects/SC2/steps/step1/content")
    assert s1.status_code == 200
    s1_body = s1.json()
    assert s1_body["tables"][0]["total_rows"] == 2
    assert s1_body["tables"][0]["skipped_rows"] == 2
    intake = s1_body["intake"]
    assert intake["total"] == 37
    # f01 (Excel), f02-f05 (立项预填), f10 (Excel) = 6
    assert intake["filled_total"] == 6
    assert intake["items"][0]["value"] == "P型项圈粗 / Rope Slip Collar"
    assert intake["items"][1]["value"] == "SC2"
    assert intake["items"][1]["updated_by"] == "立项预填"
    assert intake["source_file"] == "antigravity/第1步_上新资料表_SC2.xlsx"

    # Update intake via PUT -> merges 上新资料表 into SC2.xlsx before SKU while preserving SKU rows
    put_res = client.put(
        "/api/catalog/launch/projects/SC2/intake",
        json={"values": {"f02": "SC2", "f11": "M=60g, L=65g"}},
        headers={"X-Portal-Control": "1"},
    )
    assert put_res.status_code == 200
    assert put_res.json()["intake"]["filled_total"] == 7
    assert put_res.json()["synced_file"] == "SC2.xlsx (上新资料表)"
    wb_sc2 = openpyxl.load_workbook(proj_dir / "SC2.xlsx", read_only=True, data_only=True)
    assert wb_sc2.sheetnames == ["上新资料表", "SKU"]
    assert list(wb_sc2["SKU"].iter_rows(values_only=True))[1][1] == "SC2-Orange-M"
    wb_sc2.close()

    dl_in = client.get("/api/catalog/launch/projects/SC2/download/intake")
    assert dl_in.status_code == 200
    wb_dl = openpyxl.load_workbook(io.BytesIO(dl_in.content), read_only=True)
    assert "上新资料表" in wb_dl.sheetnames
    wb_dl.close()

    # Import modified .xlsx via POST /intake/import
    wb_imp = openpyxl.Workbook()
    ws_imp = wb_imp.active
    ws_imp.title = "资料表"
    ws_imp.append(["上新资料表"])
    ws_imp.append(["提示"])
    ws_imp.append(["序号", "类别", "项", "级别", "说明 / 条件", "用在第几步", "填写", "核对提示"])
    ws_imp.append([12, "C 成本", "包装长×宽×高（每个尺寸）", "必填", "", "4、6", "20*14*3cm", ""])
    buf_imp = io.BytesIO()
    wb_imp.save(buf_imp)
    wb_imp.close()
    imp_res = client.post(
        "/api/catalog/launch/projects/SC2/intake/import",
        content=buf_imp.getvalue(),
        headers={"X-Portal-Control": "1", "Content-Type": "application/octet-stream"},
    )
    assert imp_res.status_code == 200
    assert imp_res.json()["imported_count"] == 1
    assert imp_res.json()["synced_file"] == "SC2.xlsx (上新资料表)"
    assert imp_res.json()["intake"]["items"][11]["value"] == "20*14*3cm"

    bad_imp = client.post(
        "/api/catalog/launch/projects/SC2/intake/import",
        content=b"not-an-xlsx",
        headers={"X-Portal-Control": "1", "Content-Type": "application/octet-stream"},
    )
    assert bad_imp.status_code == 400

    # Step 8: structured A+ modules, waterfall previews, ASINs, Q&A, and artifact download
    s8 = client.get("/api/catalog/launch/projects/SC2/steps/step8/content")
    assert s8.status_code == 200
    ap = s8.json()["aplus"]
    assert ap["exists"] is True
    assert ap["stats"]["modules"] == 3
    assert ap["stats"]["pc_images"] == 2
    assert ap["stats"]["mobile_images"] == 2
    assert ap["stats"]["alt_filled"] == 2
    assert ap["asins"] == ["B0SC200001", "B0SC200002"]
    assert ap["desktop_waterfall"] == "A+/_preview_desktop_waterfall.jpg"
    assert ap["mobile_grid"] == "A+/_preview_mobile_grid.jpg"
    assert "Is it reflective?" in ap["qa_markdown"]

    art_csv = client.get("/api/catalog/launch/projects/SC2/download/artifact?kind=aplus&name=上传清单.csv")
    assert art_csv.status_code == 200
    assert "M1-Overview-pc.jpg" in art_csv.content.decode("utf-8-sig")

    # Step 8 HTML preview (fallback when 双端预览.html absent, then real file when present)
    hp_fallback = client.get("/api/catalog/launch/projects/SC2/aplus-preview/")
    assert hp_fallback.status_code == 200
    assert "text/html" in hp_fallback.headers.get("content-type", "")
    assert "M1-Overview-pc.jpg" in hp_fallback.text

    (aplus_root / "双端预览.html").write_text("<!DOCTYPE html><title>SC2 Preview</title><img src='高清图片/M1-Overview-pc.jpg'>", encoding="utf-8")
    hp_real = client.get("/api/catalog/launch/projects/SC2/aplus-preview/")
    assert hp_real.status_code == 200
    assert "SC2 Preview" in hp_real.text

    hp_img = client.get("/api/catalog/launch/projects/SC2/aplus-preview/高清图片/M1-Overview-pc.jpg")
    assert hp_img.status_code == 200
    assert hp_img.content == b"m1-pc"

    assert client.get("/api/catalog/launch/projects/SC2/aplus-preview/..%2FSC2.xlsx").status_code == 400

    # Category-aware hints in workbench
    from catalog.launch import resolve_project_category_profile
    pet_h = resolve_project_category_profile({"category": "Pet Supplies", "name": "Test"})
    assert pet_h and pet_h["id"] == "pet" and "step7" in pet_h["steps"]
    home_h = resolve_project_category_profile({"category": "Home & Kitchen", "name": "Cup"})
    assert home_h and home_h["id"] == "home_kitchen"
    assert resolve_project_category_profile({"category": "Office Electronics", "name": "Stand"}) is None


def test_next_scheduled_sync_at_beijing_schedule():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from catalog.routes import AUTO_SYNC_HOURS_BJ, next_scheduled_sync_at

    bj = ZoneInfo("Asia/Shanghai")
    assert AUTO_SYNC_HOURS_BJ == (3, 6, 9, 11, 13, 15, 17, 19, 21, 23)
    assert next_scheduled_sync_at(datetime(2026, 12, 15, 2, 59, tzinfo=bj)) == datetime(2026, 12, 15, 3, 0, tzinfo=bj)
    assert next_scheduled_sync_at(datetime(2026, 12, 15, 3, 0, tzinfo=bj)) == datetime(2026, 12, 15, 6, 0, tzinfo=bj)
    assert next_scheduled_sync_at(datetime(2026, 12, 15, 6, 30, tzinfo=bj)) == datetime(2026, 12, 15, 9, 0, tzinfo=bj)
    assert next_scheduled_sync_at(datetime(2026, 12, 15, 22, 41, tzinfo=bj)) == datetime(2026, 12, 15, 23, 0, tzinfo=bj)
    assert next_scheduled_sync_at(datetime(2026, 12, 15, 23, 5, tzinfo=bj)) == datetime(2026, 12, 16, 3, 0, tzinfo=bj)


def test_catalog_auto_sync_status_and_toggle(client, monkeypatch):
    monkeypatch.setattr(portal, "EXTRA_USERS", {"howgo04": "test-regular"})
    assert client.post("/api/auth/login", json={"username": "howgo04", "password": "test-regular"}).status_code == 200
    st = client.get("/api/catalog/sync/status")
    assert st.status_code == 200
    body = st.json()
    assert "latest_finished_at" in body
    assert body["auto_sync"]["timezone"] == "Asia/Shanghai"
    assert body["auto_sync"]["hours"] == [3, 6, 9, 11, 13, 15, 17, 19, 21, 23]
    assert body["auto_sync"]["enabled"] is True
    assert body["auto_sync"]["next_run_at"]

    # Non-admin cannot toggle auto sync
    assert client.post("/api/catalog/sync/auto", json={"enabled": False}, headers={"X-Portal-Control": "1"}).status_code == 403

    # Admin can pause and resume auto sync
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    paused = client.post("/api/catalog/sync/auto", json={"enabled": False}, headers={"X-Portal-Control": "1"})
    assert paused.status_code == 200
    assert paused.json()["auto_sync"]["enabled"] is False
    assert paused.json()["auto_sync"]["next_run_at"] is None

    resumed = client.post("/api/catalog/sync/auto", json={"enabled": True}, headers={"X-Portal-Control": "1"})
    assert resumed.status_code == 200
    assert resumed.json()["auto_sync"]["enabled"] is True
    assert resumed.json()["auto_sync"]["next_run_at"]


def test_catalog_charts_static_assets_served(client):
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200

    js_res = client.get("/console/static/catalog.js")
    assert js_res.status_code == 200
    assert "buildCatalogChartsSection" in js_res.text
    assert "buildTopBarCard" in js_res.text
    assert "buildBreakdownDonutCard" in js_res.text
    assert "buildQuadrantCard" in js_res.text

    css_res = client.get("/console/static/console.css")
    assert css_res.status_code == 200
    assert ".catalog-charts-panel" in css_res.text
    assert ".cat-quad-svg" in css_res.text
