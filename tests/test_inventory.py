"""Tests for Inventory Management parsers, store, API routes, and Console UI integration."""
from __future__ import annotations

import json
import pytest

from inventory import InventoryService, InventoryStore
from inventory.parsers import (
    detect_storage_csv_kind,
    parse_ais_csv,
    parse_inventory_planning_tsv,
    parse_msf_csv,
    parse_umsf_comparison_csv,
    read_csv_headers,
)


@pytest.fixture
def storage_dir(tmp_path, monkeypatch):
    import portal

    sdir = tmp_path / "storage_fees"
    sdir.mkdir(parents=True, exist_ok=True)
    inv_store = InventoryStore(sqlite_path=tmp_path / "test-runtime" / "inventory_case.sqlite3")
    cat_store = portal.app.state.catalog_service.store
    monkeypatch.setattr(
        portal.app.state,
        "inventory_service",
        InventoryService(inv_store, catalog_store=cat_store, storage_dirs={"US": str(sdir)}),
    )
    return sdir


def test_parse_inventory_planning_tsv_and_ais_forecast():
    tsv = (
        "snapshot-date\tsku\tfnsku\tasin\tproduct-name\tavailable\tinbound-quantity\t"
        "inbound-working\tinbound-shipped\tinbound-received\tTotal Reserved Quantity\t"
        "unfulfillable-quantity\tpending-removal-quantity\tInventory Supply at FBA\t"
        "inv-age-0-to-30-days\tinv-age-31-to-60-days\tinv-age-61-to-90-days\tinv-age-0-to-90-days\t"
        "inv-age-91-to-180-days\tinv-age-181-to-270-days\tinv-age-271-to-365-days\t"
        "inv-age-366-to-455-days\tinv-age-456-plus-days\t"
        "days-of-supply\thistorical-days-of-supply\tfba-inventory-level-health-status\t"
        "Exempted from Low-Inventory-Level fee?\tLow-Inventory-Level fee applied in current week?\t"
        "estimated-excess-quantity\trecommended-action\testimated-storage-cost-next-month\t"
        "quantity-to-be-charged-ais-181-210-days\testimated-ais-181-210-days\t"
        "quantity-to-be-charged-ais-366-455-days\testimated-ais-366-455-days\t"
        "units-shipped-t7\tunits-shipped-t30\n"
        "2026-12-15\tHG-001\tX001\tB001\tDog Toy\t50\t20\t5\t10\t5\t4\t1\t0\t74\t"
        "20\t10\t5\t35\t10\t3\t2\t4\t1\t"
        "45\t21.5\tLow stock\tNo\tYes\t"
        "12\tAdvertise listing\t18.50\t"
        "3\t1.25\t4\t3.75\t"
        "7\t30\n"
        "2026-12-15\tamzn.gr.HG-001\tX001R\tB001\tUsed\t1\t0\t0\t0\t0\t0\t0\t0\t1\t"
        "1\t0\t0\t1\t0\t0\t0\t0\t0\t10\t\t\t\t\t0\t\t0\t0\t0\t0\t0\t0\t0\n"
    )
    rows = parse_inventory_planning_tsv(tsv, marketplace="US")
    assert len(rows) == 1
    r = rows[0]
    assert r["msku"] == "HG-001"
    assert r["available"] == 50
    assert r["inbound_quantity"] == 20
    assert r["age_366_455"] == 4
    assert r["age_456_plus"] == 1
    assert r["est_storage_cost_next_month"] == 18.50
    assert r["est_ais_total"] == 5.00
    bd = json.loads(r["est_ais_breakdown_json"])
    assert bd["181-210"] == {"qty": 3, "amount": 1.25}
    assert bd["366-455"] == {"qty": 4, "amount": 3.75}


def test_parse_msf_cp1252_and_merge_with_ais(tmp_path):
    # Contains cp1252 degree symbol 0xb0 ('360°') across two fulfillment centers
    msf_text = (
        '"asin","fnsku","product_name","fulfillment_center","country_code","item_volume",'
        '"product_size_tier","average_quantity_on_hand","average_quantity_pending_removal",'
        '"estimated_total_item_volume","month_of_charge","storage_utilization_ratio","base_rate",'
        '"est_base_msf","est_sus","currency","estimated_monthly_storage_fee"\n'
        '"B001","X001","Leash 360° Swivel","\'VGT1\'","US","0.05","Standard-Size","10.0","0","0.5","2026-10","13.8","2.4","1.20","0.0","USD","1.20"\n'
        '"B001","X001","Leash 360° Swivel","\'XEW5\'","US","0.05","Standard-Size","20.0","0","1.0","2026-10","13.8","2.4","2.40","0.0","USD","2.40"\n'
    )
    msf_raw = msf_text.encode("cp1252")
    assert detect_storage_csv_kind(read_csv_headers(msf_raw), "月仓储费报告-202610.csv") == "msf"
    msf_rows = parse_msf_csv(msf_raw, filename="月仓储费报告-202610.csv", marketplace="US")
    assert len(msf_rows) == 1
    assert msf_rows[0]["month_of_charge"] == "2026-10"
    assert msf_rows[0]["fc_count"] == 2
    assert msf_rows[0]["est_base_msf"] == 3.60

    ais_raw = (
        '"snapshot-date","sku","fnsku","asin","product-name","condition","per-unit-volume","currency","volume-unit","country","qty-charged","amount-charged","surcharge-age-tier","rate-surcharge"\n'
        '"2026-10-15T09:00:00+00:00","HG-001","X001","B001","Leash","New","0.05","USD","cubic_feet","US","2","0.50","211-240","0.25"\n'
        '"2026-10-15T09:00:00+00:00","HG-001","X001","B001","Leash","New","0.05","USD","cubic_feet","US","3","1.50","366-455","0.50"\n'
    ).encode("utf-8-sig")
    assert detect_storage_csv_kind(read_csv_headers(ais_raw), "超龄库存附加费报告-202610.csv") == "ais"
    ais_rows = parse_ais_csv(ais_raw, filename="超龄库存附加费报告-202610.csv", marketplace="US")
    assert len(ais_rows) == 1
    assert ais_rows[0]["ais_qty"] == 5
    assert ais_rows[0]["ais_amount"] == 2.00

    store = InventoryStore(sqlite_path=tmp_path / "inv.sqlite3")
    # Import AIS first, then MSF, and verify both sides are preserved and total_fee = 3.60 + 2.00
    store.upsert_ais_rows("US", ais_rows, source_file="ais.csv")
    store.upsert_msf_rows("US", msf_rows, source_file="msf.csv")
    res = store.query_storage_fees(marketplace="US")
    assert len(res["monthly_trend"]) == 1
    assert res["monthly_trend"][0]["total_fee"] == 5.60
    assert res["top_skus"][0]["msku"] == "HG-001"
    assert res["top_skus"][0]["ais_qty"] == 5


