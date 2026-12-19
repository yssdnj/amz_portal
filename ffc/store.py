"""Read-only Full-Funnel Campaigns (FFC) data store backed by MySQL amazon_ads_db or SQLite."""

from __future__ import annotations

import csv
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

import pymysql
import pymysql.cursors

from catalog import CatalogStore, default_catalog_store


BRAND_OR_MULTI_KEY = "__BRAND_OR_MULTI__"
BRAND_OR_MULTI_LABEL = "— 品牌/多产品广告"
BRAND_OR_MULTI_LINE = "品牌/多产品"

RESERVED_COUNTRIES: list[dict[str, Any]] = [
    {"country_code": "US", "label": "美国 (US)", "currency": "USD", "enabled": True, "profile_id": 411773750468707},
    {"country_code": "UK", "label": "英国 (UK · 预留)", "currency": "GBP", "enabled": False, "profile_id": 1933207301971003},
    {"country_code": "DE", "label": "德国 (DE · 预留)", "currency": "EUR", "enabled": False, "profile_id": 2660206361553636},
]

_DEFAULT_ADS_DB_CONFIG = Path(r"D:\python\amazon_ads_api\config\database.json")
_SCHEMA_PATH = Path(__file__).resolve().with_name("schema.sql")

_EMPTY_METRICS = {
    "impressions": 0,
    "viewable_impressions": 0,
    "clicks": 0,
    "total_cost": 0.0,
    "sales": 0.0,
    "long_term_sales": 0.0,
    "purchases": 0,
    "units_sold": 0,
    "detail_page_views": 0,
    "add_to_cart": 0,
    "branded_searches": 0,
    "brand_store_page_views": 0,
    "new_to_brand_purchases": 0,
    "new_to_brand_sales": 0.0,
    "new_to_brand_add_to_cart": 0,
    "new_to_brand_branded_searches": 0,
    "new_to_brand_detail_page_views": 0,
}


def _safe_div(num: float, den: float, scale: float = 1.0, digits: int = 4) -> float | None:
    if den is None or den <= 0:
        return None
    return round((float(num) / float(den)) * scale, digits)


def _to_float(val: Any) -> float:
    if val is None:
        return 0.0
    return float(val)


def _to_int(val: Any) -> int:
    if val is None:
        return 0
    return int(val)


def compute_derived_metrics(row: dict[str, Any]) -> dict[str, Any]:
    imp = _to_int(row.get("impressions"))
    v_imp = _to_int(row.get("viewable_impressions"))
    clicks = _to_int(row.get("clicks"))
    cost = round(_to_float(row.get("total_cost")), 2)
    sales = round(_to_float(row.get("sales")), 2)
    lt_sales = round(_to_float(row.get("long_term_sales")), 2)
    purchases = _to_int(row.get("purchases"))
    units = _to_int(row.get("units_sold"))
    dpv = _to_int(row.get("detail_page_views"))
    atc = _to_int(row.get("add_to_cart"))
    bs = _to_int(row.get("branded_searches"))
    bspv = _to_int(row.get("brand_store_page_views"))
    ntb_purchases = _to_int(row.get("new_to_brand_purchases"))
    ntb_sales = round(_to_float(row.get("new_to_brand_sales")), 2)
    ntb_atc = _to_int(row.get("new_to_brand_add_to_cart"))
    ntb_bs = _to_int(row.get("new_to_brand_branded_searches"))
    ntb_dpv = _to_int(row.get("new_to_brand_detail_page_views"))

    return {
        "impressions": imp,
        "viewable_impressions": v_imp,
        "clicks": clicks,
        "total_cost": cost,
        "sales": sales,
        "long_term_sales": lt_sales,
        "purchases": purchases,
        "units_sold": units,
        "detail_page_views": dpv,
        "add_to_cart": atc,
        "branded_searches": bs,
        "brand_store_page_views": bspv,
        "new_to_brand_purchases": ntb_purchases,
        "new_to_brand_sales": ntb_sales,
        "new_to_brand_add_to_cart": ntb_atc,
        "new_to_brand_branded_searches": ntb_bs,
        "new_to_brand_detail_page_views": ntb_dpv,
        "ctr": _safe_div(clicks, imp, 1.0, 4),
        "cpc": _safe_div(cost, clicks, 1.0, 2),
        "cpa": _safe_div(cost, purchases, 1.0, 2),
        "roas": _safe_div(sales, cost, 1.0, 2),
        "long_term_roas": _safe_div(lt_sales, cost, 1.0, 2),
        "acos": _safe_div(cost, sales, 1.0, 4),
        "cvr": _safe_div(purchases, clicks, 1.0, 4),
        "vcpm": _safe_div(cost, v_imp / 1000.0 if v_imp else 0.0, 1.0, 2),
        "vtr": _safe_div(v_imp, imp, 1.0, 4),
        "ntb_purchase_rate": _safe_div(ntb_purchases, purchases, 1.0, 4),
        "ntb_sales_rate": _safe_div(ntb_sales, sales, 1.0, 4),
    }


def _load_mysql_ads_db_config() -> dict[str, Any]:
    host = os.environ.get("PORTAL_ADS_DB_HOST")
    if host:
        return {
            "host": host,
            "port": int(os.environ.get("PORTAL_ADS_DB_PORT", "3306")),
            "user": os.environ.get("PORTAL_ADS_DB_USER", "ads_user"),
            "password": os.environ.get("PORTAL_ADS_DB_PASSWORD", ""),
            "database": os.environ.get("PORTAL_ADS_DB_NAME", "amazon_ads_db"),
            "charset": "utf8mb4",
            "cursorclass": pymysql.cursors.DictCursor,
        }
    if _DEFAULT_ADS_DB_CONFIG.exists():
        raw = json.loads(_DEFAULT_ADS_DB_CONFIG.read_text(encoding="utf-8"))
        return {
            "host": raw.get("host", "127.0.0.1"),
            "port": int(raw.get("port", 3306)),
            "user": raw.get("user", "ads_user"),
            "password": raw.get("password", ""),
            "database": raw.get("database", "amazon_ads_db"),
            "charset": raw.get("charset", "utf8mb4"),
            "cursorclass": pymysql.cursors.DictCursor,
        }
    raise RuntimeError("No MySQL config found for FfcStore (set PORTAL_ADS_DB_HOST or database.json)")


