"""Inventory & Storage Fee store supporting SQLite (local/test) and MySQL (MWL prod)."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import threading
from typing import Any

from portal_sqlite import sqlite_session

DEFAULT_SQLITE_PATH = Path(__file__).resolve().with_name("inventory_local.db")
DEFAULT_STORAGE_FEE_DIR = os.environ.get(
    "PORTAL_STORAGE_FEE_DIR",
    r"D:\Dropbox\Amazon\howgo\店铺数据\美国\仓储费",
)
DEFAULT_RESTOCK_TEMPLATE_XLSX = os.environ.get(
    "PORTAL_RESTOCK_TEMPLATE_XLSX",
    r"D:\Dropbox\Amazon\howgo\Logistics\US\发货记录US.xlsx",
)
DEFAULT_RESTOCK_TEMPLATE_JSON = Path(__file__).resolve().with_name("restock_us2612_template.json")
_TEMPLATE_CACHE: dict[str, tuple[tuple[str, int, float], list[dict[str, Any]]]] = {}
_TEMPLATE_LOCK = threading.Lock()
ALLOWED_DAILY_BASIS = ("weighted", "max", "max_of_both")
DEFAULT_RESTOCK_SETTINGS: dict[str, Any] = {
    "target_days": 80,
    "weight_30d": 0.3,
    "weight_14d": 0.3,
    "weight_7d": 0.4,
    "growth_factor": 1.0,
    "daily_basis": "weighted",
}


def _template_targets(plan_code: str | None) -> tuple[list[str], Path]:
    pcode = (plan_code or "").strip()
    if len(pcode) == 7 and pcode[4] == "-" and pcode[:4].isdigit() and pcode[5:7].isdigit():
        yy = pcode[2:4]
        mm = pcode[5:7]
        sheet_cands = [f"US{yy}{mm}", f"US{yy}{mm}计划", "US2612", "US2612计划"]
        json_cand = Path(__file__).resolve().with_name(f"restock_us{yy}{mm}_template.json")
        return sheet_cands, (json_cand if json_cand.is_file() else DEFAULT_RESTOCK_TEMPLATE_JSON)
    return ["US2612", "US2612计划"], DEFAULT_RESTOCK_TEMPLATE_JSON


def load_restock_template(marketplace: str = "US", plan_code: str | None = None) -> list[dict[str, Any]]:
    """Load US restock template SKU list & order (Excel first, JSON snapshot fallback)."""
    mkt = (marketplace or "US").upper().strip()
    if mkt != "US":
        return []

    sheet_cands, json_fallback = _template_targets(plan_code)
    cache_key = f"{mkt}:{(plan_code or '2026-12').strip()}"

    xlsx_path = Path(DEFAULT_RESTOCK_TEMPLATE_XLSX) if DEFAULT_RESTOCK_TEMPLATE_XLSX else None
    if xlsx_path is not None and xlsx_path.is_file():
        try:
            st = xlsx_path.stat()
            sig = (str(xlsx_path), int(st.st_size), float(st.st_mtime))
            with _TEMPLATE_LOCK:
                cached = _TEMPLATE_CACHE.get(cache_key)
                if cached is not None and cached[0] == sig:
                    return [dict(r) for r in cached[1]]

            import openpyxl

            wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
            try:
                sheet_name = next((s for s in sheet_cands if s in wb.sheetnames), "")
                if sheet_name:
                    ws = wb[sheet_name]
                    rows: list[dict[str, Any]] = []
                    seen: set[str] = set()
                    cur_group = ""
                    for idx, raw in enumerate(ws.iter_rows(min_row=2, max_col=10, values_only=True), start=2):
                        if not raw:
                            continue
                        v0 = raw[0] if len(raw) > 0 else None
                        if v0 is not None and str(v0).strip():
                            cur_group = str(v0).strip()
                        msku = str(raw[1] or "").strip() if len(raw) > 1 else ""
                        fnsku = str(raw[2] or "").strip() if len(raw) > 2 else ""
                        asin = str(raw[3] or "").strip() if len(raw) > 3 else ""
                        item_name = str(raw[4] or "").strip() if len(raw) > 4 else ""
                        pro_label = str(raw[5] or "").strip() if len(raw) > 5 else ""
                        raw_plan = raw[9] if len(raw) > 9 else None
                        try:
                            planned_qty = int(round(float(raw_plan))) if raw_plan not in (None, "") else 0
                        except (TypeError, ValueError):
                            planned_qty = 0
                        if not msku and not asin:
                            continue
                        key = msku or asin
                        if key in seen:
                            continue
                        seen.add(key)
                        rows.append({
                            "sort_order": len(rows) + 1,
                            "group_name": cur_group,
                            "msku": msku,
                            "fnsku": fnsku,
                            "asin": asin,
                            "item_name": item_name,
                            "pro_label": pro_label,
                            "planned_ship_qty": planned_qty,
                        })
                    if rows:
                        with _TEMPLATE_LOCK:
                            _TEMPLATE_CACHE[cache_key] = (sig, rows)
                        return [dict(r) for r in rows]
            finally:
                wb.close()
        except Exception:
            pass

    if json_fallback.is_file():
        try:
            data = json.loads(json_fallback.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [dict(r) for r in data]
        except Exception:
            pass
    return []


MARKETPLACE_CURRENCY: dict[str, str] = {
    "US": "USD",
    "UK": "GBP",
    "DE": "EUR",
    "FR": "EUR",
    "IT": "EUR",
    "ES": "EUR",
    "JP": "JPY",
    "CA": "CAD",
    "AU": "AUD",
}
CURRENCY_SYMBOL: dict[str, str] = {
    "USD": "$",
    "GBP": "£",
    "EUR": "€",
    "JPY": "¥",
    "CAD": "CA$",
    "AUD": "A$",
}


def resolve_currency(marketplace: str, rows: list[dict[str, Any]] | None = None) -> tuple[str, str]:
    """Resolve (currency_code, symbol) from rows, falling back to marketplace default."""
    default_code = MARKETPLACE_CURRENCY.get((marketplace or "US").strip().upper(), "USD")
    counts: dict[str, int] = {}
    for r in rows or []:
        c = str(r.get("currency") or "").strip().upper()
        if c:
            counts[c] = counts.get(c, 0) + 1
    code = max(counts.items(), key=lambda kv: kv[1])[0] if counts else default_code
    sym = CURRENCY_SYMBOL.get(code, code + " ")
    return code, sym


def default_plan_code() -> str:
    return datetime.now().strftime("%Y-%m")


def _derive_product_code(item_name: str, group_name: str = "") -> str:
    """Derive short product code (SL, DL, Toy, etc.) from item_name, falling back to group_name."""
    name = (item_name or "").strip()
    if name:
        head = name.split()[0]
        if head == "VHAN1":
            return "VHAN"
        return head
    return (group_name or "").strip()


def _normalize_restock_product_line(name: str) -> str:
    """Merge 新P绳 / 老P绳 into P绳 for unified restock product line filtering & grouping."""
    val = (name or "").strip()
    if val in ("新P绳", "老P绳"):
        return "P绳"
    return val


def _enrich_month_shipment_items(
    month_shipments: list[dict[str, Any]],
    merged: list[dict[str, Any]],
    ref_by_msku: dict[str, dict[str, Any]],
    ref_by_asin: dict[str, dict[str, Any]],
    by_msku: dict[str, dict[str, Any]],
    by_fnsku: dict[str, dict[str, Any]],
    planning_by_msku: dict[str, dict[str, Any]],
    planning_by_fnsku: dict[str, dict[str, Any]],
) -> None:
    """Populate asin, item_name, product_line, product_code, sort_order on month_shipments items."""
    merged_by_msku = {str(r.get("msku") or ""): r for r in merged if r.get("msku")}
    merged_by_fnsku = {str(r.get("fnsku") or ""): r for r in merged if r.get("fnsku")}
    for sh in month_shipments:
        for it in sh.get("items") or []:
            im = str(it.get("msku") or "").strip()
            ifn = str(it.get("fnsku") or "").strip()
            m_row = merged_by_msku.get(im) or (merged_by_fnsku.get(ifn) if ifn else None)
            if m_row is not None:
                it["asin"] = str(m_row.get("asin") or "")
                it["fnsku"] = ifn or str(m_row.get("fnsku") or "")
                it["item_name"] = str(m_row.get("item_name") or "")
                it["product_line"] = str(m_row.get("product_line") or "")
                it["product_code"] = str(m_row.get("product_code") or "")
                it["sort_order"] = int(m_row.get("sort_order") or 999999)
                continue
            cat = by_msku.get(im) or (by_fnsku.get(ifn) if ifn else None) or {}
            plan_row = planning_by_msku.get(im) or (planning_by_fnsku.get(ifn) if ifn else None) or {}
            asin = str(cat.get("asin") or plan_row.get("asin") or "").strip()
            ref = ref_by_msku.get(im) or (ref_by_asin.get(asin) if asin else None) or {}
            item_name = str(ref.get("item_name") or "")
            group_name = _normalize_restock_product_line(str(ref.get("group_name") or ""))
            raw_cat_pl = _normalize_restock_product_line(str(cat.get("product_line") or ""))
            norm_pl = group_name or raw_cat_pl
            it["asin"] = asin
            it["fnsku"] = ifn or str(cat.get("fnsku") or plan_row.get("fnsku") or "")
            it["item_name"] = item_name
            it["product_line"] = norm_pl
            it["product_code"] = _derive_product_code(item_name, norm_pl)
            it["sort_order"] = int(ref.get("sort_order") or 999999)


def parse_shipment_month_and_date(shipment_name: str, fallback_month: str = "") -> tuple[str, str]:
    """Extract (plan_month 'YYYY-MM', created_date 'YYYY-MM-DD') from SP-API ShipmentName."""
    name = (shipment_name or "").strip()
    m = re.search(r"\((\d{1,2})/(\d{1,2})/(\d{4})\b", name)
    if m:
        mm, dd, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yyyy:04d}-{mm:02d}", f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    m2 = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", name)
    if m2:
        yyyy, mm, dd = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yyyy:04d}-{mm:02d}", f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    m3 = re.search(r"(?:^|[^0-9])(2\d)(0[1-9]|1[0-2])(?:[-_]|$)", name)
    if m3:
        yyyy = 2000 + int(m3.group(1))
        mm = int(m3.group(2))
        return f"{yyyy:04d}-{mm:02d}", ""
    return (fallback_month or "").strip(), ""


def compute_restock_row(
    *,
    sales_30d: int,
    sales_14d: int,
    sales_7d: int,
    available: int,
    inbound_quantity: int,
    reserved_total: int,
    carryover_pending: int = 0,
    planned_ship_qty: int = 0,
    final_ship_qty: int | None = None,
    shipped_this_month: int | None = None,
    shipped_this_week: int = 0,
    target_days: int = 80,
    weight_30d: float = 0.3,
    weight_14d: float = 0.3,
    weight_7d: float = 0.4,
    growth_factor: float = 1.0,
    daily_basis: str = "weighted",
    aged_181_plus: int = 0,
    aged_guard_enabled: bool = False,
    aged_min_qty: int = 5,
    aged_min_pct: float = 30.0,
    aged_min_dos: float = 30.0,
) -> dict[str, Any]:
    """Compute daily sales, target stock, suggested restock, and weekly remaining qty."""
    d30 = max(0, int(sales_30d)) / 30.0
    d14 = max(0, int(sales_14d)) / 14.0
    d7 = max(0, int(sales_7d)) / 7.0
    d_max = max(d30, d14, d7)
    w_sum = max(0.0, float(weight_30d)) + max(0.0, float(weight_14d)) + max(0.0, float(weight_7d))
    if w_sum > 0:
        d_weighted = (
            d30 * max(0.0, float(weight_30d))
            + d14 * max(0.0, float(weight_14d))
            + d7 * max(0.0, float(weight_7d))
        ) / w_sum
    else:
        d_weighted = 0.0

    basis = daily_basis if daily_basis in ALLOWED_DAILY_BASIS else "weighted"
    if basis == "max":
        base_daily = d_max
    elif basis == "max_of_both":
        base_daily = max(d_weighted, d_max)
    else:
        base_daily = d_weighted

    gf = max(0.0, float(growth_factor))
    adj_daily = base_daily * gf
    target_stock = adj_daily * max(0, int(target_days))
    total_fba = int(available) + int(inbound_quantity) + int(reserved_total)
    carry = int(carryover_pending)
    suggested_exact = target_stock - carry - total_fba
    suggested_round = round(suggested_exact)
    shipped = int(shipped_this_month) if shipped_this_month is not None else int(shipped_this_week)
    plan_q = int(planned_ship_qty or 0)
    planned_base = int(final_ship_qty) if final_ship_qty is not None else plan_q
    remaining_to_ship = planned_base - shipped
    est_dos_total = round(total_fba / adj_daily, 1) if adj_daily > 0 else None
    est_dos_available = round(int(available) / adj_daily, 1) if adj_daily > 0 else None
    aged_181 = max(0, int(aged_181_plus or 0))
    aged_181_pct = round((aged_181 / total_fba) * 100.0, 1) if total_fba > 0 else (100.0 if aged_181 > 0 else 0.0)
    raw_suggested_qty = suggested_round
    aged_blocked = bool(
        aged_guard_enabled
        and raw_suggested_qty > 0
        and aged_181 >= max(1, int(aged_min_qty))
        and aged_181_pct >= max(0.0, float(aged_min_pct))
        and est_dos_total is not None
        and est_dos_total >= max(0.0, float(aged_min_dos))
    )
    final_suggested_qty = 0 if aged_blocked else raw_suggested_qty

    return {
        "daily_30d": round(d30, 2),
        "daily_14d": round(d14, 2),
        "daily_7d": round(d7, 2),
        "daily_max": round(d_max, 2),
        "daily_weighted": round(d_weighted, 2),
        "base_daily_sales": round(base_daily, 2),
        "adj_daily_sales": round(adj_daily, 2),
        "target_stock": round(target_stock, 1),
        "total_fba": total_fba,
        "suggested_qty_exact": round(suggested_exact, 2),
        "raw_suggested_qty": raw_suggested_qty,
        "suggested_qty": final_suggested_qty,
        "aged_181_plus": aged_181,
        "aged_181_pct": aged_181_pct,
        "aged_blocked": aged_blocked,
        "planned_base": planned_base,
        "remaining_to_ship": remaining_to_ship,
        "est_dos_total": est_dos_total,
        "est_dos_available": est_dos_available,
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _now_mysql() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _opt_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _opt_int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


class InventoryStore:
    """Thread-safe store for SP-API inventory planning, monthly storage fees, and UMSF comparison."""

    def __init__(
        self,
        *,
        sqlite_path: Path | str | None = None,
        mysql_config: dict[str, Any] | None = None,
    ) -> None:
        if mysql_config is not None:
            self._backend = "mysql"
            self._mysql_config = dict(mysql_config)
            self._sqlite_path: Path | None = None
        else:
            self._backend = "sqlite"
            self._mysql_config = None
            self._sqlite_path = Path(sqlite_path or DEFAULT_SQLITE_PATH)
        self._lock = threading.Lock()
        self._initialized = False

    @property
    def backend(self) -> str:
        return self._backend

    def _connect(self):
        if self._backend == "mysql":
            import pymysql
            import pymysql.cursors

            cfg = dict(self._mysql_config or {})
            cfg.setdefault("charset", "utf8mb4")
            cfg.setdefault("cursorclass", pymysql.cursors.DictCursor)
            return pymysql.connect(**cfg)
        assert self._sqlite_path is not None
        self._sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite_session(self._sqlite_path)

    def _ph(self) -> str:
        return "%s" if self._backend == "mysql" else "?"

    def _execute(self, conn, sql: str, params: tuple[Any, ...] = ()):
        if self._backend == "mysql":
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur
        return conn.execute(sql, params)

    def _fetchall(self, conn, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if self._backend == "mysql":
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return [dict(r) for r in cur.fetchall()]
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def _ts(self, dt: str | None = None) -> str:
        if dt:
            return dt
        return _now_mysql() if self._backend == "mysql" else _now_iso()

    def init_schema(self) -> None:
        with self._lock:
            self._init_schema_locked()

    def _init_schema_locked(self) -> None:
        if self._initialized:
            return
        if self._backend == "mysql":
            ddl = Path(__file__).resolve().with_name("schema.sql").read_text(encoding="utf-8")
            with self._connect() as conn:
                for stmt in ddl.split(";"):
                    stmt = stmt.strip()
                    if stmt:
                        self._execute(conn, stmt)
                conn.commit()
        else:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS inv_planning_snapshot (
                        marketplace TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        fnsku TEXT NOT NULL DEFAULT '',
                        asin TEXT NOT NULL DEFAULT '',
                        product_name TEXT NOT NULL DEFAULT '',
                        snapshot_date TEXT NOT NULL DEFAULT '',
                        currency TEXT NOT NULL DEFAULT 'USD',
                        available INTEGER NOT NULL DEFAULT 0,
                        fc_transfer INTEGER NOT NULL DEFAULT 0,
                        inbound_quantity INTEGER NOT NULL DEFAULT 0,
                        inbound_working INTEGER NOT NULL DEFAULT 0,
                        inbound_shipped INTEGER NOT NULL DEFAULT 0,
                        inbound_received INTEGER NOT NULL DEFAULT 0,
                        reserved_total INTEGER NOT NULL DEFAULT 0,
                        reserved_fc_processing INTEGER NOT NULL DEFAULT 0,
                        reserved_customer_order INTEGER NOT NULL DEFAULT 0,
                        reserved_staging INTEGER NOT NULL DEFAULT 0,
                        unfulfillable_quantity INTEGER NOT NULL DEFAULT 0,
                        pending_removal_quantity INTEGER NOT NULL DEFAULT 0,
                        inventory_supply_at_fba INTEGER NOT NULL DEFAULT 0,
                        age_0_30 INTEGER NOT NULL DEFAULT 0,
                        age_31_60 INTEGER NOT NULL DEFAULT 0,
                        age_61_90 INTEGER NOT NULL DEFAULT 0,
                        age_0_90 INTEGER NOT NULL DEFAULT 0,
                        age_91_180 INTEGER NOT NULL DEFAULT 0,
                        age_181_270 INTEGER NOT NULL DEFAULT 0,
                        age_271_365 INTEGER NOT NULL DEFAULT 0,
                        age_366_455 INTEGER NOT NULL DEFAULT 0,
                        age_456_plus INTEGER NOT NULL DEFAULT 0,
                        days_of_supply INTEGER,
                        total_days_of_supply INTEGER,
                        historical_days_of_supply REAL,
                        short_term_hist_dos REAL,
                        long_term_hist_dos REAL,
                        fba_min_inventory_level INTEGER,
                        health_status TEXT NOT NULL DEFAULT '',
                        low_inv_fee_exempt TEXT NOT NULL DEFAULT '',
                        low_inv_fee_applied TEXT NOT NULL DEFAULT '',
                        projected_low_stock_date TEXT NOT NULL DEFAULT '',
                        projected_low_stock_cause TEXT NOT NULL DEFAULT '',
                        sell_through REAL,
                        item_volume REAL,
                        storage_volume REAL,
                        estimated_excess_qty INTEGER NOT NULL DEFAULT 0,
                        recommended_removal_qty INTEGER NOT NULL DEFAULT 0,
                        recommended_action TEXT NOT NULL DEFAULT '',
                        recommended_ship_in_qty INTEGER,
                        recommended_ship_in_date TEXT NOT NULL DEFAULT '',
                        no_sale_last_6m INTEGER NOT NULL DEFAULT 0,
                        est_storage_cost_next_month REAL NOT NULL DEFAULT 0.0,
                        est_ais_total REAL NOT NULL DEFAULT 0.0,
                        est_ais_breakdown_json TEXT,
                        units_shipped_t7 INTEGER NOT NULL DEFAULT 0,
                        units_shipped_t30 INTEGER NOT NULL DEFAULT 0,
                        units_shipped_t60 INTEGER NOT NULL DEFAULT 0,
                        units_shipped_t90 INTEGER NOT NULL DEFAULT 0,
                        synced_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, msku)
                    );
                    CREATE TABLE IF NOT EXISTS inv_monthly_storage_fees (
                        marketplace TEXT NOT NULL,
                        month_of_charge TEXT NOT NULL,
                        fnsku TEXT NOT NULL,
                        msku TEXT NOT NULL DEFAULT '',
                        asin TEXT NOT NULL DEFAULT '',
                        product_name TEXT NOT NULL DEFAULT '',
                        product_size_tier TEXT NOT NULL DEFAULT '',
                        item_volume REAL,
                        currency TEXT NOT NULL DEFAULT 'USD',
                        regime TEXT NOT NULL DEFAULT 'legacy',
                        avg_qty_on_hand REAL NOT NULL DEFAULT 0.0,
                        avg_qty_pending_removal REAL NOT NULL DEFAULT 0.0,
                        est_total_volume REAL NOT NULL DEFAULT 0.0,
                        storage_utilization_ratio REAL,
                        base_rate REAL,
                        fc_count INTEGER NOT NULL DEFAULT 0,
                        est_base_msf REAL NOT NULL DEFAULT 0.0,
                        est_sus REAL NOT NULL DEFAULT 0.0,
                        ais_qty INTEGER NOT NULL DEFAULT 0,
                        ais_amount REAL NOT NULL DEFAULT 0.0,
                        total_fee REAL NOT NULL DEFAULT 0.0,
                        age_breakdown_json TEXT,
                        msf_source_file TEXT NOT NULL DEFAULT '',
                        ais_source_file TEXT NOT NULL DEFAULT '',
                        imported_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, month_of_charge, fnsku)
                    );
                    CREATE TABLE IF NOT EXISTS inv_umsf_comparison (
                        marketplace TEXT NOT NULL,
                        month_of_charge TEXT NOT NULL,
                        fnsku TEXT NOT NULL,
                        msku TEXT NOT NULL DEFAULT '',
                        asin TEXT NOT NULL DEFAULT '',
                        product_name TEXT NOT NULL DEFAULT '',
                        product_size_tier TEXT NOT NULL DEFAULT '',
                        item_volume REAL,
                        avg_qty_on_hand REAL NOT NULL DEFAULT 0.0,
                        aged_qty_181_plus REAL NOT NULL DEFAULT 0.0,
                        est_base_msf REAL NOT NULL DEFAULT 0.0,
                        est_sus REAL NOT NULL DEFAULT 0.0,
                        ais_total REAL NOT NULL DEFAULT 0.0,
                        current_total REAL NOT NULL DEFAULT 0.0,
                        umsf_total REAL NOT NULL DEFAULT 0.0,
                        delta_total REAL NOT NULL DEFAULT 0.0,
                        delta_total_pct REAL,
                        current_per_unit REAL,
                        umsf_per_unit REAL,
                        delta_per_unit REAL,
                        fc_count INTEGER NOT NULL DEFAULT 0,
                        umsf_breakdown_json TEXT,
                        imported_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, month_of_charge, fnsku)
                    );
                    CREATE TABLE IF NOT EXISTS inv_import_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        kind TEXT NOT NULL,
                        marketplace TEXT NOT NULL,
                        status TEXT NOT NULL,
                        files_count INTEGER NOT NULL DEFAULT 0,
                        rows_count INTEGER NOT NULL DEFAULT 0,
                        detail TEXT NOT NULL DEFAULT '',
                        started_at TEXT NOT NULL,
                        finished_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS inv_storage_files (
                        marketplace TEXT NOT NULL,
                        file_name TEXT NOT NULL,
                        file_size INTEGER NOT NULL DEFAULT 0,
                        file_mtime REAL NOT NULL DEFAULT 0,
                        kind TEXT NOT NULL DEFAULT '',
                        rows_count INTEGER NOT NULL DEFAULT 0,
                        imported_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, file_name)
                    );
                    CREATE TABLE IF NOT EXISTS inv_restock_settings (
                        marketplace TEXT NOT NULL,
                        plan_code TEXT NOT NULL,
                        target_days INTEGER NOT NULL DEFAULT 80,
                        weight_30d REAL NOT NULL DEFAULT 0.3,
                        weight_14d REAL NOT NULL DEFAULT 0.3,
                        weight_7d REAL NOT NULL DEFAULT 0.4,
                        growth_factor REAL NOT NULL DEFAULT 1.0,
                        daily_basis TEXT NOT NULL DEFAULT 'weighted',
                        updated_by TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, plan_code)
                    );
                    CREATE TABLE IF NOT EXISTS inv_restock_plans (
                        marketplace TEXT NOT NULL,
                        plan_code TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        carryover_pending INTEGER NOT NULL DEFAULT 0,
                        final_ship_qty INTEGER,
                        shipped_this_week INTEGER NOT NULL DEFAULT 0,
                        note TEXT NOT NULL DEFAULT '',
                        updated_by TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, plan_code, msku)
                    );
                    CREATE TABLE IF NOT EXISTS inv_fba_shipments (
                        marketplace TEXT NOT NULL,
                        shipment_id TEXT NOT NULL,
                        shipment_name TEXT NOT NULL DEFAULT '',
                        shipment_status TEXT NOT NULL DEFAULT '',
                        destination_fc TEXT NOT NULL DEFAULT '',
                        created_date TEXT NOT NULL DEFAULT '',
                        plan_month TEXT NOT NULL DEFAULT '',
                        sku_count INTEGER NOT NULL DEFAULT 0,
                        units_shipped INTEGER NOT NULL DEFAULT 0,
                        units_received INTEGER NOT NULL DEFAULT 0,
                        excluded INTEGER NOT NULL DEFAULT 0,
                        synced_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, shipment_id)
                    );
                    CREATE TABLE IF NOT EXISTS inv_fba_shipment_items (
                        marketplace TEXT NOT NULL,
                        shipment_id TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        fnsku TEXT NOT NULL DEFAULT '',
                        quantity_shipped INTEGER NOT NULL DEFAULT 0,
                        quantity_received INTEGER NOT NULL DEFAULT 0,
                        quantity_in_case INTEGER NOT NULL DEFAULT 0,
                        synced_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, shipment_id, msku)
                    );
                    """
                )
                cols = {r[1] for r in conn.execute("PRAGMA table_info(inv_fba_shipments)").fetchall()}
                if "excluded" in cols:
                    conn.execute("UPDATE inv_fba_shipments SET excluded = 0 WHERE excluded != 0")
                conn.commit()
        self._initialized = True

    def upsert_planning_rows(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        *,
        synced_at: str | None = None,
    ) -> int:
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(synced_at)
        ph = self._ph()
        cols = [
            "marketplace", "msku", "fnsku", "asin", "product_name", "snapshot_date", "currency",
            "available", "fc_transfer", "inbound_quantity", "inbound_working", "inbound_shipped", "inbound_received",
            "reserved_total", "reserved_fc_processing", "reserved_customer_order", "reserved_staging",
            "unfulfillable_quantity", "pending_removal_quantity", "inventory_supply_at_fba",
            "age_0_30", "age_31_60", "age_61_90", "age_0_90", "age_91_180",
            "age_181_270", "age_271_365", "age_366_455", "age_456_plus",
            "days_of_supply", "total_days_of_supply", "historical_days_of_supply",
            "short_term_hist_dos", "long_term_hist_dos", "fba_min_inventory_level",
            "health_status", "low_inv_fee_exempt", "low_inv_fee_applied",
            "projected_low_stock_date", "projected_low_stock_cause",
            "sell_through", "item_volume", "storage_volume",
            "estimated_excess_qty", "recommended_removal_qty", "recommended_action",
            "recommended_ship_in_qty", "recommended_ship_in_date", "no_sale_last_6m",
            "est_storage_cost_next_month", "est_ais_total", "est_ais_breakdown_json",
            "units_shipped_t7", "units_shipped_t30", "units_shipped_t60", "units_shipped_t90",
            "synced_at",
        ]
        placeholders = ", ".join([ph] * len(cols))
        col_list = ", ".join(cols)
        if self._backend == "mysql":
            updates = ", ".join(f"{c}=VALUES({c})" for c in cols[2:])
            sql = f"INSERT INTO inv_planning_snapshot ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {updates}"
        else:
            sql = f"INSERT OR REPLACE INTO inv_planning_snapshot ({col_list}) VALUES ({placeholders})"

        with self._lock:
            with self._connect() as conn:
                if rows:
                    self._execute(conn, f"DELETE FROM inv_planning_snapshot WHERE marketplace = {ph}", (mkt,))
                count = 0
                for r in rows:
                    msku = str(r.get("msku") or "").strip()
                    if not msku:
                        continue
                    vals = (
                        mkt,
                        msku,
                        str(r.get("fnsku") or ""),
                        str(r.get("asin") or ""),
                        str(r.get("product_name") or "")[:512],
                        str(r.get("snapshot_date") or "")[:32],
                        str(r.get("currency") or "USD")[:8],
                        int(r.get("available") or 0),
                        int(r.get("fc_transfer") or 0),
                        int(r.get("inbound_quantity") or 0),
                        int(r.get("inbound_working") or 0),
                        int(r.get("inbound_shipped") or 0),
                        int(r.get("inbound_received") or 0),
                        int(r.get("reserved_total") or 0),
                        int(r.get("reserved_fc_processing") or 0),
                        int(r.get("reserved_customer_order") or 0),
                        int(r.get("reserved_staging") or 0),
                        int(r.get("unfulfillable_quantity") or 0),
                        int(r.get("pending_removal_quantity") or 0),
                        int(r.get("inventory_supply_at_fba") or 0),
                        int(r.get("age_0_30") or 0),
                        int(r.get("age_31_60") or 0),
                        int(r.get("age_61_90") or 0),
                        int(r.get("age_0_90") or 0),
                        int(r.get("age_91_180") or 0),
                        int(r.get("age_181_270") or 0),
                        int(r.get("age_271_365") or 0),
                        int(r.get("age_366_455") or 0),
                        int(r.get("age_456_plus") or 0),
                        _opt_int(r.get("days_of_supply")),
                        _opt_int(r.get("total_days_of_supply")),
                        _opt_float(r.get("historical_days_of_supply")),
                        _opt_float(r.get("short_term_hist_dos")),
                        _opt_float(r.get("long_term_hist_dos")),
                        _opt_int(r.get("fba_min_inventory_level")),
                        str(r.get("health_status") or "")[:64],
                        str(r.get("low_inv_fee_exempt") or "")[:16],
                        str(r.get("low_inv_fee_applied") or "")[:16],
                        str(r.get("projected_low_stock_date") or "")[:32],
                        str(r.get("projected_low_stock_cause") or "")[:128],
                        _opt_float(r.get("sell_through")),
                        _opt_float(r.get("item_volume")),
                        _opt_float(r.get("storage_volume")),
                        int(r.get("estimated_excess_qty") or 0),
                        int(r.get("recommended_removal_qty") or 0),
                        str(r.get("recommended_action") or "")[:64],
                        _opt_int(r.get("recommended_ship_in_qty")),
                        str(r.get("recommended_ship_in_date") or "")[:32],
                        int(r.get("no_sale_last_6m") or 0),
                        float(r.get("est_storage_cost_next_month") or 0.0),
                        float(r.get("est_ais_total") or 0.0),
                        str(r.get("est_ais_breakdown_json") or "{}"),
                        int(r.get("units_shipped_t7") or 0),
                        int(r.get("units_shipped_t30") or 0),
                        int(r.get("units_shipped_t60") or 0),
                        int(r.get("units_shipped_t90") or 0),
                        ts,
                    )
                    self._execute(conn, sql, vals)
                    count += 1
                conn.commit()
        return count

    def upsert_msf_rows(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        *,
        source_file: str = "",
        imported_at: str | None = None,
    ) -> int:
        """Idempotently upsert Monthly Storage Fee rows, preserving existing AIS fields."""
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(imported_at)
        ph = self._ph()
        cols = [
            "marketplace", "month_of_charge", "fnsku", "msku", "asin", "product_name",
            "product_size_tier", "item_volume", "currency", "regime",
            "avg_qty_on_hand", "avg_qty_pending_removal", "est_total_volume",
            "storage_utilization_ratio", "base_rate", "fc_count",
            "est_base_msf", "est_sus", "ais_qty", "ais_amount", "total_fee",
            "age_breakdown_json", "msf_source_file", "ais_source_file", "imported_at",
        ]
        placeholders = ", ".join([ph] * len(cols))
        col_list = ", ".join(cols)
        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_monthly_storage_fees ({col_list}) VALUES ({placeholders}) "
                f"ON DUPLICATE KEY UPDATE "
                f"asin=COALESCE(NULLIF(VALUES(asin),''), asin), "
                f"product_name=COALESCE(NULLIF(VALUES(product_name),''), product_name), "
                f"product_size_tier=COALESCE(NULLIF(VALUES(product_size_tier),''), product_size_tier), "
                f"item_volume=COALESCE(VALUES(item_volume), item_volume), "
                f"currency=VALUES(currency), "
                f"avg_qty_on_hand=VALUES(avg_qty_on_hand), "
                f"avg_qty_pending_removal=VALUES(avg_qty_pending_removal), "
                f"est_total_volume=VALUES(est_total_volume), "
                f"storage_utilization_ratio=VALUES(storage_utilization_ratio), "
                f"base_rate=VALUES(base_rate), "
                f"fc_count=VALUES(fc_count), "
                f"est_base_msf=VALUES(est_base_msf), "
                f"est_sus=VALUES(est_sus), "
                f"total_fee=ROUND(VALUES(est_base_msf) + VALUES(est_sus) + ais_amount, 2), "
                f"msf_source_file=VALUES(msf_source_file), "
                f"imported_at=VALUES(imported_at)"
            )
        else:
            sql = (
                f"INSERT INTO inv_monthly_storage_fees ({col_list}) VALUES ({placeholders}) "
                f"ON CONFLICT(marketplace, month_of_charge, fnsku) DO UPDATE SET "
                f"asin=CASE WHEN excluded.asin != '' THEN excluded.asin ELSE inv_monthly_storage_fees.asin END, "
                f"product_name=CASE WHEN excluded.product_name != '' THEN excluded.product_name ELSE inv_monthly_storage_fees.product_name END, "
                f"product_size_tier=CASE WHEN excluded.product_size_tier != '' THEN excluded.product_size_tier ELSE inv_monthly_storage_fees.product_size_tier END, "
                f"item_volume=COALESCE(excluded.item_volume, inv_monthly_storage_fees.item_volume), "
                f"currency=excluded.currency, "
                f"avg_qty_on_hand=excluded.avg_qty_on_hand, "
                f"avg_qty_pending_removal=excluded.avg_qty_pending_removal, "
                f"est_total_volume=excluded.est_total_volume, "
                f"storage_utilization_ratio=excluded.storage_utilization_ratio, "
                f"base_rate=excluded.base_rate, "
                f"fc_count=excluded.fc_count, "
                f"est_base_msf=excluded.est_base_msf, "
                f"est_sus=excluded.est_sus, "
                f"total_fee=ROUND(excluded.est_base_msf + excluded.est_sus + inv_monthly_storage_fees.ais_amount, 2), "
                f"msf_source_file=excluded.msf_source_file, "
                f"imported_at=excluded.imported_at"
            )

        with self._lock:
            with self._connect() as conn:
                count = 0
                for r in rows:
                    fnsku = str(r.get("fnsku") or "").strip()
                    month = str(r.get("month_of_charge") or "").strip()
                    if not fnsku or not month:
                        continue
                    base_msf = float(r.get("est_base_msf") or 0.0)
                    sus = float(r.get("est_sus") or 0.0)
                    vals = (
                        mkt, month, fnsku,
                        str(r.get("msku") or ""),
                        str(r.get("asin") or ""),
                        str(r.get("product_name") or "")[:512],
                        str(r.get("product_size_tier") or "")[:32],
                        _opt_float(r.get("item_volume")),
                        str(r.get("currency") or "USD")[:8],
                        "legacy",
                        float(r.get("avg_qty_on_hand") or 0.0),
                        float(r.get("avg_qty_pending_removal") or 0.0),
                        float(r.get("est_total_volume") or 0.0),
                        _opt_float(r.get("storage_utilization_ratio")),
                        _opt_float(r.get("base_rate")),
                        int(r.get("fc_count") or 0),
                        base_msf,
                        sus,
                        0,
                        0.0,
                        round(base_msf + sus, 2),
                        "{}",
                        source_file[:255],
                        "",
                        ts,
                    )
                    self._execute(conn, sql, vals)
                    count += 1
                conn.commit()
        return count

    def upsert_ais_rows(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        *,
        source_file: str = "",
        imported_at: str | None = None,
    ) -> int:
        """Idempotently upsert Aged Inventory Surcharge rows, preserving existing MSF fields."""
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(imported_at)
        ph = self._ph()
        cols = [
            "marketplace", "month_of_charge", "fnsku", "msku", "asin", "product_name",
            "product_size_tier", "item_volume", "currency", "regime",
            "avg_qty_on_hand", "avg_qty_pending_removal", "est_total_volume",
            "storage_utilization_ratio", "base_rate", "fc_count",
            "est_base_msf", "est_sus", "ais_qty", "ais_amount", "total_fee",
            "age_breakdown_json", "msf_source_file", "ais_source_file", "imported_at",
        ]
        placeholders = ", ".join([ph] * len(cols))
        col_list = ", ".join(cols)
        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_monthly_storage_fees ({col_list}) VALUES ({placeholders}) "
                f"ON DUPLICATE KEY UPDATE "
                f"msku=COALESCE(NULLIF(VALUES(msku),''), msku), "
                f"asin=COALESCE(NULLIF(VALUES(asin),''), asin), "
                f"product_name=COALESCE(NULLIF(VALUES(product_name),''), product_name), "
                f"item_volume=COALESCE(item_volume, VALUES(item_volume)), "
                f"ais_qty=VALUES(ais_qty), "
                f"ais_amount=VALUES(ais_amount), "
                f"total_fee=ROUND(est_base_msf + est_sus + VALUES(ais_amount), 2), "
                f"age_breakdown_json=VALUES(age_breakdown_json), "
                f"ais_source_file=VALUES(ais_source_file), "
                f"imported_at=VALUES(imported_at)"
            )
        else:
            sql = (
                f"INSERT INTO inv_monthly_storage_fees ({col_list}) VALUES ({placeholders}) "
                f"ON CONFLICT(marketplace, month_of_charge, fnsku) DO UPDATE SET "
                f"msku=CASE WHEN excluded.msku != '' THEN excluded.msku ELSE inv_monthly_storage_fees.msku END, "
                f"asin=CASE WHEN excluded.asin != '' THEN excluded.asin ELSE inv_monthly_storage_fees.asin END, "
                f"product_name=CASE WHEN excluded.product_name != '' THEN excluded.product_name ELSE inv_monthly_storage_fees.product_name END, "
                f"item_volume=COALESCE(inv_monthly_storage_fees.item_volume, excluded.item_volume), "
                f"ais_qty=excluded.ais_qty, "
                f"ais_amount=excluded.ais_amount, "
                f"total_fee=ROUND(inv_monthly_storage_fees.est_base_msf + inv_monthly_storage_fees.est_sus + excluded.ais_amount, 2), "
                f"age_breakdown_json=excluded.age_breakdown_json, "
                f"ais_source_file=excluded.ais_source_file, "
                f"imported_at=excluded.imported_at"
            )

        with self._lock:
            with self._connect() as conn:
                count = 0
                for r in rows:
                    fnsku = str(r.get("fnsku") or "").strip()
                    month = str(r.get("month_of_charge") or "").strip()
                    if not fnsku or not month:
                        continue
                    ais_amt = float(r.get("ais_amount") or 0.0)
                    vals = (
                        mkt, month, fnsku,
                        str(r.get("msku") or ""),
                        str(r.get("asin") or ""),
                        str(r.get("product_name") or "")[:512],
                        "",
                        _opt_float(r.get("item_volume")),
                        str(r.get("currency") or "USD")[:8],
                        "legacy",
                        0.0, 0.0, 0.0, None, None, 0,
                        0.0, 0.0,
                        int(r.get("ais_qty") or 0),
                        ais_amt,
                        round(ais_amt, 2),
                        str(r.get("age_breakdown_json") or "{}"),
                        "",
                        source_file[:255],
                        ts,
                    )
                    self._execute(conn, sql, vals)
                    count += 1
                conn.commit()
        return count

    def upsert_umsf_comparison_rows(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        *,
        imported_at: str | None = None,
    ) -> int:
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(imported_at)
        ph = self._ph()
        cols = [
            "marketplace", "month_of_charge", "fnsku", "msku", "asin", "product_name",
            "product_size_tier", "item_volume", "avg_qty_on_hand", "aged_qty_181_plus",
            "est_base_msf", "est_sus", "ais_total", "current_total", "umsf_total",
            "delta_total", "delta_total_pct", "current_per_unit", "umsf_per_unit",
            "delta_per_unit", "fc_count", "umsf_breakdown_json", "imported_at",
        ]
        placeholders = ", ".join([ph] * len(cols))
        col_list = ", ".join(cols)
        if self._backend == "mysql":
            updates = ", ".join(f"{c}=VALUES({c})" for c in cols[3:])
            sql = f"INSERT INTO inv_umsf_comparison ({col_list}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {updates}"
        else:
            sql = f"INSERT OR REPLACE INTO inv_umsf_comparison ({col_list}) VALUES ({placeholders})"

        with self._lock:
            with self._connect() as conn:
                count = 0
                for r in rows:
                    fnsku = str(r.get("fnsku") or "").strip()
                    month = str(r.get("month_of_charge") or "").strip()
                    if not fnsku or not month:
                        continue
                    vals = (
                        mkt, month, fnsku,
                        str(r.get("msku") or ""),
                        str(r.get("asin") or ""),
                        str(r.get("product_name") or "")[:512],
                        str(r.get("product_size_tier") or "")[:32],
                        _opt_float(r.get("item_volume")),
                        float(r.get("avg_qty_on_hand") or 0.0),
                        float(r.get("aged_qty_181_plus") or 0.0),
                        float(r.get("est_base_msf") or 0.0),
                        float(r.get("est_sus") or 0.0),
                        float(r.get("ais_total") or 0.0),
                        float(r.get("current_total") or 0.0),
                        float(r.get("umsf_total") or 0.0),
                        float(r.get("delta_total") or 0.0),
                        _opt_float(r.get("delta_total_pct")),
                        _opt_float(r.get("current_per_unit")),
                        _opt_float(r.get("umsf_per_unit")),
                        _opt_float(r.get("delta_per_unit")),
                        int(r.get("fc_count") or 0),
                        str(r.get("umsf_breakdown_json") or "{}"),
                        ts,
                    )
                    self._execute(conn, sql, vals)
                    count += 1
                conn.commit()
        return count

    def record_import_run(
        self,
        *,
        kind: str,
        marketplace: str,
        status: str,
        files_count: int,
        rows_count: int,
        detail: str,
        started_at: str,
        finished_at: str | None = None,
    ) -> None:
        self.init_schema()
        ph = self._ph()
        fin = self._ts(finished_at)
        with self._lock:
            with self._connect() as conn:
                self._execute(
                    conn,
                    f"INSERT INTO inv_import_runs (kind, marketplace, status, files_count, rows_count, detail, started_at, finished_at) "
                    f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})",
                    (kind, marketplace.upper(), status, files_count, rows_count, detail[:512], started_at, fin),
                )
                conn.commit()

    def recent_import_runs(self, limit: int = 10) -> list[dict[str, Any]]:
        self.init_schema()
        ph = self._ph()
        with self._connect() as conn:
            return self._fetchall(
                conn,
                f"SELECT id, kind, marketplace, status, files_count, rows_count, detail, started_at, finished_at "
                f"FROM inv_import_runs ORDER BY id DESC LIMIT {ph}",
                (limit,),
            )

    def get_storage_file_manifest(self, marketplace: str = "US") -> dict[str, dict[str, Any]]:
        self.init_schema()
        mkt = marketplace.upper()
        ph = self._ph()
        with self._connect() as conn:
            rows = self._fetchall(
                conn,
                f"SELECT file_name, file_size, file_mtime, kind, rows_count, imported_at "
                f"FROM inv_storage_files WHERE marketplace = {ph}",
                (mkt,),
            )
        return {str(r["file_name"]): r for r in rows}

    def upsert_storage_file_manifest(
        self,
        marketplace: str,
        file_name: str,
        file_size: int,
        file_mtime: float,
        kind: str,
        rows_count: int,
        *,
        imported_at: str | None = None,
    ) -> None:
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(imported_at)
        ph = self._ph()
        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_storage_files "
                f"(marketplace, file_name, file_size, file_mtime, kind, rows_count, imported_at) "
                f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}) "
                f"ON DUPLICATE KEY UPDATE "
                f"file_size=VALUES(file_size), file_mtime=VALUES(file_mtime), "
                f"kind=VALUES(kind), rows_count=VALUES(rows_count), imported_at=VALUES(imported_at)"
            )
        else:
            sql = (
                f"INSERT OR REPLACE INTO inv_storage_files "
                f"(marketplace, file_name, file_size, file_mtime, kind, rows_count, imported_at) "
                f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})"
            )
        with self._lock:
            with self._connect() as conn:
                self._execute(
                    conn,
                    sql,
                    (mkt, file_name[:255], int(file_size), float(file_mtime), kind[:32], int(rows_count), ts),
                )
                conn.commit()

    def _catalog_maps(self, catalog_store, marketplace: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
        if catalog_store is None:
            return {}, {}, {}, []
        try:
            res = catalog_store.query_skus(marketplace=marketplace, limit=2000, offset=0)
            items = res.get("items") or []
        except Exception:
            items = []
        by_msku: dict[str, dict[str, Any]] = {}
        by_fnsku: dict[str, dict[str, Any]] = {}
        by_asin: dict[str, dict[str, Any]] = {}
        for item in items:
            m = str(item.get("msku") or "").strip()
            f = str(item.get("fnsku") or "").strip()
            a = str(item.get("asin") or "").strip()
            if m:
                by_msku[m] = item
            if f and f not in by_fnsku:
                by_fnsku[f] = item
            if a and a not in by_asin:
                by_asin[a] = item
        return by_msku, by_fnsku, by_asin, items

    def query_overview(
        self,
        catalog_store=None,
        *,
        marketplace: str = "US",
        product_line: str | None = None,
        lifecycle: str | None = None,
        alert: str | None = None,
        age_bucket: str | None = None,
        q: str | None = None,
        sort_by: str = "aged_181_plus",
        sort_dir: str = "desc",
        limit: int = 300,
        offset: int = 0,
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        ph = self._ph()
        with self._connect() as conn:
            plan_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_planning_snapshot WHERE marketplace = {ph}",
                (mkt,),
            )

        by_msku, by_fnsku, by_asin, cat_items = self._catalog_maps(catalog_store, mkt)
        seen_mskus: set[str] = set()
        merged: list[dict[str, Any]] = []

        for p in plan_rows:
            msku = str(p.get("msku") or "")
            fnsku = str(p.get("fnsku") or "")
            asin = str(p.get("asin") or "")
            seen_mskus.add(msku)
            cat = by_msku.get(msku) or by_fnsku.get(fnsku) or by_asin.get(asin) or {}

            aged_181 = (
                int(p.get("age_181_270") or 0)
                + int(p.get("age_271_365") or 0)
                + int(p.get("age_366_455") or 0)
                + int(p.get("age_456_plus") or 0)
            )
            avail = int(p.get("available") or 0)
            inbound = int(p.get("inbound_quantity") or 0)
            reserved = int(p.get("reserved_total") or 0)
            total_fba = avail + inbound + reserved
            hist_dos = _opt_float(p.get("historical_days_of_supply"))
            exempt = str(p.get("low_inv_fee_exempt") or "").strip().lower()
            applied = str(p.get("low_inv_fee_applied") or "").strip().lower()
            health = str(p.get("health_status") or "").strip()
            low_inv_risk = (
                applied in ("yes", "true", "1", "y")
                or (hist_dos is not None and hist_dos < 28 and exempt not in ("yes", "true", "1", "y"))
                or any(k in health.lower() for k in ("low stock", "out of stock", "understock"))
            )
            est_next = float(p.get("est_storage_cost_next_month") or 0.0)
            est_ais = float(p.get("est_ais_total") or 0.0)
            try:
                ais_bd = json.loads(p.get("est_ais_breakdown_json") or "{}")
            except Exception:
                ais_bd = {}

            merged.append({
                "marketplace": mkt,
                "msku": msku,
                "fnsku": fnsku or str(cat.get("fnsku") or ""),
                "asin": asin or str(cat.get("asin") or ""),
                "title": str(cat.get("title") or p.get("product_name") or ""),
                "local_name": str(cat.get("local_name") or ""),
                "product_line": str(cat.get("product_line") or ""),
                "lifecycle": str(cat.get("lifecycle") or ""),
                "image_url": str(cat.get("image_url") or ""),
                "snapshot_date": str(p.get("snapshot_date") or ""),
                "currency": str(p.get("currency") or MARKETPLACE_CURRENCY.get(mkt, "USD")),
                "available": avail,
                "fc_transfer": int(p.get("fc_transfer") or 0),
                "inbound_quantity": inbound,
                "inbound_working": int(p.get("inbound_working") or 0),
                "inbound_shipped": int(p.get("inbound_shipped") or 0),
                "inbound_received": int(p.get("inbound_received") or 0),
                "reserved_total": reserved,
                "unfulfillable_quantity": int(p.get("unfulfillable_quantity") or 0),
                "pending_removal_quantity": int(p.get("pending_removal_quantity") or 0),
                "total_fba": total_fba,
                "lx_local_stock": cat.get("lx_local_stock"),
                "age_0_30": int(p.get("age_0_30") or 0),
                "age_31_60": int(p.get("age_31_60") or 0),
                "age_61_90": int(p.get("age_61_90") or 0),
                "age_0_90": int(p.get("age_0_90") or 0),
                "age_91_180": int(p.get("age_91_180") or 0),
                "age_181_270": int(p.get("age_181_270") or 0),
                "age_271_365": int(p.get("age_271_365") or 0),
                "age_366_455": int(p.get("age_366_455") or 0),
                "age_456_plus": int(p.get("age_456_plus") or 0),
                "aged_181_plus": aged_181,
                "days_of_supply": p.get("days_of_supply"),
                "total_days_of_supply": p.get("total_days_of_supply"),
                "historical_days_of_supply": hist_dos,
                "fba_min_inventory_level": p.get("fba_min_inventory_level"),
                "health_status": health,
                "low_inv_fee_exempt": str(p.get("low_inv_fee_exempt") or ""),
                "low_inv_fee_applied": str(p.get("low_inv_fee_applied") or ""),
                "low_inv_risk": low_inv_risk,
                "projected_low_stock_date": str(p.get("projected_low_stock_date") or ""),
                "projected_low_stock_cause": str(p.get("projected_low_stock_cause") or ""),
                "sell_through": _opt_float(p.get("sell_through")),
                "storage_volume": _opt_float(p.get("storage_volume")),
                "estimated_excess_qty": int(p.get("estimated_excess_qty") or 0),
                "recommended_removal_qty": int(p.get("recommended_removal_qty") or 0),
                "recommended_action": str(p.get("recommended_action") or ""),
                "recommended_ship_in_qty": p.get("recommended_ship_in_qty"),
                "recommended_ship_in_date": str(p.get("recommended_ship_in_date") or ""),
                "no_sale_last_6m": int(p.get("no_sale_last_6m") or 0),
                "est_storage_cost_next_month": round(est_next, 2),
                "est_ais_total": round(est_ais, 2),
                "est_total_next_fee": round(est_next + est_ais, 2),
                "est_ais_breakdown": ais_bd,
                "units_shipped_t7": int(p.get("units_shipped_t7") or 0),
                "units_shipped_t30": int(p.get("units_shipped_t30") or 0),
                "has_planning": True,
            })

        # Fallback: include catalog-only SKUs that hold FBA or local inventory
        for cat in cat_items:
            msku = str(cat.get("msku") or "").strip()
            if not msku or msku in seen_mskus:
                continue
            avail = int(cat.get("fba_available") or 0)
            inbound = int(cat.get("fba_inbound") or 0)
            reserved = int(cat.get("fba_reserved") or 0)
            local_stk = int(cat.get("lx_local_stock") or 0)
            if avail + inbound + reserved + local_stk <= 0:
                continue
            merged.append({
                "marketplace": mkt,
                "msku": msku,
                "fnsku": str(cat.get("fnsku") or ""),
                "asin": str(cat.get("asin") or ""),
                "title": str(cat.get("title") or ""),
                "local_name": str(cat.get("local_name") or ""),
                "product_line": str(cat.get("product_line") or ""),
                "lifecycle": str(cat.get("lifecycle") or ""),
                "image_url": str(cat.get("image_url") or ""),
                "snapshot_date": "",
                "currency": str(cat.get("currency") or MARKETPLACE_CURRENCY.get(mkt, "USD")),
                "available": avail,
                "fc_transfer": 0,
                "inbound_quantity": inbound,
                "inbound_working": 0,
                "inbound_shipped": 0,
                "inbound_received": 0,
                "reserved_total": reserved,
                "unfulfillable_quantity": int(cat.get("fba_unfulfillable") or 0),
                "pending_removal_quantity": 0,
                "total_fba": avail + inbound + reserved,
                "lx_local_stock": cat.get("lx_local_stock"),
                "age_0_30": 0, "age_31_60": 0, "age_61_90": 0, "age_0_90": 0,
                "age_91_180": 0, "age_181_270": 0, "age_271_365": 0,
                "age_366_455": 0, "age_456_plus": 0, "aged_181_plus": 0,
                "days_of_supply": cat.get("dos"),
                "total_days_of_supply": None,
                "historical_days_of_supply": None,
                "fba_min_inventory_level": None,
                "health_status": "",
                "low_inv_fee_exempt": "",
                "low_inv_fee_applied": "",
                "low_inv_risk": False,
                "projected_low_stock_date": "",
                "projected_low_stock_cause": "",
                "sell_through": None,
                "storage_volume": None,
                "estimated_excess_qty": 0,
                "recommended_removal_qty": 0,
                "recommended_action": "",
                "recommended_ship_in_qty": None,
                "recommended_ship_in_date": "",
                "no_sale_last_6m": 0,
                "est_storage_cost_next_month": 0.0,
                "est_ais_total": 0.0,
                "est_total_next_fee": 0.0,
                "est_ais_breakdown": {},
                "units_shipped_t7": int(cat.get("sales_7d") or 0),
                "units_shipped_t30": int(cat.get("sales_30d") or 0),
                "has_planning": False,
            })

        # Compute summary across all marketplace items before filtering
        snapshot_date = max((r["snapshot_date"] for r in merged if r["snapshot_date"]), default="")
        age_totals = {
            "0_30": sum(r["age_0_30"] for r in merged),
            "31_60": sum(r["age_31_60"] for r in merged),
            "61_90": sum(r["age_61_90"] for r in merged),
            "91_180": sum(r["age_91_180"] for r in merged),
            "181_270": sum(r["age_181_270"] for r in merged),
            "271_365": sum(r["age_271_365"] for r in merged),
            "366_455": sum(r["age_366_455"] for r in merged),
            "456_plus": sum(r["age_456_plus"] for r in merged),
        }
        summary = {
            "total_skus": len(merged),
            "planning_skus": sum(1 for r in merged if r["has_planning"]),
            "snapshot_date": snapshot_date,
            "total_available": sum(r["available"] for r in merged),
            "total_inbound": sum(r["inbound_quantity"] for r in merged),
            "total_reserved": sum(r["reserved_total"] for r in merged),
            "total_local": sum(int(r["lx_local_stock"] or 0) for r in merged),
            "aged_181_plus": sum(r["aged_181_plus"] for r in merged),
            "aged_181_skus": sum(1 for r in merged if r["aged_181_plus"] > 0),
            "aging_91_180": sum(r["age_91_180"] for r in merged),
            "aging_91_180_skus": sum(1 for r in merged if r["age_91_180"] > 0),
            "excess_qty": sum(r["estimated_excess_qty"] for r in merged),
            "excess_skus": sum(1 for r in merged if r["estimated_excess_qty"] > 0),
            "low_inv_risk_skus": sum(1 for r in merged if r["low_inv_risk"]),
            "est_next_month_storage": round(sum(r["est_storage_cost_next_month"] for r in merged), 2),
            "est_next_ais": round(sum(r["est_ais_total"] for r in merged), 2),
            "est_total_next_fee": round(sum(r["est_total_next_fee"] for r in merged), 2),
            "age_buckets": age_totals,
        }
        facets = {
            "product_lines": sorted({r["product_line"] for r in merged if r["product_line"]}),
            "lifecycles": sorted({r["lifecycle"] for r in merged if r["lifecycle"]}),
        }

        # Apply filters
        filtered = merged
        if product_line:
            filtered = [r for r in filtered if r["product_line"] == product_line]
        if lifecycle:
            filtered = [r for r in filtered if r["lifecycle"] == lifecycle]
        if alert:
            a = alert.strip().lower()
            if a == "aged_181":
                filtered = [r for r in filtered if r["aged_181_plus"] > 0]
            elif a == "aging_91_180":
                filtered = [r for r in filtered if r["age_91_180"] > 0]
            elif a == "excess":
                filtered = [r for r in filtered if r["estimated_excess_qty"] > 0]
            elif a == "low_inv_risk":
                filtered = [r for r in filtered if r["low_inv_risk"]]
            elif a == "low_stock":
                filtered = [r for r in filtered if 0 <= r["available"] < 50]
        if age_bucket:
            bkey = f"age_{age_bucket}"
            if bkey in ("age_0_30", "age_31_60", "age_61_90", "age_91_180", "age_181_270", "age_271_365", "age_366_455", "age_456_plus"):
                filtered = [r for r in filtered if int(r.get(bkey) or 0) > 0]
        if q:
            ql = q.strip().lower()
            filtered = [
                r for r in filtered
                if ql in r["msku"].lower()
                or ql in r["fnsku"].lower()
                or ql in r["asin"].lower()
                or ql in r["local_name"].lower()
                or ql in r["title"].lower()
                or ql in r["product_line"].lower()
            ]

        reverse = sort_dir.lower() != "asc"
        valid_sort = {
            "aged_181_plus", "available", "inbound_quantity", "total_fba",
            "estimated_excess_qty", "est_total_next_fee", "est_storage_cost_next_month",
            "days_of_supply", "age_91_180", "units_shipped_t30", "msku",
        }
        skey = sort_by if sort_by in valid_sort else "aged_181_plus"

        def _sort_val(item: dict[str, Any]):
            v = item.get(skey)
            if v is None:
                return (1, 0 if skey != "msku" else "")
            return (0, v)

        filtered.sort(key=_sort_val, reverse=reverse)
        total = len(filtered)
        page_items = filtered[offset: offset + limit]
        cur_code, cur_sym = resolve_currency(mkt, merged)
        return {
            "marketplace": mkt,
            "currency": cur_code,
            "currency_symbol": cur_sym,
            "summary": summary,
            "facets": facets,
            "total": total,
            "items": page_items,
        }

    def query_storage_fees(
        self,
        catalog_store=None,
        *,
        marketplace: str = "US",
        month: str | None = None,
        fee_type: str = "all",
        group_by: str = "sku",
        size_tier: str | None = None,
        product_line: str | None = None,
        age_tier: str | None = None,
        lifecycle: str | None = None,
        condition: str | None = None,
        diagnosis: str | None = None,
        refurbished: str = "all",
        q: str | None = None,
        sort_by: str = "total_fee",
        limit: int = 200,
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        ph = self._ph()
        with self._connect() as conn:
            fee_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_monthly_storage_fees WHERE marketplace = {ph} ORDER BY month_of_charge ASC, total_fee DESC",
                (mkt,),
            )
            umsf_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_umsf_comparison WHERE marketplace = {ph} ORDER BY month_of_charge ASC, delta_total DESC",
                (mkt,),
            )
            plan_rows = self._fetchall(
                conn,
                f"SELECT msku, fnsku, asin, snapshot_date, available, inbound_quantity, reserved_total, "
                f"unfulfillable_quantity, pending_removal_quantity, "
                f"age_181_270, age_271_365, age_366_455, age_456_plus "
                f"FROM inv_planning_snapshot WHERE marketplace = {ph}",
                (mkt,),
            )
        runs = self.recent_import_runs(10)

        by_msku, by_fnsku, by_asin, _ = self._catalog_maps(catalog_store, mkt)
        plan_by_fnsku: dict[str, dict[str, Any]] = {}
        plan_by_msku: dict[str, dict[str, Any]] = {}
        plan_by_asin: dict[str, dict[str, Any]] = {}
        live_snapshot_date = ""
        for p in plan_rows:
            sd = str(p.get("snapshot_date") or "")
            if sd > live_snapshot_date:
                live_snapshot_date = sd
            if p.get("fnsku"):
                plan_by_fnsku.setdefault(str(p["fnsku"]), p)
            if p.get("msku"):
                plan_by_msku.setdefault(str(p["msku"]), p)
            if p.get("asin"):
                plan_by_asin.setdefault(str(p["asin"]), p)

        fnsku_size_tier: dict[str, str] = {}
        fnsku_mskus: dict[str, set[str]] = {}
        for r in fee_rows:
            fn_key = str(r["fnsku"])
            st_val = str(r.get("product_size_tier") or "").strip()
            if st_val:
                fnsku_size_tier.setdefault(fn_key, st_val)
            m_val = str(r.get("msku") or "").strip()
            if m_val:
                fnsku_mskus.setdefault(fn_key, set()).add(m_val)

        def _detect_condition(fnsku_val: str, asin_val: str) -> tuple[bool, str]:
            candidates: list[str] = list(fnsku_mskus.get(fnsku_val, set()))
            plan_m = str((plan_by_fnsku.get(fnsku_val) or {}).get("msku") or "").strip()
            if plan_m:
                candidates.append(plan_m)
            cat_fn_msku = str((by_fnsku.get(fnsku_val) or {}).get("msku") or "").strip()
            if cat_fn_msku:
                candidates.append(cat_fn_msku)

            for m in candidates:
                ml = m.lower()
                if ml.startswith("amzn.gr."):
                    if ml.endswith("-ln"):
                        return True, "Used - Like New"
                    if ml.endswith("-vg"):
                        return True, "Used - Very Good"
                    if ml.endswith("-g"):
                        return True, "Used - Good"
                    if ml.endswith("-a"):
                        return True, "Used - Acceptable"
                    return True, "Used - Unknown"

            seen_m = fnsku_mskus.get(fnsku_val, set())
            if fnsku_val not in by_fnsku and not any(not m.lower().startswith("amzn.gr.") for m in seen_m):
                asin_cat = by_asin.get(asin_val) or {}
                prim_fn = str(asin_cat.get("fnsku") or "").strip()
                if prim_fn and prim_fn != fnsku_val:
                    return True, "Used - Unknown"
            return False, "New"

        enriched_rows: list[dict[str, Any]] = []
        for r in fee_rows:
            fnsku = str(r["fnsku"])
            msku = str(r.get("msku") or "")
            asin = str(r.get("asin") or "")
            exact_cat = by_msku.get(msku) or by_fnsku.get(fnsku) or {}
            cat = exact_cat or by_asin.get(asin) or {}
            row = dict(r)
            row["_fnsku"] = fnsku
            row["_msku"] = msku or str(exact_cat.get("msku") or "")
            row["_asin"] = asin or str(cat.get("asin") or "")
            row["_parent_asin"] = str(cat.get("parent_asin") or "")
            row["_parent_sku"] = str(cat.get("parent_sku") or "")
            row["_product_name"] = str(cat.get("local_name") or r.get("product_name") or cat.get("title") or "")
            row["_product_line"] = str(cat.get("product_line") or "")
            row["_lifecycle"] = str(cat.get("lifecycle") or "")
            row["_size_tier"] = str(r.get("product_size_tier") or fnsku_size_tier.get(fnsku) or "")
            is_ref, cond_label = _detect_condition(fnsku, row["_asin"])
            row["_is_refurbished"] = is_ref
            row["_condition"] = cond_label
            try:
                age_bd = json.loads(r.get("age_breakdown_json") or "{}")
            except Exception:
                age_bd = {}
            row["_age_bd"] = age_bd if isinstance(age_bd, dict) else {}
            enriched_rows.append(row)

        ft = (fee_type or "all").strip().lower()
        st_filter = size_tier.strip() if size_tier and size_tier.strip() else ""
        pl_filters = {p.strip() for p in (product_line or "").split(",") if p.strip()}
        age_tier_filters = {t.strip() for t in (age_tier or "").split(",") if t.strip()}
        lc_filters = {v.strip() for v in (lifecycle or "").split(",") if v.strip()}
        cond_filters = {v.strip() for v in (condition or "").split(",") if v.strip()}
        diag_filters = {d.strip() for d in (diagnosis or "").split(",") if d.strip()}
        ref_mode = (refurbished or "all").strip().lower()
        ql = q.strip().lower() if q and q.strip() else ""

        def _match_pl(val: str) -> bool:
            if not pl_filters:
                return True
            if not val:
                return "未分类产品线" in pl_filters
            return val in pl_filters

        def _match_lc(val: str) -> bool:
            if not lc_filters:
                return True
            if not val:
                return "未分级" in lc_filters
            return val in lc_filters

        def _match_cond(val: str) -> bool:
            if not cond_filters:
                return True
            return (val or "New") in cond_filters

        def _match_refurb(is_ref: bool) -> bool:
            if ref_mode == "exclude":
                return not is_ref
            if ref_mode == "only":
                return is_ref
            return True

        def _match_age_tier(bd_map: dict[str, Any] | None) -> bool:
            if not age_tier_filters:
                return True
            for tier, info in (bd_map or {}).items():
                if tier in age_tier_filters and (
                    int((info or {}).get("qty") or 0) > 0
                    or float((info or {}).get("amount") or 0.0) > 0
                ):
                    return True
            return False

        def _matches_dim_filters(row: dict[str, Any]) -> bool:
            if ft == "ais" and not (float(row.get("ais_amount") or 0.0) > 0 or int(row.get("ais_qty") or 0) > 0):
                return False
            if st_filter:
                if st_filter == "未标注":
                    if row["_size_tier"]:
                        return False
                elif row["_size_tier"] != st_filter:
                    return False
            if not _match_pl(row["_product_line"]):
                return False
            if not _match_age_tier(row["_age_bd"]):
                return False
            if not _match_lc(row["_lifecycle"]):
                return False
            if not _match_cond(row["_condition"]):
                return False
            if not _match_refurb(row["_is_refurbished"]):
                return False
            if ql:
                if not (
                    ql in row["_fnsku"].lower()
                    or ql in row["_msku"].lower()
                    or ql in row["_asin"].lower()
                    or ql in row["_parent_asin"].lower()
                    or ql in row["_parent_sku"].lower()
                    or ql in row["_product_name"].lower()
                    or ql in row["_product_line"].lower()
                ):
                    return False
            return True

        # Monthly trend aggregation (responds to active dimension filters, spans all months)
        def _build_trend(allowed_fnskus: set[str] | None = None):
            t_map: dict[str, dict[str, Any]] = {}
            for r in enriched_rows:
                if not _matches_dim_filters(r):
                    continue
                if allowed_fnskus is not None and r["_fnsku"] not in allowed_fnskus:
                    continue
                m = str(r["month_of_charge"])
                t = t_map.setdefault(m, {
                    "month": m,
                    "regime": str(r.get("regime") or "legacy"),
                    "base_msf": 0.0,
                    "sus": 0.0,
                    "msf_total": 0.0,
                    "msf_sku_count": 0,
                    "ais_amount": 0.0,
                    "ais_qty": 0,
                    "ais_sku_count": 0,
                    "total_fee": 0.0,
                    "fnsku_count": 0,
                    "avg_qty_on_hand": 0.0,
                })
                row_base = float(r.get("est_base_msf") or 0.0)
                row_sus = float(r.get("est_sus") or 0.0)
                row_ais = float(r.get("ais_amount") or 0.0)
                row_ais_qty = int(r.get("ais_qty") or 0)
                t["base_msf"] = round(t["base_msf"] + row_base, 2)
                t["sus"] = round(t["sus"] + row_sus, 2)
                t["msf_total"] = round(t["base_msf"] + t["sus"], 2)
                if row_base > 0 or row_sus > 0 or float(r.get("avg_qty_on_hand") or 0.0) > 0:
                    t["msf_sku_count"] += 1
                t["ais_amount"] = round(t["ais_amount"] + row_ais, 2)
                t["ais_qty"] += row_ais_qty
                if row_ais > 0 or row_ais_qty > 0:
                    t["ais_sku_count"] += 1
                t["total_fee"] = round(t["total_fee"] + float(r.get("total_fee") or 0.0), 2)
                t["fnsku_count"] += 1
                t["avg_qty_on_hand"] = round(t["avg_qty_on_hand"] + float(r.get("avg_qty_on_hand") or 0.0), 1)
            m_trend = [t_map[m] for m in sorted(t_map)]
            l_row = m_trend[-1] if m_trend else None
            c_tot = round(sum(t["total_fee"] for t in m_trend), 2)
            c_ais = round(sum(t["ais_amount"] for t in m_trend), 2)
            c_aqty = sum(t["ais_qty"] for t in m_trend)
            c_msf = round(sum(t["msf_total"] for t in m_trend), 2)
            c_sus = round(sum(t["sus"] for t in m_trend), 2)
            m_rows = [t for t in m_trend if t["msf_total"] > 0 or t["msf_sku_count"] > 0]
            a_rows = [t for t in m_trend if t["ais_amount"] > 0 or t["ais_qty"] > 0]
            return (
                m_trend,
                l_row,
                c_tot,
                c_ais,
                c_aqty,
                c_msf,
                c_sus,
                m_rows[-1] if m_rows else None,
                a_rows[-1] if a_rows else None,
            )

        (
            monthly_trend,
            latest,
            cum_total,
            cum_ais,
            cum_ais_qty,
            cum_msf,
            cum_sus,
            latest_msf_row,
            latest_ais_row,
        ) = _build_trend(None)

        # SKU table (filtered by selected month or aggregated across all months)
        selected_month = month.strip() if month and month.strip() else None
        sku_agg: dict[str, dict[str, Any]] = {}
        for r in enriched_rows:
            if selected_month and str(r["month_of_charge"]) != selected_month:
                continue
            fnsku = r["_fnsku"]

            entry = sku_agg.get(fnsku)
            if entry is None:
                p_live = plan_by_fnsku.get(fnsku) or (plan_by_msku.get(r["_msku"]) if r["_msku"] else None)
                if p_live is not None:
                    live_avail = int(p_live.get("available") or 0)
                    live_res = int(p_live.get("reserved_total") or 0)
                    live_unful = int(p_live.get("unfulfillable_quantity") or 0)
                    live_pend = int(p_live.get("pending_removal_quantity") or 0)
                    live_inb = int(p_live.get("inbound_quantity") or 0)
                    live_billable: int | None = live_avail + live_res + live_unful
                    live_aged: int | None = (
                        int(p_live.get("age_181_270") or 0)
                        + int(p_live.get("age_271_365") or 0)
                        + int(p_live.get("age_366_455") or 0)
                        + int(p_live.get("age_456_plus") or 0)
                    )
                else:
                    cat_live = by_fnsku.get(fnsku) or (by_msku.get(r["_msku"]) if r["_msku"] else None) or {}
                    if cat_live.get("fba_available") is not None:
                        live_avail = int(cat_live.get("fba_available") or 0)
                        live_res = int(cat_live.get("fba_reserved") or 0)
                        live_unful = 0
                        live_pend = 0
                        live_inb = int(cat_live.get("fba_inbound") or 0)
                        live_billable = live_avail + live_res
                        live_aged = None
                    else:
                        live_avail = live_res = live_unful = live_pend = live_inb = None
                        live_billable = None
                        live_aged = None
                entry = {
                    "fnsku": fnsku,
                    "msku": r["_msku"],
                    "asin": r["_asin"],
                    "parent_asin": r["_parent_asin"],
                    "parent_sku": r["_parent_sku"],
                    "product_name": r["_product_name"],
                    "product_line": r["_product_line"],
                    "lifecycle": r["_lifecycle"],
                    "is_refurbished": r["_is_refurbished"],
                    "condition": r["_condition"],
                    "product_size_tier": r["_size_tier"],
                    "live_billable_stock": live_billable,
                    "live_available": live_avail,
                    "live_reserved": live_res,
                    "live_unfulfillable": live_unful,
                    "live_pending_removal": live_pend,
                    "live_inbound": live_inb,
                    "live_aged_181": live_aged,
                    "months_count": 0,
                    "avg_qty_on_hand": 0.0,
                    "est_total_volume": 0.0,
                    "fc_count": 0,
                    "est_base_msf": 0.0,
                    "est_sus": 0.0,
                    "msf_total": 0.0,
                    "ais_qty": 0,
                    "ais_amount": 0.0,
                    "total_fee": 0.0,
                    "age_breakdown": {},
                }
                sku_agg[fnsku] = entry

            entry["months_count"] += 1
            entry["avg_qty_on_hand"] = round(entry["avg_qty_on_hand"] + float(r.get("avg_qty_on_hand") or 0.0), 1)
            entry["est_total_volume"] = round(entry["est_total_volume"] + float(r.get("est_total_volume") or 0.0), 4)
            entry["fc_count"] = max(entry["fc_count"], int(r.get("fc_count") or 0))
            entry["est_base_msf"] = round(entry["est_base_msf"] + float(r.get("est_base_msf") or 0.0), 2)
            entry["est_sus"] = round(entry["est_sus"] + float(r.get("est_sus") or 0.0), 2)
            entry["msf_total"] = round(entry["est_base_msf"] + entry["est_sus"], 2)
            entry["ais_qty"] += int(r.get("ais_qty") or 0)
            entry["ais_amount"] = round(entry["ais_amount"] + float(r.get("ais_amount") or 0.0), 2)
            entry["total_fee"] = round(entry["total_fee"] + float(r.get("total_fee") or 0.0), 2)
            if not entry["product_size_tier"] and r.get("product_size_tier"):
                entry["product_size_tier"] = str(r["product_size_tier"])
            try:
                bd = json.loads(r.get("age_breakdown_json") or "{}")
                for tier, info in bd.items():
                    t_cur = entry["age_breakdown"].setdefault(tier, {"qty": 0, "amount": 0.0})
                    t_cur["qty"] += int(info.get("qty") or 0)
                    t_cur["amount"] = round(t_cur["amount"] + float(info.get("amount") or 0.0), 2)
            except Exception:
                pass

        sku_list = list(sku_agg.values())
        diag_rank = {
            "urgent_clear": 4,
            "aged_bleed": 3,
            "oversize_watch": 2,
            "aged_watch": 1,
            "healthy": 0,
        }
        for item in sku_list:
            m_cnt = max(int(item["months_count"] or 1), 1)
            raw_qty_sum = float(item["avg_qty_on_hand"] or 0.0)
            if selected_month is None and m_cnt > 1:
                item["avg_qty_on_hand"] = round(raw_qty_sum / m_cnt, 1)
            item["fee_per_unit_month"] = round(item["total_fee"] / raw_qty_sum, 2) if raw_qty_sum > 0 else None

            bd_map = item.get("age_breakdown") or {}
            aged_366 = round(
                float((bd_map.get("366-455") or {}).get("amount") or 0.0)
                + float((bd_map.get("456+") or {}).get("amount") or 0.0),
                2,
            )
            item["aged_366_plus_amount"] = aged_366
            if aged_366 > 0:
                item["diagnosis"] = "urgent_clear"
            elif item["ais_amount"] > 0 and (item["ais_amount"] >= item["msf_total"] or item["ais_amount"] >= 10.0):
                item["diagnosis"] = "aged_bleed"
            elif item["product_size_tier"] == "Oversize" and item["msf_total"] >= 10.0:
                item["diagnosis"] = "oversize_watch"
            elif item["ais_amount"] > 0:
                item["diagnosis"] = "aged_watch"
            else:
                item["diagnosis"] = "healthy"

        # Structural breakdowns & facets within selected_month scope (before dimension filters)
        scope_total_fee = sum(r["total_fee"] for r in sku_list)
        size_tier_map: dict[str, dict[str, Any]] = {}
        product_line_map: dict[str, dict[str, Any]] = {}
        lifecycle_map: dict[str, dict[str, Any]] = {}
        condition_map: dict[str, dict[str, Any]] = {}
        age_tier_totals: dict[str, dict[str, Any]] = {}
        for r in sku_list:
            st_key = r["product_size_tier"] or "未标注"
            st_ent = size_tier_map.setdefault(st_key, {
                "key": st_key,
                "label": st_key,
                "sku_count": 0,
                "msf_total": 0.0,
                "ais_amount": 0.0,
                "ais_qty": 0,
                "total_fee": 0.0,
            })
            st_ent["sku_count"] += 1
            st_ent["msf_total"] = round(st_ent["msf_total"] + r["msf_total"], 2)
            st_ent["ais_amount"] = round(st_ent["ais_amount"] + r["ais_amount"], 2)
            st_ent["ais_qty"] += r["ais_qty"]
            st_ent["total_fee"] = round(st_ent["total_fee"] + r["total_fee"], 2)

            pl_key = r["product_line"] or "未分类"
            pl_ent = product_line_map.setdefault(pl_key, {
                "key": pl_key,
                "label": pl_key,
                "sku_count": 0,
                "msf_total": 0.0,
                "ais_amount": 0.0,
                "total_fee": 0.0,
            })
            pl_ent["sku_count"] += 1
            pl_ent["msf_total"] = round(pl_ent["msf_total"] + r["msf_total"], 2)
            pl_ent["ais_amount"] = round(pl_ent["ais_amount"] + r["ais_amount"], 2)
            pl_ent["total_fee"] = round(pl_ent["total_fee"] + r["total_fee"], 2)

            lc_key = r["lifecycle"] or "未分级"
            lc_ent = lifecycle_map.setdefault(lc_key, {
                "key": lc_key,
                "label": lc_key,
                "sku_count": 0,
                "msf_total": 0.0,
                "ais_amount": 0.0,
                "total_fee": 0.0,
            })
            lc_ent["sku_count"] += 1
            lc_ent["msf_total"] = round(lc_ent["msf_total"] + r["msf_total"], 2)
            lc_ent["ais_amount"] = round(lc_ent["ais_amount"] + r["ais_amount"], 2)
            lc_ent["total_fee"] = round(lc_ent["total_fee"] + r["total_fee"], 2)

            cond_key = r.get("condition") or "New"
            cond_ent = condition_map.setdefault(cond_key, {
                "key": cond_key,
                "label": cond_key,
                "sku_count": 0,
                "msf_total": 0.0,
                "ais_amount": 0.0,
                "total_fee": 0.0,
            })
            cond_ent["sku_count"] += 1
            cond_ent["msf_total"] = round(cond_ent["msf_total"] + r["msf_total"], 2)
            cond_ent["ais_amount"] = round(cond_ent["ais_amount"] + r["ais_amount"], 2)
            cond_ent["total_fee"] = round(cond_ent["total_fee"] + r["total_fee"], 2)

            for tier, info in (r.get("age_breakdown") or {}).items():
                at_ent = age_tier_totals.setdefault(tier, {"tier": tier, "qty": 0, "amount": 0.0})
                at_ent["qty"] += int(info.get("qty") or 0)
                at_ent["amount"] = round(at_ent["amount"] + float(info.get("amount") or 0.0), 2)

        by_size_tier = sorted(size_tier_map.values(), key=lambda x: x["total_fee"], reverse=True)
        for st_ent in by_size_tier:
            st_ent["pct"] = round(st_ent["total_fee"] / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0

        pl_sorted = sorted(product_line_map.values(), key=lambda x: x["total_fee"], reverse=True)
        by_product_line = pl_sorted
        for pl_ent in by_product_line:
            pl_ent["pct"] = round(pl_ent["total_fee"] / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0

        by_lifecycle = sorted(lifecycle_map.values(), key=lambda x: x["total_fee"], reverse=True)
        for lc_ent in by_lifecycle:
            lc_ent["pct"] = round(lc_ent["total_fee"] / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0

        by_condition = sorted(condition_map.values(), key=lambda x: x["total_fee"], reverse=True)
        for cond_ent in by_condition:
            cond_ent["pct"] = round(cond_ent["total_fee"] / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0

        sku_by_fee = sorted(sku_list, key=lambda x: x["total_fee"], reverse=True)
        by_top_sku: list[dict[str, Any]] = []
        for r in sku_by_fee[:7]:
            label = r["msku"] or r["fnsku"]
            by_top_sku.append({
                "key": label,
                "label": label,
                "asin": r["asin"],
                "product_line": r["product_line"],
                "msf_total": r["msf_total"],
                "ais_amount": r["ais_amount"],
                "total_fee": r["total_fee"],
                "pct": round(r["total_fee"] / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0,
            })
        if len(sku_by_fee) > 7:
            rest_skus = sku_by_fee[7:]
            rest_tot = round(sum(x["total_fee"] for x in rest_skus), 2)
            by_top_sku.append({
                "key": "__other__",
                "label": f"其余 {len(rest_skus)} 个 SKU",
                "asin": "",
                "product_line": "",
                "msf_total": round(sum(x["msf_total"] for x in rest_skus), 2),
                "ais_amount": round(sum(x["ais_amount"] for x in rest_skus), 2),
                "total_fee": rest_tot,
                "pct": round(rest_tot / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0,
            })

        aged_366_plus_total = round(
            float((age_tier_totals.get("366-455") or {}).get("amount") or 0.0)
            + float((age_tier_totals.get("456+") or {}).get("amount") or 0.0),
            2,
        )

        canonical_age_tiers = ("181-210", "211-240", "241-270", "271-300", "301-330", "331-365", "365+", "366-455", "456+")
        scope_ais_total = sum(v["amount"] for v in age_tier_totals.values())
        by_age_tier: list[dict[str, Any]] = []
        for tier in canonical_age_tiers:
            info = age_tier_totals.get(tier)
            if info and (info["qty"] > 0 or info["amount"] > 0):
                by_age_tier.append({
                    "tier": tier,
                    "qty": info["qty"],
                    "amount": info["amount"],
                    "pct": round(info["amount"] / scope_ais_total * 100, 1) if scope_ais_total > 0 else 0.0,
                })
        for tier, info in age_tier_totals.items():
            if tier not in canonical_age_tiers and (info["qty"] > 0 or info["amount"] > 0):
                by_age_tier.append({
                    "tier": tier,
                    "qty": info["qty"],
                    "amount": info["amount"],
                    "pct": round(info["amount"] / scope_ais_total * 100, 1) if scope_ais_total > 0 else 0.0,
                })

        facets = {
            "product_lines": sorted({r["product_line"] for r in sku_list if r["product_line"]}),
            "size_tiers": sorted({r["product_size_tier"] for r in sku_list if r["product_size_tier"]}),
        }

        if ft == "msf":
            sku_list = [r for r in sku_list if r["msf_total"] > 0 or r["avg_qty_on_hand"] > 0]
        elif ft == "ais":
            sku_list = [r for r in sku_list if r["ais_amount"] > 0 or r["ais_qty"] > 0]

        if size_tier:
            st_filter = size_tier.strip()
            if st_filter == "未标注":
                sku_list = [r for r in sku_list if not r["product_size_tier"]]
            else:
                sku_list = [r for r in sku_list if r["product_size_tier"] == st_filter]
        if pl_filters:
            sku_list = [r for r in sku_list if _match_pl(r["product_line"])]
        if age_tier_filters:
            sku_list = [r for r in sku_list if _match_age_tier(r.get("age_breakdown"))]
        if lc_filters:
            sku_list = [r for r in sku_list if _match_lc(r["lifecycle"])]
        if cond_filters:
            sku_list = [r for r in sku_list if _match_cond(r.get("condition") or "New")]
        if ref_mode != "all":
            sku_list = [r for r in sku_list if _match_refurb(bool(r.get("is_refurbished")))]
        if diag_filters:
            sku_list = [r for r in sku_list if r.get("diagnosis") in diag_filters]
            diag_fnskus = {r["fnsku"] for r in sku_list}
            (
                monthly_trend,
                latest,
                cum_total,
                cum_ais,
                cum_ais_qty,
                cum_msf,
                cum_sus,
                latest_msf_row,
                latest_ais_row,
            ) = _build_trend(diag_fnskus)

        if q:
            ql = q.strip().lower()
            sku_list = [
                r for r in sku_list
                if ql in r["fnsku"].lower()
                or ql in r["msku"].lower()
                or ql in r["asin"].lower()
                or ql in r["parent_asin"].lower()
                or ql in r["product_name"].lower()
                or ql in r["product_line"].lower()
            ]

        filtered_total_fee = sum(r["total_fee"] for r in sku_list)
        for r in sku_list:
            r["share_pct"] = round(r["total_fee"] / filtered_total_fee * 100, 1) if filtered_total_fee > 0 else 0.0

        valid_sort = {
            "total_fee", "msf_total", "est_base_msf", "est_sus",
            "avg_qty_on_hand", "est_total_volume", "ais_amount", "ais_qty", "sku_count",
        }
        default_sort = "msf_total" if ft == "msf" else ("ais_amount" if ft == "ais" else "total_fee")
        skey = sort_by if sort_by in valid_sort else default_sort
        sku_sort_key = "total_fee" if skey == "sku_count" else skey
        sku_list.sort(key=lambda x: float(x.get(sku_sort_key) or 0.0), reverse=True)

        gb = (group_by or "sku").strip().lower()
        if gb not in ("sku", "parent_asin", "product_line", "size_tier"):
            gb = "sku"

        groups: list[dict[str, Any]] = []
        if gb != "sku":
            gmap: dict[str, dict[str, Any]] = {}
            for r in sku_list:
                if gb == "parent_asin":
                    gkey = r["parent_asin"] or r["asin"] or r["fnsku"]
                    is_standalone = not bool(r["parent_asin"])
                    glabel = gkey
                elif gb == "product_line":
                    gkey = r["product_line"] or "未分类产品线"
                    is_standalone = False
                    glabel = gkey
                else:
                    gkey = r["product_size_tier"] or "未标注尺寸"
                    is_standalone = False
                    glabel = gkey

                g = gmap.get(gkey)
                if g is None:
                    g = {
                        "group_key": gkey,
                        "group_label": glabel,
                        "is_standalone": is_standalone,
                        "sku_count": 0,
                        "avg_qty_on_hand": 0.0,
                        "est_total_volume": 0.0,
                        "est_base_msf": 0.0,
                        "est_sus": 0.0,
                        "msf_total": 0.0,
                        "ais_qty": 0,
                        "ais_amount": 0.0,
                        "total_fee": 0.0,
                        "aged_366_plus_amount": 0.0,
                        "fee_per_unit_month": None,
                        "diagnosis": "healthy",
                        "share_pct": 0.0,
                        "size_tiers": set(),
                        "_product_lines": set(),
                        "_parent_skus": set(),
                        "_first_name": r["product_name"],
                        "_qty_months": 0.0,
                        "_has_live": False,
                        "_has_live_aged": False,
                        "live_billable_stock": 0,
                        "live_available": 0,
                        "live_reserved": 0,
                        "live_unfulfillable": 0,
                        "live_pending_removal": 0,
                        "live_inbound": 0,
                        "live_aged_181": 0,
                        "age_breakdown": {},
                        "children": [],
                    }
                    gmap[gkey] = g

                g["sku_count"] += 1
                g["avg_qty_on_hand"] = round(g["avg_qty_on_hand"] + float(r["avg_qty_on_hand"] or 0.0), 1)
                g["_qty_months"] += float(r["avg_qty_on_hand"] or 0.0) * max(int(r["months_count"] or 1), 1)
                if r.get("live_billable_stock") is not None:
                    g["_has_live"] = True
                    g["live_billable_stock"] += int(r["live_billable_stock"] or 0)
                    g["live_available"] += int(r.get("live_available") or 0)
                    g["live_reserved"] += int(r.get("live_reserved") or 0)
                    g["live_unfulfillable"] += int(r.get("live_unfulfillable") or 0)
                    g["live_pending_removal"] += int(r.get("live_pending_removal") or 0)
                    g["live_inbound"] += int(r.get("live_inbound") or 0)
                if r.get("live_aged_181") is not None:
                    g["_has_live_aged"] = True
                    g["live_aged_181"] += int(r["live_aged_181"] or 0)
                g["est_total_volume"] = round(g["est_total_volume"] + float(r["est_total_volume"] or 0.0), 4)
                g["est_base_msf"] = round(g["est_base_msf"] + float(r["est_base_msf"] or 0.0), 2)
                g["est_sus"] = round(g["est_sus"] + float(r["est_sus"] or 0.0), 2)
                g["msf_total"] = round(g["msf_total"] + float(r["msf_total"] or 0.0), 2)
                g["ais_qty"] += int(r["ais_qty"] or 0)
                g["ais_amount"] = round(g["ais_amount"] + float(r["ais_amount"] or 0.0), 2)
                g["total_fee"] = round(g["total_fee"] + float(r["total_fee"] or 0.0), 2)
                g["aged_366_plus_amount"] = round(g["aged_366_plus_amount"] + float(r.get("aged_366_plus_amount") or 0.0), 2)
                if diag_rank.get(r.get("diagnosis", "healthy"), 0) > diag_rank.get(g["diagnosis"], 0):
                    g["diagnosis"] = r["diagnosis"]
                if r["product_size_tier"]:
                    g["size_tiers"].add(r["product_size_tier"])
                if r["product_line"]:
                    g["_product_lines"].add(r["product_line"])
                if r.get("parent_sku"):
                    g["_parent_skus"].add(r["parent_sku"])
                for tier, info in (r.get("age_breakdown") or {}).items():
                    t_cur = g["age_breakdown"].setdefault(tier, {"qty": 0, "amount": 0.0})
                    t_cur["qty"] += int(info.get("qty") or 0)
                    t_cur["amount"] = round(t_cur["amount"] + float(info.get("amount") or 0.0), 2)
                g["children"].append(r)

            for g in gmap.values():
                g["size_tiers"] = sorted(g["size_tiers"])
                pls = sorted(g.pop("_product_lines"))
                pskus = sorted(g.pop("_parent_skus"))
                fn = g.pop("_first_name")
                qm = g.pop("_qty_months")
                has_live = g.pop("_has_live")
                has_live_aged = g.pop("_has_live_aged")
                if not has_live:
                    g["live_billable_stock"] = None
                    g["live_available"] = None
                    g["live_reserved"] = None
                    g["live_unfulfillable"] = None
                    g["live_pending_removal"] = None
                    g["live_inbound"] = None
                if not has_live_aged:
                    g["live_aged_181"] = None
                g["product_lines"] = pls
                g["parent_sku"] = ", ".join(pskus)
                show_single_name = bool(g["is_standalone"] or g["sku_count"] <= 1)
                g["product_name"] = fn if (gb == "parent_asin" and show_single_name) else ""
                g["fee_per_unit_month"] = round(g["total_fee"] / qm, 2) if qm > 0 else None
                if gb == "parent_asin":
                    parts = [
                        g["parent_sku"],
                        ", ".join(pls),
                        "独立 ASIN" if g["is_standalone"] else "",
                        g["product_name"],
                    ]
                    g["sub_label"] = " ".join(p for p in parts if p)
                else:
                    g["sub_label"] = f"{g['sku_count']} 个 SKU"
                g["share_pct"] = round(g["total_fee"] / filtered_total_fee * 100, 1) if filtered_total_fee > 0 else 0.0
                g["children"].sort(key=lambda x: float(x.get(sku_sort_key) or 0.0), reverse=True)
                groups.append(g)

            groups.sort(key=lambda x: float(x.get(skey) or 0.0), reverse=True)

        # UMSF comparison aggregation
        umsf_by_month_map: dict[str, dict[str, Any]] = {}
        umsf_by_sku_map: dict[str, dict[str, Any]] = {}
        for r in umsf_rows:
            m = str(r["month_of_charge"])
            bm = umsf_by_month_map.setdefault(m, {
                "month": m,
                "rows": 0,
                "current_total": 0.0,
                "umsf_total": 0.0,
                "delta_total": 0.0,
                "base_msf": 0.0,
                "sus": 0.0,
                "ais_total": 0.0,
                "inc_count": 0,
                "dec_count": 0,
            })
            cur_t = float(r.get("current_total") or 0.0)
            umsf_t = float(r.get("umsf_total") or 0.0)
            delta_t = float(r.get("delta_total") or 0.0)
            bm["rows"] += 1
            bm["current_total"] = round(bm["current_total"] + cur_t, 2)
            bm["umsf_total"] = round(bm["umsf_total"] + umsf_t, 2)
            bm["delta_total"] = round(bm["delta_total"] + delta_t, 2)
            bm["base_msf"] = round(bm["base_msf"] + float(r.get("est_base_msf") or 0.0), 2)
            bm["sus"] = round(bm["sus"] + float(r.get("est_sus") or 0.0), 2)
            bm["ais_total"] = round(bm["ais_total"] + float(r.get("ais_total") or 0.0), 2)
            if delta_t > 0.005:
                bm["inc_count"] += 1
            elif delta_t < -0.005:
                bm["dec_count"] += 1

            fnsku = str(r["fnsku"])
            msku = str(r.get("msku") or "")
            cat = by_msku.get(msku) or by_fnsku.get(fnsku) or {}
            su = umsf_by_sku_map.setdefault(fnsku, {
                "fnsku": fnsku,
                "msku": msku or str(cat.get("msku") or ""),
                "asin": str(r.get("asin") or ""),
                "product_name": str(cat.get("local_name") or r.get("product_name") or ""),
                "product_size_tier": str(r.get("product_size_tier") or ""),
                "current_total": 0.0,
                "umsf_total": 0.0,
                "delta_total": 0.0,
                "aged_qty_181_plus": 0.0,
            })
            su["current_total"] = round(su["current_total"] + cur_t, 2)
            su["umsf_total"] = round(su["umsf_total"] + umsf_t, 2)
            su["delta_total"] = round(su["delta_total"] + delta_t, 2)
            su["aged_qty_181_plus"] = round(su["aged_qty_181_plus"] + float(r.get("aged_qty_181_plus") or 0.0), 1)

        umsf_by_month = [umsf_by_month_map[m] for m in sorted(umsf_by_month_map)]
        for bm in umsf_by_month:
            bm["delta_pct"] = round(bm["delta_total"] / bm["current_total"] * 100, 1) if bm["current_total"] else 0.0
        umsf_cur_sum = round(sum(b["current_total"] for b in umsf_by_month), 2)
        umsf_new_sum = round(sum(b["umsf_total"] for b in umsf_by_month), 2)
        umsf_delta_sum = round(umsf_new_sum - umsf_cur_sum, 2)
        umsf_skus = list(umsf_by_sku_map.values())
        top_increases = sorted([x for x in umsf_skus if x["delta_total"] > 0], key=lambda x: x["delta_total"], reverse=True)[:15]
        top_decreases = sorted([x for x in umsf_skus if x["delta_total"] < 0], key=lambda x: x["delta_total"])[:10]
        umsf_delta_pct = round(umsf_delta_sum / umsf_cur_sum * 100, 1) if umsf_cur_sum else 0.0

        prev_m = monthly_trend[-2] if len(monthly_trend) >= 2 else None
        latest_mom_delta = round(latest["total_fee"] - prev_m["total_fee"], 2) if (latest and prev_m) else None
        latest_mom_pct = (
            round(latest_mom_delta / prev_m["total_fee"] * 100, 1)
            if (latest_mom_delta is not None and prev_m and prev_m["total_fee"] > 0)
            else None
        )

        cur_code, cur_sym = resolve_currency(mkt, fee_rows)

        # Executive diagnosis insights (3 concise cards for ops director)
        insights: list[dict[str, str]] = []
        if latest:
            mom_txt = ""
            if latest_mom_delta is not None and latest_mom_pct is not None:
                abs_delta = abs(latest_mom_delta)
                sign = "+" if latest_mom_delta > 0 else ("-" if latest_mom_delta < 0 else "")
                pct_sign = "+" if latest_mom_pct > 0 else ""
                mom_txt = f"（环比 {sign}{cur_sym}{abs_delta:.2f} / {pct_sign}{latest_mom_pct}%）"
            ais_share = round(latest["ais_amount"] / latest["total_fee"] * 100, 1) if latest["total_fee"] > 0 else 0.0
            heavy_pct = round(aged_366_plus_total / scope_ais_total * 100, 1) if scope_ais_total > 0 else 0.0
            insights.append({
                "tone": "danger" if ais_share >= 30 else ("warn" if ais_share >= 15 else "info"),
                "title": f"① 费用趋势与超龄压力（{latest['month']}）",
                "detail": (
                    f"最新月总仓储费 {cur_sym}{latest['total_fee']:.2f}{mom_txt}，其中超龄费 {cur_sym}{latest['ais_amount']:.2f} 占比 {ais_share}%。"
                    + (f"当前统计范围内 366 天以上重度超龄费 {cur_sym}{aged_366_plus_total:.2f}（占超龄费 {heavy_pct}%），建议优先清仓或移除。" if aged_366_plus_total > 0 else "")
                ),
            })
        if sku_by_fee:
            top3_pl = [x for x in pl_sorted[:3] if x["total_fee"] > 0]
            top3_pl_pct = round(sum(x["total_fee"] for x in top3_pl) / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0
            top5_sku_pct = round(sum(x["total_fee"] for x in sku_by_fee[:5]) / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0
            pl1 = top3_pl[0] if top3_pl else None
            s1 = sku_by_fee[0]
            s1_name = s1["msku"] or s1["fnsku"]
            s1_pct = round(s1["total_fee"] / scope_total_fee * 100, 1) if scope_total_fee > 0 else 0.0
            insights.append({
                "tone": "warn" if top5_sku_pct >= 40 else "info",
                "title": "② 费用集中度（优先止血对象）",
                "detail": (
                    f"Top 3 产品线占总仓储费 {top3_pl_pct}%（最高：{pl1['label']} {cur_sym}{pl1['total_fee']:.2f}）；" if pl1 else ""
                ) + f"Top 5 SKU 占 {top5_sku_pct}%（最高：{s1_name} {cur_sym}{s1['total_fee']:.2f} / 占 {s1_pct}%）。",
            })
        if umsf_by_month:
            u_sign = "+" if umsf_delta_sum > 0 else ("-" if umsf_delta_sum < 0 else "")
            u_pct_sign = "+" if umsf_delta_pct > 0 else ""
            insights.append({
                "tone": "danger" if umsf_delta_sum > 0 else "info",
                "title": "③ 2027-02 UMSF 新规倒计时",
                "detail": (
                    f"按 2026-07~09 库存模拟，合并超龄费后 3 个月净增 {u_sign}{cur_sym}{abs(umsf_delta_sum):.2f}（{u_pct_sign}{umsf_delta_pct}%）。"
                    f"2027-02-01 起 181+ 天库存将按月阶梯加价，请在 1 月底前处理高库龄滞销品。"
                ),
            })

        return {
            "marketplace": mkt,
            "currency": cur_code,
            "currency_symbol": cur_sym,
            "selected_month": selected_month,
            "fee_type": ft,
            "group_by": gb,
            "summary": {
                "months_count": len(monthly_trend),
                "latest_month": latest["month"] if latest else "",
                "latest_total": latest["total_fee"] if latest else 0.0,
                "latest_msf": latest["base_msf"] if latest else 0.0,
                "latest_ais": latest["ais_amount"] if latest else 0.0,
                "cumulative_total": cum_total,
                "cumulative_ais": cum_ais,
                "cumulative_ais_qty": cum_ais_qty,
                "cumulative_msf": cum_msf,
                "cumulative_sus": cum_sus,
                "latest_msf_month": latest_msf_row["month"] if latest_msf_row else "",
                "latest_msf_total": latest_msf_row["msf_total"] if latest_msf_row else 0.0,
                "latest_msf_skus": latest_msf_row["msf_sku_count"] if latest_msf_row else 0,
                "latest_ais_month": latest_ais_row["month"] if latest_ais_row else "",
                "latest_ais_amount": latest_ais_row["ais_amount"] if latest_ais_row else 0.0,
                "latest_ais_qty": latest_ais_row["ais_qty"] if latest_ais_row else 0,
                "latest_ais_skus": latest_ais_row["ais_sku_count"] if latest_ais_row else 0,
                "latest_mom_delta": latest_mom_delta,
                "latest_mom_pct": latest_mom_pct,
                "aged_366_plus_total": aged_366_plus_total,
                "live_snapshot_date": live_snapshot_date,
                "umsf_current_total": umsf_cur_sum,
                "umsf_new_total": umsf_new_sum,
                "umsf_delta_total": umsf_delta_sum,
                "umsf_delta_pct": umsf_delta_pct,
            },
            "insights": insights,
            "monthly_trend": monthly_trend,
            "breakdowns": {
                "by_product_line": by_product_line,
                "by_lifecycle": by_lifecycle,
                "by_condition": by_condition,
                "by_top_sku": by_top_sku,
                "by_size_tier": by_size_tier,
                "by_age_tier": by_age_tier,
            },
            "facets": facets,
            "groups": groups[:limit],
            "total_groups": len(groups),
            "top_skus": sku_list[:limit],
            "total_skus": len(sku_list),
            "umsf_comparison": {
                "by_month": umsf_by_month,
                "top_increases": top_increases,
                "top_decreases": top_decreases,
            },
            "recent_runs": runs,
        }

    def export_overview_csv(self, catalog_store=None, *, marketplace: str = "US", **kwargs) -> bytes:
        data = self.query_overview(catalog_store, marketplace=marketplace, limit=5000, offset=0, **kwargs)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "站点", "MSKU", "FNSKU", "ASIN", "品名", "产品线", "生命周期",
            "FBA可售", "FBA在途", "FBA预留", "不可售", "本地仓",
            "0-30天", "31-60天", "61-90天", "91-180天",
            "181-270天", "271-365天", "366-455天", "456+天", "181+超龄合计",
            "可售天数(DOS)", "历史DOS", "低库存费风险", "冗余库存",
            "下月预估仓储费", "下次预估超龄费", "官方建议动作",
        ])
        for item in data["items"]:
            writer.writerow([
                item["marketplace"], item["msku"], item["fnsku"], item["asin"],
                item["local_name"] or item["title"], item["product_line"], item["lifecycle"],
                item["available"], item["inbound_quantity"], item["reserved_total"],
                item["unfulfillable_quantity"], "" if item["lx_local_stock"] is None else item["lx_local_stock"],
                item["age_0_30"], item["age_31_60"], item["age_61_90"], item["age_91_180"],
                item["age_181_270"], item["age_271_365"], item["age_366_455"], item["age_456_plus"],
                item["aged_181_plus"],
                "" if item["days_of_supply"] is None else item["days_of_supply"],
                "" if item["historical_days_of_supply"] is None else item["historical_days_of_supply"],
                "Y" if item["low_inv_risk"] else "N",
                item["estimated_excess_qty"],
                item["est_storage_cost_next_month"],
                item["est_ais_total"],
                item["recommended_action"],
            ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    # ── FBA Inbound Shipments (SP-API) ───────────────────────────────────────

    def upsert_fba_shipments(
        self,
        marketplace: str,
        shipments: list[dict[str, Any]],
        items: list[dict[str, Any]],
        *,
        synced_at: str | None = None,
    ) -> dict[str, int]:
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(synced_at)
        ph = self._ph()

        items_by_ship: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            sid = str(it.get("shipment_id") or "").strip()
            msku = str(it.get("msku") or "").strip()
            if not sid or not msku:
                continue
            items_by_ship.setdefault(sid, []).append(it)

        if self._backend == "mysql":
            ship_sql = (
                f"INSERT INTO inv_fba_shipments "
                f"(marketplace, shipment_id, shipment_name, shipment_status, destination_fc, created_date, plan_month, sku_count, units_shipped, units_received, excluded, synced_at) "
                f"VALUES ({','.join([ph]*12)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"shipment_name=VALUES(shipment_name), shipment_status=VALUES(shipment_status), "
                f"destination_fc=VALUES(destination_fc), created_date=VALUES(created_date), plan_month=VALUES(plan_month), "
                f"sku_count=VALUES(sku_count), units_shipped=VALUES(units_shipped), units_received=VALUES(units_received), synced_at=VALUES(synced_at)"
            )
            item_sql = (
                f"INSERT INTO inv_fba_shipment_items "
                f"(marketplace, shipment_id, msku, fnsku, quantity_shipped, quantity_received, quantity_in_case, synced_at) "
                f"VALUES ({','.join([ph]*8)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"fnsku=VALUES(fnsku), quantity_shipped=VALUES(quantity_shipped), "
                f"quantity_received=VALUES(quantity_received), quantity_in_case=VALUES(quantity_in_case), synced_at=VALUES(synced_at)"
            )
        else:
            ship_sql = (
                f"INSERT INTO inv_fba_shipments "
                f"(marketplace, shipment_id, shipment_name, shipment_status, destination_fc, created_date, plan_month, sku_count, units_shipped, units_received, excluded, synced_at) "
                f"VALUES ({','.join([ph]*12)}) "
                f"ON CONFLICT(marketplace, shipment_id) DO UPDATE SET "
                f"shipment_name=excluded.shipment_name, shipment_status=excluded.shipment_status, "
                f"destination_fc=excluded.destination_fc, created_date=excluded.created_date, plan_month=excluded.plan_month, "
                f"sku_count=excluded.sku_count, units_shipped=excluded.units_shipped, units_received=excluded.units_received, synced_at=excluded.synced_at"
            )
            item_sql = (
                f"INSERT INTO inv_fba_shipment_items "
                f"(marketplace, shipment_id, msku, fnsku, quantity_shipped, quantity_received, quantity_in_case, synced_at) "
                f"VALUES ({','.join([ph]*8)}) "
                f"ON CONFLICT(marketplace, shipment_id, msku) DO UPDATE SET "
                f"fnsku=excluded.fnsku, quantity_shipped=excluded.quantity_shipped, "
                f"quantity_received=excluded.quantity_received, quantity_in_case=excluded.quantity_in_case, synced_at=excluded.synced_at"
            )

        ship_count = 0
        item_count = 0
        with self._lock, self._connect() as conn:
            for sh in shipments:
                sid = str(sh.get("shipment_id") or "").strip()
                if not sid:
                    continue
                s_items = items_by_ship.get(sid, [])
                sname = str(sh.get("shipment_name") or "").strip()
                parsed_month, parsed_date = parse_shipment_month_and_date(sname, str(sh.get("plan_month") or ""))
                c_date = str(sh.get("created_date") or parsed_date)
                p_month = str(sh.get("plan_month") or parsed_month)
                sku_cnt = len(s_items) if s_items else int(sh.get("sku_count") or 0)
                u_ship = sum(int(x.get("quantity_shipped") or 0) for x in s_items) if s_items else int(sh.get("units_shipped") or 0)
                u_recv = sum(int(x.get("quantity_received") or 0) for x in s_items) if s_items else int(sh.get("units_received") or 0)
                default_excl = 0
                self._execute(
                    conn,
                    ship_sql,
                    (
                        mkt, sid, sname[:255],
                        str(sh.get("shipment_status") or "").strip(),
                        str(sh.get("destination_fc") or "").strip(),
                        c_date, p_month, sku_cnt, u_ship, u_recv, default_excl, ts,
                    ),
                )
                ship_count += 1
                if s_items:
                    self._execute(
                        conn,
                        f"DELETE FROM inv_fba_shipment_items WHERE marketplace = {ph} AND shipment_id = {ph}",
                        (mkt, sid),
                    )
                    for it in s_items:
                        self._execute(
                            conn,
                            item_sql,
                            (
                                mkt, sid,
                                str(it.get("msku") or "").strip(),
                                str(it.get("fnsku") or "").strip(),
                                int(it.get("quantity_shipped") or 0),
                                int(it.get("quantity_received") or 0),
                                int(it.get("quantity_in_case") or 0),
                                ts,
                            ),
                        )
                        item_count += 1
            conn.commit()
        return {"shipments": ship_count, "items": item_count}

    def fba_shipment_progress(self, shipment_ids: list[str]) -> dict[tuple[str, str], dict[str, Any]]:
        """Look up receipt totals only, without loading SKU lines or triggering SP-API sync."""
        ids = sorted(set(shipment_ids))
        if not ids:
            return {}
        self.init_schema()
        progress = {}
        with self._connect() as conn:
            for offset in range(0, len(ids), 500):
                batch = tuple(ids[offset:offset + 500])
                placeholders = ",".join([self._ph()] * len(batch))
                rows = self._fetchall(
                    conn,
                    "SELECT marketplace, shipment_id, shipment_status, destination_fc, "
                    "units_shipped, units_received, synced_at FROM inv_fba_shipments "
                    f"WHERE shipment_id IN ({placeholders})",
                    batch,
                )
                for row in rows:
                    key = (row.pop("marketplace"), row.pop("shipment_id"))
                    row["synced_at"] = str(row["synced_at"] or "")
                    progress[key] = row
        return progress

    def query_fba_shipments(
        self,
        *,
        marketplace: str = "US",
        plan_month: str | None = None,
        include_all: bool = False,
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        p_month = (plan_month or "").strip() or default_plan_code()
        ph = self._ph()
        with self._connect() as conn:
            if include_all:
                ship_rows = self._fetchall(
                    conn,
                    f"SELECT * FROM inv_fba_shipments WHERE marketplace = {ph} ORDER BY created_date DESC, shipment_id DESC",
                    (mkt,),
                )
            else:
                ship_rows = self._fetchall(
                    conn,
                    f"SELECT * FROM inv_fba_shipments WHERE marketplace = {ph} AND plan_month = {ph} ORDER BY created_date DESC, shipment_id DESC",
                    (mkt, p_month),
                )
            item_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_fba_shipment_items WHERE marketplace = {ph} ORDER BY shipment_id ASC, quantity_shipped DESC, msku ASC",
                (mkt,),
            )

        items_by_ship: dict[str, list[dict[str, Any]]] = {}
        for r in item_rows:
            items_by_ship.setdefault(str(r["shipment_id"]), []).append({
                "msku": str(r["msku"]),
                "fnsku": str(r.get("fnsku") or ""),
                "quantity_shipped": int(r.get("quantity_shipped") or 0),
                "quantity_received": int(r.get("quantity_received") or 0),
                "quantity_in_case": int(r.get("quantity_in_case") or 0),
            })

        shipments: list[dict[str, Any]] = []
        for s in ship_rows:
            sid = str(s["shipment_id"])
            s_items = items_by_ship.get(sid, [])
            shipments.append({
                "marketplace": mkt,
                "shipment_id": sid,
                "shipment_name": str(s.get("shipment_name") or ""),
                "shipment_status": str(s.get("shipment_status") or ""),
                "destination_fc": str(s.get("destination_fc") or ""),
                "created_date": str(s.get("created_date") or ""),
                "plan_month": str(s.get("plan_month") or ""),
                "sku_count": int(s.get("sku_count") or len(s_items)),
                "units_shipped": int(s.get("units_shipped") or 0),
                "units_received": int(s.get("units_received") or 0),
                "excluded": bool(s.get("excluded")),
                "synced_at": str(s.get("synced_at") or ""),
                "items": s_items,
            })

        synced_at = max((s["synced_at"] for s in shipments if s["synced_at"]), default="")
        return {
            "marketplace": mkt,
            "plan_month": p_month,
            "synced_at": synced_at,
            "summary": {
                "shipments_count": len(shipments),
                "units_shipped": sum(s["units_shipped"] for s in shipments),
                "units_received": sum(s["units_received"] for s in shipments),
            },
            "shipments": shipments,
        }

    # ── FBA Restock Planning & Weekly Allocation ─────────────────────────────

    def list_restock_plans(self, marketplace: str = "US") -> list[str]:
        self.init_schema()
        mkt = marketplace.upper()
        ph = self._ph()
        with self._connect() as conn:
            s_rows = self._fetchall(
                conn,
                f"SELECT DISTINCT plan_code FROM inv_restock_settings WHERE marketplace = {ph}",
                (mkt,),
            )
            p_rows = self._fetchall(
                conn,
                f"SELECT DISTINCT plan_code FROM inv_restock_plans WHERE marketplace = {ph}",
                (mkt,),
            )
            sh_rows = self._fetchall(
                conn,
                f"SELECT DISTINCT plan_month AS plan_code FROM inv_fba_shipments WHERE marketplace = {ph}",
                (mkt,),
            )
        plans = {str(r["plan_code"]).strip() for r in (*s_rows, *p_rows, *sh_rows) if str(r.get("plan_code") or "").strip()}
        plans.add(default_plan_code())
        if mkt == "US":
            plans.add("2026-11")
        return sorted(plans, reverse=True)

    def get_restock_settings(self, marketplace: str = "US", plan_code: str | None = None) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ph = self._ph()
        with self._connect() as conn:
            rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_restock_settings WHERE marketplace = {ph} AND plan_code = {ph}",
                (mkt, pcode),
            )
        if not rows:
            return {
                "marketplace": mkt,
                "plan_code": pcode,
                **DEFAULT_RESTOCK_SETTINGS,
                "updated_by": "",
                "updated_at": "",
            }
        r = rows[0]
        basis = str(r.get("daily_basis") or "weighted")
        if basis not in ALLOWED_DAILY_BASIS:
            basis = "weighted"
        return {
            "marketplace": mkt,
            "plan_code": pcode,
            "target_days": int(r.get("target_days") or 80),
            "weight_30d": float(r["weight_30d"]) if r.get("weight_30d") is not None else 0.3,
            "weight_14d": float(r["weight_14d"]) if r.get("weight_14d") is not None else 0.3,
            "weight_7d": float(r["weight_7d"]) if r.get("weight_7d") is not None else 0.4,
            "growth_factor": float(r["growth_factor"]) if r.get("growth_factor") is not None else 1.0,
            "daily_basis": basis,
            "updated_by": str(r.get("updated_by") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def save_restock_settings(
        self,
        marketplace: str,
        plan_code: str,
        settings: dict[str, Any],
        *,
        updated_by: str = "",
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        target_days = max(1, min(365, int(settings.get("target_days") or 80)))
        w30 = max(0.0, float(settings.get("weight_30d") if settings.get("weight_30d") is not None else 0.3))
        w14 = max(0.0, float(settings.get("weight_14d") if settings.get("weight_14d") is not None else 0.3))
        w7 = max(0.0, float(settings.get("weight_7d") if settings.get("weight_7d") is not None else 0.4))
        gf = max(0.1, float(settings.get("growth_factor") if settings.get("growth_factor") is not None else 1.0))
        basis = str(settings.get("daily_basis") or "weighted").strip()
        if basis not in ALLOWED_DAILY_BASIS:
            basis = "weighted"
        ts = self._ts()
        ph = self._ph()

        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_restock_settings "
                f"(marketplace, plan_code, target_days, weight_30d, weight_14d, weight_7d, growth_factor, daily_basis, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*10)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"target_days=VALUES(target_days), weight_30d=VALUES(weight_30d), weight_14d=VALUES(weight_14d), "
                f"weight_7d=VALUES(weight_7d), growth_factor=VALUES(growth_factor), daily_basis=VALUES(daily_basis), "
                f"updated_by=VALUES(updated_by), updated_at=VALUES(updated_at)"
            )
        else:
            sql = (
                f"INSERT INTO inv_restock_settings "
                f"(marketplace, plan_code, target_days, weight_30d, weight_14d, weight_7d, growth_factor, daily_basis, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*10)}) "
                f"ON CONFLICT(marketplace, plan_code) DO UPDATE SET "
                f"target_days=excluded.target_days, weight_30d=excluded.weight_30d, weight_14d=excluded.weight_14d, "
                f"weight_7d=excluded.weight_7d, growth_factor=excluded.growth_factor, daily_basis=excluded.daily_basis, "
                f"updated_by=excluded.updated_by, updated_at=excluded.updated_at"
            )
        with self._lock, self._connect() as conn:
            self._execute(conn, sql, (mkt, pcode, target_days, w30, w14, w7, gf, basis, updated_by, ts))
            conn.commit()
        return self.get_restock_settings(mkt, pcode)

    def get_restock_plan_items_map(
        self,
        marketplace: str,
        plan_code: str,
    ) -> dict[str, dict[str, Any]]:
        """Return existing final_ship_qty and note keyed by MSKU for a restock plan."""
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ph = self._ph()
        sql = (
            f"SELECT msku, final_ship_qty, note FROM inv_restock_plans "
            f"WHERE marketplace = {ph} AND plan_code = {ph}"
        )
        result: dict[str, dict[str, Any]] = {}
        with self._lock, self._connect() as conn:
            for row in self._fetchall(conn, sql, (mkt, pcode)):
                msku = str(row.get("msku") or "").strip()
                if not msku:
                    continue
                raw_final = row.get("final_ship_qty")
                result[msku] = {
                    "final_ship_qty": None if raw_final is None else int(raw_final),
                    "note": str(row.get("note") or ""),
                }
        return result

    def upsert_restock_items(
        self,
        marketplace: str,
        plan_code: str,
        items: list[dict[str, Any]],
        *,
        updated_by: str = "",
    ) -> int:
        self.init_schema()
        if not items:
            return 0
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ts = self._ts()
        ph = self._ph()

        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_restock_plans "
                f"(marketplace, plan_code, msku, carryover_pending, final_ship_qty, shipped_this_week, note, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*9)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"carryover_pending=VALUES(carryover_pending), final_ship_qty=VALUES(final_ship_qty), "
                f"shipped_this_week=VALUES(shipped_this_week), note=VALUES(note), "
                f"updated_by=VALUES(updated_by), updated_at=VALUES(updated_at)"
            )
        else:
            sql = (
                f"INSERT INTO inv_restock_plans "
                f"(marketplace, plan_code, msku, carryover_pending, final_ship_qty, shipped_this_week, note, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*9)}) "
                f"ON CONFLICT(marketplace, plan_code, msku) DO UPDATE SET "
                f"carryover_pending=excluded.carryover_pending, final_ship_qty=excluded.final_ship_qty, "
                f"shipped_this_week=excluded.shipped_this_week, note=excluded.note, "
                f"updated_by=excluded.updated_by, updated_at=excluded.updated_at"
            )

        saved = 0
        with self._lock, self._connect() as conn:
            for item in items:
                msku = str(item.get("msku") or "").strip()
                if not msku:
                    continue
                carry = int(item.get("carryover_pending") or 0)
                raw_final = item.get("final_ship_qty")
                final_qty = None if raw_final is None or raw_final == "" else int(raw_final)
                shipped = int(item.get("shipped_this_week") or 0)
                note = str(item.get("note") or "")[:512]
                self._execute(conn, sql, (mkt, pcode, msku, carry, final_qty, shipped, note, updated_by, ts))
                saved += 1
            conn.commit()
        return saved

    def _period_sales_maps(self, catalog_store) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, dict[str, str]]]:
        """Load 30d/14d/7d period metrics from catalog_store when available."""
        sales_maps: dict[str, dict[str, dict[str, Any]]] = {"30d": {}, "14d": {}, "7d": {}}
        ranges: dict[str, dict[str, str]] = {}
        if catalog_store is None or not hasattr(catalog_store, "load_period_metrics_map"):
            return sales_maps, ranges
        for per in ("30d", "14d", "7d"):
            try:
                by_key, ranges_by_mkt = catalog_store.load_period_metrics_map(per)
                for (mkt, msku), row in by_key.items():
                    sales_maps[per].setdefault(mkt, {})[msku] = row
                for mkt, rng in ranges_by_mkt.items():
                    ranges.setdefault(f"{mkt}:{per}", rng)
            except Exception:
                continue
        return sales_maps, ranges

    def query_restock(
        self,
        catalog_store=None,
        *,
        marketplace: str = "US",
        plan_code: str | None = None,
        scope: str = "template",
        target_days: int | None = None,
        weight_30d: float | None = None,
        weight_14d: float | None = None,
        weight_7d: float | None = None,
        growth_factor: float | None = None,
        daily_basis: str | None = None,
        aged_guard: bool = False,
        aged_min_qty: int = 5,
        aged_min_pct: float = 30.0,
        aged_min_dos: float = 30.0,
        product_line: str | None = None,
        lifecycle: str | None = None,
        only_need_restock: bool = False,
        only_remaining_to_ship: bool = False,
        only_exceed_plan: bool = False,
        q: str | None = None,
        sort_by: str = "template_order",
        sort_dir: str = "asc",
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ph = self._ph()
        eff_scope = "all" if (scope or "").strip().lower() == "all" else "template"

        saved_settings = self.get_restock_settings(mkt, pcode)
        eff_target_days = max(1, min(365, int(target_days))) if target_days is not None else saved_settings["target_days"]
        eff_w30 = max(0.0, float(weight_30d)) if weight_30d is not None else saved_settings["weight_30d"]
        eff_w14 = max(0.0, float(weight_14d)) if weight_14d is not None else saved_settings["weight_14d"]
        eff_w7 = max(0.0, float(weight_7d)) if weight_7d is not None else saved_settings["weight_7d"]
        eff_gf = max(0.1, float(growth_factor)) if growth_factor is not None else saved_settings["growth_factor"]
        eff_basis = (daily_basis or saved_settings["daily_basis"]).strip()
        if eff_basis not in ALLOWED_DAILY_BASIS:
            eff_basis = "weighted"

        effective_settings = {
            "marketplace": mkt,
            "plan_code": pcode,
            "target_days": eff_target_days,
            "weight_30d": eff_w30,
            "weight_14d": eff_w14,
            "weight_7d": eff_w7,
            "growth_factor": eff_gf,
            "daily_basis": eff_basis,
            "updated_by": saved_settings.get("updated_by", ""),
            "updated_at": saved_settings.get("updated_at", ""),
        }

        with self._connect() as conn:
            plan_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_planning_snapshot WHERE marketplace = {ph}",
                (mkt,),
            )
            saved_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_restock_plans WHERE marketplace = {ph} AND plan_code = {ph}",
                (mkt, pcode),
            )
            ship_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_fba_shipments WHERE marketplace = {ph} AND plan_month = {ph} ORDER BY created_date DESC, shipment_id DESC",
                (mkt, pcode),
            )
            ship_item_rows = self._fetchall(
                conn,
                f"SELECT i.* FROM inv_fba_shipment_items i "
                f"INNER JOIN inv_fba_shipments s ON s.marketplace = i.marketplace AND s.shipment_id = i.shipment_id "
                f"WHERE s.marketplace = {ph} AND s.plan_month = {ph}",
                (mkt, pcode),
            )

        ship_by_id = {str(s["shipment_id"]): s for s in ship_rows}
        ship_items_by_sid: dict[str, list[dict[str, Any]]] = {}
        shipped_by_msku: dict[str, int] = {}
        received_by_msku: dict[str, int] = {}
        shipped_by_fnsku: dict[str, int] = {}
        received_by_fnsku: dict[str, int] = {}
        sku_ship_refs_by_msku: dict[str, list[dict[str, Any]]] = {}
        sku_ship_refs_by_fnsku: dict[str, list[dict[str, Any]]] = {}
        for it in ship_item_rows:
            sid = str(it["shipment_id"])
            im = str(it["msku"]).strip()
            ifn = str(it.get("fnsku") or "").strip()
            q_ship = int(it.get("quantity_shipped") or 0)
            q_recv = int(it.get("quantity_received") or 0)
            ship_items_by_sid.setdefault(sid, []).append({
                "msku": im,
                "fnsku": ifn,
                "quantity_shipped": q_ship,
                "quantity_received": q_recv,
                "quantity_in_case": int(it.get("quantity_in_case") or 0),
            })
            sh_meta = ship_by_id.get(sid) or {}
            ref_entry = {
                "shipment_id": sid,
                "destination_fc": str(sh_meta.get("destination_fc") or ""),
                "shipment_status": str(sh_meta.get("shipment_status") or ""),
                "created_date": str(sh_meta.get("created_date") or ""),
                "quantity_shipped": q_ship,
                "quantity_received": q_recv,
            }
            if im:
                shipped_by_msku[im] = shipped_by_msku.get(im, 0) + q_ship
                received_by_msku[im] = received_by_msku.get(im, 0) + q_recv
                sku_ship_refs_by_msku.setdefault(im, []).append(ref_entry)
            if ifn:
                shipped_by_fnsku[ifn] = shipped_by_fnsku.get(ifn, 0) + q_ship
                received_by_fnsku[ifn] = received_by_fnsku.get(ifn, 0) + q_recv
                sku_ship_refs_by_fnsku.setdefault(ifn, []).append(ref_entry)

        month_shipments: list[dict[str, Any]] = []
        for s in ship_rows:
            sid = str(s["shipment_id"])
            s_items = sorted(ship_items_by_sid.get(sid, []), key=lambda x: (-x["quantity_shipped"], x["msku"]))
            month_shipments.append({
                "shipment_id": sid,
                "shipment_name": str(s.get("shipment_name") or ""),
                "shipment_status": str(s.get("shipment_status") or ""),
                "destination_fc": str(s.get("destination_fc") or ""),
                "created_date": str(s.get("created_date") or ""),
                "plan_month": str(s.get("plan_month") or ""),
                "sku_count": int(s.get("sku_count") or len(s_items)),
                "units_shipped": int(s.get("units_shipped") or 0),
                "units_received": int(s.get("units_received") or 0),
                "excluded": bool(s.get("excluded")),
                "synced_at": str(s.get("synced_at") or ""),
                "items": s_items,
            })
        shipments_synced_at = max((s["synced_at"] for s in month_shipments if s["synced_at"]), default="")

        saved_map = {str(r["msku"]): r for r in saved_rows}
        by_msku, by_fnsku, by_asin, cat_items = self._catalog_maps(catalog_store, mkt)
        sales_maps, all_ranges = self._period_sales_maps(catalog_store)
        s30_map = sales_maps["30d"].get(mkt, {})
        s14_map = sales_maps["14d"].get(mkt, {})
        s7_map = sales_maps["7d"].get(mkt, {})
        period_ranges = {
            per: all_ranges.get(f"{mkt}:{per}", {"start_date": "", "end_date": ""})
            for per in ("30d", "14d", "7d")
        }

        # Build ASIN-level fallback maps for period sales & planning rows
        s30_by_asin: dict[str, dict[str, Any]] = {}
        s14_by_asin: dict[str, dict[str, Any]] = {}
        s7_by_asin: dict[str, dict[str, Any]] = {}
        for m, info in by_msku.items():
            a = str(info.get("asin") or "").strip()
            if not a:
                continue
            if m in s30_map and a not in s30_by_asin:
                s30_by_asin[a] = s30_map[m]
            if m in s14_map and a not in s14_by_asin:
                s14_by_asin[a] = s14_map[m]
            if m in s7_map and a not in s7_by_asin:
                s7_by_asin[a] = s7_map[m]

        planning_by_msku: dict[str, dict[str, Any]] = {}
        planning_by_fnsku: dict[str, dict[str, Any]] = {}
        planning_by_asin: dict[str, dict[str, Any]] = {}
        for p in plan_rows:
            pm = str(p.get("msku") or "").strip()
            pf = str(p.get("fnsku") or "").strip()
            pa = str(p.get("asin") or "").strip()
            if pm:
                planning_by_msku[pm] = p
            if pf and pf not in planning_by_fnsku:
                planning_by_fnsku[pf] = p
            if pa and pa not in planning_by_asin:
                planning_by_asin[pa] = p

        template_rows = load_restock_template(mkt, pcode)
        template_count = len(template_rows)
        use_template = template_count > 0

        ref_rows = template_rows if template_rows else load_restock_template("US", pcode)
        ref_by_msku: dict[str, dict[str, Any]] = {}
        ref_by_asin: dict[str, dict[str, Any]] = {}
        for rrow in ref_rows:
            rm = str(rrow.get("msku") or "").strip()
            ra = str(rrow.get("asin") or "").strip()
            if rm and rm not in ref_by_msku:
                ref_by_msku[rm] = rrow
            if ra and ra not in ref_by_asin:
                ref_by_asin[ra] = rrow

        entries: list[tuple[str, dict[str, Any] | None]] = []
        seen_mskus: set[str] = set()
        if use_template:
            for trow in template_rows:
                tm = str(trow.get("msku") or trow.get("asin") or "").strip()
                if tm and tm not in seen_mskus:
                    entries.append((tm, trow))
                    seen_mskus.add(tm)

        if not use_template or eff_scope == "all":
            for pm in planning_by_msku:
                if pm not in seen_mskus:
                    entries.append((pm, None))
                    seen_mskus.add(pm)
            for cat in cat_items:
                cm = str(cat.get("msku") or "").strip()
                if cm and cm not in seen_mskus:
                    entries.append((cm, None))
                    seen_mskus.add(cm)
            for sm in saved_map:
                if sm and sm not in seen_mskus:
                    entries.append((sm, None))
                    seen_mskus.add(sm)

        merged: list[dict[str, Any]] = []
        for idx, (msku, trow) in enumerate(entries, start=1):
            t_fnsku = str((trow or {}).get("fnsku") or "")
            t_asin = str((trow or {}).get("asin") or "")
            p = (
                planning_by_msku.get(msku)
                or (planning_by_fnsku.get(t_fnsku) if t_fnsku else None)
                or (planning_by_asin.get(t_asin) if t_asin else None)
            )
            fnsku = t_fnsku or str((p or {}).get("fnsku") or "")
            asin = t_asin or str((p or {}).get("asin") or "")
            cat = by_msku.get(msku) or by_fnsku.get(fnsku) or by_asin.get(asin) or {}

            if p is not None:
                avail = int(p.get("available") or 0)
                inbound = int(p.get("inbound_quantity") or 0)
                reserved = int(p.get("reserved_total") or 0)
                inbound_working = int(p.get("inbound_working") or 0)
                inbound_shipped = int(p.get("inbound_shipped") or 0)
                inbound_received = int(p.get("inbound_received") or 0)
                snap_date = str(p.get("snapshot_date") or "")
            else:
                avail = int(cat.get("fba_available") or 0)
                inbound = int(cat.get("fba_inbound") or 0)
                reserved = int(cat.get("fba_reserved") or 0)
                inbound_working = 0
                inbound_shipped = 0
                inbound_received = 0
                snap_date = ""

            p30 = s30_map.get(msku) or (s30_by_asin.get(asin) if asin else None) or {}
            p14 = s14_map.get(msku) or (s14_by_asin.get(asin) if asin else None) or {}
            p7 = s7_map.get(msku) or (s7_by_asin.get(asin) if asin else None) or {}
            sales_30d = int(
                p30["sales"] if p30.get("sales") is not None
                else (cat["sales_30d"] if cat.get("sales_30d") is not None else ((p or {}).get("units_shipped_t30") or 0))
            )
            sales_14d = int(p14["sales"] if p14.get("sales") is not None else 0)
            sales_7d = int(
                p7["sales"] if p7.get("sales") is not None
                else (cat["sales_7d"] if cat.get("sales_7d") is not None else ((p or {}).get("units_shipped_t7") or 0))
            )

            saved = saved_map.get(msku) or {}
            carry = int(saved.get("carryover_pending") or 0)
            final_ship_qty = _opt_int(saved.get("final_ship_qty"))
            shipped_this_week = int(saved.get("shipped_this_week") or 0)
            note = str(saved.get("note") or "")
            listing_status = str(cat.get("listing_status") or "").lower()

            if (
                trow is None
                and p is None
                and avail + inbound + reserved == 0
                and sales_30d + sales_14d + sales_7d == 0
                and msku not in saved_map
                and listing_status != "active"
            ):
                continue

            planned_ship_qty = int((trow or {}).get("planned_ship_qty") or 0)
            eff_fnsku = fnsku or str(cat.get("fnsku") or "")
            shipped_this_month = int(
                shipped_by_msku[msku] if msku in shipped_by_msku
                else shipped_by_fnsku.get(eff_fnsku, 0)
            )
            received_this_month = int(
                received_by_msku[msku] if msku in received_by_msku
                else received_by_fnsku.get(eff_fnsku, 0)
            )
            age_181_270 = int((p or {}).get("age_181_270") or 0)
            age_271_365 = int((p or {}).get("age_271_365") or 0)
            age_366_455 = int((p or {}).get("age_366_455") or 0)
            age_456_plus = int((p or {}).get("age_456_plus") or 0)
            aged_181 = age_181_270 + age_271_365 + age_366_455 + age_456_plus
            calc = compute_restock_row(
                sales_30d=sales_30d,
                sales_14d=sales_14d,
                sales_7d=sales_7d,
                available=avail,
                inbound_quantity=inbound,
                reserved_total=reserved,
                carryover_pending=carry,
                planned_ship_qty=planned_ship_qty,
                final_ship_qty=final_ship_qty,
                shipped_this_month=shipped_this_month,
                shipped_this_week=shipped_this_week,
                target_days=eff_target_days,
                weight_30d=eff_w30,
                weight_14d=eff_w14,
                weight_7d=eff_w7,
                growth_factor=eff_gf,
                daily_basis=eff_basis,
                aged_181_plus=aged_181,
                aged_guard_enabled=aged_guard,
                aged_min_qty=aged_min_qty,
                aged_min_pct=aged_min_pct,
                aged_min_dos=aged_min_dos,
            )

            if trow is not None:
                ref_row = trow
            else:
                ref_row = ref_by_msku.get(msku) or (ref_by_asin.get(asin) if asin else None)

            group_name = _normalize_restock_product_line(str((ref_row or {}).get("group_name") or ""))
            item_name = str((ref_row or {}).get("item_name") or "")
            pro_label = str((ref_row or {}).get("pro_label") or "")
            raw_cat_pl = _normalize_restock_product_line(str(cat.get("product_line") or ""))
            norm_pl = group_name or raw_cat_pl
            product_code = _derive_product_code(item_name, norm_pl)

            merged.append({
                "marketplace": mkt,
                "plan_code": pcode,
                "sort_order": int((ref_row or {}).get("sort_order") or (900000 + idx)),
                "in_template": trow is not None,
                "group_name": group_name,
                "item_name": item_name,
                "pro_label": pro_label,
                "product_code": product_code,
                "msku": msku,
                "fnsku": fnsku or str(cat.get("fnsku") or ""),
                "asin": asin or str(cat.get("asin") or ""),
                "title": item_name or str(cat.get("title") or (p or {}).get("product_name") or ""),
                "local_name": pro_label or str(cat.get("local_name") or ""),
                "product_line": norm_pl,
                "lifecycle": str(cat.get("lifecycle") or ""),
                "image_url": str(cat.get("image_url") or ""),
                "snapshot_date": snap_date,
                "available": avail,
                "inbound_quantity": inbound,
                "inbound_working": inbound_working,
                "inbound_shipped": inbound_shipped,
                "inbound_received": inbound_received,
                "reserved_total": reserved,
                "age_181_270": age_181_270,
                "age_271_365": age_271_365,
                "age_366_455": age_366_455,
                "age_456_plus": age_456_plus,
                "lx_local_stock": cat.get("lx_local_stock"),
                "sales_30d": sales_30d,
                "sales_14d": sales_14d,
                "sales_7d": sales_7d,
                "carryover_pending": carry,
                "planned_ship_qty": planned_ship_qty,
                "final_ship_qty": final_ship_qty,
                "shipped_this_month": shipped_this_month,
                "received_this_month": received_this_month,
                "month_shipments": (
                    sku_ship_refs_by_msku.get(msku)
                    or sku_ship_refs_by_fnsku.get(eff_fnsku)
                    or []
                ),
                "shipped_this_week": shipped_this_week,
                "note": note,
                "updated_by": str(saved.get("updated_by") or ""),
                "updated_at": str(saved.get("updated_at") or ""),
                **calc,
            })

        _enrich_month_shipment_items(
            month_shipments,
            merged,
            ref_by_msku,
            ref_by_asin,
            by_msku,
            by_fnsku,
            planning_by_msku,
            planning_by_fnsku,
        )

        snapshot_date = max((r["snapshot_date"] for r in merged if r["snapshot_date"]), default="")
        summary = {
            "total_skus": len(merged),
            "need_restock_skus": sum(1 for r in merged if r["suggested_qty"] > 0),
            "total_suggested_qty": sum(max(0, r["suggested_qty"]) for r in merged),
            "total_planned_ship_qty": sum(r["planned_ship_qty"] for r in merged),
            "planned_ship_skus": sum(1 for r in merged if r["planned_ship_qty"] > 0),
            "total_final_ship_qty": sum(r["final_ship_qty"] for r in merged if r["final_ship_qty"] is not None),
            "finalized_skus": sum(1 for r in merged if r["final_ship_qty"] is not None),
            "total_shipped_this_week": sum(r["shipped_this_week"] for r in merged),
            "total_shipped_this_month": sum(s["units_shipped"] for s in month_shipments),
            "total_received_this_month": sum(s["units_received"] for s in month_shipments),
            "month_shipments_count": len(month_shipments),
            "total_remaining_to_ship": sum(max(0, r["remaining_to_ship"]) for r in merged),
            "total_fba": sum(r["total_fba"] for r in merged),
            "total_available": sum(r["available"] for r in merged),
            "total_inbound": sum(r["inbound_quantity"] for r in merged),
            "total_reserved": sum(r["reserved_total"] for r in merged),
            "total_carryover_pending": sum(r["carryover_pending"] for r in merged),
        }
        pl_codes: dict[str, str] = {}
        pl_order: list[str] = []
        for r in merged:
            pl = r["product_line"]
            if not pl:
                continue
            if pl not in pl_codes:
                pl_codes[pl] = r.get("product_code") or ""
                pl_order.append(pl)
        pl_options = [
            {
                "value": pl,
                "code": pl_codes[pl],
                "label": f"{pl} ({pl_codes[pl]})" if pl_codes[pl] and pl_codes[pl] != pl else pl,
            }
            for pl in pl_order
        ]
        facets = {
            "product_lines": pl_order,
            "product_line_options": pl_options,
            "lifecycles": sorted({r["lifecycle"] for r in merged if r["lifecycle"]}),
        }

        filtered = merged
        if product_line:
            norm_filter_pl = _normalize_restock_product_line(product_line)
            filtered = [r for r in filtered if r["product_line"] == norm_filter_pl]
        if lifecycle:
            filtered = [r for r in filtered if r["lifecycle"] == lifecycle]
        if only_need_restock:
            filtered = [r for r in filtered if r["suggested_qty"] > 0]
        if only_remaining_to_ship:
            filtered = [r for r in filtered if r["remaining_to_ship"] > 0]
        if only_exceed_plan:
            filtered = [r for r in filtered if r["suggested_qty"] > r["planned_ship_qty"]]
        if q:
            ql = q.strip().lower()
            filtered = [
                r for r in filtered
                if ql in r["msku"].lower()
                or ql in r["fnsku"].lower()
                or ql in r["asin"].lower()
                or ql in r["local_name"].lower()
                or ql in r["title"].lower()
                or ql in r["product_line"].lower()
                or ql in r["product_code"].lower()
                or ql in r["note"].lower()
            ]

        reverse = sort_dir.lower() != "asc"
        valid_sort = {
            "template_order", "suggested_qty", "planned_ship_qty", "shipped_this_month",
            "remaining_to_ship", "base_daily_sales", "adj_daily_sales",
            "total_fba", "available", "sales_30d", "sales_14d", "sales_7d",
            "target_stock", "est_dos_total", "msku",
        }
        skey = sort_by if sort_by in valid_sort else "template_order"

        def _sort_val(item: dict[str, Any]):
            if skey == "template_order":
                return (0, (int(item.get("sort_order") or 999999), item.get("msku") or ""))
            v = item.get(skey)
            if v is None:
                return (1, 0 if skey != "msku" else "")
            return (0, v)

        filtered.sort(key=_sort_val, reverse=reverse)
        total = len(filtered)
        page_items = filtered[offset: offset + limit]
        available_plans = self.list_restock_plans(mkt)
        if pcode not in available_plans:
            available_plans = sorted({*available_plans, pcode}, reverse=True)

        return {
            "marketplace": mkt,
            "plan_code": pcode,
            "scope": eff_scope,
            "template_count": template_count,
            "available_plans": available_plans,
            "settings": effective_settings,
            "period_ranges": period_ranges,
            "snapshot_date": snapshot_date,
            "shipments_synced_at": shipments_synced_at,
            "month_shipments": month_shipments,
            "summary": summary,
            "facets": facets,
            "total": total,
            "items": page_items,
        }

    def export_restock_csv(self, catalog_store=None, *, marketplace: str = "US", **kwargs) -> bytes:
        data = self.query_restock(catalog_store, marketplace=marketplace, limit=5000, offset=0, **kwargs)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "序号", "站点", "计划期数", "产品", "名称/产品线", "MSKU", "FNSKU", "ASIN", "品名", "Pro(规格)", "生命周期",
            "30D销量", "30D日均", "14D销量", "14D日均", "7D销量", "7D日均",
            "峰值日销(Max)", "加权日销", "选定基准日销", "增长后日销",
            "FBA可售", "FBA在途", "FBA预留", "FBA总库存", "本地仓", "总库存可售天数",
            "目标覆盖天数", "目标库存", "建议补货量", "本月计划发货",
            "人工定稿发货量", "本月已发(FBA货件)", "剩余待发量", "备注",
        ])
        s = data["settings"]
        for i, item in enumerate(data["items"], start=1):
            writer.writerow([
                item["sort_order"] if item.get("in_template") else i,
                item["marketplace"], item["plan_code"], item.get("product_code", ""), item["product_line"],
                item["msku"], item["fnsku"], item["asin"],
                item.get("item_name", ""), item["local_name"], item["lifecycle"],
                item["sales_30d"], item["daily_30d"],
                item["sales_14d"], item["daily_14d"],
                item["sales_7d"], item["daily_7d"],
                item["daily_max"], item["daily_weighted"],
                item["base_daily_sales"], item["adj_daily_sales"],
                item["available"], item["inbound_quantity"], item["reserved_total"], item["total_fba"],
                "" if item["lx_local_stock"] is None else item["lx_local_stock"],
                "" if item["est_dos_total"] is None else item["est_dos_total"],
                s["target_days"], item["target_stock"], item["suggested_qty"],
                item.get("planned_ship_qty", 0),
                "" if item["final_ship_qty"] is None else item["final_ship_qty"],
                item.get("shipped_this_month", 0),
                item["remaining_to_ship"], item["note"],
            ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    def export_storage_fees_csv(
        self,
        catalog_store=None,
        *,
        marketplace: str = "US",
        month: str | None = None,
        fee_type: str = "all",
        size_tier: str | None = None,
        product_line: str | None = None,
        age_tier: str | None = None,
        lifecycle: str | None = None,
        condition: str | None = None,
        diagnosis: str | None = None,
        refurbished: str = "all",
        q: str | None = None,
    ) -> bytes:
        data = self.query_storage_fees(
            catalog_store,
            marketplace=marketplace,
            month=month,
            fee_type=fee_type,
            size_tier=size_tier,
            product_line=product_line,
            age_tier=age_tier,
            lifecycle=lifecycle,
            condition=condition,
            diagnosis=diagnosis,
            refurbished=refurbished,
            q=q,
            limit=5000,
        )
        buf = io.StringIO()
        writer = csv.writer(buf)
        scope = data["selected_month"] or "全部已导入月份"
        ft = data.get("fee_type") or "all"
        if ft == "msf":
            writer.writerow([
                "站点", "统计范围", "FNSKU", "MSKU", "ASIN", "品名", "产品线", "尺寸分段",
                "月均在库", "计费体积", "分布仓数", "基础月仓储费", "利用率附加费", "月仓储费合计",
            ])
            for item in data["top_skus"]:
                writer.writerow([
                    marketplace.upper(), scope, item["fnsku"], item["msku"], item["asin"],
                    item["product_name"], item["product_line"], item["product_size_tier"],
                    item["avg_qty_on_hand"], item["est_total_volume"], item["fc_count"],
                    item["est_base_msf"], item["est_sus"], item["msf_total"],
                ])
        elif ft == "ais":
            cur_sym = data.get("currency_symbol") or CURRENCY_SYMBOL.get(
                MARKETPLACE_CURRENCY.get(marketplace.upper(), "USD"), "$"
            )
            writer.writerow([
                "站点", "统计范围", "FNSKU", "MSKU", "ASIN", "品名", "产品线",
                "超龄件数", "超龄附加费", "超龄库龄分布",
            ])
            for item in data["top_skus"]:
                bd_str = "; ".join(
                    f"{t}d:{v.get('qty', 0)}件/{cur_sym}{v.get('amount', 0)}"
                    for t, v in (item.get("age_breakdown") or {}).items()
                    if (v.get("qty") or 0) > 0 or (v.get("amount") or 0) > 0
                )
                writer.writerow([
                    marketplace.upper(), scope, item["fnsku"], item["msku"], item["asin"],
                    item["product_name"], item["product_line"],
                    item["ais_qty"], item["ais_amount"], bd_str,
                ])
        else:
            writer.writerow([
                "站点", "统计范围", "FNSKU", "MSKU", "ASIN", "品名", "产品线", "尺寸分段",
                "月均在库", "基础月仓储费", "利用率附加费", "超龄件数", "超龄附加费", "总仓储费",
            ])
            for item in data["top_skus"]:
                writer.writerow([
                    marketplace.upper(), scope, item["fnsku"], item["msku"], item["asin"],
                    item["product_name"], item["product_line"], item["product_size_tier"],
                    item["avg_qty_on_hand"], item["est_base_msf"], item["est_sus"],
                    item["ais_qty"], item["ais_amount"], item["total_fee"],
                ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    # ── FBA Inbound Shipments (SP-API) ───────────────────────────────────────

    def upsert_fba_shipments(
        self,
        marketplace: str,
        shipments: list[dict[str, Any]],
        items: list[dict[str, Any]],
        *,
        synced_at: str | None = None,
    ) -> dict[str, int]:
        self.init_schema()
        mkt = marketplace.upper()
        ts = self._ts(synced_at)
        ph = self._ph()

        items_by_ship: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            sid = str(it.get("shipment_id") or "").strip()
            msku = str(it.get("msku") or "").strip()
            if not sid or not msku:
                continue
            items_by_ship.setdefault(sid, []).append(it)

        if self._backend == "mysql":
            ship_sql = (
                f"INSERT INTO inv_fba_shipments "
                f"(marketplace, shipment_id, shipment_name, shipment_status, destination_fc, created_date, plan_month, sku_count, units_shipped, units_received, excluded, synced_at) "
                f"VALUES ({','.join([ph]*12)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"shipment_name=VALUES(shipment_name), shipment_status=VALUES(shipment_status), "
                f"destination_fc=VALUES(destination_fc), created_date=VALUES(created_date), plan_month=VALUES(plan_month), "
                f"sku_count=VALUES(sku_count), units_shipped=VALUES(units_shipped), units_received=VALUES(units_received), synced_at=VALUES(synced_at)"
            )
            item_sql = (
                f"INSERT INTO inv_fba_shipment_items "
                f"(marketplace, shipment_id, msku, fnsku, quantity_shipped, quantity_received, quantity_in_case, synced_at) "
                f"VALUES ({','.join([ph]*8)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"fnsku=VALUES(fnsku), quantity_shipped=VALUES(quantity_shipped), "
                f"quantity_received=VALUES(quantity_received), quantity_in_case=VALUES(quantity_in_case), synced_at=VALUES(synced_at)"
            )
        else:
            ship_sql = (
                f"INSERT INTO inv_fba_shipments "
                f"(marketplace, shipment_id, shipment_name, shipment_status, destination_fc, created_date, plan_month, sku_count, units_shipped, units_received, excluded, synced_at) "
                f"VALUES ({','.join([ph]*12)}) "
                f"ON CONFLICT(marketplace, shipment_id) DO UPDATE SET "
                f"shipment_name=excluded.shipment_name, shipment_status=excluded.shipment_status, "
                f"destination_fc=excluded.destination_fc, created_date=excluded.created_date, plan_month=excluded.plan_month, "
                f"sku_count=excluded.sku_count, units_shipped=excluded.units_shipped, units_received=excluded.units_received, synced_at=excluded.synced_at"
            )
            item_sql = (
                f"INSERT INTO inv_fba_shipment_items "
                f"(marketplace, shipment_id, msku, fnsku, quantity_shipped, quantity_received, quantity_in_case, synced_at) "
                f"VALUES ({','.join([ph]*8)}) "
                f"ON CONFLICT(marketplace, shipment_id, msku) DO UPDATE SET "
                f"fnsku=excluded.fnsku, quantity_shipped=excluded.quantity_shipped, "
                f"quantity_received=excluded.quantity_received, quantity_in_case=excluded.quantity_in_case, synced_at=excluded.synced_at"
            )

        ship_count = 0
        item_count = 0
        with self._lock, self._connect() as conn:
            for sh in shipments:
                sid = str(sh.get("shipment_id") or "").strip()
                if not sid:
                    continue
                s_items = items_by_ship.get(sid, [])
                sname = str(sh.get("shipment_name") or "").strip()
                parsed_month, parsed_date = parse_shipment_month_and_date(sname, str(sh.get("plan_month") or ""))
                c_date = str(sh.get("created_date") or parsed_date)
                p_month = str(sh.get("plan_month") or parsed_month)
                sku_cnt = len(s_items) if s_items else int(sh.get("sku_count") or 0)
                u_ship = sum(int(x.get("quantity_shipped") or 0) for x in s_items) if s_items else int(sh.get("units_shipped") or 0)
                u_recv = sum(int(x.get("quantity_received") or 0) for x in s_items) if s_items else int(sh.get("units_received") or 0)
                default_excl = 0
                self._execute(
                    conn,
                    ship_sql,
                    (
                        mkt, sid, sname[:255],
                        str(sh.get("shipment_status") or "").strip(),
                        str(sh.get("destination_fc") or "").strip(),
                        c_date, p_month, sku_cnt, u_ship, u_recv, default_excl, ts,
                    ),
                )
                ship_count += 1
                if s_items:
                    self._execute(
                        conn,
                        f"DELETE FROM inv_fba_shipment_items WHERE marketplace = {ph} AND shipment_id = {ph}",
                        (mkt, sid),
                    )
                    for it in s_items:
                        self._execute(
                            conn,
                            item_sql,
                            (
                                mkt, sid,
                                str(it.get("msku") or "").strip(),
                                str(it.get("fnsku") or "").strip(),
                                int(it.get("quantity_shipped") or 0),
                                int(it.get("quantity_received") or 0),
                                int(it.get("quantity_in_case") or 0),
                                ts,
                            ),
                        )
                        item_count += 1
            conn.commit()
        return {"shipments": ship_count, "items": item_count}

    def query_fba_shipments(
        self,
        *,
        marketplace: str = "US",
        plan_month: str | None = None,
        include_all: bool = False,
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        p_month = (plan_month or "").strip() or default_plan_code()
        ph = self._ph()
        with self._connect() as conn:
            if include_all:
                ship_rows = self._fetchall(
                    conn,
                    f"SELECT * FROM inv_fba_shipments WHERE marketplace = {ph} ORDER BY created_date DESC, shipment_id DESC",
                    (mkt,),
                )
            else:
                ship_rows = self._fetchall(
                    conn,
                    f"SELECT * FROM inv_fba_shipments WHERE marketplace = {ph} AND plan_month = {ph} ORDER BY created_date DESC, shipment_id DESC",
                    (mkt, p_month),
                )
            item_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_fba_shipment_items WHERE marketplace = {ph} ORDER BY shipment_id ASC, quantity_shipped DESC, msku ASC",
                (mkt,),
            )

        items_by_ship: dict[str, list[dict[str, Any]]] = {}
        for r in item_rows:
            items_by_ship.setdefault(str(r["shipment_id"]), []).append({
                "msku": str(r["msku"]),
                "fnsku": str(r.get("fnsku") or ""),
                "quantity_shipped": int(r.get("quantity_shipped") or 0),
                "quantity_received": int(r.get("quantity_received") or 0),
                "quantity_in_case": int(r.get("quantity_in_case") or 0),
            })

        shipments: list[dict[str, Any]] = []
        for s in ship_rows:
            sid = str(s["shipment_id"])
            s_items = items_by_ship.get(sid, [])
            shipments.append({
                "marketplace": mkt,
                "shipment_id": sid,
                "shipment_name": str(s.get("shipment_name") or ""),
                "shipment_status": str(s.get("shipment_status") or ""),
                "destination_fc": str(s.get("destination_fc") or ""),
                "created_date": str(s.get("created_date") or ""),
                "plan_month": str(s.get("plan_month") or ""),
                "sku_count": int(s.get("sku_count") or len(s_items)),
                "units_shipped": int(s.get("units_shipped") or 0),
                "units_received": int(s.get("units_received") or 0),
                "excluded": bool(s.get("excluded")),
                "synced_at": str(s.get("synced_at") or ""),
                "items": s_items,
            })

        synced_at = max((s["synced_at"] for s in shipments if s["synced_at"]), default="")
        return {
            "marketplace": mkt,
            "plan_month": p_month,
            "synced_at": synced_at,
            "summary": {
                "shipments_count": len(shipments),
                "units_shipped": sum(s["units_shipped"] for s in shipments),
                "units_received": sum(s["units_received"] for s in shipments),
            },
            "shipments": shipments,
        }

    # ── FBA Restock Planning & Weekly Allocation ─────────────────────────────

    def list_restock_plans(self, marketplace: str = "US") -> list[str]:
        self.init_schema()
        mkt = marketplace.upper()
        ph = self._ph()
        with self._connect() as conn:
            s_rows = self._fetchall(
                conn,
                f"SELECT DISTINCT plan_code FROM inv_restock_settings WHERE marketplace = {ph}",
                (mkt,),
            )
            p_rows = self._fetchall(
                conn,
                f"SELECT DISTINCT plan_code FROM inv_restock_plans WHERE marketplace = {ph}",
                (mkt,),
            )
            sh_rows = self._fetchall(
                conn,
                f"SELECT DISTINCT plan_month AS plan_code FROM inv_fba_shipments WHERE marketplace = {ph}",
                (mkt,),
            )
        plans = {str(r["plan_code"]).strip() for r in (*s_rows, *p_rows, *sh_rows) if str(r.get("plan_code") or "").strip()}
        plans.add(default_plan_code())
        if mkt == "US":
            plans.add("2026-11")
        return sorted(plans, reverse=True)

    def get_restock_settings(self, marketplace: str = "US", plan_code: str | None = None) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ph = self._ph()
        with self._connect() as conn:
            rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_restock_settings WHERE marketplace = {ph} AND plan_code = {ph}",
                (mkt, pcode),
            )
        if not rows:
            return {
                "marketplace": mkt,
                "plan_code": pcode,
                **DEFAULT_RESTOCK_SETTINGS,
                "updated_by": "",
                "updated_at": "",
            }
        r = rows[0]
        basis = str(r.get("daily_basis") or "weighted")
        if basis not in ALLOWED_DAILY_BASIS:
            basis = "weighted"
        return {
            "marketplace": mkt,
            "plan_code": pcode,
            "target_days": int(r.get("target_days") or 80),
            "weight_30d": float(r["weight_30d"]) if r.get("weight_30d") is not None else 0.3,
            "weight_14d": float(r["weight_14d"]) if r.get("weight_14d") is not None else 0.3,
            "weight_7d": float(r["weight_7d"]) if r.get("weight_7d") is not None else 0.4,
            "growth_factor": float(r["growth_factor"]) if r.get("growth_factor") is not None else 1.0,
            "daily_basis": basis,
            "updated_by": str(r.get("updated_by") or ""),
            "updated_at": str(r.get("updated_at") or ""),
        }

    def save_restock_settings(
        self,
        marketplace: str,
        plan_code: str,
        settings: dict[str, Any],
        *,
        updated_by: str = "",
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        target_days = max(1, min(365, int(settings.get("target_days") or 80)))
        w30 = max(0.0, float(settings.get("weight_30d") if settings.get("weight_30d") is not None else 0.3))
        w14 = max(0.0, float(settings.get("weight_14d") if settings.get("weight_14d") is not None else 0.3))
        w7 = max(0.0, float(settings.get("weight_7d") if settings.get("weight_7d") is not None else 0.4))
        gf = max(0.1, float(settings.get("growth_factor") if settings.get("growth_factor") is not None else 1.0))
        basis = str(settings.get("daily_basis") or "weighted").strip()
        if basis not in ALLOWED_DAILY_BASIS:
            basis = "weighted"
        ts = self._ts()
        ph = self._ph()

        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_restock_settings "
                f"(marketplace, plan_code, target_days, weight_30d, weight_14d, weight_7d, growth_factor, daily_basis, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*10)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"target_days=VALUES(target_days), weight_30d=VALUES(weight_30d), weight_14d=VALUES(weight_14d), "
                f"weight_7d=VALUES(weight_7d), growth_factor=VALUES(growth_factor), daily_basis=VALUES(daily_basis), "
                f"updated_by=VALUES(updated_by), updated_at=VALUES(updated_at)"
            )
        else:
            sql = (
                f"INSERT INTO inv_restock_settings "
                f"(marketplace, plan_code, target_days, weight_30d, weight_14d, weight_7d, growth_factor, daily_basis, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*10)}) "
                f"ON CONFLICT(marketplace, plan_code) DO UPDATE SET "
                f"target_days=excluded.target_days, weight_30d=excluded.weight_30d, weight_14d=excluded.weight_14d, "
                f"weight_7d=excluded.weight_7d, growth_factor=excluded.growth_factor, daily_basis=excluded.daily_basis, "
                f"updated_by=excluded.updated_by, updated_at=excluded.updated_at"
            )
        with self._lock, self._connect() as conn:
            self._execute(conn, sql, (mkt, pcode, target_days, w30, w14, w7, gf, basis, updated_by, ts))
            conn.commit()
        return self.get_restock_settings(mkt, pcode)

    def get_restock_plan_items_map(
        self,
        marketplace: str,
        plan_code: str,
    ) -> dict[str, dict[str, Any]]:
        """Return existing final_ship_qty and note keyed by MSKU for a restock plan."""
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ph = self._ph()
        sql = (
            f"SELECT msku, final_ship_qty, note FROM inv_restock_plans "
            f"WHERE marketplace = {ph} AND plan_code = {ph}"
        )
        result: dict[str, dict[str, Any]] = {}
        with self._lock, self._connect() as conn:
            for row in self._fetchall(conn, sql, (mkt, pcode)):
                msku = str(row.get("msku") or "").strip()
                if not msku:
                    continue
                raw_final = row.get("final_ship_qty")
                result[msku] = {
                    "final_ship_qty": None if raw_final is None else int(raw_final),
                    "note": str(row.get("note") or ""),
                }
        return result

    def upsert_restock_items(
        self,
        marketplace: str,
        plan_code: str,
        items: list[dict[str, Any]],
        *,
        updated_by: str = "",
    ) -> int:
        self.init_schema()
        if not items:
            return 0
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ts = self._ts()
        ph = self._ph()

        if self._backend == "mysql":
            sql = (
                f"INSERT INTO inv_restock_plans "
                f"(marketplace, plan_code, msku, carryover_pending, final_ship_qty, shipped_this_week, note, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*9)}) "
                f"ON DUPLICATE KEY UPDATE "
                f"carryover_pending=VALUES(carryover_pending), final_ship_qty=VALUES(final_ship_qty), "
                f"shipped_this_week=VALUES(shipped_this_week), note=VALUES(note), "
                f"updated_by=VALUES(updated_by), updated_at=VALUES(updated_at)"
            )
        else:
            sql = (
                f"INSERT INTO inv_restock_plans "
                f"(marketplace, plan_code, msku, carryover_pending, final_ship_qty, shipped_this_week, note, updated_by, updated_at) "
                f"VALUES ({','.join([ph]*9)}) "
                f"ON CONFLICT(marketplace, plan_code, msku) DO UPDATE SET "
                f"carryover_pending=excluded.carryover_pending, final_ship_qty=excluded.final_ship_qty, "
                f"shipped_this_week=excluded.shipped_this_week, note=excluded.note, "
                f"updated_by=excluded.updated_by, updated_at=excluded.updated_at"
            )

        saved = 0
        with self._lock, self._connect() as conn:
            for item in items:
                msku = str(item.get("msku") or "").strip()
                if not msku:
                    continue
                carry = int(item.get("carryover_pending") or 0)
                raw_final = item.get("final_ship_qty")
                final_qty = None if raw_final is None or raw_final == "" else int(raw_final)
                shipped = int(item.get("shipped_this_week") or 0)
                note = str(item.get("note") or "")[:512]
                self._execute(conn, sql, (mkt, pcode, msku, carry, final_qty, shipped, note, updated_by, ts))
                saved += 1
            conn.commit()
        return saved

    def _period_sales_maps(self, catalog_store) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, dict[str, str]]]:
        """Load 30d/14d/7d period metrics from catalog_store when available."""
        sales_maps: dict[str, dict[str, dict[str, Any]]] = {"30d": {}, "14d": {}, "7d": {}}
        ranges: dict[str, dict[str, str]] = {}
        if catalog_store is None or not hasattr(catalog_store, "load_period_metrics_map"):
            return sales_maps, ranges
        for per in ("30d", "14d", "7d"):
            try:
                by_key, ranges_by_mkt = catalog_store.load_period_metrics_map(per)
                for (mkt, msku), row in by_key.items():
                    sales_maps[per].setdefault(mkt, {})[msku] = row
                for mkt, rng in ranges_by_mkt.items():
                    ranges.setdefault(f"{mkt}:{per}", rng)
            except Exception:
                continue
        return sales_maps, ranges

    def query_restock(
        self,
        catalog_store=None,
        *,
        marketplace: str = "US",
        plan_code: str | None = None,
        scope: str = "template",
        target_days: int | None = None,
        weight_30d: float | None = None,
        weight_14d: float | None = None,
        weight_7d: float | None = None,
        growth_factor: float | None = None,
        daily_basis: str | None = None,
        aged_guard: bool = False,
        aged_min_qty: int = 5,
        aged_min_pct: float = 30.0,
        aged_min_dos: float = 30.0,
        product_line: str | None = None,
        lifecycle: str | None = None,
        only_need_restock: bool = False,
        only_remaining_to_ship: bool = False,
        only_exceed_plan: bool = False,
        q: str | None = None,
        sort_by: str = "template_order",
        sort_dir: str = "asc",
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        self.init_schema()
        mkt = marketplace.upper()
        pcode = (plan_code or "").strip() or default_plan_code()
        ph = self._ph()
        eff_scope = "all" if (scope or "").strip().lower() == "all" else "template"

        saved_settings = self.get_restock_settings(mkt, pcode)
        eff_target_days = max(1, min(365, int(target_days))) if target_days is not None else saved_settings["target_days"]
        eff_w30 = max(0.0, float(weight_30d)) if weight_30d is not None else saved_settings["weight_30d"]
        eff_w14 = max(0.0, float(weight_14d)) if weight_14d is not None else saved_settings["weight_14d"]
        eff_w7 = max(0.0, float(weight_7d)) if weight_7d is not None else saved_settings["weight_7d"]
        eff_gf = max(0.1, float(growth_factor)) if growth_factor is not None else saved_settings["growth_factor"]
        eff_basis = (daily_basis or saved_settings["daily_basis"]).strip()
        if eff_basis not in ALLOWED_DAILY_BASIS:
            eff_basis = "weighted"

        effective_settings = {
            "marketplace": mkt,
            "plan_code": pcode,
            "target_days": eff_target_days,
            "weight_30d": eff_w30,
            "weight_14d": eff_w14,
            "weight_7d": eff_w7,
            "growth_factor": eff_gf,
            "daily_basis": eff_basis,
            "updated_by": saved_settings.get("updated_by", ""),
            "updated_at": saved_settings.get("updated_at", ""),
        }

        with self._connect() as conn:
            plan_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_planning_snapshot WHERE marketplace = {ph}",
                (mkt,),
            )
            saved_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_restock_plans WHERE marketplace = {ph} AND plan_code = {ph}",
                (mkt, pcode),
            )
            ship_rows = self._fetchall(
                conn,
                f"SELECT * FROM inv_fba_shipments WHERE marketplace = {ph} AND plan_month = {ph} ORDER BY created_date DESC, shipment_id DESC",
                (mkt, pcode),
            )
            ship_item_rows = self._fetchall(
                conn,
                f"SELECT i.* FROM inv_fba_shipment_items i "
                f"INNER JOIN inv_fba_shipments s ON s.marketplace = i.marketplace AND s.shipment_id = i.shipment_id "
                f"WHERE s.marketplace = {ph} AND s.plan_month = {ph}",
                (mkt, pcode),
            )

        ship_by_id = {str(s["shipment_id"]): s for s in ship_rows}
        ship_items_by_sid: dict[str, list[dict[str, Any]]] = {}
        shipped_by_msku: dict[str, int] = {}
        received_by_msku: dict[str, int] = {}
        shipped_by_fnsku: dict[str, int] = {}
        received_by_fnsku: dict[str, int] = {}
        sku_ship_refs_by_msku: dict[str, list[dict[str, Any]]] = {}
        sku_ship_refs_by_fnsku: dict[str, list[dict[str, Any]]] = {}
        for it in ship_item_rows:
            sid = str(it["shipment_id"])
            im = str(it["msku"]).strip()
            ifn = str(it.get("fnsku") or "").strip()
            q_ship = int(it.get("quantity_shipped") or 0)
            q_recv = int(it.get("quantity_received") or 0)
            ship_items_by_sid.setdefault(sid, []).append({
                "msku": im,
                "fnsku": ifn,
                "quantity_shipped": q_ship,
                "quantity_received": q_recv,
                "quantity_in_case": int(it.get("quantity_in_case") or 0),
            })
            sh_meta = ship_by_id.get(sid) or {}
            ref_entry = {
                "shipment_id": sid,
                "destination_fc": str(sh_meta.get("destination_fc") or ""),
                "shipment_status": str(sh_meta.get("shipment_status") or ""),
                "created_date": str(sh_meta.get("created_date") or ""),
                "quantity_shipped": q_ship,
                "quantity_received": q_recv,
            }
            if im:
                shipped_by_msku[im] = shipped_by_msku.get(im, 0) + q_ship
                received_by_msku[im] = received_by_msku.get(im, 0) + q_recv
                sku_ship_refs_by_msku.setdefault(im, []).append(ref_entry)
            if ifn:
                shipped_by_fnsku[ifn] = shipped_by_fnsku.get(ifn, 0) + q_ship
                received_by_fnsku[ifn] = received_by_fnsku.get(ifn, 0) + q_recv
                sku_ship_refs_by_fnsku.setdefault(ifn, []).append(ref_entry)

        month_shipments: list[dict[str, Any]] = []
        for s in ship_rows:
            sid = str(s["shipment_id"])
            s_items = sorted(ship_items_by_sid.get(sid, []), key=lambda x: (-x["quantity_shipped"], x["msku"]))
            month_shipments.append({
                "shipment_id": sid,
                "shipment_name": str(s.get("shipment_name") or ""),
                "shipment_status": str(s.get("shipment_status") or ""),
                "destination_fc": str(s.get("destination_fc") or ""),
                "created_date": str(s.get("created_date") or ""),
                "plan_month": str(s.get("plan_month") or ""),
                "sku_count": int(s.get("sku_count") or len(s_items)),
                "units_shipped": int(s.get("units_shipped") or 0),
                "units_received": int(s.get("units_received") or 0),
                "excluded": bool(s.get("excluded")),
                "synced_at": str(s.get("synced_at") or ""),
                "items": s_items,
            })
        shipments_synced_at = max((s["synced_at"] for s in month_shipments if s["synced_at"]), default="")

        saved_map = {str(r["msku"]): r for r in saved_rows}
        by_msku, by_fnsku, by_asin, cat_items = self._catalog_maps(catalog_store, mkt)
        sales_maps, all_ranges = self._period_sales_maps(catalog_store)
        s30_map = sales_maps["30d"].get(mkt, {})
        s14_map = sales_maps["14d"].get(mkt, {})
        s7_map = sales_maps["7d"].get(mkt, {})
        period_ranges = {
            per: all_ranges.get(f"{mkt}:{per}", {"start_date": "", "end_date": ""})
            for per in ("30d", "14d", "7d")
        }

        # Build ASIN-level fallback maps for period sales & planning rows
        s30_by_asin: dict[str, dict[str, Any]] = {}
        s14_by_asin: dict[str, dict[str, Any]] = {}
        s7_by_asin: dict[str, dict[str, Any]] = {}
        for m, info in by_msku.items():
            a = str(info.get("asin") or "").strip()
            if not a:
                continue
            if m in s30_map and a not in s30_by_asin:
                s30_by_asin[a] = s30_map[m]
            if m in s14_map and a not in s14_by_asin:
                s14_by_asin[a] = s14_map[m]
            if m in s7_map and a not in s7_by_asin:
                s7_by_asin[a] = s7_map[m]

        planning_by_msku: dict[str, dict[str, Any]] = {}
        planning_by_fnsku: dict[str, dict[str, Any]] = {}
        planning_by_asin: dict[str, dict[str, Any]] = {}
        for p in plan_rows:
            pm = str(p.get("msku") or "").strip()
            pf = str(p.get("fnsku") or "").strip()
            pa = str(p.get("asin") or "").strip()
            if pm:
                planning_by_msku[pm] = p
            if pf and pf not in planning_by_fnsku:
                planning_by_fnsku[pf] = p
            if pa and pa not in planning_by_asin:
                planning_by_asin[pa] = p

        template_rows = load_restock_template(mkt, pcode)
        template_count = len(template_rows)
        use_template = template_count > 0

        ref_rows = template_rows if template_rows else load_restock_template("US", pcode)
        ref_by_msku: dict[str, dict[str, Any]] = {}
        ref_by_asin: dict[str, dict[str, Any]] = {}
        for rrow in ref_rows:
            rm = str(rrow.get("msku") or "").strip()
            ra = str(rrow.get("asin") or "").strip()
            if rm and rm not in ref_by_msku:
                ref_by_msku[rm] = rrow
            if ra and ra not in ref_by_asin:
                ref_by_asin[ra] = rrow

        entries: list[tuple[str, dict[str, Any] | None]] = []
        seen_mskus: set[str] = set()
        if use_template:
            for trow in template_rows:
                tm = str(trow.get("msku") or trow.get("asin") or "").strip()
                if tm and tm not in seen_mskus:
                    entries.append((tm, trow))
                    seen_mskus.add(tm)

        if not use_template or eff_scope == "all":
            for pm in planning_by_msku:
                if pm not in seen_mskus:
                    entries.append((pm, None))
                    seen_mskus.add(pm)
            for cat in cat_items:
                cm = str(cat.get("msku") or "").strip()
                if cm and cm not in seen_mskus:
                    entries.append((cm, None))
                    seen_mskus.add(cm)
            for sm in saved_map:
                if sm and sm not in seen_mskus:
                    entries.append((sm, None))
                    seen_mskus.add(sm)

        merged: list[dict[str, Any]] = []
        for idx, (msku, trow) in enumerate(entries, start=1):
            t_fnsku = str((trow or {}).get("fnsku") or "")
            t_asin = str((trow or {}).get("asin") or "")
            p = (
                planning_by_msku.get(msku)
                or (planning_by_fnsku.get(t_fnsku) if t_fnsku else None)
                or (planning_by_asin.get(t_asin) if t_asin else None)
            )
            fnsku = t_fnsku or str((p or {}).get("fnsku") or "")
            asin = t_asin or str((p or {}).get("asin") or "")
            cat = by_msku.get(msku) or by_fnsku.get(fnsku) or by_asin.get(asin) or {}

            if p is not None:
                avail = int(p.get("available") or 0)
                inbound = int(p.get("inbound_quantity") or 0)
                reserved = int(p.get("reserved_total") or 0)
                inbound_working = int(p.get("inbound_working") or 0)
                inbound_shipped = int(p.get("inbound_shipped") or 0)
                inbound_received = int(p.get("inbound_received") or 0)
                snap_date = str(p.get("snapshot_date") or "")
            else:
                avail = int(cat.get("fba_available") or 0)
                inbound = int(cat.get("fba_inbound") or 0)
                reserved = int(cat.get("fba_reserved") or 0)
                inbound_working = 0
                inbound_shipped = 0
                inbound_received = 0
                snap_date = ""

            p30 = s30_map.get(msku) or (s30_by_asin.get(asin) if asin else None) or {}
            p14 = s14_map.get(msku) or (s14_by_asin.get(asin) if asin else None) or {}
            p7 = s7_map.get(msku) or (s7_by_asin.get(asin) if asin else None) or {}
            sales_30d = int(
                p30["sales"] if p30.get("sales") is not None
                else (cat["sales_30d"] if cat.get("sales_30d") is not None else ((p or {}).get("units_shipped_t30") or 0))
            )
            sales_14d = int(p14["sales"] if p14.get("sales") is not None else 0)
            sales_7d = int(
                p7["sales"] if p7.get("sales") is not None
                else (cat["sales_7d"] if cat.get("sales_7d") is not None else ((p or {}).get("units_shipped_t7") or 0))
            )

            saved = saved_map.get(msku) or {}
            carry = int(saved.get("carryover_pending") or 0)
            final_ship_qty = _opt_int(saved.get("final_ship_qty"))
            shipped_this_week = int(saved.get("shipped_this_week") or 0)
            note = str(saved.get("note") or "")
            listing_status = str(cat.get("listing_status") or "").lower()

            if (
                trow is None
                and p is None
                and avail + inbound + reserved == 0
                and sales_30d + sales_14d + sales_7d == 0
                and msku not in saved_map
                and listing_status != "active"
            ):
                continue

            planned_ship_qty = int((trow or {}).get("planned_ship_qty") or 0)
            eff_fnsku = fnsku or str(cat.get("fnsku") or "")
            shipped_this_month = int(
                shipped_by_msku[msku] if msku in shipped_by_msku
                else shipped_by_fnsku.get(eff_fnsku, 0)
            )
            received_this_month = int(
                received_by_msku[msku] if msku in received_by_msku
                else received_by_fnsku.get(eff_fnsku, 0)
            )
            age_181_270 = int((p or {}).get("age_181_270") or 0)
            age_271_365 = int((p or {}).get("age_271_365") or 0)
            age_366_455 = int((p or {}).get("age_366_455") or 0)
            age_456_plus = int((p or {}).get("age_456_plus") or 0)
            aged_181 = age_181_270 + age_271_365 + age_366_455 + age_456_plus
            calc = compute_restock_row(
                sales_30d=sales_30d,
                sales_14d=sales_14d,
                sales_7d=sales_7d,
                available=avail,
                inbound_quantity=inbound,
                reserved_total=reserved,
                carryover_pending=carry,
                planned_ship_qty=planned_ship_qty,
                final_ship_qty=final_ship_qty,
                shipped_this_month=shipped_this_month,
                shipped_this_week=shipped_this_week,
                target_days=eff_target_days,
                weight_30d=eff_w30,
                weight_14d=eff_w14,
                weight_7d=eff_w7,
                growth_factor=eff_gf,
                daily_basis=eff_basis,
                aged_181_plus=aged_181,
                aged_guard_enabled=aged_guard,
                aged_min_qty=aged_min_qty,
                aged_min_pct=aged_min_pct,
                aged_min_dos=aged_min_dos,
            )

            if trow is not None:
                ref_row = trow
            else:
                ref_row = ref_by_msku.get(msku) or (ref_by_asin.get(asin) if asin else None)

            group_name = _normalize_restock_product_line(str((ref_row or {}).get("group_name") or ""))
            item_name = str((ref_row or {}).get("item_name") or "")
            pro_label = str((ref_row or {}).get("pro_label") or "")
            raw_cat_pl = _normalize_restock_product_line(str(cat.get("product_line") or ""))
            norm_pl = group_name or raw_cat_pl
            product_code = _derive_product_code(item_name, norm_pl)

            merged.append({
                "marketplace": mkt,
                "plan_code": pcode,
                "sort_order": int((ref_row or {}).get("sort_order") or (900000 + idx)),
                "in_template": trow is not None,
                "group_name": group_name,
                "item_name": item_name,
                "pro_label": pro_label,
                "product_code": product_code,
                "msku": msku,
                "fnsku": fnsku or str(cat.get("fnsku") or ""),
                "asin": asin or str(cat.get("asin") or ""),
                "title": item_name or str(cat.get("title") or (p or {}).get("product_name") or ""),
                "local_name": pro_label or str(cat.get("local_name") or ""),
                "product_line": norm_pl,
                "lifecycle": str(cat.get("lifecycle") or ""),
                "image_url": str(cat.get("image_url") or ""),
                "snapshot_date": snap_date,
                "available": avail,
                "inbound_quantity": inbound,
                "inbound_working": inbound_working,
                "inbound_shipped": inbound_shipped,
                "inbound_received": inbound_received,
                "reserved_total": reserved,
                "age_181_270": age_181_270,
                "age_271_365": age_271_365,
                "age_366_455": age_366_455,
                "age_456_plus": age_456_plus,
                "lx_local_stock": cat.get("lx_local_stock"),
                "sales_30d": sales_30d,
                "sales_14d": sales_14d,
                "sales_7d": sales_7d,
                "carryover_pending": carry,
                "planned_ship_qty": planned_ship_qty,
                "final_ship_qty": final_ship_qty,
                "shipped_this_month": shipped_this_month,
                "received_this_month": received_this_month,
                "month_shipments": (
                    sku_ship_refs_by_msku.get(msku)
                    or sku_ship_refs_by_fnsku.get(eff_fnsku)
                    or []
                ),
                "shipped_this_week": shipped_this_week,
                "note": note,
                "updated_by": str(saved.get("updated_by") or ""),
                "updated_at": str(saved.get("updated_at") or ""),
                **calc,
            })

        _enrich_month_shipment_items(
            month_shipments,
            merged,
            ref_by_msku,
            ref_by_asin,
            by_msku,
            by_fnsku,
            planning_by_msku,
            planning_by_fnsku,
        )

        snapshot_date = max((r["snapshot_date"] for r in merged if r["snapshot_date"]), default="")
        summary = {
            "total_skus": len(merged),
            "need_restock_skus": sum(1 for r in merged if r["suggested_qty"] > 0),
            "total_suggested_qty": sum(max(0, r["suggested_qty"]) for r in merged),
            "total_planned_ship_qty": sum(r["planned_ship_qty"] for r in merged),
            "planned_ship_skus": sum(1 for r in merged if r["planned_ship_qty"] > 0),
            "total_final_ship_qty": sum(r["final_ship_qty"] for r in merged if r["final_ship_qty"] is not None),
            "finalized_skus": sum(1 for r in merged if r["final_ship_qty"] is not None),
            "total_shipped_this_week": sum(r["shipped_this_week"] for r in merged),
            "total_shipped_this_month": sum(s["units_shipped"] for s in month_shipments),
            "total_received_this_month": sum(s["units_received"] for s in month_shipments),
            "month_shipments_count": len(month_shipments),
            "total_remaining_to_ship": sum(max(0, r["remaining_to_ship"]) for r in merged),
            "total_fba": sum(r["total_fba"] for r in merged),
            "total_available": sum(r["available"] for r in merged),
            "total_inbound": sum(r["inbound_quantity"] for r in merged),
            "total_reserved": sum(r["reserved_total"] for r in merged),
            "total_carryover_pending": sum(r["carryover_pending"] for r in merged),
        }
        pl_codes: dict[str, str] = {}
        pl_order: list[str] = []
        for r in merged:
            pl = r["product_line"]
            if not pl:
                continue
            if pl not in pl_codes:
                pl_codes[pl] = r.get("product_code") or ""
                pl_order.append(pl)
        pl_options = [
            {
                "value": pl,
                "code": pl_codes[pl],
                "label": f"{pl} ({pl_codes[pl]})" if pl_codes[pl] and pl_codes[pl] != pl else pl,
            }
            for pl in pl_order
        ]
        facets = {
            "product_lines": pl_order,
            "product_line_options": pl_options,
            "lifecycles": sorted({r["lifecycle"] for r in merged if r["lifecycle"]}),
        }

        filtered = merged
        if product_line:
            norm_filter_pl = _normalize_restock_product_line(product_line)
            filtered = [r for r in filtered if r["product_line"] == norm_filter_pl]
        if lifecycle:
            filtered = [r for r in filtered if r["lifecycle"] == lifecycle]
        if only_need_restock:
            filtered = [r for r in filtered if r["suggested_qty"] > 0]
        if only_remaining_to_ship:
            filtered = [r for r in filtered if r["remaining_to_ship"] > 0]
        if only_exceed_plan:
            filtered = [r for r in filtered if r["suggested_qty"] > r["planned_ship_qty"]]
        if q:
            ql = q.strip().lower()
            filtered = [
                r for r in filtered
                if ql in r["msku"].lower()
                or ql in r["fnsku"].lower()
                or ql in r["asin"].lower()
                or ql in r["local_name"].lower()
                or ql in r["title"].lower()
                or ql in r["product_line"].lower()
                or ql in r["product_code"].lower()
                or ql in r["note"].lower()
            ]

        reverse = sort_dir.lower() != "asc"
        valid_sort = {
            "template_order", "suggested_qty", "planned_ship_qty", "shipped_this_month",
            "remaining_to_ship", "base_daily_sales", "adj_daily_sales",
            "total_fba", "available", "sales_30d", "sales_14d", "sales_7d",
            "target_stock", "est_dos_total", "msku",
        }
        skey = sort_by if sort_by in valid_sort else "template_order"

        def _sort_val(item: dict[str, Any]):
            if skey == "template_order":
                return (0, (int(item.get("sort_order") or 999999), item.get("msku") or ""))
            v = item.get(skey)
            if v is None:
                return (1, 0 if skey != "msku" else "")
            return (0, v)

        filtered.sort(key=_sort_val, reverse=reverse)
        total = len(filtered)
        page_items = filtered[offset: offset + limit]
        available_plans = self.list_restock_plans(mkt)
        if pcode not in available_plans:
            available_plans = sorted({*available_plans, pcode}, reverse=True)

        return {
            "marketplace": mkt,
            "plan_code": pcode,
            "scope": eff_scope,
            "template_count": template_count,
            "available_plans": available_plans,
            "settings": effective_settings,
            "period_ranges": period_ranges,
            "snapshot_date": snapshot_date,
            "shipments_synced_at": shipments_synced_at,
            "month_shipments": month_shipments,
            "summary": summary,
            "facets": facets,
            "total": total,
            "items": page_items,
        }

    def export_restock_csv(self, catalog_store=None, *, marketplace: str = "US", **kwargs) -> bytes:
        data = self.query_restock(catalog_store, marketplace=marketplace, limit=5000, offset=0, **kwargs)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "序号", "站点", "计划期数", "产品", "名称/产品线", "MSKU", "FNSKU", "ASIN", "品名", "Pro(规格)", "生命周期",
            "30D销量", "30D日均", "14D销量", "14D日均", "7D销量", "7D日均",
            "峰值日销(Max)", "加权日销", "选定基准日销", "增长后日销",
            "FBA可售", "FBA在途", "FBA预留", "FBA总库存", "本地仓", "总库存可售天数",
            "目标覆盖天数", "目标库存", "建议补货量", "本月计划发货",
            "人工定稿发货量", "本月已发(FBA货件)", "剩余待发量", "备注",
        ])
        s = data["settings"]
        for i, item in enumerate(data["items"], start=1):
            writer.writerow([
                item["sort_order"] if item.get("in_template") else i,
                item["marketplace"], item["plan_code"], item.get("product_code", ""), item["product_line"],
                item["msku"], item["fnsku"], item["asin"],
                item.get("item_name", ""), item["local_name"], item["lifecycle"],
                item["sales_30d"], item["daily_30d"],
                item["sales_14d"], item["daily_14d"],
                item["sales_7d"], item["daily_7d"],
                item["daily_max"], item["daily_weighted"],
                item["base_daily_sales"], item["adj_daily_sales"],
                item["available"], item["inbound_quantity"], item["reserved_total"], item["total_fba"],
                "" if item["lx_local_stock"] is None else item["lx_local_stock"],
                "" if item["est_dos_total"] is None else item["est_dos_total"],
                s["target_days"], item["target_stock"], item["suggested_qty"],
                item.get("planned_ship_qty", 0),
                "" if item["final_ship_qty"] is None else item["final_ship_qty"],
                item.get("shipped_this_month", 0),
                item["remaining_to_ship"], item["note"],
            ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")


def default_inventory_store() -> InventoryStore:
    mysql_host = os.environ.get("PORTAL_PRODUCTS_DB_HOST", "").strip()
    if mysql_host:
        return InventoryStore(
            mysql_config={
                "host": mysql_host,
                "port": int(os.environ.get("PORTAL_PRODUCTS_DB_PORT", "3306")),
                "database": os.environ.get("PORTAL_PRODUCTS_DB_NAME", "products_db"),
                "user": os.environ.get("PORTAL_PRODUCTS_DB_USER", "amz_user"),
                "password": os.environ.get("PORTAL_PRODUCTS_DB_PASSWORD", ""),
            }
        )
    sqlite_override = os.environ.get("PORTAL_INVENTORY_SQLITE", "").strip()
    return InventoryStore(sqlite_path=sqlite_override or DEFAULT_SQLITE_PATH)