def test_parse_umsf_comparison_csv(tmp_path):
    raw = (
        "month_of_charge,fnsku,msku,asin,product_name,item_volume,product_size_tier,"
        "average_quantity_on_hand,est_base_msf,est_sus,ais_amount_charged_181To210,"
        "umsf_qty_0To180,umsf_rate_0To180,umsf_amount_0To180,"
        "umsf_qty_181To210,umsf_rate_181To210,umsf_amount_181To210,"
        "fulfillment_center_count,umsf_total,current_total,delta_total,delta_total_pct,current_per_unit,umsf_per_unit,delta_per_unit\n"
        "2026-07-01,X001,HG-001,B001,Toy,0.10,Standard-Size,20.0,3.00,0.00,2.00,15.0,0.20,3.00,5.0,0.60,3.00,12,6.00,5.00,1.00,0.20,0.25,0.30,0.05\n"
    ).encode("utf-8")
    assert detect_storage_csv_kind(read_csv_headers(raw), "usf-comparison-report.csv") == "umsf_comparison"
    rows = parse_umsf_comparison_csv(raw, marketplace="US")
    assert len(rows) == 1
    assert rows[0]["month_of_charge"] == "2026-07"
    assert rows[0]["aged_qty_181_plus"] == 5.0
    assert rows[0]["delta_total"] == 1.00


def test_inventory_api_requires_auth(client):
    assert client.get("/api/inventory/overview").status_code == 401
    assert client.get("/api/inventory/storage-fees").status_code == 401
    assert client.post("/api/inventory/sync-planning", json={"marketplace": "US"}).status_code == 401
    assert client.get("/api/inventory/restock").status_code == 401
    assert client.put("/api/inventory/restock/settings", json={"marketplace": "US"}).status_code == 401
    assert client.put(
        "/api/inventory/restock/item",
        json={"marketplace": "US", "plan_code": "2026-12", "msku": "SKU-1"},
    ).status_code == 401