class FfcStore:
    """Read-only FFC analytics store supporting MySQL (production) and SQLite (tests)."""

    def __init__(
        self,
        *,
        sqlite_path: Path | None = None,
        mysql_config: dict[str, Any] | None = None,
        catalog_store: CatalogStore | None = None,
    ) -> None:
        self.sqlite_path = Path(sqlite_path) if sqlite_path is not None else None
        self.mysql_config = dict(mysql_config) if mysql_config else None
        self.catalog_store = catalog_store

    @property
    def backend(self) -> str:
        return "sqlite" if self.sqlite_path is not None else "mysql"

    def init_sqlite_schema(self) -> None:
        if self.sqlite_path is None:
            return
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        sql_text = _SCHEMA_PATH.read_text(encoding="utf-8")
        with sqlite3.connect(self.sqlite_path) as conn:
            conn.executescript(sql_text)

    def _connect(self):
        if self.sqlite_path is not None:
            conn = sqlite3.connect(self.sqlite_path)
            conn.row_factory = sqlite3.Row
            return conn
        cfg = self.mysql_config or _load_mysql_ads_db_config()
        return pymysql.connect(**cfg)

    def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if self.sqlite_path is not None:
            q_sql = sql.replace("%s", "?")
            with self._connect() as conn:
                rows = conn.execute(q_sql, params).fetchall()
                return [dict(r) for r in rows]
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return [dict(r) for r in cur.fetchall()]

    def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        rows = self._fetchall(sql, params)
        return rows[0] if rows else None

    def _get_catalog_store(self) -> CatalogStore | None:
        if self.catalog_store is not None:
            return self.catalog_store
        try:
            return default_catalog_store()
        except Exception:
            return None

    def _asin_meta_map(self, country_code: str) -> dict[str, dict[str, Any]]:
        cs = self._get_catalog_store()
        if cs is None:
            return {}
        try:
            rows = cs._load_merged_rows()
        except Exception:
            return {}
        mp = country_code.strip().upper()
        mapping: dict[str, dict[str, Any]] = {}
        for r in rows:
            if str(r.get("marketplace") or "").upper() != mp:
                continue
            asin = str(r.get("asin") or "").strip()
            if not asin:
                continue
            parent_asin = str(r.get("parent_asin") or "").strip() or asin
            product_line = str(r.get("product_line") or "").strip() or "未分组"
            existing = mapping.get(asin)
            if existing is None:
                mapping[asin] = {
                    "asin": asin,
                    "parent_asin": parent_asin,
                    "product_line": product_line,
                    "msku": str(r.get("msku") or "").strip(),
                    "title": str(r.get("title") or "").strip(),
                    "image_url": str(r.get("image_url") or "").strip(),
                    "skus": [str(r.get("msku") or "").strip()] if r.get("msku") else [],
                }
            else:
                sku = str(r.get("msku") or "").strip()
                if sku and sku not in existing["skus"]:
                    existing["skus"].append(sku)
        return mapping

    def _resolve_date_range(
        self, country_code: str, start_date: str | None, end_date: str | None
    ) -> tuple[str, str]:
        if start_date and end_date:
            return start_date, end_date
        bounds = self._fetchone(
            """
            SELECT MIN(report_date) AS min_d, MAX(report_date) AS max_d
            FROM ffc_daily_campaign_reports
            WHERE country_code = %s
            """,
            (country_code,),
        )
        max_d = str(bounds["max_d"]) if bounds and bounds.get("max_d") else (date.today() - timedelta(days=1)).isoformat()
        max_dt = date.fromisoformat(max_d[:10])
        min_default = (max_dt - timedelta(days=29)).isoformat()
        min_d = str(bounds["min_d"])[:10] if bounds and bounds.get("min_d") else min_default
        resolved_end = end_date or max_d[:10]
        resolved_start = start_date or max(min_d, min_default)
        return resolved_start, resolved_end

    def _campaign_asin_tags(
        self, country_code: str, start_date: str, end_date: str, asin_meta: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, list[str]]]:
        rows = self._fetchall(
            """
            SELECT DISTINCT campaign_id, advertised_asin
            FROM ffc_daily_advertised_product_reports
            WHERE country_code = %s AND report_date BETWEEN %s AND %s
            """,
            (country_code, start_date, end_date),
        )
        asset_rows = self._fetchall(
            """
            SELECT DISTINCT campaign_id, asin AS advertised_asin
            FROM ffc_campaign_product_assets
            WHERE country_code = %s AND asin <> '' AND asin <> '__BRAND_LOGO__'
            """,
            (country_code,),
        )
        tags: dict[str, dict[str, set[str]]] = {}
        for r in [*rows, *asset_rows]:
            cid = str(r["campaign_id"])
            asin = str(r.get("advertised_asin") or "").strip()
            entry = tags.setdefault(cid, {"parent_asins": set(), "product_lines": set(), "asins": set()})
            if not asin:
                entry["parent_asins"].add(BRAND_OR_MULTI_KEY)
                entry["product_lines"].add(BRAND_OR_MULTI_LINE)
            else:
                entry["asins"].add(asin)
                meta = asin_meta.get(asin)
                if meta:
                    entry["parent_asins"].add(meta["parent_asin"])
                    entry["product_lines"].add(meta["product_line"])
                else:
                    entry["parent_asins"].add(asin)
                    entry["product_lines"].add("未分组")
        return {
            cid: {
                "parent_asins": sorted(v["parent_asins"]),
                "product_lines": sorted(v["product_lines"]),
                "asins": sorted(v["asins"]),
            }
            for cid, v in tags.items()
        }

    def list_campaigns(
        self,
        *,
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        state: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
    ) -> dict[str, Any]:
        cc = country_code.strip().upper()
        d_from, d_to = self._resolve_date_range(cc, start_date, end_date)
        asin_meta = self._asin_meta_map(cc)
        tags = self._campaign_asin_tags(cc, d_from, d_to, asin_meta)

        settings_rows = self._fetchall(
            """
            SELECT campaign_id, campaign_name, ad_product, state, delivery_status,
                   budget_amount, budget_type, budget_currency, start_date, end_date,
                   goal, bidding_strategy, synced_at
            FROM ffc_campaign_settings
            WHERE country_code = %s
            """,
            (cc,),
        )
        settings_map = {str(r["campaign_id"]): r for r in settings_rows}

        agg_rows = self._fetchall(
            """
            SELECT campaign_id,
                   MAX(campaign_name) AS campaign_name,
                   MAX(budget_currency) AS budget_currency,
                   SUM(impressions) AS impressions,
                   SUM(viewable_impressions) AS viewable_impressions,
                   SUM(clicks) AS clicks,
                   SUM(total_cost) AS total_cost,
                   SUM(sales) AS sales,
                   SUM(long_term_sales) AS long_term_sales,
                   SUM(purchases) AS purchases,
                   SUM(units_sold) AS units_sold,
                   SUM(detail_page_views) AS detail_page_views,
                   SUM(add_to_cart) AS add_to_cart,
                   SUM(branded_searches) AS branded_searches,
                   SUM(brand_store_page_views) AS brand_store_page_views,
                   SUM(new_to_brand_purchases) AS new_to_brand_purchases,
                   SUM(new_to_brand_sales) AS new_to_brand_sales,
                   SUM(new_to_brand_add_to_cart) AS new_to_brand_add_to_cart,
                   SUM(new_to_brand_branded_searches) AS new_to_brand_branded_searches,
                   SUM(new_to_brand_detail_page_views) AS new_to_brand_detail_page_views
            FROM ffc_daily_campaign_reports
            WHERE country_code = %s AND report_date BETWEEN %s AND %s
            GROUP BY campaign_id
            """,
            (cc, d_from, d_to),
        )
        agg_map = {str(r["campaign_id"]): r for r in agg_rows}

        all_cids = sorted(set(settings_map.keys()) | set(agg_map.keys()))
        items: list[dict[str, Any]] = []
        q = (search or "").strip().lower()
        st = (state or "").strip().upper()
        pl = (product_line or "").strip()
        pa = (parent_asin or "").strip()

        for cid in all_cids:
            s = settings_map.get(cid, {})
            a = agg_map.get(cid, {})
            name = str(s.get("campaign_name") or a.get("campaign_name") or cid)
            c_state = str(s.get("state") or "ENABLED").upper()
            c_tags = tags.get(cid, {"parent_asins": [], "product_lines": [], "asins": []})

            if q and q not in name.lower() and q not in cid.lower():
                continue
            if st and st != "ALL" and c_state != st:
                continue
            if pl and pl not in c_tags["product_lines"]:
                continue
            if pa and pa not in c_tags["parent_asins"]:
                continue

            metrics = compute_derived_metrics(a or _EMPTY_METRICS)
            items.append(
                {
                    "campaign_id": cid,
                    "campaign_name": name,
                    "country_code": cc,
                    "ad_product": str(s.get("ad_product") or "FULL_FUNNEL"),
                    "state": c_state,
                    "delivery_status": str(s.get("delivery_status") or ""),
                    "budget_amount": _to_float(s.get("budget_amount")) if s.get("budget_amount") is not None else None,
                    "budget_type": str(s.get("budget_type") or ""),
                    "budget_currency": str(s.get("budget_currency") or a.get("budget_currency") or "USD"),
                    "start_date": str(s.get("start_date") or ""),
                    "end_date": str(s.get("end_date") or ""),
                    "goal": str(s.get("goal") or ""),
                    "bidding_strategy": str(s.get("bidding_strategy") or ""),
                    "product_lines": c_tags["product_lines"],
                    "parent_asins": c_tags["parent_asins"],
                    "asin_count": len(c_tags["asins"]),
                    **metrics,
                }
            )

        items.sort(key=lambda x: (-x["total_cost"], -x["sales"], x["campaign_name"]))
        return {
            "country_code": cc,
            "start_date": d_from,
            "end_date": d_to,
            "total": len(items),
            "items": items,
        }

    def get_summary(
        self,
        *,
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        state: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
    ) -> dict[str, Any]:
        cc = country_code.strip().upper()
        d_from, d_to = self._resolve_date_range(cc, start_date, end_date)
        camp_res = self.list_campaigns(
            country_code=cc,
            start_date=d_from,
            end_date=d_to,
            search=search,
            state=state,
            product_line=product_line,
            parent_asin=parent_asin,
        )
        matched_cids = [c["campaign_id"] for c in camp_res["items"]]

        totals_raw = dict(_EMPTY_METRICS)
        for item in camp_res["items"]:
            for k in _EMPTY_METRICS:
                totals_raw[k] += item.get(k, 0) or 0
        totals = compute_derived_metrics(totals_raw)

        series: list[dict[str, Any]] = []
        if matched_cids:
            placeholders = ",".join(["%s"] * len(matched_cids))
            daily_rows = self._fetchall(
                f"""
                SELECT report_date,
                       SUM(impressions) AS impressions,
                       SUM(viewable_impressions) AS viewable_impressions,
                       SUM(clicks) AS clicks,
                       SUM(total_cost) AS total_cost,
                       SUM(sales) AS sales,
                       SUM(long_term_sales) AS long_term_sales,
                       SUM(purchases) AS purchases,
                       SUM(units_sold) AS units_sold,
                       SUM(detail_page_views) AS detail_page_views,
                       SUM(add_to_cart) AS add_to_cart,
                       SUM(branded_searches) AS branded_searches,
                       SUM(brand_store_page_views) AS brand_store_page_views,
                       SUM(new_to_brand_purchases) AS new_to_brand_purchases,
                       SUM(new_to_brand_sales) AS new_to_brand_sales
                FROM ffc_daily_campaign_reports
                WHERE country_code = %s
                  AND report_date BETWEEN %s AND %s
                  AND campaign_id IN ({placeholders})
                GROUP BY report_date
                ORDER BY report_date ASC
                """,
                (cc, d_from, d_to, *matched_cids),
            )
            for dr in daily_rows:
                series.append({"date": str(dr["report_date"])[:10], **compute_derived_metrics(dr)})

        # Available filter options across full range
        asin_meta = self._asin_meta_map(cc)
        all_tags = self._campaign_asin_tags(cc, d_from, d_to, asin_meta)
        all_lines = sorted({pl for v in all_tags.values() for pl in v["product_lines"]})
        all_parents_set = {pa for v in all_tags.values() for pa in v["parent_asins"]}
        parent_options = []
        for pa in sorted(all_parents_set):
            if pa == BRAND_OR_MULTI_KEY:
                parent_options.append({"parent_asin": pa, "label": BRAND_OR_MULTI_LABEL, "product_line": BRAND_OR_MULTI_LINE})
            else:
                pl_match = next((m["product_line"] for m in asin_meta.values() if m["parent_asin"] == pa), "未分组")
                parent_options.append({"parent_asin": pa, "label": f"{pa} ({pl_match})", "product_line": pl_match})

        last_sync = self._fetchone(
            "SELECT MAX(synced_at) AS last_synced_at FROM ffc_daily_campaign_reports WHERE country_code = %s",
            (cc,),
        )
        return {
            "country_code": cc,
            "countries": RESERVED_COUNTRIES,
            "start_date": d_from,
            "end_date": d_to,
            "campaign_count": camp_res["total"],
            "totals": totals,
            "series": series,
            "filter_options": {
                "product_lines": all_lines,
                "parent_asins": parent_options,
            },
            "last_synced_at": str(last_sync["last_synced_at"]) if last_sync and last_sync.get("last_synced_at") else None,
        }

    def list_parent_asins(
        self,
        *,
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
    ) -> dict[str, Any]:
        cc = country_code.strip().upper()
        d_from, d_to = self._resolve_date_range(cc, start_date, end_date)
        asin_meta = self._asin_meta_map(cc)

        rows = self._fetchall(
            """
            SELECT advertised_asin,
                   MAX(advertised_sku) AS advertised_sku,
                   MAX(is_brand_or_multi) AS is_brand_or_multi,
                   campaign_id,
                   MAX(campaign_name) AS campaign_name,
                   SUM(impressions) AS impressions,
                   SUM(viewable_impressions) AS viewable_impressions,
                   SUM(clicks) AS clicks,
                   SUM(total_cost) AS total_cost,
                   SUM(sales) AS sales,
                   SUM(long_term_sales) AS long_term_sales,
                   SUM(purchases) AS purchases,
                   SUM(units_sold) AS units_sold,
                   SUM(detail_page_views) AS detail_page_views,
                   SUM(add_to_cart) AS add_to_cart,
                   SUM(new_to_brand_purchases) AS new_to_brand_purchases,
                   SUM(new_to_brand_sales) AS new_to_brand_sales
            FROM ffc_daily_advertised_product_reports
            WHERE country_code = %s AND report_date BETWEEN %s AND %s
            GROUP BY advertised_asin, campaign_id
            """,
            (cc, d_from, d_to),
        )

        groups: dict[str, dict[str, Any]] = {}
        for r in rows:
            asin = str(r.get("advertised_asin") or "").strip()
            is_bm = bool(r.get("is_brand_or_multi")) or not asin
            if is_bm:
                p_key = BRAND_OR_MULTI_KEY
                p_label = BRAND_OR_MULTI_LABEL
                p_line = BRAND_OR_MULTI_LINE
                sku = ""
                title = "品牌级/多产品全流域广告（无单一推广 ASIN）"
                img = ""
            else:
                meta = asin_meta.get(asin, {})
                p_key = meta.get("parent_asin") or asin
                p_line = meta.get("product_line") or "未分组"
                p_label = p_key
                sku = str(r.get("advertised_sku") or meta.get("msku") or "")
                title = str(meta.get("title") or "")
                img = str(meta.get("image_url") or "")

            grp = groups.setdefault(
                p_key,
                {
                    "parent_asin": p_key,
                    "parent_label": p_label,
                    "product_line": p_line,
                    "is_brand_or_multi": is_bm,
                    "image_url": img,
                    "raw_totals": dict(_EMPTY_METRICS),
                    "children": {},
                    "campaigns": {},
                },
            )
            if not grp["image_url"] and img:
                grp["image_url"] = img

            for k in ("impressions", "viewable_impressions", "clicks", "total_cost", "sales", "long_term_sales",
                      "purchases", "units_sold", "detail_page_views", "add_to_cart", "new_to_brand_purchases", "new_to_brand_sales"):
                grp["raw_totals"][k] += _to_float(r.get(k)) if "cost" in k or "sales" in k else _to_int(r.get(k))

            child_key = asin or BRAND_OR_MULTI_KEY
            ch = grp["children"].setdefault(
                child_key,
                {
                    "asin": asin,
                    "display_asin": "—" if is_bm else asin,
                    "sku": sku,
                    "title": title,
                    "image_url": img,
                    "is_brand_or_multi": is_bm,
                    "raw_totals": dict(_EMPTY_METRICS),
                    "campaign_ids": set(),
                },
            )
            ch["campaign_ids"].add(str(r["campaign_id"]))
            for k in ("impressions", "viewable_impressions", "clicks", "total_cost", "sales", "long_term_sales",
                      "purchases", "units_sold", "detail_page_views", "add_to_cart", "new_to_brand_purchases", "new_to_brand_sales"):
                ch["raw_totals"][k] += _to_float(r.get(k)) if "cost" in k or "sales" in k else _to_int(r.get(k))

            cid = str(r["campaign_id"])
            cp = grp["campaigns"].setdefault(
                cid,
                {
                    "campaign_id": cid,
                    "campaign_name": str(r.get("campaign_name") or cid),
                    "raw_totals": dict(_EMPTY_METRICS),
                },
            )
            for k in ("impressions", "viewable_impressions", "clicks", "total_cost", "sales", "long_term_sales",
                      "purchases", "units_sold", "detail_page_views", "add_to_cart", "new_to_brand_purchases", "new_to_brand_sales"):
                cp["raw_totals"][k] += _to_float(r.get(k)) if "cost" in k or "sales" in k else _to_int(r.get(k))

        q = (search or "").strip().lower()
        pl_filter = (product_line or "").strip()
        pa_filter = (parent_asin or "").strip()

        items: list[dict[str, Any]] = []
        for grp in groups.values():
            if pl_filter and grp["product_line"] != pl_filter:
                continue
            if pa_filter and grp["parent_asin"] != pa_filter:
                continue
            children_list = []
            for ch in grp["children"].values():
                children_list.append(
                    {
                        "asin": ch["asin"],
                        "display_asin": ch["display_asin"],
                        "sku": ch["sku"],
                        "title": ch["title"],
                        "image_url": ch["image_url"],
                        "is_brand_or_multi": ch["is_brand_or_multi"],
                        "campaign_count": len(ch["campaign_ids"]),
                        **compute_derived_metrics(ch["raw_totals"]),
                    }
                )
            children_list.sort(key=lambda x: (-x["total_cost"], -x["sales"], x["display_asin"]))

            campaigns_list = [
                {
                    "campaign_id": cp["campaign_id"],
                    "campaign_name": cp["campaign_name"],
                    **compute_derived_metrics(cp["raw_totals"]),
                }
                for cp in grp["campaigns"].values()
            ]
            campaigns_list.sort(key=lambda x: (-x["total_cost"], -x["sales"]))

            if q:
                haystack = " ".join(
                    [grp["parent_asin"], grp["parent_label"], grp["product_line"]]
                    + [c["asin"] + " " + c["sku"] + " " + c["title"] for c in children_list]
                ).lower()
                if q not in haystack:
                    continue

            items.append(
                {
                    "parent_asin": grp["parent_asin"],
                    "parent_label": grp["parent_label"],
                    "product_line": grp["product_line"],
                    "is_brand_or_multi": grp["is_brand_or_multi"],
                    "image_url": grp["image_url"],
                    "child_count": len(children_list),
                    "campaign_count": len(campaigns_list),
                    **compute_derived_metrics(grp["raw_totals"]),
                    "children": children_list,
                    "campaigns": campaigns_list,
                }
            )

        items.sort(key=lambda x: (1 if x["is_brand_or_multi"] else 0, -x["total_cost"], -x["sales"], x["parent_asin"]))
        return {
            "country_code": cc,
            "start_date": d_from,
            "end_date": d_to,
            "total": len(items),
            "items": items,
        }

    def _campaign_active_asins(self, country_code: str, campaign_id: str) -> set[str]:
        rows = self._fetchall(
            """
            SELECT DISTINCT asin
            FROM ffc_campaign_product_assets
            WHERE country_code = %s AND campaign_id = %s AND asin <> '' AND asin <> '__BRAND_LOGO__'
            """,
            (country_code, campaign_id),
        )
        return {str(r["asin"]).strip() for r in rows if r.get("asin")}

    def list_campaign_advertised_products(
        self,
        campaign_id: str,
        *,
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
        promo_status: str = "all",
    ) -> dict[str, Any]:
        cc = country_code.strip().upper()
        d_from, d_to = self._resolve_date_range(cc, start_date, end_date)
        asin_meta = self._asin_meta_map(cc)
        active_asins = self._campaign_active_asins(cc, campaign_id)
        status_filter = (promo_status or "all").strip().lower()

        rows = self._fetchall(
            """
            SELECT advertised_asin,
                   MAX(advertised_sku) AS advertised_sku,
                   MAX(is_brand_or_multi) AS is_brand_or_multi,
                   MAX(budget_currency) AS budget_currency,
                   SUM(impressions) AS impressions,
                   SUM(viewable_impressions) AS viewable_impressions,
                   SUM(clicks) AS clicks,
                   SUM(total_cost) AS total_cost,
                   SUM(sales) AS sales,
                   SUM(long_term_sales) AS long_term_sales,
                   SUM(purchases) AS purchases,
                   SUM(units_sold) AS units_sold,
                   SUM(detail_page_views) AS detail_page_views,
                   SUM(add_to_cart) AS add_to_cart,
                   SUM(new_to_brand_purchases) AS new_to_brand_purchases,
                   SUM(new_to_brand_sales) AS new_to_brand_sales
            FROM ffc_daily_advertised_product_reports
            WHERE country_code = %s AND campaign_id = %s AND report_date BETWEEN %s AND %s
            GROUP BY advertised_asin
            """,
            (cc, campaign_id, d_from, d_to),
        )
        q = (search or "").strip().lower()
        items: list[dict[str, Any]] = []
        for r in rows:
            asin = str(r.get("advertised_asin") or "").strip()
            is_bm = bool(r.get("is_brand_or_multi")) or not asin
            meta = asin_meta.get(asin, {}) if asin else {}
            display_asin = "—" if is_bm else asin
            sku = "" if is_bm else str(r.get("advertised_sku") or meta.get("msku") or "")
            title = "品牌级/多产品广告" if is_bm else str(meta.get("title") or "")
            parent_asin_val = BRAND_OR_MULTI_KEY if is_bm else str(meta.get("parent_asin") or asin)
            product_line_val = BRAND_OR_MULTI_LINE if is_bm else str(meta.get("product_line") or "未分组")
            if product_line and product_line_val != product_line:
                continue
            if parent_asin and parent_asin_val != parent_asin:
                continue
            if q and q not in f"{display_asin} {sku} {title} {parent_asin_val} {product_line_val}".lower():
                continue
            if is_bm:
                is_active: bool | None = None
                p_status = "品牌/多产品"
            elif asin in active_asins:
                is_active = True
                p_status = "在投"
            else:
                is_active = False
                p_status = "已暂停/移除"
            if status_filter == "active" and is_active is not True:
                continue
            if status_filter == "inactive" and is_active is not False:
                continue
            items.append(
                {
                    "asin": asin,
                    "display_asin": display_asin,
                    "sku": sku,
                    "title": title,
                    "image_url": "" if is_bm else str(meta.get("image_url") or ""),
                    "parent_asin": parent_asin_val,
                    "product_line": product_line_val,
                    "is_brand_or_multi": is_bm,
                    "is_currently_active": is_active,
                    "promotion_status": p_status,
                    "budget_currency": str(r.get("budget_currency") or "USD"),
                    **compute_derived_metrics(r),
                }
            )
        items.sort(key=lambda x: (0 if x["is_brand_or_multi"] else 1, -x["total_cost"], -x["sales"]))
        return {
            "campaign_id": campaign_id,
            "country_code": cc,
            "start_date": d_from,
            "end_date": d_to,
            "total": len(items),
            "active_advertised_total": len(active_asins),
            "items": items,
        }

    def list_campaign_converted_products(
        self,
        campaign_id: str,
        *,
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
    ) -> dict[str, Any]:
        cc = country_code.strip().upper()
        d_from, d_to = self._resolve_date_range(cc, start_date, end_date)
        asin_meta = self._asin_meta_map(cc)

        rows = self._fetchall(
            """
            SELECT converted_asin,
                   MAX(product_relevance) AS product_relevance,
                   MAX(budget_currency) AS budget_currency,
                   SUM(sales) AS sales,
                   SUM(sales_from_clicks) AS sales_from_clicks,
                   SUM(purchases) AS purchases,
                   SUM(purchases_from_clicks) AS purchases_from_clicks,
                   SUM(units_sold) AS units_sold,
                   SUM(detail_page_views) AS detail_page_views,
                   SUM(new_to_brand_purchases) AS new_to_brand_purchases,
                   SUM(new_to_brand_sales) AS new_to_brand_sales
            FROM ffc_daily_converted_product_reports
            WHERE country_code = %s AND campaign_id = %s AND report_date BETWEEN %s AND %s
            GROUP BY converted_asin
            """,
            (cc, campaign_id, d_from, d_to),
        )
        q = (search or "").strip().lower()
        items: list[dict[str, Any]] = []
        for r in rows:
            asin = str(r.get("converted_asin") or "").strip()
            meta = asin_meta.get(asin, {}) if asin else {}
            display_asin = asin or "—"
            sku = str(meta.get("msku") or "")
            title = str(meta.get("title") or "")
            parent_asin_val = str(meta.get("parent_asin") or asin)
            product_line_val = str(meta.get("product_line") or "未分组")
            if product_line and product_line_val != product_line:
                continue
            if parent_asin and parent_asin_val != parent_asin:
                continue
            if q and q not in f"{display_asin} {sku} {title} {parent_asin_val} {product_line_val}".lower():
                continue
            sales = round(_to_float(r.get("sales")), 2)
            purchases = _to_int(r.get("purchases"))
            ntb_purchases = _to_int(r.get("new_to_brand_purchases"))
            ntb_sales = round(_to_float(r.get("new_to_brand_sales")), 2)
            items.append(
                {
                    "asin": asin,
                    "display_asin": display_asin,
                    "sku": sku,
                    "title": title,
                    "image_url": str(meta.get("image_url") or ""),
                    "parent_asin": parent_asin_val,
                    "product_line": product_line_val,
                    "product_relevance": str(r.get("product_relevance") or ""),
                    "budget_currency": str(r.get("budget_currency") or "USD"),
                    "sales": sales,
                    "sales_from_clicks": round(_to_float(r.get("sales_from_clicks")), 2),
                    "purchases": purchases,
                    "purchases_from_clicks": _to_int(r.get("purchases_from_clicks")),
                    "units_sold": _to_int(r.get("units_sold")),
                    "detail_page_views": _to_int(r.get("detail_page_views")),
                    "new_to_brand_purchases": ntb_purchases,
                    "new_to_brand_sales": ntb_sales,
                    "ntb_purchase_rate": _safe_div(ntb_purchases, purchases, 1.0, 4),
                    "ntb_sales_rate": _safe_div(ntb_sales, sales, 1.0, 4),
                }
            )
        items.sort(key=lambda x: (-x["sales"], -x["purchases"], x["display_asin"]))
        return {
            "campaign_id": campaign_id,
            "country_code": cc,
            "start_date": d_from,
            "end_date": d_to,
            "total": len(items),
            "items": items,
        }

    def list_campaign_products(
        self,
        campaign_id: str,
        *,
        scope: str = "all",
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
        promo_status: str = "all",
    ) -> dict[str, Any]:
        mode = (scope or "all").strip().lower()
        status_filter = (promo_status or "all").strip().lower()
        adv = self.list_campaign_advertised_products(
            campaign_id,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            product_line=product_line,
            parent_asin=parent_asin,
            promo_status=status_filter if mode != "converted" else "all",
        )
        conv = self.list_campaign_converted_products(
            campaign_id,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            product_line=product_line,
            parent_asin=parent_asin,
        )
        if mode == "advertised":
            return {
                **adv,
                "scope": "advertised",
                "advertised_total": adv["total"],
                "converted_total": conv["total"],
                "active_advertised_total": adv["active_advertised_total"],
            }
        if mode == "converted":
            return {
                **conv,
                "scope": "converted",
                "advertised_total": adv["total"],
                "converted_total": conv["total"],
                "active_advertised_total": adv["active_advertised_total"],
            }

        merged: dict[str, dict[str, Any]] = {}
        for r in adv["items"]:
            key = BRAND_OR_MULTI_KEY if r["is_brand_or_multi"] else r["asin"]
            merged[key] = {
                "asin": r["asin"],
                "display_asin": r["display_asin"],
                "sku": r["sku"],
                "title": r["title"],
                "image_url": r["image_url"],
                "parent_asin": r["parent_asin"],
                "product_line": r["product_line"],
                "is_brand_or_multi": r["is_brand_or_multi"],
                "is_currently_active": r["is_currently_active"],
                "promotion_status": r["promotion_status"],
                "product_type": "推广",
                "product_type_code": "advertised",
                "impressions": r["impressions"],
                "clicks": r["clicks"],
                "ctr": r["ctr"],
                "total_cost": r["total_cost"],
                "cpc": r["cpc"],
                "sales": r["sales"],
                "purchases": r["purchases"],
                "roas": r["roas"],
                "acos": r["acos"],
                "converted_sales": 0.0,
                "converted_purchases": 0,
                "converted_units_sold": 0,
                "converted_ntb_purchases": 0,
                "converted_ntb_sales": 0.0,
                "product_relevance": "",
            }

        for c in conv["items"]:
            key = c["asin"] or "__CONV_EMPTY__"
            existing = merged.get(key)
            if existing is not None and not existing["is_brand_or_multi"]:
                existing["product_type"] = "推广+转化"
                existing["product_type_code"] = "both"
                existing["converted_sales"] = c["sales"]
                existing["converted_purchases"] = c["purchases"]
                existing["converted_units_sold"] = c["units_sold"]
                existing["converted_ntb_purchases"] = c["new_to_brand_purchases"]
                existing["converted_ntb_sales"] = c["new_to_brand_sales"]
                existing["product_relevance"] = c["product_relevance"]
            else:
                merged[key] = {
                    "asin": c["asin"],
                    "display_asin": c["display_asin"],
                    "sku": c["sku"],
                    "title": c["title"],
                    "image_url": c["image_url"],
                    "parent_asin": c["parent_asin"],
                    "product_line": c["product_line"],
                    "is_brand_or_multi": False,
                    "is_currently_active": None,
                    "promotion_status": "—",
                    "product_type": "转化",
                    "product_type_code": "converted",
                    "impressions": 0,
                    "clicks": 0,
                    "ctr": None,
                    "total_cost": 0.0,
                    "cpc": None,
                    "sales": 0.0,
                    "purchases": 0,
                    "roas": None,
                    "acos": None,
                    "converted_sales": c["sales"],
                    "converted_purchases": c["purchases"],
                    "converted_units_sold": c["units_sold"],
                    "converted_ntb_purchases": c["new_to_brand_purchases"],
                    "converted_ntb_sales": c["new_to_brand_sales"],
                    "product_relevance": c["product_relevance"],
                }

        items = list(merged.values())
        if status_filter == "active":
            items = [x for x in items if x.get("is_currently_active") is True]
        elif status_filter == "inactive":
            items = [x for x in items if x.get("is_currently_active") is False]
        items.sort(
            key=lambda x: (
                0 if x["is_brand_or_multi"] else 1,
                -(x["total_cost"] or 0.0),
                -(x["converted_sales"] or x["sales"] or 0.0),
                x["display_asin"],
            )
        )
        return {
            "campaign_id": campaign_id,
            "scope": "all",
            "country_code": adv["country_code"],
            "start_date": adv["start_date"],
            "end_date": adv["end_date"],
            "total": len(items),
            "all_total": len(items),
            "advertised_total": adv["total"],
            "converted_total": conv["total"],
            "active_advertised_total": adv["active_advertised_total"],
            "items": items,
        }

    def get_campaign_detail(
        self,
        campaign_id: str,
        *,
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any] | None:
        cc = country_code.strip().upper()
        d_from, d_to = self._resolve_date_range(cc, start_date, end_date)
        camp_res = self.list_campaigns(country_code=cc, start_date=d_from, end_date=d_to)
        campaign = next((c for c in camp_res["items"] if c["campaign_id"] == campaign_id), None)
        if campaign is None:
            return None

        daily_rows = self._fetchall(
            """
            SELECT report_date,
                   SUM(impressions) AS impressions,
                   SUM(viewable_impressions) AS viewable_impressions,
                   SUM(clicks) AS clicks,
                   SUM(total_cost) AS total_cost,
                   SUM(sales) AS sales,
                   SUM(long_term_sales) AS long_term_sales,
                   SUM(purchases) AS purchases,
                   SUM(units_sold) AS units_sold,
                   SUM(detail_page_views) AS detail_page_views,
                   SUM(add_to_cart) AS add_to_cart,
                   SUM(branded_searches) AS branded_searches,
                   SUM(brand_store_page_views) AS brand_store_page_views,
                   SUM(new_to_brand_purchases) AS new_to_brand_purchases,
                   SUM(new_to_brand_sales) AS new_to_brand_sales
            FROM ffc_daily_campaign_reports
            WHERE country_code = %s AND campaign_id = %s AND report_date BETWEEN %s AND %s
            GROUP BY report_date
            ORDER BY report_date ASC
            """,
            (cc, campaign_id, d_from, d_to),
        )
        series = [{"date": str(r["report_date"])[:10], **compute_derived_metrics(r)} for r in daily_rows]

        adv = self.list_campaign_advertised_products(campaign_id, country_code=cc, start_date=d_from, end_date=d_to)
        conv = self.list_campaign_converted_products(campaign_id, country_code=cc, start_date=d_from, end_date=d_to)
        all_prod = self.list_campaign_products(campaign_id, scope="all", country_code=cc, start_date=d_from, end_date=d_to)
        pl_set = sorted({x["product_line"] for x in all_prod["items"] if x.get("product_line")})
        pa_map: dict[str, dict[str, str]] = {}
        for x in all_prod["items"]:
            pa_key = x.get("parent_asin") or ""
            if not pa_key:
                continue
            if pa_key == BRAND_OR_MULTI_KEY:
                pa_map[pa_key] = {"parent_asin": pa_key, "label": BRAND_OR_MULTI_LABEL, "product_line": BRAND_OR_MULTI_LINE}
            else:
                pa_map[pa_key] = {"parent_asin": pa_key, "label": f"{pa_key} ({x.get('product_line') or '未分组'})", "product_line": x.get("product_line") or "未分组"}

        assets = self._fetchall(
            """
            SELECT p.asin, p.marketplace_code, p.asset_id, p.asset_version,
                   c.asset_name, c.asset_sub_types_json, c.asset_status, c.file_url, c.width, c.height
            FROM ffc_campaign_product_assets p
            LEFT JOIN ffc_creative_assets c
              ON p.asset_id = c.asset_id AND p.asset_version = c.asset_version
            WHERE p.country_code = %s AND p.campaign_id = %s
            ORDER BY p.asin ASC, p.asset_id ASC
            """,
            (cc, campaign_id),
        )
        targets = self._fetchall(
            """
            SELECT target_id, ad_group_id, target_level, negative, expression_type, match_type, target_value, state
            FROM ffc_targeting_settings
            WHERE country_code = %s AND campaign_id = %s
            ORDER BY negative DESC, target_value ASC
            """,
            (cc, campaign_id),
        )
        raw_row = self._fetchone(
            "SELECT raw_json FROM ffc_campaign_settings WHERE country_code = %s AND campaign_id = %s",
            (cc, campaign_id),
        )
        raw_cfg: dict[str, Any] = {}
        if raw_row and raw_row.get("raw_json"):
            try:
                raw_cfg = json.loads(raw_row["raw_json"])
            except Exception:
                raw_cfg = {}
        opts = raw_cfg.get("optimizations") or {}
        goal_settings = opts.get("goalSettings") or {}
        bid_settings = opts.get("bidSettings") or {}

        asin_meta = self._asin_meta_map(cc)
        active_prod_map: dict[str, dict[str, Any]] = {}
        creative_map: dict[tuple[str, str], dict[str, Any]] = {}
        brand_logos: list[dict[str, Any]] = []
        for a in assets:
            a_asin = str(a.get("asin") or "").strip()
            aid = str(a.get("asset_id") or "").strip()
            aver = str(a.get("asset_version") or "").strip()
            sub_types = str(a.get("asset_sub_types_json") or "")
            f_url = str(a.get("file_url") or "")
            is_video = ("VIDEO" in sub_types.upper()) or f_url.lower().endswith((".mp4", ".mov", ".webm"))
            media_type = "video" if is_video else "image"

            if a_asin == "__BRAND_LOGO__":
                if aid:
                    brand_logos.append(
                        {
                            "asset_id": aid,
                            "asset_version": aver,
                            "asset_name": str(a.get("asset_name") or aid),
                            "file_url": f_url,
                            "width": a.get("width"),
                            "height": a.get("height"),
                        }
                    )
                continue

            if a_asin:
                ap = active_prod_map.setdefault(
                    a_asin,
                    {
                        "asin": a_asin,
                        "sku": str((asin_meta.get(a_asin) or {}).get("msku") or ""),
                        "title": str((asin_meta.get(a_asin) or {}).get("title") or ""),
                        "image_url": str((asin_meta.get(a_asin) or {}).get("image_url") or ""),
                        "parent_asin": str((asin_meta.get(a_asin) or {}).get("parent_asin") or a_asin),
                        "product_line": str((asin_meta.get(a_asin) or {}).get("product_line") or "未分组"),
                        "asset_count": 0,
                    },
                )
                if aid:
                    ap["asset_count"] += 1
            if aid and (aid, aver) not in creative_map:
                creative_map[(aid, aver)] = {
                    "asset_id": aid,
                    "asset_version": aver,
                    "asset_name": str(a.get("asset_name") or aid),
                    "asset_status": str(a.get("asset_status") or ""),
                    "media_type": media_type,
                    "file_url": f_url,
                    "width": a.get("width"),
                    "height": a.get("height"),
                    "asin": a_asin,
                }

        asset_cfg = raw_cfg.get("assetSettings") or {}
        headlines = [str(h) for h in (asset_cfg.get("headlines") or []) if h]
        settings_obj = {
            "start_date": str(raw_cfg.get("startDateTime") or campaign.get("start_date") or "")[:10],
            "end_date": str(raw_cfg.get("endDateTime") or campaign.get("end_date") or "")[:10],
            "goal": str(goal_settings.get("goal") or campaign.get("goal") or "GROW_SALES"),
            "kpi": str(goal_settings.get("kpi") or "ROAS"),
            "roas_threshold": goal_settings.get("kpiValue"),
            "bid_strategy": str(bid_settings.get("bidStrategy") or campaign.get("bidding_strategy") or "SALES_DOWN_ONLY"),
            "active_products": sorted(active_prod_map.values(), key=lambda x: (x["product_line"], x["asin"])),
            "creative_assets": list(creative_map.values()),
            "brand_logos": brand_logos,
            "headlines": headlines,
        }
        return {
            "campaign": campaign,
            "settings": settings_obj,
            "start_date": d_from,
            "end_date": d_to,
            "series": series,
            "advertised_products_preview": adv["items"][:8],
            "advertised_products_total": adv["total"],
            "active_advertised_total": adv["active_advertised_total"],
            "converted_products_preview": conv["items"][:8],
            "converted_products_total": conv["total"],
            "all_products_total": all_prod["total"],
            "filter_options": {
                "product_lines": pl_set,
                "parent_asins": [pa_map[k] for k in sorted(pa_map.keys())],
            },
            "product_assets": assets,
            "targets": targets,
        }

    def search_catalog_asins(self, *, country_code: str = "US", q: str = "", limit: int = 30) -> list[dict[str, Any]]:
        cc = country_code.strip().upper()
        asin_meta = self._asin_meta_map(cc)
        needle = (q or "").strip().lower()
        out: list[dict[str, Any]] = []
        for asin, meta in asin_meta.items():
            hay = f"{asin} {meta.get('msku','')} {meta.get('parent_asin','')} {meta.get('product_line','')} {meta.get('title','')}".lower()
            if needle and needle not in hay:
                continue
            out.append(meta)
            if len(out) >= limit:
                break
        out.sort(key=lambda x: (x.get("product_line", ""), x.get("asin", "")))
        return out

    def export_csv(
        self,
        *,
        view: str = "campaigns",
        campaign_id: str | None = None,
        scope: str = "all",
        country_code: str = "US",
        start_date: str | None = None,
        end_date: str | None = None,
        search: str | None = None,
        state: str | None = None,
        product_line: str | None = None,
        parent_asin: str | None = None,
    ) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        if campaign_id:
            res = self.list_campaign_products(
                campaign_id,
                scope=scope,
                country_code=country_code,
                start_date=start_date,
                end_date=end_date,
                search=search,
                product_line=product_line,
                parent_asin=parent_asin,
            )
            if view == "parent_asins":
                groups: dict[str, dict[str, Any]] = {}
                for r in res["items"]:
                    pa = r.get("parent_asin") or r.get("display_asin") or ""
                    g = groups.setdefault(
                        pa,
                        {
                            "parent_label": BRAND_OR_MULTI_LABEL if r.get("is_brand_or_multi") else pa,
                            "product_line": r.get("product_line") or "",
                            "child_count": 0,
                            "impressions": 0,
                            "clicks": 0,
                            "total_cost": 0.0,
                            "sales": 0.0,
                            "purchases": 0,
                            "converted_sales": 0.0,
                            "converted_purchases": 0,
                        },
                    )
                    g["child_count"] += 1
                    g["impressions"] += _to_int(r.get("impressions"))
                    g["clicks"] += _to_int(r.get("clicks"))
                    g["total_cost"] += _to_float(r.get("total_cost"))
                    g["sales"] += _to_float(r.get("sales"))
                    g["purchases"] += _to_int(r.get("purchases"))
                    g["converted_sales"] += _to_float(r.get("converted_sales") if scope == "all" else r.get("sales"))
                    g["converted_purchases"] += _to_int(r.get("converted_purchases") if scope == "all" else r.get("purchases"))
                writer.writerow(["父体ASIN", "产品线", "子ASIN数", "展示量", "点击量", "总成本", "推广销售额", "购买量", "转化销售额"])
                for g in groups.values():
                    writer.writerow([
                        g["parent_label"], g["product_line"], g["child_count"],
                        g["impressions"], g["clicks"], round(g["total_cost"], 2),
                        round(g["sales"], 2), g["converted_purchases"], round(g["converted_sales"], 2),
                    ])
            else:
                writer.writerow(["ASIN", "SKU", "父体ASIN", "产品线", "商品类型", "展示量", "点击量", "总成本", "推广销售额", "转化购买量", "转化销售额", "相关性"])
                for r in res["items"]:
                    writer.writerow([
                        r.get("display_asin", ""),
                        r.get("sku", ""),
                        "—" if r.get("is_brand_or_multi") else r.get("parent_asin", ""),
                        r.get("product_line", ""),
                        r.get("product_type") or ("推广" if scope == "advertised" else "转化"),
                        r.get("impressions", 0),
                        r.get("clicks", 0),
                        r.get("total_cost", 0),
                        r.get("sales", 0),
                        r.get("converted_purchases") if scope == "all" else r.get("purchases", 0),
                        r.get("converted_sales") if scope == "all" else r.get("sales", 0),
                        r.get("product_relevance", ""),
                    ])
            return "\ufeff" + buf.getvalue()
        if view == "parent_asins":
            res = self.list_parent_asins(
                country_code=country_code,
                start_date=start_date,
                end_date=end_date,
                search=search,
                product_line=product_line,
                parent_asin=parent_asin,
            )
            writer.writerow(
                ["父体ASIN", "产品线", "子ASIN数", "关联活动数", "展示量", "可见展示量", "点击量", "CTR",
                 "总成本", "CPC", "销售额", "长期销售额", "购买量", "售出件数", "ROAS", "ACOS", "CPA",
                 "新客购买量", "新客销售额", "详情页浏览", "加购量"]
            )
            for r in res["items"]:
                writer.writerow(
                    [
                        r["parent_label"], r["product_line"], r["child_count"], r["campaign_count"],
                        r["impressions"], r["viewable_impressions"], r["clicks"], r["ctr"] or "",
                        r["total_cost"], r["cpc"] or "", r["sales"], r["long_term_sales"],
                        r["purchases"], r["units_sold"], r["roas"] or "", r["acos"] or "", r["cpa"] or "",
                        r["new_to_brand_purchases"], r["new_to_brand_sales"], r["detail_page_views"], r["add_to_cart"],
                    ]
                )
        else:
            res = self.list_campaigns(
                country_code=country_code,
                start_date=start_date,
                end_date=end_date,
                search=search,
                state=state,
                product_line=product_line,
                parent_asin=parent_asin,
            )
            writer.writerow(
                ["活动ID", "活动名称", "状态", "预算", "币种", "产品线", "父体ASIN数", "展示量", "可见展示量",
                 "点击量", "CTR", "总成本", "CPC", "销售额", "长期销售额", "购买量", "售出件数", "ROAS",
                 "ACOS", "CPA", "新客购买量", "新客销售额", "详情页浏览", "加购量", "品牌搜索量"]
            )
            for r in res["items"]:
                writer.writerow(
                    [
                        r["campaign_id"], r["campaign_name"], r["state"], r["budget_amount"] or "",
                        r["budget_currency"], ",".join(r["product_lines"]), len(r["parent_asins"]),
                        r["impressions"], r["viewable_impressions"], r["clicks"], r["ctr"] or "",
                        r["total_cost"], r["cpc"] or "", r["sales"], r["long_term_sales"],
                        r["purchases"], r["units_sold"], r["roas"] or "", r["acos"] or "", r["cpa"] or "",
                        r["new_to_brand_purchases"], r["new_to_brand_sales"], r["detail_page_views"],
                        r["add_to_cart"], r["branded_searches"],
                    ]
                )
        return "\ufeff" + buf.getvalue()

    def get_user_columns(self, username: str) -> list[str] | None:
        cs = self._get_catalog_store()
        if cs is None or not username:
            return None
        preset = cs.get_user_preset(username, preset_name="ffc_columns")
        if not preset:
            return None
        cols = preset.get("visible_cols")
        return list(cols) if isinstance(cols, list) and cols else None

    def save_user_columns(self, username: str, columns: list[str]) -> list[str]:
        clean = [str(c).strip() for c in (columns or []) if str(c).strip()]
        if not clean:
            raise ValueError("至少保留一列指标")
        cs = self._get_catalog_store()
        if cs is not None and username:
            saved = cs.save_user_preset(username, clean, {}, preset_name="ffc_columns")
            return list(saved.get("visible_cols") or clean)
        return clean


_DEFAULT_STORE: FfcStore | None = None


def default_ffc_store() -> FfcStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = FfcStore()
    return _DEFAULT_STORE
