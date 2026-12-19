"""Dual-backend (SQLite / MySQL) SKU master store for US / UK / DE."""
from __future__ import annotations

import csv
from datetime import date, datetime
import io
import json
import os
from pathlib import Path
import threading
from typing import Any

from portal_sqlite import sqlite_session

ALLOWED_MARKETPLACES = ("US", "UK", "DE")
ALLOWED_PERIODS = ("1d", "7d", "14d", "30d", "this_week", "last_week", "this_month", "last_month")
ALLOWED_LIFECYCLES = {"", "new", "mature", "tail", "clearance"}
MANUAL_FIELDS = ("product_line", "model_code", "color", "size", "lifecycle", "owner", "note")
DEFAULT_SQLITE_PATH = Path(__file__).resolve().parent.parent / ".portal-runtime" / "catalog.sqlite3"

_STOREFRONT_HOSTS = {
    "US": "https://www.amazon.com/dp/",
    "UK": "https://www.amazon.co.uk/dp/",
    "DE": "https://www.amazon.de/dp/",
}

_RMB_RATES = {
    "USD": 6.8,
    "GBP": 8.6,
    "EUR": 7.2,
}

_SP_EXTRA_COLUMNS = (
    ("parent_sku", "TEXT NOT NULL DEFAULT ''", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("bullet_points", "TEXT NOT NULL DEFAULT ''", "TEXT"),
    ("image_url", "TEXT NOT NULL DEFAULT ''", "VARCHAR(512) NOT NULL DEFAULT ''"),
    ("brand", "TEXT NOT NULL DEFAULT ''", "VARCHAR(128) NOT NULL DEFAULT ''"),
    ("category", "TEXT NOT NULL DEFAULT ''", "VARCHAR(128) NOT NULL DEFAULT ''"),
    ("original_price", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("sale_price", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("sale_start_date", "TEXT NOT NULL DEFAULT ''", "VARCHAR(32) NOT NULL DEFAULT ''"),
    ("sale_end_date", "TEXT NOT NULL DEFAULT ''", "VARCHAR(32) NOT NULL DEFAULT ''"),
    ("fba_unfulfillable", "INTEGER NOT NULL DEFAULT 0", "INT NOT NULL DEFAULT 0"),
    ("fba_fee", "REAL", "DECIMAL(10,2) DEFAULT NULL"),
    ("referral_fee", "REAL", "DECIMAL(10,2) DEFAULT NULL"),
    ("rating", "REAL", "DECIMAL(3,2) DEFAULT NULL"),
    ("review_count", "INTEGER", "INT DEFAULT NULL"),
    ("bsr_rank", "INTEGER", "INT DEFAULT NULL"),
    ("bsr_category", "TEXT NOT NULL DEFAULT ''", "VARCHAR(128) NOT NULL DEFAULT ''"),
    ("sub_bsr_rank", "INTEGER", "INT DEFAULT NULL"),
    ("sub_bsr_category", "TEXT NOT NULL DEFAULT ''", "VARCHAR(128) NOT NULL DEFAULT ''"),
    ("sp_color", "TEXT NOT NULL DEFAULT ''", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("sp_size", "TEXT NOT NULL DEFAULT ''", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("sp_style", "TEXT NOT NULL DEFAULT ''", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("sp_sessions_30d", "INTEGER", "INT DEFAULT NULL"),
    ("sp_mobile_sessions_30d", "INTEGER", "INT DEFAULT NULL"),
    ("sp_pc_sessions_30d", "INTEGER", "INT DEFAULT NULL"),
    ("sp_orders_30d", "INTEGER", "INT DEFAULT NULL"),
    ("sp_units_30d", "INTEGER", "INT DEFAULT NULL"),
    ("sp_revenue_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("sp_cvr_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
)

_LX_EXTRA_COLUMNS = (
    ("lx_local_stock", "INTEGER", "INT DEFAULT NULL"),
    ("sales_7d", "INTEGER", "INT DEFAULT NULL"),
    ("prev_sales_7d", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_sales_7d", "INTEGER", "INT DEFAULT NULL"),
    ("sales_30d", "INTEGER", "INT DEFAULT NULL"),
    ("prev_sales_30d", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_sales_30d", "INTEGER", "INT DEFAULT NULL"),
    ("revenue_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("prev_revenue_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("yoy_revenue_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("ad_spend_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("prev_ad_spend_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("yoy_ad_spend_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("acos_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("return_rate_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("orders_30d", "INTEGER", "INT DEFAULT NULL"),
    ("promo_amount_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("net_revenue_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("acoas_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("adv_order_rate_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("impressions_30d", "INTEGER", "INT DEFAULT NULL"),
    ("clicks_30d", "INTEGER", "INT DEFAULT NULL"),
    ("ad_orders_30d", "INTEGER", "INT DEFAULT NULL"),
    ("ad_units_30d", "INTEGER", "INT DEFAULT NULL"),
    ("ad_sales_30d", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("ctr_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("ad_cvr_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("cpc_30d", "REAL", "DECIMAL(10,4) DEFAULT NULL"),
    ("ad_acos_30d", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("roas_30d", "REAL", "DECIMAL(10,4) DEFAULT NULL"),
)

_PERIOD_EXTRA_COLUMNS = (
    ("prev_orders", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_orders", "INTEGER", "INT DEFAULT NULL"),
    ("prev_net_revenue", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("yoy_net_revenue", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("prev_impressions", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_impressions", "INTEGER", "INT DEFAULT NULL"),
    ("prev_clicks", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_clicks", "INTEGER", "INT DEFAULT NULL"),
    ("prev_ad_orders", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_ad_orders", "INTEGER", "INT DEFAULT NULL"),
    ("prev_ad_sales", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("yoy_ad_sales", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("prev_promo_amount", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("yoy_promo_amount", "REAL", "DECIMAL(12,2) DEFAULT NULL"),
    ("prev_return_rate", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("yoy_return_rate", "REAL", "DECIMAL(8,4) DEFAULT NULL"),
    ("prev_ad_units", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_ad_units", "INTEGER", "INT DEFAULT NULL"),
    ("prev_sessions", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_sessions", "INTEGER", "INT DEFAULT NULL"),
    ("prev_mobile_sessions", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_mobile_sessions", "INTEGER", "INT DEFAULT NULL"),
    ("prev_pc_sessions", "INTEGER", "INT DEFAULT NULL"),
    ("yoy_pc_sessions", "INTEGER", "INT DEFAULT NULL"),
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _now_mysql() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _opt_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _compute_age_days(open_date: str) -> int | None:
    s = (open_date or "").strip()[:10]
    if len(s) != 10:
        return None
    try:
        d = date.fromisoformat(s)
        return max(0, (date.today() - d).days)
    except ValueError:
        return None


class CatalogStore:
    """Thread-safe SKU master store supporting SQLite (local/test) and MySQL (MWL prod)."""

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

    def _ensure_missing_columns(self, conn, table: str, columns: tuple[tuple[str, str, str], ...]) -> None:
        if self._backend == "sqlite":
            existing = {r["name"] for r in self._fetchall(conn, f"PRAGMA table_info({table})")}
            for col, sqlite_def, _ in columns:
                if col not in existing:
                    self._execute(conn, f"ALTER TABLE {table} ADD COLUMN {col} {sqlite_def}")
        else:
            existing = {r["Field"] for r in self._fetchall(conn, f"SHOW COLUMNS FROM {table}")}
            for col, _, mysql_def in columns:
                if col not in existing:
                    self._execute(conn, f"ALTER TABLE {table} ADD COLUMN {col} {mysql_def}")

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
                    if stmt and not stmt.upper().startswith("CREATE OR REPLACE VIEW"):
                        self._execute(conn, stmt)
                self._ensure_missing_columns(conn, "sku_master_sp", _SP_EXTRA_COLUMNS)
                self._ensure_missing_columns(conn, "sku_master_lingxing", _LX_EXTRA_COLUMNS)
                self._ensure_missing_columns(conn, "sku_period_metrics", _PERIOD_EXTRA_COLUMNS)
                for stmt in ddl.split(";"):
                    stmt = stmt.strip()
                    if stmt.upper().startswith("CREATE OR REPLACE VIEW"):
                        self._execute(conn, stmt)
                conn.commit()
        else:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS sku_master_sp (
                        marketplace TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        marketplace_id TEXT NOT NULL DEFAULT '',
                        asin TEXT NOT NULL DEFAULT '',
                        parent_asin TEXT NOT NULL DEFAULT '',
                        fnsku TEXT NOT NULL DEFAULT '',
                        title TEXT NOT NULL DEFAULT '',
                        image_url TEXT NOT NULL DEFAULT '',
                        brand TEXT NOT NULL DEFAULT '',
                        category TEXT NOT NULL DEFAULT '',
                        listing_status TEXT NOT NULL DEFAULT '',
                        fulfillment_channel TEXT NOT NULL DEFAULT '',
                        price REAL,
                        original_price REAL,
                        currency TEXT NOT NULL DEFAULT '',
                        fba_available INTEGER NOT NULL DEFAULT 0,
                        fba_inbound INTEGER NOT NULL DEFAULT 0,
                        fba_reserved INTEGER NOT NULL DEFAULT 0,
                        fba_unfulfillable INTEGER NOT NULL DEFAULT 0,
                        fba_fee REAL,
                        referral_fee REAL,
                        rating REAL,
                        review_count INTEGER,
                        bsr_rank INTEGER,
                        open_date TEXT NOT NULL DEFAULT '',
                        sp_synced_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, msku)
                    );
                    CREATE INDEX IF NOT EXISTS idx_sp_asin ON sku_master_sp(asin);

                    CREATE TABLE IF NOT EXISTS sku_master_lingxing (
                        marketplace TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        sid INTEGER,
                        asin TEXT NOT NULL DEFAULT '',
                        local_sku TEXT NOT NULL DEFAULT '',
                        local_name TEXT NOT NULL DEFAULT '',
                        cost_rmb REAL,
                        freight_usd REAL,
                        lx_available INTEGER,
                        lx_local_stock INTEGER,
                        sales_7d INTEGER,
                        prev_sales_7d INTEGER,
                        yoy_sales_7d INTEGER,
                        sales_30d INTEGER,
                        prev_sales_30d INTEGER,
                        yoy_sales_30d INTEGER,
                        revenue_30d REAL,
                        prev_revenue_30d REAL,
                        yoy_revenue_30d REAL,
                        ad_spend_30d REAL,
                        prev_ad_spend_30d REAL,
                        yoy_ad_spend_30d REAL,
                        acos_30d REAL,
                        return_rate_30d REAL,
                        lx_synced_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, msku)
                    );

                    CREATE TABLE IF NOT EXISTS sku_manual_meta (
                        marketplace TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        product_line TEXT NOT NULL DEFAULT '',
                        model_code TEXT NOT NULL DEFAULT '',
                        color TEXT NOT NULL DEFAULT '',
                        size TEXT NOT NULL DEFAULT '',
                        lifecycle TEXT NOT NULL DEFAULT '',
                        owner TEXT NOT NULL DEFAULT '',
                        note TEXT NOT NULL DEFAULT '',
                        updated_by TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, msku)
                    );

                    CREATE TABLE IF NOT EXISTS sku_sync_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source TEXT NOT NULL,
                        marketplace TEXT NOT NULL,
                        status TEXT NOT NULL,
                        rows_count INTEGER NOT NULL DEFAULT 0,
                        detail TEXT NOT NULL DEFAULT '',
                        started_at TEXT NOT NULL,
                        finished_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS sku_user_presets (
                        username TEXT NOT NULL,
                        preset_name TEXT NOT NULL DEFAULT 'core',
                        visible_cols TEXT NOT NULL,
                        layout_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (username, preset_name)
                    );

                    CREATE TABLE IF NOT EXISTS sku_bsr_history (
                        marketplace TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        snapshot_date TEXT NOT NULL,
                        bsr_rank INTEGER,
                        bsr_category TEXT NOT NULL DEFAULT '',
                        sub_bsr_rank INTEGER,
                        sub_bsr_category TEXT NOT NULL DEFAULT '',
                        recorded_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, msku, snapshot_date)
                    );

                    CREATE TABLE IF NOT EXISTS sku_period_metrics (
                        marketplace TEXT NOT NULL,
                        msku TEXT NOT NULL,
                        period TEXT NOT NULL,
                        start_date TEXT NOT NULL DEFAULT '',
                        end_date TEXT NOT NULL DEFAULT '',
                        sales INTEGER,
                        prev_sales INTEGER,
                        yoy_sales INTEGER,
                        orders INTEGER,
                        prev_orders INTEGER,
                        yoy_orders INTEGER,
                        revenue REAL,
                        prev_revenue REAL,
                        yoy_revenue REAL,
                        promo_amount REAL,
                        prev_promo_amount REAL,
                        yoy_promo_amount REAL,
                        net_revenue REAL,
                        prev_net_revenue REAL,
                        yoy_net_revenue REAL,
                        sessions INTEGER,
                        prev_sessions INTEGER,
                        yoy_sessions INTEGER,
                        mobile_sessions INTEGER,
                        prev_mobile_sessions INTEGER,
                        yoy_mobile_sessions INTEGER,
                        pc_sessions INTEGER,
                        prev_pc_sessions INTEGER,
                        yoy_pc_sessions INTEGER,
                        cvr REAL,
                        ad_spend REAL,
                        prev_ad_spend REAL,
                        yoy_ad_spend REAL,
                        tacos REAL,
                        acoas REAL,
                        adv_order_rate REAL,
                        return_rate REAL,
                        prev_return_rate REAL,
                        yoy_return_rate REAL,
                        impressions INTEGER,
                        prev_impressions INTEGER,
                        yoy_impressions INTEGER,
                        clicks INTEGER,
                        prev_clicks INTEGER,
                        yoy_clicks INTEGER,
                        ad_orders INTEGER,
                        prev_ad_orders INTEGER,
                        yoy_ad_orders INTEGER,
                        ad_units INTEGER,
                        prev_ad_units INTEGER,
                        yoy_ad_units INTEGER,
                        ad_sales REAL,
                        prev_ad_sales REAL,
                        yoy_ad_sales REAL,
                        ctr REAL,
                        ad_cvr REAL,
                        cpc REAL,
                        ad_acos REAL,
                        roas REAL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (marketplace, msku, period)
                    );
                    """
                )
                self._ensure_missing_columns(conn, "sku_master_sp", _SP_EXTRA_COLUMNS)
                self._ensure_missing_columns(conn, "sku_master_lingxing", _LX_EXTRA_COLUMNS)
                self._ensure_missing_columns(conn, "sku_period_metrics", _PERIOD_EXTRA_COLUMNS)
                conn.commit()
        self._initialized = True

    def _ts(self, dt: str | None = None) -> str:
        if dt:
            return dt
        return _now_mysql() if self._backend == "mysql" else _now_iso()

    def upsert_sp_rows(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        synced_at: str | None = None,
    ) -> int:
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        ts = self._ts(synced_at)
        ph = self._ph()
        cols = (
            "marketplace", "msku", "marketplace_id", "asin", "parent_asin", "fnsku", "title",
            "image_url", "brand", "category", "listing_status", "fulfillment_channel",
            "price", "original_price", "sale_price", "sale_start_date", "sale_end_date",
            "currency", "fba_available", "fba_inbound",
            "fba_reserved", "fba_unfulfillable", "fba_fee", "referral_fee",
            "rating", "review_count", "bsr_rank", "open_date", "sp_synced_at",
        )
        updates = cols[2:]
        if self._backend == "mysql":
            upd = ", ".join(f"{c}=VALUES({c})" for c in updates)
            sql = f"INSERT INTO sku_master_sp ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))}) ON DUPLICATE KEY UPDATE {upd}"
        else:
            upd = ", ".join(f"{c}=excluded.{c}" for c in updates)
            sql = f"INSERT INTO sku_master_sp ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))}) ON CONFLICT(marketplace, msku) DO UPDATE SET {upd}"

        count = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    params = (
                        mkt,
                        msku,
                        str(row.get("marketplace_id") or ""),
                        str(row.get("asin") or "").upper(),
                        str(row.get("parent_asin") or "").upper(),
                        str(row.get("fnsku") or ""),
                        str(row.get("title") or "")[:500],
                        str(row.get("image_url") or "")[:500],
                        str(row.get("brand") or "")[:120],
                        str(row.get("category") or "")[:120],
                        str(row.get("listing_status") or ""),
                        str(row.get("fulfillment_channel") or ""),
                        _opt_float(row.get("price")),
                        _opt_float(row.get("original_price")),
                        _opt_float(row.get("sale_price")),
                        str(row.get("sale_start_date") or ""),
                        str(row.get("sale_end_date") or ""),
                        str(row.get("currency") or ""),
                        int(row.get("fba_available") or 0),
                        int(row.get("fba_inbound") or 0),
                        int(row.get("fba_reserved") or 0),
                        int(row.get("fba_unfulfillable") or 0),
                        _opt_float(row.get("fba_fee")),
                        _opt_float(row.get("referral_fee")),
                        _opt_float(row.get("rating")),
                        _opt_int(row.get("review_count")),
                        _opt_int(row.get("bsr_rank")),
                        str(row.get("open_date") or ""),
                        ts,
                    )
                    self._execute(conn, sql, params)
                    count += 1
                conn.commit()
        return count

    def update_sp_catalog_attributes(
        self,
        marketplace: str,
        attrs_by_asin: dict[str, dict[str, str]],
    ) -> int:
        """Persist official SP-API Catalog Items variation attributes keyed by ASIN."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not attrs_by_asin:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"parent_asin = COALESCE(NULLIF({ph}, ''), parent_asin), "
            f"sp_color = COALESCE(NULLIF({ph}, ''), sp_color), "
            f"sp_size = COALESCE(NULLIF({ph}, ''), sp_size), "
            f"sp_style = {ph}, "
            f"bullet_points = COALESCE(NULLIF({ph}, ''), bullet_points) "
            f"WHERE marketplace = {ph} AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, info in attrs_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    if not clean_asin or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            str(info.get("parent_asin") or "").strip().upper(),
                            str(info.get("sp_color") or "").strip(),
                            str(info.get("sp_size") or "").strip(),
                            str(info.get("sp_style") or "").strip(),
                            str(info.get("bullet_points") or "").strip(),
                            mkt,
                            clean_asin,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_sp_sales_traffic(
        self,
        marketplace: str,
        rows_by_asin: dict[str, dict[str, Any]],
    ) -> int:
        """Persist official SP-API Sales & Traffic 30D metrics keyed by child ASIN."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not rows_by_asin:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"sp_sessions_30d = {ph}, "
            f"sp_mobile_sessions_30d = {ph}, "
            f"sp_pc_sessions_30d = {ph}, "
            f"sp_orders_30d = {ph}, "
            f"sp_units_30d = {ph}, "
            f"sp_revenue_30d = {ph}, "
            f"sp_cvr_30d = {ph} "
            f"WHERE marketplace = {ph} AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, info in rows_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    if not clean_asin or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            _opt_int(info.get("sp_sessions_30d")),
                            _opt_int(info.get("sp_mobile_sessions_30d")),
                            _opt_int(info.get("sp_pc_sessions_30d")),
                            _opt_int(info.get("sp_orders_30d")),
                            _opt_int(info.get("sp_units_30d")),
                            _opt_float(info.get("sp_revenue_30d")),
                            _opt_float(info.get("sp_cvr_30d")),
                            mkt,
                            clean_asin,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_sp_parent_skus(
        self,
        marketplace: str,
        sku_by_asin: dict[str, str],
    ) -> int:
        """Persist official parent Seller SKU keyed by parent_asin (or standalone asin)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not sku_by_asin:
            return 0
        ph = self._ph()
        sql_parent = (
            f"UPDATE sku_master_sp SET parent_sku = {ph} "
            f"WHERE marketplace = {ph} AND parent_asin = {ph}"
        )
        sql_standalone = (
            f"UPDATE sku_master_sp SET parent_sku = {ph} "
            f"WHERE marketplace = {ph} AND parent_asin = '' AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, sku in sku_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    clean_sku = str(sku or "").strip()
                    if not clean_asin or not clean_sku:
                        continue
                    c1 = self._execute(conn, sql_parent, (clean_sku, mkt, clean_asin))
                    c2 = self._execute(conn, sql_standalone, (clean_sku, mkt, clean_asin))
                    updated += (c1.rowcount or 0) + (c2.rowcount or 0)
                conn.commit()
        return updated

    def update_sp_pricing(
        self,
        marketplace: str,
        pricing_by_msku: dict[str, dict[str, Any]],
    ) -> int:
        """Persist official SP-API Listings Items pricing (list_price, price, sale_price + validity)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not pricing_by_msku:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"original_price = COALESCE({ph}, original_price), "
            f"price = COALESCE({ph}, price), "
            f"sale_price = {ph}, "
            f"sale_start_date = {ph}, "
            f"sale_end_date = {ph} "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for msku, info in pricing_by_msku.items():
                    clean_msku = str(msku or "").strip()
                    if not clean_msku or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            _opt_float(info.get("original_price")),
                            _opt_float(info.get("price")),
                            _opt_float(info.get("sale_price")),
                            str(info.get("sale_start_date") or "").strip(),
                            str(info.get("sale_end_date") or "").strip(),
                            mkt,
                            clean_msku,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def upsert_lingxing_rows(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        synced_at: str | None = None,
    ) -> int:
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        ts = self._ts(synced_at)
        ph = self._ph()
        cols = (
            "marketplace", "msku", "sid", "asin", "local_sku", "local_name",
            "cost_rmb", "freight_usd", "lx_available", "lx_local_stock",
            "sales_7d", "sales_30d", "revenue_30d", "ad_spend_30d", "acos_30d", "return_rate_30d",
            "lx_synced_at",
        )
        updates = cols[2:]
        if self._backend == "mysql":
            upd = ", ".join(f"{c}=VALUES({c})" for c in updates)
            sql = f"INSERT INTO sku_master_lingxing ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))}) ON DUPLICATE KEY UPDATE {upd}"
        else:
            upd = ", ".join(f"{c}=excluded.{c}" for c in updates)
            sql = f"INSERT INTO sku_master_lingxing ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))}) ON CONFLICT(marketplace, msku) DO UPDATE SET {upd}"

        count = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    params = (
                        mkt,
                        msku,
                        _opt_int(row.get("sid")),
                        str(row.get("asin") or "").upper(),
                        str(row.get("local_sku") or ""),
                        str(row.get("local_name") or "")[:250],
                        _opt_float(row.get("cost_rmb")),
                        _opt_float(row.get("freight_usd")),
                        _opt_int(row.get("lx_available")),
                        _opt_int(row.get("lx_local_stock")),
                        _opt_int(row.get("sales_7d")),
                        _opt_int(row.get("sales_30d")),
                        _opt_float(row.get("revenue_30d")),
                        _opt_float(row.get("ad_spend_30d")),
                        _opt_float(row.get("acos_30d")),
                        _opt_float(row.get("return_rate_30d")),
                        ts,
                    )
                    self._execute(conn, sql, params)
                    count += 1
                conn.commit()
        return count

    def update_sp_catalog_attributes(
        self,
        marketplace: str,
        attrs_by_asin: dict[str, dict[str, str]],
    ) -> int:
        """Persist official SP-API Catalog Items variation attributes keyed by ASIN."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not attrs_by_asin:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"parent_asin = COALESCE(NULLIF({ph}, ''), parent_asin), "
            f"sp_color = COALESCE(NULLIF({ph}, ''), sp_color), "
            f"sp_size = COALESCE(NULLIF({ph}, ''), sp_size), "
            f"sp_style = {ph}, "
            f"bullet_points = COALESCE(NULLIF({ph}, ''), bullet_points) "
            f"WHERE marketplace = {ph} AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, info in attrs_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    if not clean_asin or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            str(info.get("parent_asin") or "").strip().upper(),
                            str(info.get("sp_color") or "").strip(),
                            str(info.get("sp_size") or "").strip(),
                            str(info.get("sp_style") or "").strip(),
                            str(info.get("bullet_points") or "").strip(),
                            mkt,
                            clean_asin,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_sp_sales_traffic(
        self,
        marketplace: str,
        rows_by_asin: dict[str, dict[str, Any]],
    ) -> int:
        """Persist official SP-API Sales & Traffic 30D metrics keyed by child ASIN."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not rows_by_asin:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"sp_sessions_30d = {ph}, "
            f"sp_mobile_sessions_30d = {ph}, "
            f"sp_pc_sessions_30d = {ph}, "
            f"sp_orders_30d = {ph}, "
            f"sp_units_30d = {ph}, "
            f"sp_revenue_30d = {ph}, "
            f"sp_cvr_30d = {ph} "
            f"WHERE marketplace = {ph} AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, info in rows_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    if not clean_asin or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            _opt_int(info.get("sp_sessions_30d")),
                            _opt_int(info.get("sp_mobile_sessions_30d")),
                            _opt_int(info.get("sp_pc_sessions_30d")),
                            _opt_int(info.get("sp_orders_30d")),
                            _opt_int(info.get("sp_units_30d")),
                            _opt_float(info.get("sp_revenue_30d")),
                            _opt_float(info.get("sp_cvr_30d")),
                            mkt,
                            clean_asin,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_sp_parent_skus(
        self,
        marketplace: str,
        sku_by_asin: dict[str, str],
    ) -> int:
        """Persist official parent Seller SKU keyed by parent_asin (or standalone asin)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not sku_by_asin:
            return 0
        ph = self._ph()
        sql_parent = (
            f"UPDATE sku_master_sp SET parent_sku = {ph} "
            f"WHERE marketplace = {ph} AND parent_asin = {ph}"
        )
        sql_standalone = (
            f"UPDATE sku_master_sp SET parent_sku = {ph} "
            f"WHERE marketplace = {ph} AND parent_asin = '' AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, sku in sku_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    clean_sku = str(sku or "").strip()
                    if not clean_asin or not clean_sku:
                        continue
                    c1 = self._execute(conn, sql_parent, (clean_sku, mkt, clean_asin))
                    c2 = self._execute(conn, sql_standalone, (clean_sku, mkt, clean_asin))
                    updated += (c1.rowcount or 0) + (c2.rowcount or 0)
                conn.commit()
        return updated

    def update_sp_pricing(
        self,
        marketplace: str,
        pricing_by_msku: dict[str, dict[str, Any]],
    ) -> int:
        """Persist official SP-API Listings Items pricing (list_price, price, sale_price + validity)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not pricing_by_msku:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"original_price = COALESCE({ph}, original_price), "
            f"price = COALESCE({ph}, price), "
            f"sale_price = {ph}, "
            f"sale_start_date = {ph}, "
            f"sale_end_date = {ph} "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for msku, info in pricing_by_msku.items():
                    clean_msku = str(msku or "").strip()
                    if not clean_msku or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            _opt_float(info.get("original_price")),
                            _opt_float(info.get("price")),
                            _opt_float(info.get("sale_price")),
                            str(info.get("sale_start_date") or "").strip(),
                            str(info.get("sale_end_date") or "").strip(),
                            mkt,
                            clean_msku,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_manual_meta(
        self,
        marketplace: str,
        msku: str,
        data: dict[str, Any],
        updated_by: str,
    ) -> dict[str, Any]:
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError("站点仅支持 US / UK / DE")
        clean_msku = msku.strip()
        if not clean_msku:
            raise ValueError("MSKU 不能为空")
        lifecycle = str(data.get("lifecycle") or "").strip()
        if lifecycle not in ALLOWED_LIFECYCLES:
            raise ValueError("生命周期值不合法")

        ts = self._ts()
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                existing = self._fetchall(
                    conn,
                    f"SELECT * FROM sku_manual_meta WHERE marketplace = {ph} AND msku = {ph}",
                    (mkt, clean_msku),
                )
                prev = existing[0] if existing else {}
                merged = {
                    field: str(data[field]).strip() if field in data and data[field] is not None else str(prev.get(field) or "")
                    for field in MANUAL_FIELDS
                }
                if self._backend == "mysql":
                    sql = (
                        "INSERT INTO sku_manual_meta "
                        "(marketplace, msku, product_line, model_code, color, size, lifecycle, owner, note, updated_by, updated_at) "
                        f"VALUES ({','.join([ph]*11)}) "
                        "ON DUPLICATE KEY UPDATE "
                        "product_line=VALUES(product_line), model_code=VALUES(model_code), "
                        "color=VALUES(color), size=VALUES(size), lifecycle=VALUES(lifecycle), "
                        "owner=VALUES(owner), note=VALUES(note), updated_by=VALUES(updated_by), updated_at=VALUES(updated_at)"
                    )
                else:
                    sql = (
                        "INSERT INTO sku_manual_meta "
                        "(marketplace, msku, product_line, model_code, color, size, lifecycle, owner, note, updated_by, updated_at) "
                        f"VALUES ({','.join([ph]*11)}) "
                        "ON CONFLICT(marketplace, msku) DO UPDATE SET "
                        "product_line=excluded.product_line, model_code=excluded.model_code, "
                        "color=excluded.color, size=excluded.size, lifecycle=excluded.lifecycle, "
                        "owner=excluded.owner, note=excluded.note, updated_by=excluded.updated_by, updated_at=excluded.updated_at"
                    )
                self._execute(
                    conn,
                    sql,
                    (
                        mkt,
                        clean_msku,
                        merged["product_line"],
                        merged["model_code"],
                        merged["color"],
                        merged["size"],
                        merged["lifecycle"],
                        merged["owner"],
                        merged["note"],
                        updated_by,
                        ts,
                    ),
                )
                conn.commit()
        return {"marketplace": mkt, "msku": clean_msku, **merged, "updated_by": updated_by, "updated_at": ts}

    def get_user_preset(self, username: str, preset_name: str = "core") -> dict[str, Any] | None:
        clean_user = (username or "").strip()
        clean_name = (preset_name or "core").strip() or "core"
        if not clean_user:
            return None
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                rows = self._fetchall(
                    conn,
                    f"SELECT visible_cols, layout_json, updated_at FROM sku_user_presets WHERE username = {ph} AND preset_name = {ph}",
                    (clean_user, clean_name),
                )
        if not rows:
            return None
        row = rows[0]
        try:
            visible_cols = json.loads(row.get("visible_cols") or "[]")
        except (TypeError, ValueError):
            visible_cols = []
        try:
            layout = json.loads(row.get("layout_json") or "{}")
        except (TypeError, ValueError):
            layout = {}
        return {
            "visible_cols": visible_cols if isinstance(visible_cols, list) else [],
            "layout": layout if isinstance(layout, dict) else {},
            "updated_at": str(row.get("updated_at") or ""),
        }

    def save_user_preset(
        self,
        username: str,
        visible_cols: list[str],
        layout: dict[str, Any],
        preset_name: str = "core",
    ) -> dict[str, Any]:
        clean_user = (username or "").strip()
        clean_name = (preset_name or "core").strip() or "core"
        if not clean_user:
            raise ValueError("用户名不能为空")
        clean_cols = [str(c).strip() for c in (visible_cols or []) if str(c).strip()]
        if not clean_cols:
            raise ValueError("至少选择一列后再保存个人精选")
        clean_layout = layout if isinstance(layout, dict) else {}
        cols_json = json.dumps(clean_cols, ensure_ascii=False)
        layout_json = json.dumps(clean_layout, ensure_ascii=False)
        ts = self._ts()
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                if self._backend == "mysql":
                    sql = (
                        "INSERT INTO sku_user_presets (username, preset_name, visible_cols, layout_json, updated_at) "
                        f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}) "
                        "ON DUPLICATE KEY UPDATE "
                        "visible_cols=VALUES(visible_cols), layout_json=VALUES(layout_json), updated_at=VALUES(updated_at)"
                    )
                else:
                    sql = (
                        "INSERT INTO sku_user_presets (username, preset_name, visible_cols, layout_json, updated_at) "
                        f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}) "
                        "ON CONFLICT(username, preset_name) DO UPDATE SET "
                        "visible_cols=excluded.visible_cols, layout_json=excluded.layout_json, updated_at=excluded.updated_at"
                    )
                self._execute(conn, sql, (clean_user, clean_name, cols_json, layout_json, ts))
                conn.commit()
        return {
            "visible_cols": clean_cols,
            "layout": clean_layout,
            "updated_at": ts,
        }

    def backfill_sp_metadata(self, marketplace: str, rows: list[dict[str, Any]]) -> int:
        """Fill only blank/NULL display fields on existing sku_master_sp rows."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not rows:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"parent_asin = COALESCE(NULLIF(parent_asin, ''), {ph}), "
            f"image_url = COALESCE(NULLIF(image_url, ''), {ph}), "
            f"brand = COALESCE(NULLIF(brand, ''), {ph}), "
            f"category = COALESCE(NULLIF(category, ''), {ph}), "
            f"open_date = COALESCE(NULLIF(open_date, ''), {ph}), "
            f"fba_fee = COALESCE(fba_fee, {ph}), "
            f"referral_fee = COALESCE(referral_fee, {ph}), "
            f"rating = COALESCE(rating, {ph}), "
            f"review_count = COALESCE(review_count, {ph}), "
            f"bsr_rank = COALESCE({ph}, bsr_rank), "
            f"bsr_category = COALESCE(NULLIF({ph}, ''), bsr_category), "
            f"sub_bsr_rank = COALESCE({ph}, sub_bsr_rank), "
            f"sub_bsr_category = COALESCE(NULLIF({ph}, ''), sub_bsr_category), "
            f"original_price = COALESCE({ph}, original_price), "
            f"sale_price = COALESCE({ph}, sale_price), "
            f"sale_start_date = COALESCE(NULLIF({ph}, ''), sale_start_date), "
            f"sale_end_date = COALESCE(NULLIF({ph}, ''), sale_end_date) "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    params = (
                        str(row.get("parent_asin") or "").strip().upper(),
                        str(row.get("image_url") or "").strip(),
                        str(row.get("brand") or "").strip(),
                        str(row.get("category") or "").strip(),
                        str(row.get("open_date") or "").strip(),
                        _opt_float(row.get("fba_fee")),
                        _opt_float(row.get("referral_fee")),
                        _opt_float(row.get("rating")),
                        _opt_int(row.get("review_count")),
                        _opt_int(row.get("bsr_rank")),
                        str(row.get("bsr_category") or "").strip(),
                        _opt_int(row.get("sub_bsr_rank")),
                        str(row.get("sub_bsr_category") or "").strip(),
                        _opt_float(row.get("original_price")),
                        _opt_float(row.get("sale_price")),
                        str(row.get("sale_start_date") or "").strip(),
                        str(row.get("sale_end_date") or "").strip(),
                        mkt,
                        msku,
                    )
                    cur = self._execute(conn, sql, params)
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        self.record_bsr_snapshots(mkt, rows)
        return updated

    def record_bsr_snapshots(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        snapshot_date: str | None = None,
    ) -> int:
        """Record daily BSR main/sub rank snapshot for day-over-day comparison."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        snap_date = (snapshot_date or date.today().isoformat()).strip()[:10]
        ts = self._ts()
        ph = self._ph()
        if self._backend == "mysql":
            sql = (
                "INSERT INTO sku_bsr_history "
                "(marketplace, msku, snapshot_date, bsr_rank, bsr_category, sub_bsr_rank, sub_bsr_category, recorded_at) "
                f"VALUES ({','.join([ph]*8)}) "
                "ON DUPLICATE KEY UPDATE "
                "bsr_rank=VALUES(bsr_rank), bsr_category=VALUES(bsr_category), "
                "sub_bsr_rank=VALUES(sub_bsr_rank), sub_bsr_category=VALUES(sub_bsr_category), recorded_at=VALUES(recorded_at)"
            )
        else:
            sql = (
                "INSERT INTO sku_bsr_history "
                "(marketplace, msku, snapshot_date, bsr_rank, bsr_category, sub_bsr_rank, sub_bsr_category, recorded_at) "
                f"VALUES ({','.join([ph]*8)}) "
                "ON CONFLICT(marketplace, msku, snapshot_date) DO UPDATE SET "
                "bsr_rank=excluded.bsr_rank, bsr_category=excluded.bsr_category, "
                "sub_bsr_rank=excluded.sub_bsr_rank, sub_bsr_category=excluded.sub_bsr_category, recorded_at=excluded.recorded_at"
            )
        count = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    bsr = _opt_int(row.get("bsr_rank"))
                    sub_bsr = _opt_int(row.get("sub_bsr_rank"))
                    if not msku or (bsr is None and sub_bsr is None):
                        continue
                    self._execute(
                        conn,
                        sql,
                        (
                            mkt,
                            msku,
                            snap_date,
                            bsr,
                            str(row.get("bsr_category") or "").strip(),
                            sub_bsr,
                            str(row.get("sub_bsr_category") or "").strip(),
                            ts,
                        ),
                    )
                    count += 1
                conn.commit()
        return count

    def update_sp_catalog_attributes(
        self,
        marketplace: str,
        attrs_by_asin: dict[str, dict[str, str]],
    ) -> int:
        """Persist official SP-API Catalog Items variation attributes keyed by ASIN."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not attrs_by_asin:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"parent_asin = COALESCE(NULLIF({ph}, ''), parent_asin), "
            f"sp_color = COALESCE(NULLIF({ph}, ''), sp_color), "
            f"sp_size = COALESCE(NULLIF({ph}, ''), sp_size), "
            f"sp_style = {ph}, "
            f"bullet_points = COALESCE(NULLIF({ph}, ''), bullet_points) "
            f"WHERE marketplace = {ph} AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, info in attrs_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    if not clean_asin or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            str(info.get("parent_asin") or "").strip().upper(),
                            str(info.get("sp_color") or "").strip(),
                            str(info.get("sp_size") or "").strip(),
                            str(info.get("sp_style") or "").strip(),
                            str(info.get("bullet_points") or "").strip(),
                            mkt,
                            clean_asin,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_sp_sales_traffic(
        self,
        marketplace: str,
        rows_by_asin: dict[str, dict[str, Any]],
    ) -> int:
        """Persist official SP-API Sales & Traffic 30D metrics keyed by child ASIN."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not rows_by_asin:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"sp_sessions_30d = {ph}, "
            f"sp_mobile_sessions_30d = {ph}, "
            f"sp_pc_sessions_30d = {ph}, "
            f"sp_orders_30d = {ph}, "
            f"sp_units_30d = {ph}, "
            f"sp_revenue_30d = {ph}, "
            f"sp_cvr_30d = {ph} "
            f"WHERE marketplace = {ph} AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, info in rows_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    if not clean_asin or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            _opt_int(info.get("sp_sessions_30d")),
                            _opt_int(info.get("sp_mobile_sessions_30d")),
                            _opt_int(info.get("sp_pc_sessions_30d")),
                            _opt_int(info.get("sp_orders_30d")),
                            _opt_int(info.get("sp_units_30d")),
                            _opt_float(info.get("sp_revenue_30d")),
                            _opt_float(info.get("sp_cvr_30d")),
                            mkt,
                            clean_asin,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_sp_parent_skus(
        self,
        marketplace: str,
        sku_by_asin: dict[str, str],
    ) -> int:
        """Persist official parent Seller SKU keyed by parent_asin (or standalone asin)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not sku_by_asin:
            return 0
        ph = self._ph()
        sql_parent = (
            f"UPDATE sku_master_sp SET parent_sku = {ph} "
            f"WHERE marketplace = {ph} AND parent_asin = {ph}"
        )
        sql_standalone = (
            f"UPDATE sku_master_sp SET parent_sku = {ph} "
            f"WHERE marketplace = {ph} AND parent_asin = '' AND asin = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for asin, sku in sku_by_asin.items():
                    clean_asin = str(asin or "").strip().upper()
                    clean_sku = str(sku or "").strip()
                    if not clean_asin or not clean_sku:
                        continue
                    c1 = self._execute(conn, sql_parent, (clean_sku, mkt, clean_asin))
                    c2 = self._execute(conn, sql_standalone, (clean_sku, mkt, clean_asin))
                    updated += (c1.rowcount or 0) + (c2.rowcount or 0)
                conn.commit()
        return updated

    def update_sp_pricing(
        self,
        marketplace: str,
        pricing_by_msku: dict[str, dict[str, Any]],
    ) -> int:
        """Persist official SP-API Listings Items pricing (list_price, price, sale_price + validity)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not pricing_by_msku:
            return 0
        ph = self._ph()
        sql = (
            "UPDATE sku_master_sp SET "
            f"original_price = COALESCE({ph}, original_price), "
            f"price = COALESCE({ph}, price), "
            f"sale_price = {ph}, "
            f"sale_start_date = {ph}, "
            f"sale_end_date = {ph} "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for msku, info in pricing_by_msku.items():
                    clean_msku = str(msku or "").strip()
                    if not clean_msku or not isinstance(info, dict):
                        continue
                    cur = self._execute(
                        conn,
                        sql,
                        (
                            _opt_float(info.get("original_price")),
                            _opt_float(info.get("price")),
                            _opt_float(info.get("sale_price")),
                            str(info.get("sale_start_date") or "").strip(),
                            str(info.get("sale_end_date") or "").strip(),
                            mkt,
                            clean_msku,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                conn.commit()
        return updated

    def update_lingxing_comparisons(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
    ) -> int:
        """Persist MoM/YoY comparison baselines (and backfill rating/review_count)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not rows:
            return 0
        ph = self._ph()
        lx_sql = (
            "UPDATE sku_master_lingxing SET "
            f"sales_7d = COALESCE({ph}, sales_7d), "
            f"prev_sales_7d = COALESCE({ph}, prev_sales_7d), "
            f"yoy_sales_7d = COALESCE({ph}, yoy_sales_7d), "
            f"sales_30d = COALESCE({ph}, sales_30d), "
            f"prev_sales_30d = COALESCE({ph}, prev_sales_30d), "
            f"yoy_sales_30d = COALESCE({ph}, yoy_sales_30d), "
            f"revenue_30d = COALESCE({ph}, revenue_30d), "
            f"prev_revenue_30d = COALESCE({ph}, prev_revenue_30d), "
            f"yoy_revenue_30d = COALESCE({ph}, yoy_revenue_30d), "
            f"ad_spend_30d = COALESCE({ph}, ad_spend_30d), "
            f"prev_ad_spend_30d = COALESCE({ph}, prev_ad_spend_30d), "
            f"yoy_ad_spend_30d = COALESCE({ph}, yoy_ad_spend_30d), "
            f"orders_30d = COALESCE({ph}, orders_30d), "
            f"promo_amount_30d = COALESCE({ph}, promo_amount_30d), "
            f"net_revenue_30d = COALESCE({ph}, net_revenue_30d), "
            f"acoas_30d = COALESCE({ph}, acoas_30d), "
            f"adv_order_rate_30d = COALESCE({ph}, adv_order_rate_30d), "
            f"return_rate_30d = COALESCE({ph}, return_rate_30d), "
            f"impressions_30d = COALESCE({ph}, impressions_30d), "
            f"clicks_30d = COALESCE({ph}, clicks_30d), "
            f"ad_orders_30d = COALESCE({ph}, ad_orders_30d), "
            f"ad_units_30d = COALESCE({ph}, ad_units_30d), "
            f"ad_sales_30d = COALESCE({ph}, ad_sales_30d), "
            f"ctr_30d = COALESCE({ph}, ctr_30d), "
            f"ad_cvr_30d = COALESCE({ph}, ad_cvr_30d), "
            f"cpc_30d = COALESCE({ph}, cpc_30d), "
            f"ad_acos_30d = COALESCE({ph}, ad_acos_30d), "
            f"roas_30d = COALESCE({ph}, roas_30d) "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        sp_sql = (
            "UPDATE sku_master_sp SET "
            f"rating = COALESCE({ph}, rating), "
            f"review_count = COALESCE({ph}, review_count) "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        updated = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    cur = self._execute(
                        conn,
                        lx_sql,
                        (
                            _opt_int(row.get("sales_7d")),
                            _opt_int(row.get("prev_sales_7d")),
                            _opt_int(row.get("yoy_sales_7d")),
                            _opt_int(row.get("sales_30d")),
                            _opt_int(row.get("prev_sales_30d")),
                            _opt_int(row.get("yoy_sales_30d")),
                            _opt_float(row.get("revenue_30d")),
                            _opt_float(row.get("prev_revenue_30d")),
                            _opt_float(row.get("yoy_revenue_30d")),
                            _opt_float(row.get("ad_spend_30d")),
                            _opt_float(row.get("prev_ad_spend_30d")),
                            _opt_float(row.get("yoy_ad_spend_30d")),
                            _opt_int(row.get("orders_30d")),
                            _opt_float(row.get("promo_amount_30d")),
                            _opt_float(row.get("net_revenue_30d")),
                            _opt_float(row.get("acoas_30d")),
                            _opt_float(row.get("adv_order_rate_30d")),
                            _opt_float(row.get("return_rate_30d")),
                            _opt_int(row.get("impressions_30d")),
                            _opt_int(row.get("clicks_30d")),
                            _opt_int(row.get("ad_orders_30d")),
                            _opt_int(row.get("ad_units_30d")),
                            _opt_float(row.get("ad_sales_30d")),
                            _opt_float(row.get("ctr_30d")),
                            _opt_float(row.get("ad_cvr_30d")),
                            _opt_float(row.get("cpc_30d")),
                            _opt_float(row.get("ad_acos_30d")),
                            _opt_float(row.get("roas_30d")),
                            mkt,
                            msku,
                        ),
                    )
                    if cur.rowcount:
                        updated += cur.rowcount
                    if row.get("rating") is not None or row.get("review_count") is not None:
                        self._execute(
                            conn,
                            sp_sql,
                            (
                                _opt_float(row.get("rating")),
                                _opt_int(row.get("review_count")),
                                mkt,
                                msku,
                            ),
                        )
                conn.commit()
        return updated

    def upsert_period_metrics(
        self,
        marketplace: str,
        period: str,
        rows: list[dict[str, Any]],
        *,
        start_date: str = "",
        end_date: str = "",
    ) -> int:
        """Persist pre-aggregated period metrics keyed by (marketplace, msku, period)."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        per = period.lower().strip()
        if per not in ALLOWED_PERIODS:
            raise ValueError(f"Unsupported period: {period}")
        if not rows:
            return 0
        ts = self._ts()
        ph = self._ph()
        cols = (
            "marketplace", "msku", "period", "start_date", "end_date",
            "sales", "prev_sales", "yoy_sales", "orders", "prev_orders", "yoy_orders",
            "revenue", "prev_revenue", "yoy_revenue",
            "promo_amount", "prev_promo_amount", "yoy_promo_amount",
            "net_revenue", "prev_net_revenue", "yoy_net_revenue",
            "sessions", "prev_sessions", "yoy_sessions",
            "mobile_sessions", "prev_mobile_sessions", "yoy_mobile_sessions",
            "pc_sessions", "prev_pc_sessions", "yoy_pc_sessions", "cvr",
            "ad_spend", "prev_ad_spend", "yoy_ad_spend",
            "tacos", "acoas", "adv_order_rate",
            "return_rate", "prev_return_rate", "yoy_return_rate",
            "impressions", "prev_impressions", "yoy_impressions",
            "clicks", "prev_clicks", "yoy_clicks",
            "ad_orders", "prev_ad_orders", "yoy_ad_orders",
            "ad_units", "prev_ad_units", "yoy_ad_units",
            "ad_sales", "prev_ad_sales", "yoy_ad_sales",
            "ctr", "ad_cvr", "cpc", "ad_acos", "roas", "updated_at",
        )
        metric_cols = cols[5:-1]
        if self._backend == "mysql":
            upd = (
                "start_date=COALESCE(NULLIF(VALUES(start_date),''), start_date), "
                "end_date=COALESCE(NULLIF(VALUES(end_date),''), end_date), "
                + ", ".join(f"{c}=COALESCE(VALUES({c}), {c})" for c in metric_cols)
                + ", updated_at=VALUES(updated_at)"
            )
            sql = f"INSERT INTO sku_period_metrics ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))}) ON DUPLICATE KEY UPDATE {upd}"
        else:
            upd = (
                "start_date=COALESCE(NULLIF(excluded.start_date,''), sku_period_metrics.start_date), "
                "end_date=COALESCE(NULLIF(excluded.end_date,''), sku_period_metrics.end_date), "
                + ", ".join(f"{c}=COALESCE(excluded.{c}, sku_period_metrics.{c})" for c in metric_cols)
                + ", updated_at=excluded.updated_at"
            )
            sql = f"INSERT INTO sku_period_metrics ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))}) ON CONFLICT(marketplace, msku, period) DO UPDATE SET {upd}"

        count = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    params = (
                        mkt, msku, per, str(start_date or row.get("start_date") or ""), str(end_date or row.get("end_date") or ""),
                        _opt_int(row.get("sales")), _opt_int(row.get("prev_sales")), _opt_int(row.get("yoy_sales")),
                        _opt_int(row.get("orders")), _opt_int(row.get("prev_orders")), _opt_int(row.get("yoy_orders")),
                        _opt_float(row.get("revenue")), _opt_float(row.get("prev_revenue")), _opt_float(row.get("yoy_revenue")),
                        _opt_float(row.get("promo_amount")), _opt_float(row.get("prev_promo_amount")), _opt_float(row.get("yoy_promo_amount")),
                        _opt_float(row.get("net_revenue")), _opt_float(row.get("prev_net_revenue")), _opt_float(row.get("yoy_net_revenue")),
                        _opt_int(row.get("sessions")), _opt_int(row.get("prev_sessions")), _opt_int(row.get("yoy_sessions")),
                        _opt_int(row.get("mobile_sessions")), _opt_int(row.get("prev_mobile_sessions")), _opt_int(row.get("yoy_mobile_sessions")),
                        _opt_int(row.get("pc_sessions")), _opt_int(row.get("prev_pc_sessions")), _opt_int(row.get("yoy_pc_sessions")),
                        _opt_float(row.get("cvr")),
                        _opt_float(row.get("ad_spend")), _opt_float(row.get("prev_ad_spend")), _opt_float(row.get("yoy_ad_spend")),
                        _opt_float(row.get("tacos")), _opt_float(row.get("acoas")), _opt_float(row.get("adv_order_rate")),
                        _opt_float(row.get("return_rate")), _opt_float(row.get("prev_return_rate")), _opt_float(row.get("yoy_return_rate")),
                        _opt_int(row.get("impressions")), _opt_int(row.get("prev_impressions")), _opt_int(row.get("yoy_impressions")),
                        _opt_int(row.get("clicks")), _opt_int(row.get("prev_clicks")), _opt_int(row.get("yoy_clicks")),
                        _opt_int(row.get("ad_orders")), _opt_int(row.get("prev_ad_orders")), _opt_int(row.get("yoy_ad_orders")),
                        _opt_int(row.get("ad_units")), _opt_int(row.get("prev_ad_units")), _opt_int(row.get("yoy_ad_units")),
                        _opt_float(row.get("ad_sales")), _opt_float(row.get("prev_ad_sales")), _opt_float(row.get("yoy_ad_sales")),
                        _opt_float(row.get("ctr")), _opt_float(row.get("ad_cvr")), _opt_float(row.get("cpc")),
                        _opt_float(row.get("ad_acos")), _opt_float(row.get("roas")), ts,
                    )
                    self._execute(conn, sql, params)
                    count += 1
                conn.commit()
        return count

    def update_period_sp_traffic(
        self,
        marketplace: str,
        period: str,
        rows_by_asin: dict[str, dict[str, Any]],
        *,
        start_date: str = "",
        end_date: str = "",
    ) -> int:
        """Map SP-API child-ASIN Sales & Traffic rows to MSKUs and persist for a preset period."""
        mkt = marketplace.upper()
        if not rows_by_asin:
            return 0
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                sp_rows = self._fetchall(
                    conn,
                    f"SELECT asin, msku FROM sku_master_sp WHERE marketplace = {ph} AND asin != ''",
                    (mkt,),
                )
        mskus_by_asin: dict[str, list[str]] = {}
        for sr in sp_rows:
            a = str(sr.get("asin") or "").strip().upper()
            m = str(sr.get("msku") or "").strip()
            if a and m:
                mskus_by_asin.setdefault(a, []).append(m)

        mapped: list[dict[str, Any]] = []
        for asin, info in rows_by_asin.items():
            clean_asin = str(asin or "").strip().upper()
            for msku in mskus_by_asin.get(clean_asin, []):
                mapped.append({
                    "msku": msku,
                    "sessions": info.get("sp_sessions_30d"),
                    "mobile_sessions": info.get("sp_mobile_sessions_30d"),
                    "pc_sessions": info.get("sp_pc_sessions_30d"),
                    "orders": info.get("sp_orders_30d"),
                    "cvr": info.get("sp_cvr_30d"),
                })
        return self.upsert_period_metrics(mkt, period, mapped, start_date=start_date, end_date=end_date)

    def update_period_asin_session_baselines(
        self,
        marketplace: str,
        period: str,
        rows_by_asin: dict[str, dict[str, Any]],
        *,
        start_date: str = "",
        end_date: str = "",
    ) -> int:
        """Map ASIN-level session MoM/YoY baselines to MSKUs and merge into sku_period_metrics."""
        mkt = marketplace.upper()
        if not rows_by_asin:
            return 0
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                sp_rows = self._fetchall(
                    conn,
                    f"SELECT asin, msku FROM sku_master_sp WHERE marketplace = {ph} AND asin != ''",
                    (mkt,),
                )
        mskus_by_asin: dict[str, list[str]] = {}
        for sr in sp_rows:
            a = str(sr.get("asin") or "").strip().upper()
            m = str(sr.get("msku") or "").strip()
            if a and m:
                mskus_by_asin.setdefault(a, []).append(m)

        mapped: list[dict[str, Any]] = []
        for asin, info in rows_by_asin.items():
            clean_asin = str(asin or "").strip().upper()
            for msku in mskus_by_asin.get(clean_asin, []):
                mapped.append({
                    "msku": msku,
                    "prev_sessions": info.get("prev_sessions"),
                    "yoy_sessions": info.get("yoy_sessions"),
                    "prev_mobile_sessions": info.get("prev_mobile_sessions"),
                    "yoy_mobile_sessions": info.get("yoy_mobile_sessions"),
                    "prev_pc_sessions": info.get("prev_pc_sessions"),
                    "yoy_pc_sessions": info.get("yoy_pc_sessions"),
                })
        return self.upsert_period_metrics(mkt, period, mapped, start_date=start_date, end_date=end_date)

    def seed_prev_bsr_snapshots(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        *,
        snapshot_date: str,
    ) -> int:
        """Seed yesterday's BSR ranks into sku_bsr_history so ↑/↓ rank deltas show immediately."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES or not rows or not snapshot_date:
            return 0
        ts = self._ts()
        ph = self._ph()
        if self._backend == "mysql":
            hist_sql = (
                "INSERT INTO sku_bsr_history "
                "(marketplace, msku, snapshot_date, bsr_rank, bsr_category, sub_bsr_rank, sub_bsr_category, recorded_at) "
                f"VALUES ({','.join([ph]*8)}) "
                "ON DUPLICATE KEY UPDATE "
                "bsr_rank=COALESCE(VALUES(bsr_rank), bsr_rank), "
                "bsr_category=COALESCE(NULLIF(VALUES(bsr_category),''), bsr_category), "
                "sub_bsr_rank=COALESCE(VALUES(sub_bsr_rank), sub_bsr_rank), "
                "sub_bsr_category=COALESCE(NULLIF(VALUES(sub_bsr_category),''), sub_bsr_category), "
                "recorded_at=VALUES(recorded_at)"
            )
        else:
            hist_sql = (
                "INSERT INTO sku_bsr_history "
                "(marketplace, msku, snapshot_date, bsr_rank, bsr_category, sub_bsr_rank, sub_bsr_category, recorded_at) "
                f"VALUES ({','.join([ph]*8)}) "
                "ON CONFLICT(marketplace, msku, snapshot_date) DO UPDATE SET "
                "bsr_rank=COALESCE(excluded.bsr_rank, sku_bsr_history.bsr_rank), "
                "bsr_category=COALESCE(NULLIF(excluded.bsr_category,''), sku_bsr_history.bsr_category), "
                "sub_bsr_rank=COALESCE(excluded.sub_bsr_rank, sku_bsr_history.sub_bsr_rank), "
                "sub_bsr_category=COALESCE(NULLIF(excluded.sub_bsr_category,''), sku_bsr_history.sub_bsr_category), "
                "recorded_at=excluded.recorded_at"
            )
        sp_sql = (
            "UPDATE sku_master_sp SET "
            f"bsr_rank = COALESCE({ph}, bsr_rank), "
            f"bsr_category = COALESCE(NULLIF({ph}, ''), bsr_category), "
            f"sub_bsr_rank = COALESCE({ph}, sub_bsr_rank), "
            f"sub_bsr_category = COALESCE(NULLIF({ph}, ''), sub_bsr_category) "
            f"WHERE marketplace = {ph} AND msku = {ph}"
        )
        saved = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    prev_b = _opt_int(row.get("prev_bsr_rank"))
                    prev_sb = _opt_int(row.get("prev_sub_bsr_rank"))
                    b_cat = str(row.get("bsr_category") or "").strip()
                    sb_cat = str(row.get("sub_bsr_category") or "").strip()
                    if prev_b is not None or prev_sb is not None:
                        self._execute(conn, hist_sql, (mkt, msku, snapshot_date, prev_b, b_cat, prev_sb, sb_cat, ts))
                        saved += 1
                    cur_b = _opt_int(row.get("bsr_rank"))
                    cur_sb = _opt_int(row.get("sub_bsr_rank"))
                    if cur_b is not None or cur_sb is not None:
                        self._execute(conn, sp_sql, (cur_b, b_cat, cur_sb, sb_cat, mkt, msku))
                conn.commit()
        return saved

    def load_period_metrics_map(self, period: str) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, dict[str, str]]]:
        per = period.lower().strip()
        if per not in ALLOWED_PERIODS:
            return {}, {}
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                rows = self._fetchall(
                    conn,
                    f"SELECT * FROM sku_period_metrics WHERE period = {ph}",
                    (per,),
                )
        by_key: dict[tuple[str, str], dict[str, Any]] = {}
        ranges_by_mkt: dict[str, dict[str, str]] = {}
        for r in rows:
            mkt = r["marketplace"]
            by_key[(mkt, r["msku"])] = r
            sd = str(r.get("start_date") or "")
            ed = str(r.get("end_date") or "")
            if mkt not in ranges_by_mkt and (sd or ed):
                ranges_by_mkt[mkt] = {"start_date": sd, "end_date": ed}
        return by_key, ranges_by_mkt

    def fill_blank_manual_meta(
        self,
        marketplace: str,
        rows: list[dict[str, Any]],
        updated_by: str = "auto_sync",
    ) -> int:
        """Insert or fill blank product_line/color/size/lifecycle without overwriting user edits."""
        mkt = marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {marketplace}")
        if not rows:
            return 0
        ts = self._ts()
        ph = self._ph()
        touched = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                existing_rows = self._fetchall(
                    conn,
                    f"SELECT * FROM sku_manual_meta WHERE marketplace = {ph}",
                    (mkt,),
                )
                existing = {str(r["msku"]): r for r in existing_rows}
                for row in rows:
                    msku = str(row.get("msku") or "").strip()
                    if not msku:
                        continue
                    lc = str(row.get("lifecycle") or "").strip()
                    if lc not in ALLOWED_LIFECYCLES:
                        lc = ""
                    parsed = {
                        "product_line": str(row.get("product_line") or "").strip(),
                        "color": str(row.get("color") or "").strip(),
                        "size": str(row.get("size") or "").strip(),
                        "lifecycle": lc,
                    }
                    if not any(parsed.values()):
                        continue
                    prev = existing.get(msku)
                    if not prev:
                        sql = (
                            "INSERT INTO sku_manual_meta "
                            "(marketplace, msku, product_line, model_code, color, size, lifecycle, owner, note, updated_by, updated_at) "
                            f"VALUES ({','.join([ph]*11)})"
                        )
                        self._execute(
                            conn,
                            sql,
                            (
                                mkt,
                                msku,
                                parsed["product_line"],
                                "",
                                parsed["color"],
                                parsed["size"],
                                parsed["lifecycle"],
                                "",
                                "",
                                updated_by,
                                ts,
                            ),
                        )
                        touched += 1
                    else:
                        updates = {
                            k: v for k, v in parsed.items()
                            if v and not str(prev.get(k) or "").strip()
                        }
                        if updates:
                            set_sql = ", ".join(f"{k} = {ph}" for k in updates)
                            self._execute(
                                conn,
                                f"UPDATE sku_manual_meta SET {set_sql}, updated_by = {ph}, updated_at = {ph} WHERE marketplace = {ph} AND msku = {ph}",
                                list(updates.values()) + [updated_by, ts, mkt, msku],
                            )
                            touched += 1
                conn.commit()
        return touched

    def migrate_from_legacy_products_info(self, default_marketplace: str = "US") -> int:
        mkt = default_marketplace.upper()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"Unsupported marketplace: {default_marketplace}")
        ph = self._ph()
        ts = self._ts()
        inserted = 0
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                if self._backend == "sqlite":
                    tbl = self._fetchall(
                        conn,
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='products_info'",
                    )
                else:
                    tbl = self._fetchall(conn, "SHOW TABLES LIKE 'products_info'")
                if not tbl:
                    return 0

                legacy_rows = self._fetchall(
                    conn,
                    "SELECT product, model, asin, msku, color, size FROM products_info",
                )
                for r in legacy_rows:
                    msku = str(r.get("msku") or "").strip()
                    if not msku:
                        continue
                    exists = self._fetchall(
                        conn,
                        f"SELECT 1 AS x FROM sku_manual_meta WHERE marketplace = {ph} AND msku = {ph}",
                        (mkt, msku),
                    )
                    if exists:
                        continue
                    self._execute(
                        conn,
                        "INSERT INTO sku_manual_meta "
                        "(marketplace, msku, product_line, model_code, color, size, lifecycle, owner, note, updated_by, updated_at) "
                        f"VALUES ({','.join([ph]*11)})",
                        (
                            mkt,
                            msku,
                            str(r.get("product") or "").strip(),
                            str(r.get("model") or "").strip(),
                            str(r.get("color") or "").strip(),
                            str(r.get("size") or "").strip(),
                            "",
                            "",
                            "从 products_info 迁移",
                            "migration",
                            ts,
                        ),
                    )
                    inserted += 1
                conn.commit()
        return inserted

    def record_sync_run(
        self,
        *,
        source: str,
        marketplace: str,
        status: str,
        rows_count: int = 0,
        detail: str = "",
        started_at: str | None = None,
        finished_at: str | None = None,
    ) -> None:
        ph = self._ph()
        s_ts = self._ts(started_at)
        f_ts = self._ts(finished_at)
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                self._execute(
                    conn,
                    "INSERT INTO sku_sync_runs (source, marketplace, status, rows_count, detail, started_at, finished_at) "
                    f"VALUES ({','.join([ph]*7)})",
                    (source, marketplace.upper(), status, int(rows_count), detail[:500], s_ts, f_ts),
                )
                conn.commit()

    def recent_sync_runs(self, limit: int = 12) -> list[dict[str, Any]]:
        ph = self._ph()
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                rows = self._fetchall(
                    conn,
                    "SELECT id, source, marketplace, status, rows_count, detail, started_at, finished_at "
                    f"FROM sku_sync_runs ORDER BY id DESC LIMIT {ph}",
                    (int(limit),),
                )
        for row in rows:
            for k in ("started_at", "finished_at"):
                if isinstance(row.get(k), datetime):
                    row[k] = row[k].isoformat(timespec="seconds")
        return rows

    def _load_merged_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            self._init_schema_locked()
            with self._connect() as conn:
                sp_rows = self._fetchall(conn, "SELECT * FROM sku_master_sp")
                lx_rows = self._fetchall(conn, "SELECT * FROM sku_master_lingxing")
                mm_rows = self._fetchall(conn, "SELECT * FROM sku_manual_meta")
                bsr_rows = self._fetchall(
                    conn,
                    "SELECT marketplace, msku, snapshot_date, bsr_rank, sub_bsr_rank "
                    "FROM sku_bsr_history ORDER BY snapshot_date DESC",
                )

        sp_map = {(r["marketplace"], r["msku"]): r for r in sp_rows}
        lx_map = {(r["marketplace"], r["msku"]): r for r in lx_rows}
        mm_map = {(r["marketplace"], r["msku"]): r for r in mm_rows}

        today_str = date.today().isoformat()
        prev_bsr_map: dict[tuple[str, str], dict[str, Any]] = {}
        latest_snap_by_key: dict[tuple[str, str], str] = {}
        for br in bsr_rows:
            bkey = (br["marketplace"], br["msku"])
            sdate = str(br.get("snapshot_date") or "")
            if bkey not in latest_snap_by_key:
                latest_snap_by_key[bkey] = sdate
                if sdate and sdate < today_str:
                    prev_bsr_map[bkey] = br
                continue
            if bkey not in prev_bsr_map and sdate < latest_snap_by_key[bkey]:
                prev_bsr_map[bkey] = br

        all_keys = sorted(set(sp_map) | set(lx_map) | set(mm_map))
        merged: list[dict[str, Any]] = []
        for key in all_keys:
            mkt, msku = key
            sp = sp_map.get(key) or {}
            lx = lx_map.get(key) or {}
            mm = mm_map.get(key) or {}
            asin = sp.get("asin") or lx.get("asin") or ""
            price = _opt_float(sp.get("price"))
            original_price = _opt_float(sp.get("original_price"))
            currency = sp.get("currency") or ({"US": "USD", "UK": "GBP", "DE": "EUR"}.get(mkt, "USD"))
            fba_avail = int(sp.get("fba_available") or 0)
            fba_in = int(sp.get("fba_inbound") or 0)
            fba_res = int(sp.get("fba_reserved") or 0)
            fba_unful = int(sp.get("fba_unfulfillable") or 0)
            total_inv = fba_avail + fba_in + fba_res
            fba_fee = _opt_float(sp.get("fba_fee"))
            referral_fee = _opt_float(sp.get("referral_fee"))
            est_ref_fee = referral_fee if referral_fee is not None else (round(price * 0.15, 2) if price is not None else None)
            cost_rmb = _opt_float(lx.get("cost_rmb"))
            freight_usd = _opt_float(lx.get("freight_usd"))
            sales_30d = _opt_int(lx.get("sales_30d"))
            daily_sales_30d = round(sales_30d / 30.0, 2) if sales_30d is not None else None
            dos_days = round(fba_avail / daily_sales_30d, 1) if (daily_sales_30d is not None and daily_sales_30d > 0) else None

            est_profit = None
            est_margin_pct = None
            if price is not None and price > 0 and cost_rmb is not None:
                rate = _RMB_RATES.get(currency, 6.8)
                cost_local = cost_rmb / rate
                freight_local = freight_usd or 0.0
                if currency != "USD" and freight_usd is not None:
                    freight_local = freight_usd * (_RMB_RATES["USD"] / rate)
                fee_sum = (fba_fee or 0.0) + (est_ref_fee or 0.0)
                est_profit = round(price - cost_local - freight_local - fee_sum, 2)
                est_margin_pct = round((est_profit / price) * 100.0, 1)

            sp_synced = sp.get("sp_synced_at")
            lx_synced = lx.get("lx_synced_at")
            if isinstance(sp_synced, datetime):
                sp_synced = sp_synced.isoformat(timespec="seconds")
            if isinstance(lx_synced, datetime):
                lx_synced = lx_synced.isoformat(timespec="seconds")
            open_date = sp.get("open_date") or ""
            raw_bullets = sp.get("bullet_points") or ""
            bullets: list[str] = []
            if isinstance(raw_bullets, list):
                bullets = [str(b).strip() for b in raw_bullets if str(b).strip()]
            elif isinstance(raw_bullets, str) and raw_bullets.strip():
                try:
                    parsed_b = json.loads(raw_bullets)
                    if isinstance(parsed_b, list):
                        bullets = [str(b).strip() for b in parsed_b if str(b).strip()]
                except (TypeError, ValueError):
                    pass

            merged.append({
                "marketplace": mkt,
                "msku": msku,
                "marketplace_id": sp.get("marketplace_id") or "",
                "asin": asin,
                "parent_asin": sp.get("parent_asin") or "",
                "parent_sku": sp.get("parent_sku") or "",
                "fnsku": sp.get("fnsku") or "",
                "storefront_url": (_STOREFRONT_HOSTS[mkt] + asin) if (asin and mkt in _STOREFRONT_HOSTS) else "",
                "title": sp.get("title") or lx.get("local_name") or "",
                "bullet_points": bullets,
                "image_url": sp.get("image_url") or "",
                "brand": sp.get("brand") or "",
                "category": sp.get("category") or "",
                "listing_status": sp.get("listing_status") or "",
                "fulfillment_channel": sp.get("fulfillment_channel") or "",
                "price": price,
                "original_price": original_price,
                "sale_price": _opt_float(sp.get("sale_price")),
                "sale_start_date": sp.get("sale_start_date") or "",
                "sale_end_date": sp.get("sale_end_date") or "",
                "currency": currency,
                "rmb_rate": _RMB_RATES.get(currency, 6.8),
                "fba_available": fba_avail,
                "fba_inbound": fba_in,
                "fba_reserved": fba_res,
                "fba_unfulfillable": fba_unful,
                "total_inventory": total_inv,
                "fba_fee": fba_fee,
                "referral_fee": est_ref_fee,
                "est_profit": est_profit,
                "est_margin_pct": est_margin_pct,
                "rating": _opt_float(sp.get("rating")),
                "review_count": _opt_int(sp.get("review_count")),
                "bsr_rank": _opt_int(sp.get("bsr_rank")),
                "bsr_category": sp.get("bsr_category") or "",
                "sub_bsr_rank": _opt_int(sp.get("sub_bsr_rank")),
                "sub_bsr_category": sp.get("sub_bsr_category") or "",
                "bsr_rank_prev": (prev_b := _opt_int((prev_bsr_map.get(key) or {}).get("bsr_rank"))),
                "bsr_rank_delta": (prev_b - _opt_int(sp.get("bsr_rank"))) if (prev_b is not None and _opt_int(sp.get("bsr_rank")) is not None) else None,
                "sub_bsr_rank_prev": (prev_sb := _opt_int((prev_bsr_map.get(key) or {}).get("sub_bsr_rank"))),
                "sub_bsr_rank_delta": (prev_sb - _opt_int(sp.get("sub_bsr_rank"))) if (prev_sb is not None and _opt_int(sp.get("sub_bsr_rank")) is not None) else None,
                "open_date": open_date,
                "age_days": _compute_age_days(open_date),
                "sp_synced_at": sp_synced,
                "sid": _opt_int(lx.get("sid")),
                "local_sku": lx.get("local_sku") or "",
                "local_name": lx.get("local_name") or "",
                "cost_rmb": cost_rmb,
                "freight_usd": freight_usd,
                "lx_available": _opt_int(lx.get("lx_available")),
                "lx_local_stock": _opt_int(lx.get("lx_local_stock")),
                "sales_7d": _opt_int(lx.get("sales_7d")),
                "prev_sales_7d": _opt_int(lx.get("prev_sales_7d")),
                "yoy_sales_7d": _opt_int(lx.get("yoy_sales_7d")),
                "sales_30d": sales_30d,
                "prev_sales_30d": _opt_int(lx.get("prev_sales_30d")),
                "yoy_sales_30d": _opt_int(lx.get("yoy_sales_30d")),
                "daily_sales_30d": daily_sales_30d,
                "dos_days": dos_days,
                "revenue_30d": _opt_float(lx.get("revenue_30d")),
                "prev_revenue_30d": _opt_float(lx.get("prev_revenue_30d")),
                "yoy_revenue_30d": _opt_float(lx.get("yoy_revenue_30d")),
                "ad_spend_30d": (ad_spend := _opt_float(lx.get("ad_spend_30d"))),
                "prev_ad_spend_30d": _opt_float(lx.get("prev_ad_spend_30d")),
                "yoy_ad_spend_30d": _opt_float(lx.get("yoy_ad_spend_30d")),
                "acos_30d": _opt_float(lx.get("acos_30d")),
                "return_rate_30d": _opt_float(lx.get("return_rate_30d")),
                "sessions_30d": (sess_30 := _opt_int(sp.get("sp_sessions_30d"))),
                "mobile_sessions_30d": _opt_int(sp.get("sp_mobile_sessions_30d")),
                "pc_sessions_30d": _opt_int(sp.get("sp_pc_sessions_30d")),
                "orders_30d": (ord_30 := (_opt_int(sp.get("sp_orders_30d")) if sp.get("sp_orders_30d") is not None else _opt_int(lx.get("orders_30d")))),
                "cvr_30d": (
                    _opt_float(sp.get("sp_cvr_30d"))
                    if sp.get("sp_cvr_30d") is not None
                    else (round(ord_30 / sess_30, 4) if (ord_30 is not None and sess_30 and sess_30 > 0) else None)
                ),
                "promo_amount_30d": _opt_float(lx.get("promo_amount_30d")),
                "net_revenue_30d": (net_rev := _opt_float(lx.get("net_revenue_30d"))),
                "acoas_30d": (
                    _opt_float(lx.get("acoas_30d"))
                    if lx.get("acoas_30d") is not None
                    else (round(ad_spend / net_rev, 4) if (ad_spend is not None and net_rev and net_rev > 0) else None)
                ),
                "adv_order_rate_30d": (
                    _opt_float(lx.get("adv_order_rate_30d"))
                    if lx.get("adv_order_rate_30d") is not None
                    else (round(_opt_int(lx.get("ad_orders_30d")) / ord_30, 4) if (lx.get("ad_orders_30d") is not None and ord_30 and ord_30 > 0) else None)
                ),
                "impressions_30d": _opt_int(lx.get("impressions_30d")),
                "clicks_30d": _opt_int(lx.get("clicks_30d")),
                "ad_orders_30d": _opt_int(lx.get("ad_orders_30d")),
                "ad_units_30d": _opt_int(lx.get("ad_units_30d")),
                "ad_sales_30d": _opt_float(lx.get("ad_sales_30d")),
                "ctr_30d": _opt_float(lx.get("ctr_30d")),
                "ad_cvr_30d": _opt_float(lx.get("ad_cvr_30d")),
                "cpc_30d": _opt_float(lx.get("cpc_30d")),
                "ad_acos_30d": _opt_float(lx.get("ad_acos_30d")),
                "roas_30d": _opt_float(lx.get("roas_30d")),
                "lx_synced_at": lx_synced,
                "product_line": mm.get("product_line") or "",
                "model_code": mm.get("model_code") or "",
                "sp_color": sp.get("sp_color") or "",
                "sp_size": sp.get("sp_size") or "",
                "sp_style": sp.get("sp_style") or "",
                "color": sp.get("sp_color") or mm.get("color") or "",
                "size": sp.get("sp_size") or mm.get("size") or "",
                "style": sp.get("sp_style") or "",
                "lifecycle": mm.get("lifecycle") or "",
                "owner": mm.get("owner") or "",
                "note": mm.get("note") or "",
                "updated_by": mm.get("updated_by") or "",
            })
        return merged

    def query_skus(
        self,
        *,
        marketplace: str | None = None,
        status: str | None = None,
        lifecycle: str | None = None,
        low_stock: bool = False,
        low_stock_threshold: int = 50,
        q: str | None = None,
        period: str = "30d",
        custom_metrics_by_key: dict[tuple[str, str], dict[str, Any]] | None = None,
        period_range: dict[str, str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        all_rows = self._load_merged_rows()
        per_key = (period or "30d").lower().strip()
        resolved_range = dict(period_range or {})
        ranges_by_mkt: dict[str, dict[str, str]] = {}
        period_map: dict[tuple[str, str], dict[str, Any]] = {}
        if custom_metrics_by_key is not None:
            period_map = custom_metrics_by_key
            per_key = "custom"
        elif per_key in ALLOWED_PERIODS:
            period_map, ranges_by_mkt = self.load_period_metrics_map(per_key)

        if period_map:
            for row in all_rows:
                pm = period_map.get((row["marketplace"], row["msku"]))
                if pm:
                    row["sales_30d"] = _opt_int(pm.get("sales"))
                    row["prev_sales_30d"] = _opt_int(pm.get("prev_sales"))
                    row["yoy_sales_30d"] = _opt_int(pm.get("yoy_sales"))
                    row["orders_30d"] = _opt_int(pm.get("orders"))
                    row["prev_orders_30d"] = _opt_int(pm.get("prev_orders"))
                    row["yoy_orders_30d"] = _opt_int(pm.get("yoy_orders"))
                    row["revenue_30d"] = _opt_float(pm.get("revenue"))
                    row["prev_revenue_30d"] = _opt_float(pm.get("prev_revenue"))
                    row["yoy_revenue_30d"] = _opt_float(pm.get("yoy_revenue"))
                    row["promo_amount_30d"] = _opt_float(pm.get("promo_amount"))
                    row["prev_promo_amount_30d"] = _opt_float(pm.get("prev_promo_amount"))
                    row["yoy_promo_amount_30d"] = _opt_float(pm.get("yoy_promo_amount"))
                    row["net_revenue_30d"] = _opt_float(pm.get("net_revenue"))
                    row["prev_net_revenue_30d"] = _opt_float(pm.get("prev_net_revenue"))
                    row["yoy_net_revenue_30d"] = _opt_float(pm.get("yoy_net_revenue"))
                    row["sessions_30d"] = _opt_int(pm.get("sessions"))
                    row["prev_sessions_30d"] = _opt_int(pm.get("prev_sessions"))
                    row["yoy_sessions_30d"] = _opt_int(pm.get("yoy_sessions"))
                    row["mobile_sessions_30d"] = _opt_int(pm.get("mobile_sessions"))
                    row["prev_mobile_sessions_30d"] = _opt_int(pm.get("prev_mobile_sessions"))
                    row["yoy_mobile_sessions_30d"] = _opt_int(pm.get("yoy_mobile_sessions"))
                    row["pc_sessions_30d"] = _opt_int(pm.get("pc_sessions"))
                    row["prev_pc_sessions_30d"] = _opt_int(pm.get("prev_pc_sessions"))
                    row["yoy_pc_sessions_30d"] = _opt_int(pm.get("yoy_pc_sessions"))
                    row["cvr_30d"] = _opt_float(pm.get("cvr"))
                    row["ad_spend_30d"] = _opt_float(pm.get("ad_spend"))
                    row["prev_ad_spend_30d"] = _opt_float(pm.get("prev_ad_spend"))
                    row["yoy_ad_spend_30d"] = _opt_float(pm.get("yoy_ad_spend"))
                    row["acos_30d"] = _opt_float(pm.get("tacos"))
                    row["acoas_30d"] = _opt_float(pm.get("acoas"))
                    row["adv_order_rate_30d"] = _opt_float(pm.get("adv_order_rate"))
                    row["return_rate_30d"] = _opt_float(pm.get("return_rate"))
                    row["prev_return_rate_30d"] = _opt_float(pm.get("prev_return_rate"))
                    row["yoy_return_rate_30d"] = _opt_float(pm.get("yoy_return_rate"))
                    row["impressions_30d"] = _opt_int(pm.get("impressions"))
                    row["prev_impressions_30d"] = _opt_int(pm.get("prev_impressions"))
                    row["yoy_impressions_30d"] = _opt_int(pm.get("yoy_impressions"))
                    row["clicks_30d"] = _opt_int(pm.get("clicks"))
                    row["prev_clicks_30d"] = _opt_int(pm.get("prev_clicks"))
                    row["yoy_clicks_30d"] = _opt_int(pm.get("yoy_clicks"))
                    row["ad_orders_30d"] = _opt_int(pm.get("ad_orders"))
                    row["prev_ad_orders_30d"] = _opt_int(pm.get("prev_ad_orders"))
                    row["yoy_ad_orders_30d"] = _opt_int(pm.get("yoy_ad_orders"))
                    row["ad_units_30d"] = _opt_int(pm.get("ad_units"))
                    row["prev_ad_units_30d"] = _opt_int(pm.get("prev_ad_units"))
                    row["yoy_ad_units_30d"] = _opt_int(pm.get("yoy_ad_units"))
                    row["ad_sales_30d"] = _opt_float(pm.get("ad_sales"))
                    row["prev_ad_sales_30d"] = _opt_float(pm.get("prev_ad_sales"))
                    row["yoy_ad_sales_30d"] = _opt_float(pm.get("yoy_ad_sales"))
                    row["ctr_30d"] = _opt_float(pm.get("ctr"))
                    row["ad_cvr_30d"] = _opt_float(pm.get("ad_cvr"))
                    row["cpc_30d"] = _opt_float(pm.get("cpc"))
                    row["ad_acos_30d"] = _opt_float(pm.get("ad_acos"))
                    row["roas_30d"] = _opt_float(pm.get("roas"))
                elif per_key != "30d":
                    for f in (
                        "sales_30d", "prev_sales_30d", "yoy_sales_30d", "orders_30d", "prev_orders_30d", "yoy_orders_30d",
                        "revenue_30d", "prev_revenue_30d", "yoy_revenue_30d",
                        "promo_amount_30d", "prev_promo_amount_30d", "yoy_promo_amount_30d",
                        "net_revenue_30d", "prev_net_revenue_30d", "yoy_net_revenue_30d",
                        "sessions_30d", "prev_sessions_30d", "yoy_sessions_30d",
                        "mobile_sessions_30d", "prev_mobile_sessions_30d", "yoy_mobile_sessions_30d",
                        "pc_sessions_30d", "prev_pc_sessions_30d", "yoy_pc_sessions_30d", "cvr_30d",
                        "ad_spend_30d", "prev_ad_spend_30d", "yoy_ad_spend_30d", "acos_30d", "acoas_30d",
                        "adv_order_rate_30d",
                        "return_rate_30d", "prev_return_rate_30d", "yoy_return_rate_30d",
                        "impressions_30d", "prev_impressions_30d", "yoy_impressions_30d",
                        "clicks_30d", "prev_clicks_30d", "yoy_clicks_30d",
                        "ad_orders_30d", "prev_ad_orders_30d", "yoy_ad_orders_30d",
                        "ad_units_30d", "prev_ad_units_30d", "yoy_ad_units_30d",
                        "ad_sales_30d", "prev_ad_sales_30d", "yoy_ad_sales_30d",
                        "ctr_30d", "ad_cvr_30d", "cpc_30d", "ad_acos_30d", "roas_30d",
                    ):
                        row[f] = None

        by_mkt = {m: 0 for m in ALLOWED_MARKETPLACES}
        active_total = 0
        low_stock_total = 0
        for row in all_rows:
            if row["marketplace"] in by_mkt:
                by_mkt[row["marketplace"]] += 1
            if row["listing_status"].lower() == "active":
                active_total += 1
                if row["fba_available"] < low_stock_threshold:
                    low_stock_total += 1

        mkt_filter = marketplace.upper() if marketplace and marketplace.upper() in ALLOWED_MARKETPLACES else None
        filtered_ranges: dict[str, dict[str, str]] = {}
        for m in ALLOWED_MARKETPLACES:
            if mkt_filter and m != mkt_filter:
                continue
            if m in ranges_by_mkt:
                filtered_ranges[m] = ranges_by_mkt[m]
        if not resolved_range:
            if mkt_filter and mkt_filter in filtered_ranges:
                resolved_range = filtered_ranges[mkt_filter]
            elif filtered_ranges:
                resolved_range = next(iter(filtered_ranges.values()))

        status_filter = status.strip().lower() if status else None
        lc_filter = lifecycle.strip().lower() if lifecycle else None
        q_filter = q.strip().lower() if q else None

        filtered: list[dict[str, Any]] = []
        for row in all_rows:
            if mkt_filter and row["marketplace"] != mkt_filter:
                continue
            if status_filter and row["listing_status"].lower() != status_filter:
                continue
            if lc_filter and row["lifecycle"].lower() != lc_filter:
                continue
            if low_stock and row["fba_available"] >= low_stock_threshold:
                continue
            if q_filter:
                hay = " ".join(
                    str(row.get(k) or "")
                    for k in ("asin", "parent_asin", "msku", "fnsku", "local_sku", "title", "local_name", "brand", "model_code", "product_line", "owner")
                ).lower()
                if q_filter not in hay:
                    continue
            filtered.append(row)

        total_filtered = len(filtered)
        paged = filtered[max(0, offset):max(0, offset) + max(1, limit)]
        return {
            "items": paged,
            "total": total_filtered,
            "summary": {
                "total": len(all_rows),
                "active": active_total,
                "low_stock": low_stock_total,
                "by_marketplace": by_mkt,
            },
            "period": per_key,
            "period_range": resolved_range,
            "period_ranges": filtered_ranges,
            "last_sync": self.recent_sync_runs(9),
        }

    def export_csv(self, **filters: Any) -> bytes:
        filters.pop("limit", None)
        filters.pop("offset", None)
        result = self.query_skus(limit=50000, offset=0, **filters)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "站点", "ASIN", "父ASIN", "MSKU", "FNSKU", "本地SKU", "品名", "品牌", "类目",
            "配送方式", "状态", "售价", "原价", "币种", "成本(RMB)", "头程(USD)", "FBA尾程费",
            "平台佣金", "预估毛利", "毛利率%", "FBA可售", "FBA在途", "FBA预留", "不可售",
            "总库存", "本地仓", "7D销量", "30D销量", "日均销量", "可售天数(DOS)",
            "30D销售额", "30D广告花费", "ACOS%", "评分", "评论数", "BSR排名",
            "上架日期", "上架天数", "产品系列", "款号", "颜色", "尺寸", "生命周期", "负责人", "备注",
        ])
        for item in result["items"]:
            writer.writerow([
                item["marketplace"], item["asin"], item["parent_asin"], item["msku"], item["fnsku"],
                item["local_sku"], item["title"], item["brand"], item["category"],
                item["fulfillment_channel"], item["listing_status"],
                "" if item["price"] is None else item["price"],
                "" if item["original_price"] is None else item["original_price"],
                item["currency"],
                "" if item["cost_rmb"] is None else item["cost_rmb"],
                "" if item["freight_usd"] is None else item["freight_usd"],
                "" if item["fba_fee"] is None else item["fba_fee"],
                "" if item["referral_fee"] is None else item["referral_fee"],
                "" if item["est_profit"] is None else item["est_profit"],
                "" if item["est_margin_pct"] is None else item["est_margin_pct"],
                item["fba_available"], item["fba_inbound"], item["fba_reserved"], item["fba_unfulfillable"],
                item["total_inventory"],
                "" if item["lx_local_stock"] is None else item["lx_local_stock"],
                "" if item["sales_7d"] is None else item["sales_7d"],
                "" if item["sales_30d"] is None else item["sales_30d"],
                "" if item["daily_sales_30d"] is None else item["daily_sales_30d"],
                "" if item["dos_days"] is None else item["dos_days"],
                "" if item["revenue_30d"] is None else item["revenue_30d"],
                "" if item["ad_spend_30d"] is None else item["ad_spend_30d"],
                "" if item["acos_30d"] is None else item["acos_30d"],
                "" if item["rating"] is None else item["rating"],
                "" if item["review_count"] is None else item["review_count"],
                "" if item["bsr_rank"] is None else item["bsr_rank"],
                item["open_date"],
                "" if item["age_days"] is None else item["age_days"],
                item["product_line"], item["model_code"], item["color"], item["size"],
                item["lifecycle"], item["owner"], item["note"],
            ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")


def default_catalog_store() -> CatalogStore:
    mysql_host = os.environ.get("PORTAL_PRODUCTS_DB_HOST", "").strip()
    if mysql_host:
        return CatalogStore(
            mysql_config={
                "host": mysql_host,
                "port": int(os.environ.get("PORTAL_PRODUCTS_DB_PORT", "3306")),
                "database": os.environ.get("PORTAL_PRODUCTS_DB_NAME", "products_db"),
                "user": os.environ.get("PORTAL_PRODUCTS_DB_USER", "amz_user"),
                "password": os.environ.get("PORTAL_PRODUCTS_DB_PASSWORD", ""),
            }
        )
    sqlite_override = os.environ.get("PORTAL_CATALOG_SQLITE", "").strip()
    return CatalogStore(sqlite_path=sqlite_override or DEFAULT_SQLITE_PATH)