def test_inventory_api_permissions_and_console_ui(authenticated_client, storage_dir):
    # Legacy manual import endpoint is removed -> 404/405
    old_res = authenticated_client.post(
        "/api/inventory/storage-fees/import-dir",
        json={"directory": str(storage_dir)},
        headers={"x-portal-control": "1"},
    )
    assert old_res.status_code in (404, 405)

    # 1. Drop MSF CSV into directory and load storage-fees -> auto-scans and imports
    (storage_dir / "月仓储费报告-202611.csv").write_text(
        '"asin","fnsku","product_name","fulfillment_center","country_code","item_volume","product_size_tier","average_quantity_on_hand","average_quantity_pending_removal","estimated_total_item_volume","month_of_charge","storage_utilization_ratio","base_rate","est_base_msf","est_sus","currency","estimated_monthly_storage_fee"\n'
        '"B001","X001","Toy","\'VGT1\'","US","0.1","Standard-Size","10","0","1.0","2026-11","12.0","2.4","2.40","0.0","USD","2.40"\n'
        '"B002","X002","Leash","\'VGT1\'","US","0.1","Standard-Size","5","0","0.5","2026-11","12.0","2.4","1.20","0.0","USD","1.20"\n',
        encoding="utf-8",
    )
    sf1 = authenticated_client.get("/api/inventory/storage-fees?marketplace=US")
    assert sf1.status_code == 200
    d1 = sf1.json()
    assert d1["source"]["exists"] is True
    assert d1["source"]["files_imported"] == 1
    assert d1["summary"]["latest_month"] == "2026-11"
    assert d1["summary"]["latest_total"] == 3.60

    # 2. Rescan with no changes -> 0 files imported
    sf2 = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&rescan=1")
    assert sf2.status_code == 200
    assert sf2.json()["source"]["files_imported"] == 0

    # 3. Drop new AIS CSV -> rescan picks up only the new file and merges into 2026-11
    (storage_dir / "超龄库存附加费报告-202611.csv").write_text(
        '"snapshot-date","sku","fnsku","asin","product-name","condition","per-unit-volume","currency","volume-unit","country","qty-charged","amount-charged","surcharge-age-tier","rate-surcharge"\n'
        '"2026-11-15T09:00:00+00:00","HG-001","X001","B001","Toy","New","0.1","USD","cubic_feet","US","2","1.10","211-240","0.55"\n',
        encoding="utf-8-sig",
    )
    sf3 = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&rescan=1")
    assert sf3.status_code == 200
    d3 = sf3.json()
    assert d3["source"]["files_imported"] == 1
    assert d3["summary"]["latest_total"] == 4.70
    assert d3["summary"]["latest_msf_total"] == 3.60
    assert d3["summary"]["latest_ais_amount"] == 1.10

    # 4. Separate fee_type=msf and fee_type=ais queries
    msf_only = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&fee_type=msf").json()
    assert {r["fnsku"] for r in msf_only["top_skus"]} == {"X001", "X002"}

    ais_only = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&fee_type=ais").json()
    assert [r["fnsku"] for r in ais_only["top_skus"]] == ["X001"]

    exp = authenticated_client.get("/api/inventory/export?tab=storage_fees&fee_type=ais&marketplace=US")
    assert exp.status_code == 200
    assert "X001" in exp.text
    assert "X002" not in exp.text

    # 5. Multi-dimensional rollup: parent_asin, size_tier, and breakdowns
    import portal
    portal.app.state.catalog_service.store.upsert_sp_rows("US", [
        {"msku": "HG-001", "asin": "B001", "parent_asin": "B0PARENT1", "fnsku": "X001", "title": "Toy 1"},
        {"msku": "HG-002", "asin": "B002", "parent_asin": "B0PARENT1", "fnsku": "X002", "title": "Toy 2"},
    ])
    portal.app.state.inventory_service.store.upsert_planning_rows("US", [{
        "marketplace": "US",
        "msku": "HG-001",
        "fnsku": "X001",
        "asin": "B001",
        "snapshot_date": "2026-12-10",
        "available": 30,
        "reserved_total": 8,
        "unfulfillable_quantity": 2,
        "pending_removal_quantity": 5,
        "inbound_quantity": 12,
        "age_181_270": 4,
    }])
    pa_res = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&group_by=parent_asin").json()
    assert pa_res["group_by"] == "parent_asin"
    assert pa_res["total_groups"] == 1
    grp = pa_res["groups"][0]
    assert grp["group_key"] == "B0PARENT1"
    assert grp["sku_count"] == 2
    assert grp["msf_total"] == 3.60
    assert grp["ais_amount"] == 1.10
    assert grp["total_fee"] == 4.70
    assert grp["share_pct"] == 100.0
    assert len(grp["children"]) == 2
    assert pa_res["breakdowns"]["by_size_tier"][0]["key"] == "Standard-Size"
    assert pa_res["breakdowns"]["by_age_tier"][0]["tier"] == "211-240"
    assert len(pa_res["breakdowns"]["by_product_line"]) >= 1
    assert len(pa_res["breakdowns"]["by_top_sku"]) == 2
    assert pa_res["breakdowns"]["by_top_sku"][0]["key"] == "HG-001"
    assert grp["fee_per_unit_month"] is not None
    assert grp["diagnosis"] in ("aged_watch", "aged_bleed", "urgent_clear", "oversize_watch", "healthy")
    assert len(pa_res["insights"]) >= 2
    assert {"tone", "title", "detail"}.issubset(pa_res["insights"][0].keys())
    assert pa_res["summary"]["live_snapshot_date"] == "2026-12-10"
    assert grp["live_billable_stock"] == 40
    assert grp["live_aged_181"] == 4

    st_res = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&group_by=size_tier&size_tier=Oversize").json()
    assert st_res["total_groups"] == 0
    st_res2 = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&group_by=size_tier&size_tier=Standard-Size").json()
    assert st_res2["total_groups"] == 1
    q_res = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&q=X002").json()
    assert q_res["monthly_trend"][0]["total_fee"] == 1.20
    assert q_res["summary"]["latest_total"] == 1.20

    age_res = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&age_tier=211-240").json()
    assert age_res["total_skus"] == 1
    assert age_res["top_skus"][0]["fnsku"] == "X001"
    age_empty = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&age_tier=456%2B").json()
    assert age_empty["total_skus"] == 0

    diag_res = authenticated_client.get("/api/inventory/storage-fees?marketplace=US&diagnosis=healthy").json()
    assert diag_res["total_skus"] == 1
    assert diag_res["top_skus"][0]["fnsku"] == "X002"
    assert diag_res["monthly_trend"][0]["total_fee"] == 1.20

    # Console HTML includes inventory nav, submenu, and assets
    html = authenticated_client.get("/console/").text
    assert 'data-view="inventory"' in html
    assert 'id="submenu-inventory"' in html
    assert 'data-subtab="overview"' in html
    assert 'data-subtab="restock"' in html
    assert 'data-subtab="storage_fees"' in html
    assert "inventory.css" in html
    assert "inventory.js" in html


def test_storage_fees_returns_all_product_lines_without_truncation(tmp_path):
    from catalog.store import CatalogStore
    from inventory.store import InventoryStore

    cat = CatalogStore(sqlite_path=tmp_path / "cat.sqlite3")
    inv = InventoryStore(sqlite_path=tmp_path / "inv.sqlite3")

    cat_rows = []
    msf_rows = []
    for i in range(1, 9):
        msku = f"SKU-PL-{i}"
        cat_rows.append({"msku": msku, "asin": f"B0PL{i:05d}", "product_line": f"Line{i}"})
        msf_rows.append({
            "marketplace": "US",
            "month_of_charge": "2026-11",
            "fnsku": f"FNPL{i:04d}",
            "asin": f"B0PL{i:05d}",
            "msku": msku,
            "product_name": f"Product {i}",
            "product_size_tier": "Standard-Size",
            "est_base_msf": float(i),
            "est_sus": 0.0,
            "total_fee": float(i),
        })
    cat.upsert_sp_rows("US", cat_rows)
    for r in cat_rows:
        cat.update_manual_meta("US", r["msku"], {"product_line": r["product_line"]}, "test")
    inv.upsert_msf_rows("US", msf_rows, source_file="msf.csv")

    res = inv.query_storage_fees(cat, marketplace="US")
    lines = res["breakdowns"]["by_product_line"]
    assert len(lines) == 8
    assert [x["key"] for x in lines] == [f"Line{i}" for i in range(8, 0, -1)]
    assert all(x["key"] != "__other__" for x in lines)


def test_secondary_fnsku_does_not_borrow_msku_or_live_stock(tmp_path):
    from catalog.store import CatalogStore
    from inventory.store import InventoryStore

    cat = CatalogStore(sqlite_path=tmp_path / "cat.sqlite3")
    inv = InventoryStore(sqlite_path=tmp_path / "inv.sqlite3")

    cat.upsert_sp_rows("US", [
        {"msku": "HG-001", "asin": "B001", "parent_asin": "B0PARENT1", "fnsku": "X001", "title": "Toy 1"},
    ])
    cat.update_manual_meta("US", "HG-001", {"lifecycle": "mature"}, "test")
    inv.upsert_msf_rows("US", [
        {
            "marketplace": "US",
            "month_of_charge": "2026-11",
            "fnsku": "X001",
            "asin": "B001",
            "product_name": "Toy 1",
            "product_size_tier": "Standard-Size",
            "est_base_msf": 2.00,
            "est_sus": 0.0,
            "total_fee": 2.00,
        },
        {
            "marketplace": "US",
            "month_of_charge": "2026-11",
            "fnsku": "X001_ALT",
            "asin": "B001",
            "msku": "amzn.gr.HG-001-abc-LN",
            "product_name": "Toy 1",
            "product_size_tier": "Standard-Size",
            "est_base_msf": 0.50,
            "est_sus": 0.0,
            "total_fee": 0.50,
        },
        {
            "marketplace": "US",
            "month_of_charge": "2026-11",
            "fnsku": "X001_VG",
            "asin": "B001",
            "msku": "amzn.gr.HG-001-xyz-VG",
            "product_name": "Toy 1",
            "product_size_tier": "Standard-Size",
            "est_base_msf": 0.25,
            "est_sus": 0.0,
            "total_fee": 0.25,
        },
    ], source_file="msf.csv")
    inv.upsert_planning_rows("US", [{
        "marketplace": "US",
        "msku": "HG-001",
        "fnsku": "X001",
        "asin": "B001",
        "snapshot_date": "2026-12-10",
        "available": 30,
    }])

    res = inv.query_storage_fees(cat, marketplace="US", group_by="parent_asin")
    by_fn = {r["fnsku"]: r for r in res["top_skus"]}
    assert by_fn["X001"]["msku"] == "HG-001"
    assert by_fn["X001"]["is_refurbished"] is False
    assert by_fn["X001"]["condition"] == "New"
    assert by_fn["X001"]["live_billable_stock"] == 30
    assert by_fn["X001_ALT"]["is_refurbished"] is True
    assert by_fn["X001_ALT"]["condition"] == "Used - Like New"
    assert by_fn["X001_ALT"]["live_billable_stock"] is None
    assert by_fn["X001_VG"]["condition"] == "Used - Very Good"
    assert res["groups"][0]["live_billable_stock"] == 30
    assert {c["key"] for c in res["breakdowns"]["by_condition"]} == {"New", "Used - Like New", "Used - Very Good"}

    no_ref = inv.query_storage_fees(cat, marketplace="US", refurbished="exclude")
    assert [r["fnsku"] for r in no_ref["top_skus"]] == ["X001"]
    only_ref = inv.query_storage_fees(cat, marketplace="US", refurbished="only")
    assert {r["fnsku"] for r in only_ref["top_skus"]} == {"X001_ALT", "X001_VG"}
    ln_res = inv.query_storage_fees(cat, marketplace="US", condition="Used - Like New")
    assert [r["fnsku"] for r in ln_res["top_skus"]] == ["X001_ALT"]


def test_compute_restock_row_formulas():
    from inventory.store import compute_restock_row

    # 30D=300 -> 10/d, 14D=280 -> 20/d, 7D=70 -> 10/d
    # weighted(0.3,0.3,0.4) = 10*0.3 + 20*0.3 + 10*0.4 = 13.0/d
    # max = 20.0/d
    w = compute_restock_row(
        sales_30d=300, sales_14d=280, sales_7d=70,
        available=100, inbound_quantity=50, reserved_total=20,
        carryover_pending=30, final_ship_qty=None, shipped_this_week=100,
        target_days=80, weight_30d=0.3, weight_14d=0.3, weight_7d=0.4,
        growth_factor=1.0, daily_basis="weighted",
    )
    assert w["daily_30d"] == 10.0
    assert w["daily_14d"] == 20.0
    assert w["daily_7d"] == 10.0
    assert w["daily_weighted"] == 13.0
    assert w["daily_max"] == 20.0
    assert w["total_fba"] == 170
    assert w["target_stock"] == 1040.0
    # 1040 - 30 - 170 = 840
    assert w["suggested_qty"] == 840
    assert w["remaining_to_ship"] == -100

    p = compute_restock_row(
        sales_30d=300, sales_14d=280, sales_7d=70,
        available=100, inbound_quantity=50, reserved_total=20,
        carryover_pending=30, final_ship_qty=None,
        planned_ship_qty=300, shipped_this_month=100,
        target_days=80, weight_30d=0.3, weight_14d=0.3, weight_7d=0.4,
        growth_factor=1.0, daily_basis="weighted",
    )
    assert p["remaining_to_ship"] == 200

    # max_of_both + growth_factor=1.2 -> 20 * 1.2 = 24/d -> 24 * 80 = 1920
    m = compute_restock_row(
        sales_30d=300, sales_14d=280, sales_7d=70,
        available=100, inbound_quantity=50, reserved_total=20,
        carryover_pending=30, final_ship_qty=500, shipped_this_week=120,
        target_days=80, weight_30d=0.3, weight_14d=0.3, weight_7d=0.4,
        growth_factor=1.2, daily_basis="max_of_both",
    )
    assert m["base_daily_sales"] == 20.0
    assert m["adj_daily_sales"] == 24.0
    assert m["target_stock"] == 1920.0
    assert m["suggested_qty"] == 1720
    assert m["remaining_to_ship"] == 380


def test_restock_aged_181_guard():
    from inventory.store import compute_restock_row

    # Guard off (default): keeps raw suggested_qty even when aged_181_plus is high
    off_row = compute_restock_row(
        sales_30d=6, sales_14d=3, sales_7d=1,
        available=13, inbound_quantity=0, reserved_total=0,
        aged_181_plus=13, aged_guard_enabled=False,
        target_days=80,
    )
    assert off_row["aged_181_plus"] == 13
    assert off_row["aged_181_pct"] == 100.0
    assert off_row["aged_blocked"] is False
    assert off_row["suggested_qty"] > 0

    # Guard on: 13 >= 5, 100% >= 30%, DOS >= 30 -> blocked to 0
    on_row = compute_restock_row(
        sales_30d=6, sales_14d=3, sales_7d=1,
        available=13, inbound_quantity=0, reserved_total=0,
        aged_181_plus=13, aged_guard_enabled=True,
        aged_min_qty=5, aged_min_pct=30.0, aged_min_dos=30.0,
        target_days=80,
    )
    assert on_row["aged_blocked"] is True
    assert on_row["raw_suggested_qty"] > 0
    assert on_row["suggested_qty"] == 0

    # Guard on but aged qty < 5 -> NOT blocked
    small_qty = compute_restock_row(
        sales_30d=30, sales_14d=14, sales_7d=7,
        available=10, inbound_quantity=0, reserved_total=0,
        aged_181_plus=2, aged_guard_enabled=True,
        aged_min_qty=5, aged_min_pct=30.0, aged_min_dos=30.0,
        target_days=80,
    )
    assert small_qty["aged_blocked"] is False
    assert small_qty["suggested_qty"] > 0

    # Guard on but DOS < 30 -> NOT blocked
    low_dos = compute_restock_row(
        sales_30d=30, sales_14d=14, sales_7d=7,
        available=10, inbound_quantity=0, reserved_total=0,
        aged_181_plus=10, aged_guard_enabled=True,
        aged_min_qty=5, aged_min_pct=30.0, aged_min_dos=30.0,
        target_days=80,
    )
    assert low_dos["est_dos_total"] == 10.0
    assert low_dos["aged_blocked"] is False
    assert low_dos["suggested_qty"] > 0


def test_restock_api_end_to_end(authenticated_client):
    # Missing x-portal-control header -> 403
    assert authenticated_client.put(
        "/api/inventory/restock/settings",
        json={"marketplace": "US", "plan_code": "2026-12", "target_days": 80},
    ).status_code == 403

    app = authenticated_client.app
    inv_store = app.state.inventory_service.store
    cat_store = app.state.inventory_service.catalog_store

    cat_store.upsert_sp_rows("US", [
        {"msku": "SKU-RS-1", "asin": "B0RS00001", "fnsku": "X00RS01", "title": "Leash Black", "listing_status": "active"},
        {"msku": "SKU-RS-2", "asin": "B0RS00002", "fnsku": "X00RS02", "title": "Leash Pink", "listing_status": "active"},
    ])
    cat_store.upsert_period_metrics("US", "30d", [
        {"msku": "SKU-RS-1", "sales": 300},
        {"msku": "SKU-RS-2", "sales": 60},
    ])
    cat_store.upsert_period_metrics("US", "14d", [
        {"msku": "SKU-RS-1", "sales": 140},
        {"msku": "SKU-RS-2", "sales": 14},
    ])
    cat_store.upsert_period_metrics("US", "7d", [
        {"msku": "SKU-RS-1", "sales": 70},
        {"msku": "SKU-RS-2", "sales": 7},
    ])
    inv_store.upsert_planning_rows("US", [
        {
            "msku": "SKU-RS-1", "fnsku": "X00RS01", "asin": "B0RS00001",
            "available": 100, "inbound_quantity": 50, "reserved_total": 20,
            "units_shipped_t30": 300, "units_shipped_t7": 70,
        },
        {
            "msku": "SKU-RS-2", "fnsku": "X00RS02", "asin": "B0RS00002",
            "available": 300, "inbound_quantity": 0, "reserved_total": 0,
            "units_shipped_t30": 60, "units_shipped_t7": 7,
        },
    ])

    # Save settings for 2026-12
    s_res = authenticated_client.put(
        "/api/inventory/restock/settings",
        json={
            "marketplace": "US",
            "plan_code": "2026-12",
            "target_days": 80,
            "weight_30d": 0.3,
            "weight_14d": 0.3,
            "weight_7d": 0.4,
            "growth_factor": 1.0,
            "daily_basis": "weighted",
        },
        headers={"x-portal-control": "1"},
    )
    assert s_res.status_code == 200
    assert s_res.json()["settings"]["target_days"] == 80

    # Save single item & batch items
    i_res = authenticated_client.put(
        "/api/inventory/restock/item",
        json={
            "marketplace": "US",
            "plan_code": "2026-12",
            "msku": "SKU-RS-1",
            "carryover_pending": 30,
            "final_ship_qty": 600,
            "shipped_this_week": 200,
            "note": "先发200",
        },
        headers={"x-portal-control": "1"},
    )
    assert i_res.status_code == 200
    assert i_res.json()["saved"] == 1

    b_res = authenticated_client.put(
        "/api/inventory/restock/items",
        json={
            "marketplace": "US",
            "plan_code": "2026-12",
            "items": [
                {"msku": "SKU-RS-2", "carryover_pending": 0, "final_ship_qty": None, "shipped_this_week": 0, "note": "库存充足"},
            ],
        },
        headers={"x-portal-control": "1"},
    )
    assert b_res.status_code == 200
    assert b_res.json()["saved"] == 1

    # Query restock (scope=all includes synthetic non-template SKUs)
    q_res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12&scope=all")
    assert q_res.status_code == 200
    data = q_res.json()
    assert data["plan_code"] == "2026-12"
    assert "2026-12" in data["available_plans"]
    by_m = {it["msku"]: it for it in data["items"]}
    it1 = by_m["SKU-RS-1"]
    assert it1["sales_30d"] == 300
    assert it1["sales_14d"] == 140
    assert it1["sales_7d"] == 70
    assert it1["total_fba"] == 170
    # 10/d * 80 - 30 - 170 = 600
    assert it1["suggested_qty"] == 600
    assert it1["final_ship_qty"] == 600
    assert it1["shipped_this_month"] == 0
    assert it1["remaining_to_ship"] == 600
    assert it1["note"] == "先发200"

    # CSV export
    exp = authenticated_client.get("/api/inventory/export?tab=restock&marketplace=US&plan_code=2026-12&scope=all")
    assert exp.status_code == 200
    assert "text/csv" in exp.headers.get("content-type", "")
    csv_text = exp.content.decode("utf-8-sig")
    assert "人工定稿发货量" in csv_text
    assert "SKU-RS-1" in csv_text
    assert "先发200" in csv_text


def test_restock_us2612_template_and_default_order(authenticated_client):
    app = authenticated_client.app
    inv_store = app.state.inventory_service.store
    cat_store = app.state.inventory_service.catalog_store

    # Seed planning & period sales for the first US2612 SKU (9N-QRYJ-LDMM / B0D6FW6XSN)
    cat_store.upsert_sp_rows("US", [
        {"msku": "9N-QRYJ-LDMM", "asin": "B0D6FW6XSN", "fnsku": "X0049QBNVR", "title": "SL MultiColor 5.5FT"},
    ])
    cat_store.upsert_period_metrics("US", "30d", [{"msku": "9N-QRYJ-LDMM", "sales": 120}])
    cat_store.upsert_period_metrics("US", "14d", [{"msku": "9N-QRYJ-LDMM", "sales": 56}])
    cat_store.upsert_period_metrics("US", "7d", [{"msku": "9N-QRYJ-LDMM", "sales": 28}])
    inv_store.upsert_planning_rows("US", [
        {
            "msku": "9N-QRYJ-LDMM", "fnsku": "X0049QBNVR", "asin": "B0D6FW6XSN",
            "available": 100, "inbound_quantity": 50, "reserved_total": 10,
        },
    ])

    res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12")
    assert res.status_code == 200
    data = res.json()
    assert data["scope"] == "template"
    assert data["template_count"] == 262
    assert data["total"] == 262
    items = data["items"]
    assert len(items) == 262

    # Exact US2612 order check: first, second, newly added P型项圈2, and last
    assert items[0]["sort_order"] == 1
    assert items[0]["msku"] == "9N-QRYJ-LDMM"
    assert items[0]["asin"] == "B0D6FW6XSN"
    assert items[0]["product_code"] == "SL"
    assert items[0]["product_line"] == "P绳"
    assert items[0]["local_name"] == "多巴胺"
    assert items[0]["planned_ship_qty"] == 60
    assert data["summary"]["total_planned_ship_qty"] == 3510
    assert data["summary"]["planned_ship_skus"] == 97
    assert items[0]["total_fba"] == 160
    assert items[0]["sales_30d"] == 120
    assert items[0]["sales_14d"] == 56
    assert items[0]["sales_7d"] == 28

    assert items[1]["sort_order"] == 2
    assert items[1]["msku"] == "HG-US-Leash-GN"
    assert items[1]["asin"] == "B0DGKXLZDV"

    assert any(it["msku"] == "SC2-Orange-M" and it["asin"] == "B0HTQ9XDS7" for it in items)
    assert items[-1]["sort_order"] == 262
    assert items[-1]["msku"] == "HG-bottle24-Yellow-L"
    assert items[-1]["asin"] == "B0CZL559DB"
    assert items[-1]["product_line"] == "水杯"

    # Product line facets merge 新P绳/老P绳 -> P绳 with SL/DL/DSL suffixes
    pl_opts = data["facets"]["product_line_options"]
    pl_labels = {o["value"]: o["label"] for o in pl_opts}
    assert "新P绳" not in pl_labels
    assert "老P绳" not in pl_labels
    assert pl_labels["P绳"] == "P绳 (SL)"
    assert pl_labels["双头绳"] == "双头绳 (DL)"
    assert pl_labels["双头P绳"] == "双头P绳 (DSL)"

    sl_res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12&product_line=P绳").json()
    assert sl_res["total"] == 33
    assert all(it["product_code"] == "SL" for it in sl_res["items"])

    # Filter: suggested_qty > planned_ship_qty
    ex_res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12&only_exceed_plan=1").json()
    assert ex_res["total"] >= 1
    assert all(it["suggested_qty"] > it["planned_ship_qty"] for it in ex_res["items"])

    # Split filters: only_need_restock vs only_remaining_to_ship
    need_res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12&only_need_restock=1").json()
    assert need_res["total"] >= 1
    assert all(it["suggested_qty"] > 0 for it in need_res["items"])

    rem_res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12&only_remaining_to_ship=1").json()
    assert rem_res["total"] >= 1
    assert all(it["remaining_to_ship"] > 0 for it in rem_res["items"])

    both_res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12&only_need_restock=1&only_remaining_to_ship=1").json()
    assert all(it["suggested_qty"] > 0 and it["remaining_to_ship"] > 0 for it in both_res["items"])

    # CSV export follows the same US2612 order
    exp = authenticated_client.get("/api/inventory/export?tab=restock&marketplace=US&plan_code=2026-12")
    assert exp.status_code == 200
    lines = exp.content.decode("utf-8-sig").splitlines()
    assert len(lines) == 263
    assert "本月计划发货" in lines[0]
    assert "上期剩余待发" not in lines[0]
    assert "本周已发量" not in lines[0]
    assert "9N-QRYJ-LDMM" in lines[1]
    assert "HG-bottle24-Yellow-L" in lines[-1]


def test_restock_uk_de_short_names_and_blank_fallback(authenticated_client):
    app = authenticated_client.app
    inv_store = app.state.inventory_service.store

    inv_store.upsert_planning_rows("UK", [
        {
            "msku": "9N-QRYJ-LDMM",
            "fnsku": "X0022WJ5AX",
            "asin": "B0D6FW6XSN",
            "product_name": "HOWGO Very Long English Title That Should Not Appear In Item Name Column",
            "available": 80,
        },
        {
            "msku": "5A-HTMM-Z9GI",
            "fnsku": "X00RAIN01",
            "asin": "B0CGX5NSR9",
            "product_name": "HOWGO Dog Raincoat Adjustable Pet Waterproof Windproof Jacket",
            "available": 20,
        },
    ])
    inv_store.upsert_planning_rows("DE", [
        {
            "msku": "9N-QRYJ-LDMM",
            "fnsku": "X0022WJ5AX",
            "asin": "B0D6FW6XSN",
            "product_name": "Howgo Sehr Langer Deutscher Titel",
            "available": 40,
        },
        {
            "msku": "5A-HTMM-Z9GI",
            "fnsku": "X00RAIN01",
            "asin": "B0CGX5NSR9",
            "product_name": "HOWGO Hunde-Regenmantel wasserdicht",
            "available": 10,
        },
    ])

    for mkt in ("UK", "DE"):
        res = authenticated_client.get(f"/api/inventory/restock?marketplace={mkt}&plan_code=2026-12")
        assert res.status_code == 200
        items = res.json()["items"]
        assert [it["msku"] for it in items] == ["9N-QRYJ-LDMM", "5A-HTMM-Z9GI"]
        assert items[0]["fnsku"] == "X0022WJ5AX"
        assert items[0]["product_code"] == "SL"
        assert items[0]["item_name"] == "SL MultiColor 5.5FT"
        assert items[0]["sort_order"] == 1
        assert items[1]["item_name"] == ""
        assert items[1]["product_code"] == ""


def test_parse_shipment_month_and_date():
    from inventory.store import parse_shipment_month_and_date

    assert parse_shipment_month_and_date("FBA STA (12/07/2026 06:52)-LGB8_2612-1海卡") == ("2026-12", "2026-12-07")
    assert parse_shipment_month_and_date("FBA STA (11/16/2026 05:36)-MCC1_US2611-03卡航") == ("2026-11", "2026-11-16")
    assert parse_shipment_month_and_date("LGB8_2612-1海卡") == ("2026-12", "")


def test_fba_shipments_and_restock_monthly_shipped(authenticated_client):
    app = authenticated_client.app
    inv_store = app.state.inventory_service.store

    inv_store.upsert_fba_shipments(
        "US",
        [
            {
                "shipment_id": "FBA1B00LK2RZ",
                "shipment_name": "FBA STA (12/07/2026 06:52)-LGB8_2612-1海卡",
                "shipment_status": "SHIPPED",
                "destination_fc": "LGB8",
            },
            {
                "shipment_id": "FBA1B00NQRKL",
                "shipment_name": "FBA STA (12/07/2026 06:52)-IND9_2612-1海卡",
                "shipment_status": "SHIPPED",
                "destination_fc": "IND9",
            },
            {
                "shipment_id": "FBA19WKDHJ4Z",
                "shipment_name": "FBA STA (11/09/2026 07:53)-MEM1_US2611-02卡航",
                "shipment_status": "RECEIVING",
                "destination_fc": "MEM1",
            },
        ],
        [
            {"shipment_id": "FBA1B00LK2RZ", "msku": "9N-QRYJ-LDMM", "fnsku": "X0049QBNVR", "quantity_shipped": 40, "quantity_received": 0},
            {"shipment_id": "FBA1B00NQRKL", "msku": "9N-QRYJ-LDMM", "fnsku": "X0049QBNVR", "quantity_shipped": 25, "quantity_received": 5},
            {"shipment_id": "FBA19WKDHJ4Z", "msku": "9N-QRYJ-LDMM", "fnsku": "X0049QBNVR", "quantity_shipped": 100, "quantity_received": 90},
        ],
    )

    res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-12")
    assert res.status_code == 200
    data = res.json()
    assert data["summary"]["month_shipments_count"] == 2
    assert data["summary"]["total_shipped_this_month"] == 65
    assert data["summary"]["total_received_this_month"] == 5
    assert len(data["month_shipments"]) == 2
    assert {s["shipment_id"] for s in data["month_shipments"]} == {"FBA1B00LK2RZ", "FBA1B00NQRKL"}
    sh0_items = data["month_shipments"][0]["items"]
    assert sh0_items and sh0_items[0]["msku"] == "9N-QRYJ-LDMM"
    assert sh0_items[0]["asin"] == "B0D6FW6XSN"
    assert sh0_items[0]["fnsku"] == "X0049QBNVR"
    assert sh0_items[0]["item_name"] == "SL MultiColor 5.5FT"
    assert sh0_items[0]["product_code"] == "SL"
    assert sh0_items[0]["product_line"] == "P绳"

    first = data["items"][0]
    assert first["msku"] == "9N-QRYJ-LDMM"
    assert first["planned_ship_qty"] == 60
    assert first["shipped_this_month"] == 65
    assert first["received_this_month"] == 5
    assert first["remaining_to_ship"] == -5
    assert len(first["month_shipments"]) == 2

    sh_res = authenticated_client.get("/api/inventory/shipments?marketplace=US&plan_month=2026-12")
    assert sh_res.status_code == 200
    sh_data = sh_res.json()
    assert sh_data["summary"]["shipments_count"] == 2
    assert sh_data["summary"]["units_shipped"] == 65

    exp = authenticated_client.get("/api/inventory/export?tab=restock&marketplace=US&plan_code=2026-12")
    assert exp.status_code == 200
    csv_text = exp.content.decode("utf-8-sig")
    assert "本月已发(FBA货件)" in csv_text


def test_shipment_worker_does_not_loop_on_items_next_token(tmp_path, monkeypatch):
    import inventory.routes as inv_routes
    from inventory.store import InventoryStore

    store = InventoryStore(sqlite_path=tmp_path / "ship_loop.sqlite3")
    svc = InventoryService(store)
    calls: list[str] = []

    class FakeClient:
        def __init__(self, creds):
            pass

        def _api_json(self, method: str, path: str):
            calls.append(path)
            if path.startswith("/fba/inbound/v0/shipments?"):
                return {
                    "payload": {
                        "ShipmentData": [
                            {
                                "ShipmentId": "FBA_DEC_1",
                                "ShipmentName": "FBA STA (12/07/2026 06:52)-LGB8_2612-1海卡",
                                "ShipmentStatus": "SHIPPED",
                                "DestinationFulfillmentCenterId": "LGB8",
                            },
                            {
                                "ShipmentId": "FBA_NOV_1",
                                "ShipmentName": "FBA STA (11/09/2026 07:53)-MEM1_US2611-02卡航",
                                "ShipmentStatus": "RECEIVING",
                                "DestinationFulfillmentCenterId": "MEM1",
                            },
                        ],
                        "NextToken": "ignored-on-empty-next-page",
                    }
                }
            if "QueryType=NEXT_TOKEN" in path:
                return {"payload": {"ShipmentData": []}}
            if "/FBA_DEC_1/items?" in path:
                return {
                    "payload": {
                        "ItemData": [
                            {
                                "SellerSKU": "9N-QRYJ-LDMM",
                                "FulfillmentNetworkSKU": "X0049QBNVR",
                                "QuantityShipped": 30,
                                "QuantityReceived": 0,
                                "QuantityInCase": 0,
                            }
                        ],
                        "NextToken": "sp-api-bogus-token-that-used-to-loop",
                    }
                }
            raise AssertionError(f"Unexpected SP-API path: {path}")

    monkeypatch.setattr(inv_routes, "load_sp_credentials", lambda mkt: {"marketplace_id": "ATVPDKIKX0DER"})
    monkeypatch.setattr(inv_routes, "SpApiReportClient", FakeClient)

    svc._shipment_worker("US", "2026-12")
    assert svc.shipment_sync_status()["last_error"] is None
    assert svc.shipment_sync_status()["last_summary"] == {"plan_code": "2026-12", "shipments": 1, "items": 1}
    # Only 1 call for /FBA_DEC_1/items, none for /FBA_NOV_1/items
    item_calls = [c for c in calls if "/items?" in c]
    assert len(item_calls) == 1
    assert "/FBA_DEC_1/items?" in item_calls[0]
    sh = store.query_fba_shipments(marketplace="US", plan_month="2026-12")
    assert sh["summary"]["shipments_count"] == 1
    assert sh["summary"]["units_shipped"] == 30


def test_restock_us2611_plan_code_template(authenticated_client):
    res = authenticated_client.get("/api/inventory/restock?marketplace=US&plan_code=2026-11")
    assert res.status_code == 200
    data = res.json()
    assert data["plan_code"] == "2026-11"
    assert "2026-11" in data["available_plans"]
    assert data["template_count"] == 238
    assert data["summary"]["total_planned_ship_qty"] == 4330
    by_m = {it["msku"]: it for it in data["items"]}
    assert by_m["HG-US-Leash-GN"]["planned_ship_qty"] == 250


def test_storage_fees_currency_per_marketplace(tmp_path):
    store = InventoryStore(sqlite_path=tmp_path / "inv_currency.sqlite3")

    uk_msf = parse_msf_csv(
        (
            '"asin","fnsku","product_name","fulfillment_center","country_code","item_volume",'
            '"product_size_tier","average_quantity_on_hand","average_quantity_pending_removal",'
            '"estimated_total_item_volume","month_of_charge","storage_utilization_ratio","base_rate",'
            '"est_base_msf","est_sus","currency","estimated_monthly_storage_fee"\n'
            '"B0UK1","XUK1","UK Leash","\'BHX4\'","GB","0.05","Standard-Size","10.0","0","0.5","2026-11","10.0","1.0","407.30","0.0","GBP","407.30"\n'
        ).encode("utf-8"),
        filename="月仓储费报告-202611.csv",
        marketplace="UK",
    )
    uk_ais = parse_ais_csv(
        (
            '"snapshot-date","sku","fnsku","asin","product-name","condition","per-unit-volume","currency","volume-unit","country","qty-charged","amount-charged","surcharge-age-tier","rate-surcharge"\n'
            '"2026-11-15T09:00:00+00:00","HG-UK-01","XUK1","B0UK1","UK Leash","New","0.05","GBP","cubic_feet","GB","5","370.77","366-455","1.00"\n'
        ).encode("utf-8"),
        filename="超龄库存附加费报告-202611.csv",
        marketplace="UK",
    )
    store.upsert_msf_rows("UK", uk_msf, source_file="uk_msf.csv")
    store.upsert_ais_rows("UK", uk_ais, source_file="uk_ais.csv")

    uk_res = store.query_storage_fees(marketplace="UK")
    assert uk_res["currency"] == "GBP"
    assert uk_res["currency_symbol"] == "£"
    assert uk_res["insights"]
    for card in uk_res["insights"]:
        assert "£" in card["detail"]
        assert "$" not in card["detail"]

    uk_csv = store.export_storage_fees_csv(marketplace="UK", fee_type="ais").decode("utf-8-sig")
    assert "£" in uk_csv
    assert "$" not in uk_csv

    de_msf = parse_msf_csv(
        (
            '"asin","fnsku","product_name","fulfillment_center","country_code","item_volume",'
            '"product_size_tier","average_quantity_on_hand","average_quantity_pending_removal",'
            '"estimated_total_item_volume","month_of_charge","storage_utilization_ratio","base_rate",'
            '"est_base_msf","est_sus","currency","estimated_monthly_storage_fee"\n'
            '"B0DE1","XDE1","DE Leash","\'FRA3\'","DE","0.05","Standard-Size","10.0","0","0.5","2026-11","10.0","1.0","120.50","0.0","EUR","120.50"\n'
        ).encode("utf-8"),
        filename="月仓储费报告-202611.csv",
        marketplace="DE",
    )
    store.upsert_msf_rows("DE", de_msf, source_file="de_msf.csv")
    de_res = store.query_storage_fees(marketplace="DE")
    assert de_res["currency"] == "EUR"
    assert de_res["currency_symbol"] == "€"
    assert "€" in de_res["insights"][0]["detail"]

    us_res = store.query_storage_fees(marketplace="US")
    assert us_res["currency"] == "USD"
    assert us_res["currency_symbol"] == "$"

