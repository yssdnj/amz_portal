"""Read-only Promotion Catalog store backed directly by MySQL amazon_center (or SQLite in tests)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from io import BytesIO
import json
import math
import os
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Font
import pymysql
import pymysql.cursors

SUPPORTED_CATALOG_TYPES = (
    "STANDARD_COUPON",
    "BEST_DEAL",
    "LIGHTNING_DEAL",
    "FIXED_PRICE_DISCOUNT",
    "BUY_X_GET_Y",
)

_DEFAULT_SP_DB_CONFIG = Path(r"D:\python\amazon_sp_api\db_config.json")
_ALLOWED_SORT_KEYS = frozenset({
    "name", "status", "start_at", "end_at", "asin_count",
    "benefit", "purchase_requirements", "budget_config",
    "clips", "redemptions", "redemption_rate", "sales", "units_sold", "daily_units",
    "glance_views", "conversion", "budget_spent", "upfront_fee", "sales_fee_rate",
    "estimated_fee", "snapshot_date",
})
_NUMERIC_SORTS = frozenset({
    "asin_count", "sales", "units_sold", "daily_units", "glance_views", "conversion",
    "clips", "redemptions", "redemption_rate", "budget_spent", "upfront_fee", "sales_fee_rate",
    "estimated_fee",
})
_DATE_SORTS = frozenset({"start_at", "end_at", "snapshot_date"})


class PromotionCatalogUnavailableError(RuntimeError):
    """Raised when amazon_center database is not configured or unreachable."""


class PromotionCatalogNotFoundError(LookupError):
    """Raised when a requested promotion activity or snapshot is not found."""


def _load_mysql_promo_db_config() -> dict[str, Any]:
    host = os.environ.get("PORTAL_PROMO_DB_HOST")
    if host:
        return {
            "host": host,
            "port": int(os.environ.get("PORTAL_PROMO_DB_PORT", "3306")),
            "user": os.environ.get("PORTAL_PROMO_DB_USER", "root"),
            "password": os.environ.get("PORTAL_PROMO_DB_PASSWORD", ""),
            "database": os.environ.get("PORTAL_PROMO_DB_NAME", "amazon_center"),
            "charset": "utf8mb4",
            "cursorclass": pymysql.cursors.DictCursor,
            "connect_timeout": 5,
            "read_timeout": 15,
        }
    cfg_override = os.environ.get("PORTAL_PROMO_DB_CONFIG")
    cfg_path = Path(cfg_override) if cfg_override else _DEFAULT_SP_DB_CONFIG
    if cfg_path.is_file():
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        return {
            "host": raw.get("host", "127.0.0.1"),
            "port": int(raw.get("port", 3306)),
            "user": raw.get("user", "root"),
            "password": raw.get("password", ""),
            "database": raw.get("database", "amazon_center"),
            "charset": raw.get("charset", "utf8mb4"),
            "cursorclass": pymysql.cursors.DictCursor,
            "connect_timeout": 5,
            "read_timeout": 15,
        }
    raise PromotionCatalogUnavailableError(
        "未配置促销数据库（请设置 PORTAL_PROMO_DB_HOST 或 PORTAL_PROMO_DB_CONFIG）"
    )


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    return float(val)


def _to_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    return int(val)


def _parse_json(val: Any, default: Any) -> Any:
    if val is None:
        return default
    if isinstance(val, (dict, list)):
        return val
    if isinstance(val, (bytes, bytearray)):
        val = val.decode("utf-8", errors="replace")
    if isinstance(val, str):
        text = val.strip()
        if not text:
            return default
        try:
            return json.loads(text)
        except ValueError:
            return default
    return default


def _iso_utc(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%dT%H:%M:%SZ") if val.tzinfo is None else val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    text = str(val).strip()
    if not text:
        return None
    if " " in text and "T" not in text and "+" not in text and not text.endswith("Z"):
        return text.replace(" ", "T") + "Z"
    return text


def _date_str(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    return str(val).strip()[:10] or None


def _safe_cell(val: Any) -> Any:
    if isinstance(val, str) and val.startswith(("=", "+", "-", "@")):
        return "'" + val
    return val


def _missing_performance_reason(category: str | None) -> str:
    if category == "FIXED_PRICE_DISCOUNT":
        return "卖家版 SP-API 暂未提供 Fixed Price Discount 的活动归因销售表现；商品期间总销售不能替代。"
    return "暂无可靠关联的活动归因表现；缺失不代表零。"


def _parse_utc_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=UTC) if val.tzinfo is None else val.astimezone(UTC)
    text = str(val).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


_STATUS_MAP = {
    "RUNNING": "Running",
    "ACTIVE": "Running",
    "UPCOMING": "Upcoming",
    "SCHEDULED": "Upcoming",
    "ENDED": "Ended",
    "EXPIRED": "Ended",
    "COMPLETED": "Ended",
    "BUDGET_EXHAUSTED": "Ended",
    "CANCELED": "Canceled",
    "CANCELLED": "Canceled",
    "CANCELING": "Canceling",
    "CANCELLING": "Canceling",
    "FAILED": "Failed",
    "REJECTED": "Failed",
    "HAS_ISSUES": "Has Issues",
    "NEEDS_ATTENTION": "Has Issues",
    "NEEDS_YOUR_ATTENTION": "Has Issues",
    "SUPPRESSED": "Has Issues",
    "PROCESSING": "Processing",
    "PENDING": "Processing",
    "SUBMITTED": "Processing",
    "DRAFT": "Processing",
}


def _normalize_status(
    raw_status: str | None,
    end_at: Any = None,
    *,
    now_utc: datetime | None = None,
) -> str | None:
    if raw_status is None:
        return None
    raw_str = str(raw_status).strip()
    if not raw_str:
        return None
    key = raw_str.upper().replace(" ", "_")
    if key == "APPROVED":
        end_dt = _parse_utc_dt(end_at)
        ref_now = now_utc or datetime.now(UTC)
        if end_dt is not None and end_dt < ref_now:
            return "Ended"
        return "Upcoming"
    return _STATUS_MAP.get(key, raw_str)


def _readable_rule(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    parts: list[str] = []
    for k in sorted(obj.keys()):
        v = obj[k]
        if isinstance(v, dict):
            parts.append(f"{k}:{_readable_rule(v)}")
        else:
            parts.append(f"{k}:{v}")
    return " ".join(parts)


class PromotionCatalogStore:
    """Read-only Promotion Catalog store backed by MySQL amazon_center (or SQLite for tests)."""

    def __init__(
        self,
        *,
        sqlite_path: Path | str | None = None,
        mysql_config: dict[str, Any] | None = None,
        catalog_store: Any | None = None,
    ) -> None:
        self.sqlite_path = Path(sqlite_path) if sqlite_path is not None else None
        self.mysql_config = dict(mysql_config) if mysql_config else None
        self.catalog_store = catalog_store

    def _connect(self):
        if self.sqlite_path is not None:
            if not self.sqlite_path.exists():
                raise PromotionCatalogUnavailableError(f"SQLite 数据库不存在: {self.sqlite_path}")
            conn = sqlite3.connect(self.sqlite_path)
            conn.row_factory = sqlite3.Row
            return conn
        cfg = self.mysql_config or _load_mysql_promo_db_config()
        try:
            return pymysql.connect(**cfg)
        except Exception as exc:
            raise PromotionCatalogUnavailableError(f"无法连接促销数据库 amazon_center: {exc}") from None

    def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if self.sqlite_path is not None:
            q_sql = sql.replace("%s", "?")
            try:
                with self._connect() as conn:
                    rows = conn.execute(q_sql, params).fetchall()
                    return [dict(r) for r in rows]
            except sqlite3.Error as exc:
                raise PromotionCatalogUnavailableError(f"SQLite 查询失败: {exc}") from None
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    return [dict(r) for r in cur.fetchall()]
        except PromotionCatalogUnavailableError:
            raise
        except Exception as exc:
            raise PromotionCatalogUnavailableError(f"MySQL 查询失败: {exc}") from None

    def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        rows = self._fetchall(sql, params)
        return rows[0] if rows else None

    def _asin_meta_map(self) -> dict[str, dict[str, Any]]:
        if self.catalog_store is None:
            return {}
        try:
            res = self.catalog_store.query_skus(marketplace="US", limit=10000)
            items = res.get("items") or []
        except Exception:
            return {}
        mapping: dict[str, dict[str, Any]] = {}
        for r in items:
            asin = str(r.get("asin") or "").strip().upper()
            if not asin:
                continue
            existing = mapping.get(asin)
            if existing is None:
                mapping[asin] = {
                    "sku": str(r.get("msku") or r.get("sku") or "").strip() or None,
                    "product_line": str(r.get("product_line") or "").strip() or None,
                    "product_name": str(r.get("title") or r.get("product_name") or "").strip() or None,
                    "style_code": str(r.get("model_code") or r.get("product_line") or "").strip() or None,
                    "color": str(r.get("color") or "").strip() or None,
                    "size": str(r.get("size") or "").strip() or None,
                }
            else:
                pl = str(r.get("product_line") or "").strip()
                if pl and not existing.get("product_line"):
                    existing["product_line"] = pl
                for k_src, k_dst in (("model_code", "style_code"), ("color", "color"), ("size", "size")):
                    val = str(r.get(k_src) or "").strip()
                    if val and existing[k_dst] and existing[k_dst] != val:
                        existing[k_dst] = None
        return mapping

    def _latest_config(self, activity_id: int, snapshot_date: str | None = None) -> dict[str, Any] | None:
        if snapshot_date:
            return self._fetchone(
                """
                SELECT * FROM promotion_config_daily_snapshots
                WHERE activity_id = %s AND snapshot_date = %s
                LIMIT 1
                """,
                (activity_id, snapshot_date),
            )
        return self._fetchone(
            """
            SELECT * FROM promotion_config_daily_snapshots
            WHERE activity_id = %s
            ORDER BY snapshot_date DESC
            LIMIT 1
            """,
            (activity_id,),
        )

    def _latest_report(
        self,
        activity: dict[str, Any],
        observed_at_cutoff: Any = None,
    ) -> dict[str, Any] | None:
        target_id = activity["id"]
        api_pid = activity.get("api_promotion_id")
        if api_pid:
            linked = self._fetchone(
                """
                SELECT id FROM promotion_activities
                WHERE seller_account_key = %s
                  AND marketplace_id = %s
                  AND source_type IN ('COUPON', 'PROMOTION')
                  AND promotions_api_mapping_id = %s
                LIMIT 1
                """,
                (activity["seller_account_key"], activity["marketplace_id"], api_pid),
            )
            if linked:
                target_id = linked["id"]
        if observed_at_cutoff is not None:
            return self._fetchone(
                """
                SELECT * FROM promotion_daily_snapshots
                WHERE activity_id = %s AND observed_at_utc <= %s
                ORDER BY snapshot_date DESC
                LIMIT 1
                """,
                (target_id, observed_at_cutoff),
            )
        return self._fetchone(
            """
            SELECT * FROM promotion_daily_snapshots
            WHERE activity_id = %s
            ORDER BY snapshot_date DESC
            LIMIT 1
            """,
            (target_id,),
        )

    def _performance_fields(self, snapshot: dict[str, Any] | None) -> dict[str, Any]:
        if snapshot is None:
            return {
                "units_sold": None,
                "glance_views": None,
                "clips": None,
                "redemptions": None,
                "budget": None,
                "budget_spent": None,
                "budget_remaining": None,
                "budget_percentage_used": None,
                "sales": None,
                "sales_currency_code": None,
                "conversion": None,
                "metrics_source": None,
                "metrics_scope": None,
                "metrics_observed_at": None,
            }
        units = _to_int(snapshot.get("units_sold"))
        views = _to_int(snapshot.get("glance_views"))
        sales_raw = snapshot.get("sales") if snapshot.get("sales") is not None else snapshot.get("revenue")
        currency = snapshot.get("sales_currency_code") or snapshot.get("revenue_currency_code")
        return {
            "units_sold": units,
            "glance_views": views,
            "clips": _to_int(snapshot.get("clips")),
            "redemptions": _to_int(snapshot.get("redemptions")),
            "budget": _to_float(snapshot.get("budget")),
            "budget_spent": _to_float(snapshot.get("budget_spent")),
            "budget_remaining": _to_float(snapshot.get("budget_remaining")),
            "budget_percentage_used": _to_float(snapshot.get("budget_percentage_used")),
            "sales": _to_float(sales_raw),
            "sales_currency_code": currency,
            "conversion": round(units / views, 6) if units is not None and views else None,
            "metrics_source": "Reports API",
            "metrics_scope": "活动累计表现",
            "metrics_observed_at": _iso_utc(snapshot.get("observed_at_utc")),
        }

    def _load_order_attribution_summary(self) -> dict[int, dict[str, Any]]:
        try:
            rows = self._fetchall("SELECT * FROM promotion_order_attribution_summary")
        except PromotionCatalogUnavailableError:
            return {}
        return {int(r["activity_id"]): r for r in rows}

    def _load_order_attribution_asins(self, activity_id: int) -> dict[str, dict[str, Any]]:
        try:
            rows = self._fetchall(
                "SELECT * FROM promotion_order_attribution_asins WHERE activity_id = %s",
                (int(activity_id),),
            )
        except PromotionCatalogUnavailableError:
            return {}
        return {str(r["asin"]).strip().upper(): r for r in rows if r.get("asin")}

    def _order_promo_key(self, activity: dict[str, Any], category: str | None) -> str | None:
        if category == "STANDARD_COUPON" and activity.get("api_promotion_id"):
            return f"PLM-{activity['api_promotion_id']}"
        if category == "BUY_X_GET_Y" and activity.get("api_tracking_id"):
            return str(activity["api_tracking_id"])
        return None

    def _build_record(
        self,
        activity: dict[str, Any],
        config: dict[str, Any] | None,
        report: dict[str, Any] | None,
        asin_count: int | None,
        order_attr: dict[str, Any] | None = None,
        products: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        raw = _parse_json(config.get("raw_configuration"), {}) if config else {}
        schedule = raw.get("schedule") or {}
        fees = (raw.get("feeSnapshot") or {}).get("previewedFeeRates") or {}
        upfront = fees.get("upfrontFee") or {}
        variable = fees.get("variableFee") or {}
        benefit = raw.get("benefit") or {}
        item_issues = _parse_json(config.get("item_issues"), []) if config else []
        category = config["category"] if config else activity["activity_type"]
        selection_type = (raw.get("selection") or {}).get("type")
        start_at = schedule.get("startDate") or _iso_utc(activity.get("source_start_at_utc"))
        end_at = schedule.get("endDate") or _iso_utc(activity.get("source_end_at_utc"))
        raw_status = config.get("status") if config else (report.get("status") if report else None)

        perf = self._performance_fields(report)
        unavailable_reason = _missing_performance_reason(category) if report is None else None
        if report is None and order_attr is not None:
            perf.update(
                sales=round(_to_float(order_attr.get("sales")) or 0.0, 2),
                sales_currency_code="USD",
                units_sold=_to_int(order_attr.get("units_sold")),
                budget_spent=round(_to_float(order_attr.get("promo_discount")) or 0.0, 2),
                metrics_source="订单反算",
                metrics_scope="订单促销ID反算（不含取消单）",
                metrics_observed_at=_iso_utc(order_attr.get("updated_at_utc")),
            )
            unavailable_reason = None
        elif category == "STANDARD_COUPON" and perf.get("units_sold") is None and order_attr is not None:
            perf["units_sold"] = _to_int(order_attr.get("units_sold"))

        norm_status = _normalize_status(raw_status, end_at)
        duration_days: float | None = None
        st_dt = _parse_utc_dt(start_at)
        en_dt = _parse_utc_dt(end_at)
        if norm_status != "Upcoming" and st_dt is not None and en_dt is not None:
            eff_end = min(en_dt, datetime.now(UTC))
            if eff_end > st_dt:
                duration_days = round(max(1.0, (eff_end - st_dt).total_seconds() / 86400.0), 2)

        units_val = perf.get("units_sold")
        daily_units = (
            round(units_val / duration_days, 2)
            if (units_val is not None and duration_days is not None and duration_days > 0)
            else None
        )
        clips_val = perf.get("clips")
        redeem_val = perf.get("redemptions")
        redemption_rate = (
            round(redeem_val / clips_val, 6)
            if (redeem_val is not None and clips_val is not None and clips_val > 0)
            else None
        )

        upfront_amount = _to_float((upfront.get("rate") or {}).get("amount"))
        fee_freq = upfront.get("frequency")
        sales_rate = _to_float(variable.get("salesPercentage"))
        fee_cap = _to_float((variable.get("feeCapAmount") or {}).get("amount"))
        sales_val = perf.get("sales")

        est_upfront: float | None = None
        est_variable: float | None = None
        est_total_fee: float | None = None
        if norm_status == "Canceled" and (sales_val or 0.0) == 0.0 and (upfront_amount is not None or sales_rate is not None):
            est_upfront = 0.0
            est_variable = 0.0
            est_total_fee = 0.0
        elif upfront_amount is not None or sales_rate is not None:
            if upfront_amount is not None:
                if fee_freq == "DAILY" and st_dt is not None and en_dt is not None and en_dt > st_dt:
                    sched_days = max(1, math.ceil((en_dt - st_dt).total_seconds() / 86400.0))
                    est_upfront = round(upfront_amount * sched_days, 2)
                else:
                    est_upfront = round(upfront_amount, 2)
            if sales_rate is not None and sales_val is not None:
                raw_var = round(sales_val * sales_rate, 2)
                est_variable = min(raw_var, round(fee_cap, 2)) if fee_cap is not None else raw_var
            if (sales_rate is None or est_variable is not None) and (est_upfront is not None or est_variable is not None):
                est_total_fee = round((est_upfront or 0.0) + (est_variable or 0.0), 2)

        result = {
            "id": int(activity["id"]),
            "promotion_id": activity.get("api_promotion_id"),
            "tracking_id": activity.get("api_tracking_id"),
            "order_promo_key": self._order_promo_key(activity, category),
            "report_activity_id": activity.get("external_activity_id") if activity.get("source_type") != "CATALOG" else None,
            "name": raw.get("promotionTitle") or activity.get("activity_name"),
            "activity_type": category,
            "api_type": config.get("api_type") if config else None,
            "status": norm_status,
            "raw_status": raw_status,
            "start_at": start_at,
            "end_at": end_at,
            "duration_days": duration_days,
            "daily_units": daily_units,
            "redemption_rate": redemption_rate,
            "snapshot_date": _date_str(config.get("snapshot_date") if config else (report.get("snapshot_date") if report else None)),
            "observed_at": _iso_utc(config.get("observed_at_utc") if config else (report.get("observed_at_utc") if report else None)),
            "config_source": "Reports API（尚未关联配置）" if config is None else "Promotions API",
            "asin_count": None if selection_type == "CATALOG" else int(asin_count or 0),
            "products": products or [],
            "items_complete": bool(config.get("items_complete")) if config else False,
            "upfront_fee": upfront_amount,
            "fee_frequency": fee_freq,
            "sales_fee_rate": sales_rate,
            "fee_cap_amount": fee_cap,
            "estimated_upfront_fee": est_upfront,
            "estimated_variable_fee": est_variable,
            "estimated_fee": est_total_fee,
            "budget_config": raw.get("budget"),
            "benefit": benefit,
            "purchase_requirements": raw.get("purchaseRequirements"),
            "customer_segments": raw.get("customerSegments") or [],
            "issue_count": len(raw.get("issues") or []) + len(item_issues),
            **perf,
        }
        result["metrics_unavailable_reason"] = unavailable_reason
        return result

    def _collect_all_records(self) -> list[dict[str, Any]]:
        activities = self._fetchall("SELECT * FROM promotion_activities")
        if not activities:
            return []

        config_rows = self._fetchall(
            """
            SELECT c.* FROM promotion_config_daily_snapshots c
            INNER JOIN (
                SELECT activity_id, MAX(snapshot_date) AS max_date
                FROM promotion_config_daily_snapshots
                GROUP BY activity_id
            ) latest ON c.activity_id = latest.activity_id AND c.snapshot_date = latest.max_date
            """
        )
        config_by_aid = {int(r["activity_id"]): r for r in config_rows}

        report_rows = self._fetchall(
            """
            SELECT d.* FROM promotion_daily_snapshots d
            INNER JOIN (
                SELECT activity_id, MAX(snapshot_date) AS max_date
                FROM promotion_daily_snapshots
                GROUP BY activity_id
            ) latest ON d.activity_id = latest.activity_id AND d.snapshot_date = latest.max_date
            """
        )
        report_by_aid = {int(r["activity_id"]): r for r in report_rows}

        item_asins_by_cid: dict[int, set[str]] = {}
        for r in self._fetchall("SELECT DISTINCT config_snapshot_id, asin FROM promotion_item_config_daily_snapshots"):
            cid = int(r["config_snapshot_id"])
            asin = str(r.get("asin") or "").strip().upper()
            if asin:
                item_asins_by_cid.setdefault(cid, set()).add(asin)

        report_asins_by_rid: dict[int, set[str]] = {}
        for r in self._fetchall("SELECT DISTINCT activity_snapshot_id, asin FROM promotion_asin_daily_snapshots"):
            rid = int(r["activity_snapshot_id"])
            asin = str(r.get("asin") or "").strip().upper()
            if asin:
                report_asins_by_rid.setdefault(rid, set()).add(asin)

        catalog_meta = self._asin_meta_map()

        def _summarize_products(asins: set[str]) -> list[dict[str, Any]]:
            if not asins:
                return []
            counts: dict[str, int] = {}
            for a in asins:
                pl = (catalog_meta.get(a) or {}).get("product_line") or "未归类"
                counts[pl] = counts.get(pl, 0) + 1
            return [
                {"product": pl, "count": cnt}
                for pl, cnt in sorted(counts.items(), key=lambda kv: (kv[0] == "未归类", -kv[1], kv[0]))
            ]

        mapped_api_keys = {
            (r["seller_account_key"], r["marketplace_id"], r["api_promotion_id"])
            for r in activities
            if r.get("api_promotion_id")
        }
        report_by_mapping: dict[tuple[str, str, str], dict[str, Any]] = {}
        for act in activities:
            if act.get("source_type") in ("COUPON", "PROMOTION") and act.get("promotions_api_mapping_id"):
                rep = report_by_aid.get(int(act["id"]))
                if rep is not None:
                    report_by_mapping[(act["seller_account_key"], act["marketplace_id"], act["promotions_api_mapping_id"])] = rep

        order_attr_by_aid = self._load_order_attribution_summary()

        records: list[dict[str, Any]] = []
        for act in activities:
            aid = int(act["id"])
            config = config_by_aid.get(aid)
            mapping_id = act.get("promotions_api_mapping_id")
            if config is None and mapping_id and (act["seller_account_key"], act["marketplace_id"], mapping_id) in mapped_api_keys:
                continue
            if config is None and act.get("activity_type") not in ("BEST_DEAL", "LIGHTNING_DEAL"):
                continue
            category = config["category"] if config else act.get("activity_type")
            if category not in SUPPORTED_CATALOG_TYPES:
                continue

            report = None
            if act.get("api_promotion_id"):
                report = report_by_mapping.get((act["seller_account_key"], act["marketplace_id"], act["api_promotion_id"]))
            if report is None:
                report = report_by_aid.get(aid)

            if config is not None:
                asins_set = item_asins_by_cid.get(int(config["id"]), set())
                asin_count = len(asins_set)
            elif report is not None:
                asins_set = report_asins_by_rid.get(int(report["id"]), set())
                asin_count = len(asins_set)
            else:
                asins_set = set()
                asin_count = 0

            records.append(
                self._build_record(
                    act,
                    config,
                    report,
                    asin_count,
                    order_attr=order_attr_by_aid.get(aid),
                    products=_summarize_products(asins_set),
                )
            )
        return records

    def get_summary(self) -> dict[str, Any]:
        try:
            records = self._collect_all_records()
        except PromotionCatalogUnavailableError as exc:
            return {
                "online": False,
                "marketplace": "US",
                "counts": {category: 0 for category in SUPPORTED_CATALOG_TYPES},
                "total": 0,
                "latest_snapshot_date": None,
                "error": str(exc),
            }
        counts = {category: 0 for category in SUPPORTED_CATALOG_TYPES}
        latest_dates: list[str] = []
        for r in records:
            cat = r.get("activity_type")
            if cat in counts:
                counts[cat] += 1
            if r.get("snapshot_date"):
                latest_dates.append(str(r["snapshot_date"]))
        return {
            "online": True,
            "marketplace": "US",
            "counts": counts,
            "total": len(records),
            "latest_snapshot_date": max(latest_dates) if latest_dates else None,
        }

    def list_records(
        self,
        activity_type: str,
        *,
        page: int = 1,
        page_size: int = 25,
        query: str = "",
        status: str = "",
        sort: str = "end_at",
        direction: str = "desc",
    ) -> dict[str, Any]:
        norm_type = str(activity_type or "").strip().upper()
        if norm_type not in SUPPORTED_CATALOG_TYPES:
            raise ValueError(f"unsupported activity type: {activity_type}")
        if sort not in _ALLOWED_SORT_KEYS:
            raise ValueError(f"unsupported sort key: {sort}")
        if direction not in ("asc", "desc"):
            raise ValueError("direction must be asc or desc")

        all_records = self._collect_all_records()
        q = query.strip().lower()
        st = status.strip()
        filtered: list[dict[str, Any]] = []
        for rec in all_records:
            if rec["activity_type"] != norm_type:
                continue
            if q:
                hay = f"{rec.get('name') or ''} {rec.get('promotion_id') or rec.get('report_activity_id') or ''}".lower()
                if q not in hay:
                    continue
            if st:
                st_low = st.lower()
                rec_status = str(rec.get("status") or "").lower()
                rec_raw = str(rec.get("raw_status") or "").lower()
                if st_low != rec_status and st_low != rec_raw:
                    continue
            filtered.append(rec)

        reverse = direction == "desc"

        def _sort_key(row: dict[str, Any]):
            if sort in ("benefit", "budget_config", "purchase_requirements"):
                raw_obj = (row.get(sort) or {}).get("condition") if sort == "purchase_requirements" else row.get(sort)
                val = _readable_rule(raw_obj).lower()
                return (val == "", val)
            val = row.get(sort)
            if sort in _NUMERIC_SORTS:
                num = _to_float(val)
                return (1, 0.0) if num is None else (0, -num if reverse else num)
            if sort in _DATE_SORTS:
                text = str(val or "")
                if not text:
                    return (1, "")
                return (0, text)
            text = str(val or "").lower()
            return (1, "") if not text else (0, text)

        if sort in _NUMERIC_SORTS:
            filtered.sort(key=lambda r: (r["id"] if not reverse else -r["id"]))
            filtered.sort(key=_sort_key)
        else:
            filtered.sort(key=lambda r: r["id"], reverse=(sort == "end_at" and reverse))
            non_null = [r for r in filtered if not _sort_key(r)[0]]
            null_rows = [r for r in filtered if _sort_key(r)[0]]
            non_null.sort(key=lambda r: _sort_key(r)[1], reverse=reverse)
            filtered = non_null + null_rows

        start = (page - 1) * page_size
        end = start + page_size
        return {
            "total": len(filtered),
            "page": page,
            "page_size": page_size,
            "items": filtered[start:end],
        }

    def get_detail(self, activity_id: int, snapshot_date: str | None = None) -> dict[str, Any]:
        activity = self._fetchone("SELECT * FROM promotion_activities WHERE id = %s", (int(activity_id),))
        if activity is None:
            raise PromotionCatalogNotFoundError("activity not found")

        config = self._latest_config(int(activity_id), snapshot_date)
        if snapshot_date and config is None and activity.get("api_promotion_id"):
            raise PromotionCatalogNotFoundError("snapshot not found")
        if config is None and activity.get("activity_type") not in ("BEST_DEAL", "LIGHTNING_DEAL"):
            raise PromotionCatalogNotFoundError("activity not found")

        as_of = config.get("observed_at_utc") if (snapshot_date and config is not None) else None
        report = self._latest_report(activity, as_of)

        if config is not None:
            cnt_row = self._fetchone(
                "SELECT COUNT(DISTINCT asin) AS cnt FROM promotion_item_config_daily_snapshots WHERE config_snapshot_id = %s",
                (int(config["id"]),),
            )
            asin_count = int(cnt_row["cnt"]) if cnt_row else 0
        elif report is not None:
            cnt_row = self._fetchone(
                "SELECT COUNT(*) AS cnt FROM promotion_asin_daily_snapshots WHERE activity_snapshot_id = %s",
                (int(report["id"]),),
            )
            asin_count = int(cnt_row["cnt"]) if cnt_row else 0
        else:
            asin_count = 0

        order_attr = self._load_order_attribution_summary().get(int(activity_id))
        result = self._build_record(activity, config, report, asin_count, order_attr=order_attr)
        if snapshot_date and config is None:
            snap_report = self._fetchone(
                "SELECT * FROM promotion_daily_snapshots WHERE activity_id = %s AND snapshot_date = %s LIMIT 1",
                (int(activity_id), snapshot_date),
            )
            if snap_report is None:
                raise PromotionCatalogNotFoundError("snapshot not found")
            snap_raw_status = snap_report.get("status")
            result.update(
                status=_normalize_status(snap_raw_status, result.get("end_at")),
                raw_status=snap_raw_status,
                snapshot_date=_date_str(snap_report.get("snapshot_date")),
                observed_at=_iso_utc(snap_report.get("observed_at_utc")),
                **self._performance_fields(snap_report),
            )

        config_snaps = self._fetchall(
            "SELECT * FROM promotion_config_daily_snapshots WHERE activity_id = %s ORDER BY snapshot_date DESC",
            (int(activity_id),),
        )
        result["configuration"] = _parse_json(config.get("raw_configuration"), None) if config else None
        result["item_issues"] = _parse_json(config.get("item_issues"), []) if config else []
        if config_snaps:
            result["snapshots"] = [
                {
                    "snapshot_date": _date_str(s.get("snapshot_date")),
                    "observed_at": _iso_utc(s.get("observed_at_utc")),
                    "status": _normalize_status(s.get("status"), result.get("end_at")),
                    "raw_status": s.get("status"),
                    "items_complete": bool(s.get("items_complete")),
                    **self._performance_fields(self._latest_report(activity, s.get("observed_at_utc"))),
                }
                for s in config_snaps
            ]
        else:
            rep_snaps = self._fetchall(
                "SELECT * FROM promotion_daily_snapshots WHERE activity_id = %s ORDER BY snapshot_date DESC",
                (int(activity_id),),
            )
            result["snapshots"] = [
                {
                    "snapshot_date": _date_str(s.get("snapshot_date")),
                    "observed_at": _iso_utc(s.get("observed_at_utc")),
                    "status": _normalize_status(s.get("status"), result.get("end_at")),
                    "raw_status": s.get("status"),
                    "items_complete": False,
                    **self._performance_fields(s),
                }
                for s in rep_snaps
            ]
        return result

    def get_items(self, activity_id: int, snapshot_date: str, *, historical: bool = False) -> dict[str, Any]:
        activity = self._fetchone("SELECT * FROM promotion_activities WHERE id = %s", (int(activity_id),))
        if activity is None:
            raise PromotionCatalogNotFoundError("activity not found")

        config = self._latest_config(int(activity_id), snapshot_date)
        latest = self._latest_config(int(activity_id))
        as_of = config.get("observed_at_utc") if (config and (historical or (latest and config["id"] != latest["id"]))) else None
        report = self._latest_report(activity, as_of)

        if config is None and (
            activity.get("api_promotion_id")
            or report is None
            or _date_str(report.get("snapshot_date")) != snapshot_date
            or activity.get("activity_type") not in ("BEST_DEAL", "LIGHTNING_DEAL")
        ):
            raise PromotionCatalogNotFoundError("snapshot not found")

        metrics: dict[str, dict[str, Any]] = {}
        if report is not None:
            for row in self._fetchall(
                "SELECT * FROM promotion_asin_daily_snapshots WHERE activity_snapshot_id = %s",
                (int(report["id"]),),
            ):
                metrics[str(row["asin"]).strip().upper()] = row

        item_rows: list[dict[str, Any]] = []
        if config is not None:
            item_rows = self._fetchall(
                """
                SELECT * FROM promotion_item_config_daily_snapshots
                WHERE config_snapshot_id = %s
                ORDER BY asin, sku
                """,
                (int(config["id"]),),
            )

        asins = sorted({str(r["asin"]).strip().upper() for r in (item_rows if config else list(metrics.values())) if r.get("asin")})
        offers_by_asin: dict[str, dict[str, Any]] = {}
        if asins:
            placeholders = ", ".join(["%s"] * len(asins))
            offer_rows = self._fetchall(
                f"""
                SELECT * FROM promotion_asin_latest_offers
                WHERE seller_account_key = %s
                  AND marketplace_id = %s
                  AND asin IN ({placeholders})
                """,
                (activity["seller_account_key"], activity["marketplace_id"], *asins),
            )
            offers_by_asin = {str(r["asin"]).strip().upper(): r for r in offer_rows}

        catalog_meta = self._asin_meta_map()
        order_asin_attr = self._load_order_attribution_asins(int(activity_id))
        category = config["category"] if config else activity["activity_type"]
        item_issues = _parse_json(config.get("item_issues"), []) if config else []
        raw_cfg = _parse_json(config.get("raw_configuration"), {}) if config else {}

        result_items: list[dict[str, Any]] = []
        used_asins: set[str] = set()
        source_rows = item_rows if config else list(metrics.values())
        for row in source_rows:
            asin = str(row["asin"]).strip().upper()
            meta = catalog_meta.get(asin, {})
            offer = offers_by_asin.get(asin)
            metric = metrics.get(asin)
            role = row.get("selection_role", "BENEFIT") if config else "BENEFIT"
            report_available = (
                metric is not None
                and bool(metric.get("metrics_available"))
                and asin not in used_asins
                and (config is None or role == "BENEFIT")
            )
            order_metric = order_asin_attr.get(asin)
            order_available = (
                not report_available
                and order_metric is not None
                and asin not in used_asins
                and (config is None or role == "BENEFIT")
            )
            if report_available or order_available:
                used_asins.add(asin)

            if report_available:
                units = _to_int(metric.get("units_sold"))
                sales = _to_float(metric.get("revenue"))
                views = _to_int(metric.get("glance_views"))
                sales_ccy = metric.get("revenue_currency_code")
                m_scope = "ASIN累计表现（不按SKU重复分配）"
                m_reason = None
                m_obs = _iso_utc(report.get("observed_at_utc")) if report else None
            elif order_available:
                units = _to_int(order_metric.get("units_sold"))
                sales = round(_to_float(order_metric.get("sales")) or 0.0, 2)
                views = None
                sales_ccy = "USD"
                m_scope = "订单促销ID反算（单ASIN）"
                m_reason = None
                m_obs = _iso_utc(order_metric.get("updated_at_utc"))
            else:
                units = None
                sales = None
                views = None
                sales_ccy = None
                m_scope = None
                m_reason = _missing_performance_reason(category)
                m_obs = None
            raw_item = _parse_json(row.get("raw_item"), {}) if config else {}
            sku_val = (row.get("sku") or None) if config else meta.get("sku")

            matched_issues = []
            if config is not None:
                for iss in item_issues:
                    ident = (iss.get("identifier") or {}) if isinstance(iss, dict) else {}
                    if str(ident.get("asin") or "").strip().upper() == asin and (
                        not ident.get("sku") or ident.get("sku") == row.get("sku")
                    ):
                        matched_issues.append(iss)

            result_items.append({
                "asin": asin,
                "sku": sku_val,
                "product_name": meta.get("product_name") or (metric.get("product_name") if metric else None),
                "style_code": meta.get("style_code"),
                "color": meta.get("color"),
                "size": meta.get("size"),
                "selection_role": role,
                "promotion_price": _to_float(row.get("promotion_price")) if config else None,
                "currency_code": row.get("currency_code") if config else None,
                "benefit": raw_item.get("benefit") if config else None,
                "budget_type": row.get("budget_type") if config else None,
                "budget_value": _to_float(row.get("budget_value")) if config else None,
                "featured_offer": _to_float(offer.get("featured_offer_price")) if offer else None,
                "featured_offer_currency": offer.get("currency_code") if offer else None,
                "featured_offer_observed_at": _iso_utc(offer.get("last_success_at_utc")) if offer else None,
                "order_count": _to_int(order_metric.get("order_count")) if (order_metric is not None and not report_available and asin not in used_asins) else (_to_int(order_metric.get("order_count")) if order_available else None),
                "promo_discount": round(_to_float(order_metric.get("promo_discount")) or 0.0, 2) if order_available else None,
                "units_sold": units,
                "sales": sales,
                "sales_currency_code": sales_ccy,
                "glance_views": views,
                "conversion": round(units / views, 6) if units is not None and views else None,
                "metrics_scope": m_scope,
                "metrics_unavailable_reason": m_reason,
                "metrics_observed_at": m_obs,
                "issues": matched_issues,
            })

        return {
            "activity_id": int(activity_id),
            "snapshot_date": snapshot_date,
            "total": len(result_items),
            "items": result_items,
            "selection_scope": (raw_cfg.get("selection") or {}).get("type") if config else None,
        }

    def get_orders(
        self,
        activity_id: int,
        *,
        page: int = 1,
        page_size: int = 50,
        query: str = "",
    ) -> dict[str, Any]:
        activity = self._fetchone("SELECT id, activity_name FROM promotion_activities WHERE id = %s", (int(activity_id),))
        if activity is None:
            raise PromotionCatalogNotFoundError("activity not found")

        try:
            rows = self._fetchall(
                """
                SELECT * FROM promotion_order_attribution_orders
                WHERE activity_id = %s
                ORDER BY purchase_date_utc DESC, id DESC
                """,
                (int(activity_id),),
            )
        except PromotionCatalogUnavailableError:
            return {"available": False, "total": 0, "page": page, "page_size": page_size, "items": []}

        q = query.strip().lower()
        filtered: list[dict[str, Any]] = []
        daily_acc: dict[str, dict[str, Any]] = {}
        pt_tz = ZoneInfo("America/Los_Angeles")

        for r in rows:
            if q:
                hay = f"{r.get('amazon_order_id') or ''} {r.get('asin') or ''} {r.get('sku') or ''}".lower()
                if q not in hay:
                    continue
            qty = _to_int(r.get("quantity")) or 0
            net_s = round(_to_float(r.get("net_sales")) or 0.0, 2)
            alloc_d = round(_to_float(r.get("allocated_discount")) or 0.0, 2)
            p_dt = _parse_utc_dt(r.get("purchase_date_utc"))
            pt_day = p_dt.astimezone(pt_tz).date().isoformat() if p_dt else None
            if pt_day:
                bucket = daily_acc.setdefault(
                    pt_day,
                    {"date": pt_day, "orders_set": set(), "units": 0, "sales": 0.0, "discount": 0.0},
                )
                if r.get("amazon_order_id"):
                    bucket["orders_set"].add(r["amazon_order_id"])
                bucket["units"] += qty
                bucket["sales"] = round(bucket["sales"] + net_s, 2)
                bucket["discount"] = round(bucket["discount"] + alloc_d, 2)

            filtered.append({
                "amazon_order_id": r.get("amazon_order_id"),
                "purchase_date": _iso_utc(r.get("purchase_date_utc")),
                "order_status": r.get("order_status"),
                "asin": r.get("asin"),
                "sku": r.get("sku"),
                "quantity": qty,
                "item_price": round(_to_float(r.get("item_price")) or 0.0, 2),
                "item_promo_discount": round(_to_float(r.get("item_promo_discount")) or 0.0, 2),
                "allocated_discount": alloc_d,
                "net_sales": net_s,
                "is_stacked": bool(r.get("is_stacked")),
                "promotion_ids_raw": r.get("promotion_ids_raw"),
            })

        daily_trend = [
            {
                "date": d,
                "orders": len(b["orders_set"]),
                "units": b["units"],
                "sales": b["sales"],
                "discount": b["discount"],
            }
            for d, b in sorted(daily_acc.items())
        ]

        start = (page - 1) * page_size
        end = start + page_size
        return {
            "available": True,
            "total": len(filtered),
            "page": page,
            "page_size": page_size,
            "daily_trend": daily_trend,
            "items": filtered[start:end],
        }

    def export_orders_xlsx(self, activity_id: int) -> tuple[bytes, str]:
        detail = self.get_detail(activity_id)
        orders_page = self.get_orders(activity_id, page=1, page_size=50000)
        asin_map = self._load_order_attribution_asins(int(activity_id))
        catalog_meta = self._asin_meta_map()

        book = openpyxl.Workbook()
        asin_sheet = book.active
        asin_sheet.title = "ASIN维度统计"
        asin_sheet.append(["ASIN", "SKU", "款号", "Color", "Size", "商品名称", "关联订单数", "销量", "折后净销售额(USD)", "分摊折扣额(USD)"])
        for asin, row in sorted(asin_map.items(), key=lambda kv: float(kv[1].get("sales") or 0), reverse=True):
            meta = catalog_meta.get(asin, {})
            asin_sheet.append([
                _safe_cell(asin),
                _safe_cell(row.get("sku") or meta.get("sku") or "-"),
                _safe_cell(meta.get("style_code") or "-"),
                _safe_cell(meta.get("color") or "-"),
                _safe_cell(meta.get("size") or "-"),
                _safe_cell(meta.get("product_name") or "-"),
                _to_int(row.get("order_count")) or 0,
                _to_int(row.get("units_sold")) or 0,
                round(_to_float(row.get("sales")) or 0.0, 2),
                round(_to_float(row.get("promo_discount")) or 0.0, 2),
            ])

        ord_sheet = book.create_sheet("关联订单明细")
        ord_sheet.append(["订单号", "下单时间(UTC)", "订单状态", "ASIN", "SKU", "数量", "商品金额(USD)", "整行总折扣(USD)", "本活动分摊折扣(USD)", "折后净销售额(USD)", "是否叠加", "原始promotion-ids"])
        for it in orders_page.get("items") or []:
            ord_sheet.append([
                _safe_cell(it.get("amazon_order_id")),
                _safe_cell(it.get("purchase_date") or "-"),
                _safe_cell(it.get("order_status") or "-"),
                _safe_cell(it.get("asin") or "-"),
                _safe_cell(it.get("sku") or "-"),
                it.get("quantity") or 0,
                it.get("item_price") or 0.0,
                it.get("item_promo_discount") or 0.0,
                it.get("allocated_discount") or 0.0,
                it.get("net_sales") or 0.0,
                "是" if it.get("is_stacked") else "否",
                _safe_cell(it.get("promotion_ids_raw") or ""),
            ])

        for target in book:
            target.freeze_panes = "A2"
            target.auto_filter.ref = target.dimensions
            for cell in target[1]:
                cell.font = Font(bold=True)
        for r_idx in range(2, asin_sheet.max_row + 1):
            for c_idx in (9, 10):
                asin_sheet.cell(r_idx, c_idx).number_format = "0.00"
        for r_idx in range(2, ord_sheet.max_row + 1):
            for c_idx in (7, 8, 9, 10):
                ord_sheet.cell(r_idx, c_idx).number_format = "0.00"

        stream = BytesIO()
        book.save(stream)
        disposition = f'attachment; filename="promotion-orders-{int(activity_id)}-{detail["activity_type"].lower()}.xlsx"'
        return stream.getvalue(), disposition

    def get_sales_traffic(self, activity_id: int) -> dict[str, Any]:
        activity = self._fetchone("SELECT id FROM promotion_activities WHERE id = %s", (int(activity_id),))
        if activity is None:
            raise PromotionCatalogNotFoundError("activity not found")

        latest = self._fetchone(
            """
            SELECT * FROM asin_sales_traffic_period_snapshots
            WHERE activity_id = %s
            ORDER BY observed_at_utc DESC, id DESC
            LIMIT 1
            """,
            (int(activity_id),),
        )
        if latest is None:
            return {"available": False, "total": 0, "items": []}

        rows = self._fetchall(
            """
            SELECT * FROM asin_sales_traffic_period_snapshots
            WHERE activity_id = %s AND report_id = %s
            ORDER BY asin
            """,
            (int(activity_id), latest["report_id"]),
        )
        catalog_meta = self._asin_meta_map()
        items: list[dict[str, Any]] = []
        for row in rows:
            asin = str(row["asin"]).strip().upper()
            meta = catalog_meta.get(asin, {})
            items.append({
                "asin": asin,
                "sku": row.get("sku"),
                "style_code": meta.get("style_code"),
                "color": meta.get("color"),
                "size": meta.get("size"),
                "metrics_available": bool(row.get("metrics_available")),
                "units_ordered": _to_int(row.get("units_ordered")),
                "ordered_product_sales": _to_float(row.get("ordered_product_sales")),
                "currency_code": row.get("currency_code"),
                "page_views": _to_int(row.get("page_views")),
                "sessions": _to_int(row.get("sessions")),
                "unit_session_percentage": _to_float(row.get("unit_session_percentage")),
                "buy_box_percentage": _to_float(row.get("buy_box_percentage")),
            })

        summary: dict[str, Any] = {}
        for key in ("units_ordered", "ordered_product_sales", "page_views", "sessions"):
            vals = [it[key] for it in items if it.get(key) is not None]
            summary[key] = round(sum(vals), 2) if key == "ordered_product_sales" and vals else (sum(vals) if vals else None)
        matched = [it for it in items if it["metrics_available"]]
        complete = bool(matched) and all(it["units_ordered"] is not None and it["sessions"] is not None for it in matched)
        summary["unit_session_percentage"] = (
            round(summary["units_ordered"] / summary["sessions"], 6)
            if complete and summary.get("sessions")
            else None
        )

        return {
            "available": True,
            "report_id": latest["report_id"],
            "period_start": _date_str(latest.get("period_start")),
            "period_end": _date_str(latest.get("period_end")),
            "observed_at": _iso_utc(latest.get("observed_at_utc")),
            "timezone": "America/Los_Angeles",
            "currency_code": "USD",
            "scope": "PRODUCT_PERIOD_NOT_PROMOTION_ATTRIBUTED",
            "total": len(items),
            "matched": sum(1 for it in items if it["metrics_available"]),
            "summary": summary,
            "items": items,
        }

    def export_activity_xlsx(self, activity_id: int, snapshot_date: str) -> tuple[bytes, str]:
        record = self.get_detail(activity_id, snapshot_date)
        page = self.get_items(activity_id, snapshot_date, historical=True)

        book = openpyxl.Workbook()
        summary = book.active
        summary.title = "活动详情"
        summary.append(["字段", "值"])
        for key in (
            "name", "activity_type", "promotion_id", "status", "sales",
            "units_sold", "glance_views", "conversion", "metrics_scope",
            "metrics_observed_at", "metrics_unavailable_reason",
        ):
            val = record.get(key)
            summary.append([key, _safe_cell(val) if val is not None else "-"])

        sheet = book.create_sheet("商品明细")
        keys = (
            "asin", "sku", "style_code", "color", "size", "product_name",
            "promotion_price", "featured_offer", "units_sold", "sales",
            "glance_views", "conversion", "selection_role", "budget_type",
            "budget_value", "metrics_scope", "metrics_unavailable_reason",
        )
        sheet.append([
            "ASIN", "SKU", "款号", "Color", "Size", "商品名称",
            "Promotion price", "Featured offer（最新）", "Units Sold", "Sales",
            "Glance Views", "Conversion", "商品角色", "数量预算类型",
            "数量预算", "表现范围", "表现缺失原因",
        ])
        for row in page["items"]:
            sheet.append([_safe_cell(row.get(k)) if row.get(k) is not None else "-" for k in keys])

        for target in book:
            target.freeze_panes = "A2"
            target.auto_filter.ref = target.dimensions
            for cell in target[1]:
                cell.font = Font(bold=True)
        for row_idx in range(2, sheet.max_row + 1):
            for col_idx in (7, 8, 10):
                sheet.cell(row_idx, col_idx).number_format = "0.00"
            sheet.cell(row_idx, 12).number_format = "0.0%"

        stream = BytesIO()
        book.save(stream)
        disposition = f'attachment; filename="promotion-{int(activity_id)}-{snapshot_date}.xlsx"'
        return stream.getvalue(), disposition

    def export_sales_traffic_xlsx(self, activity_id: int) -> tuple[bytes, str]:
        period = self.get_sales_traffic(activity_id)
        if not period.get("available"):
            raise PromotionCatalogNotFoundError("period performance not found")

        book = openpyxl.Workbook()
        notes = book.active
        notes.title = "说明"
        notes.append(["字段", "值"])
        for key in ("scope", "period_start", "period_end", "report_id", "observed_at", "total", "matched"):
            val = period.get(key)
            notes.append([key, _safe_cell(val) if val is not None else "-"])
        notes.append(["时区", "America/Los_Angeles（美国太平洋时间）"])
        notes.append(["表现口径", "商品期间累计销售与流量，非促销归因；缺失显示 -，不代表零。销售额币种 USD。"])

        sheet = book.create_sheet("ASIN期间表现")
        keys = (
            "asin", "sku", "style_code", "color", "size",
            "units_ordered", "ordered_product_sales", "page_views", "sessions",
            "unit_session_percentage", "buy_box_percentage",
        )
        sheet.append([
            "ASIN", "SKU", "款号", "Color", "Size",
            "订购数量", "订购销售额（USD）", "Page Views", "Sessions",
            "Unit Session Percentage", "Featured Offer 占比",
        ])
        for item in period["items"]:
            sheet.append([_safe_cell(item.get(k)) if item.get(k) is not None else "-" for k in keys])

        for target in book:
            target.freeze_panes = "A2"
            target.auto_filter.ref = target.dimensions
            for cell in target[1]:
                cell.font = Font(bold=True)
            for col in target.columns:
                width = max(len(str(cell.value or "")) for cell in col) + 4
                target.column_dimensions[col[0].column_letter].width = min(65, max(16, width))
        for row_idx in range(2, sheet.max_row + 1):
            sheet.cell(row_idx, 7).number_format = "0.00"
            for col_idx in (10, 11):
                sheet.cell(row_idx, col_idx).number_format = "0.00%"

        stream = BytesIO()
        book.save(stream)
        disposition = f'attachment; filename="asin-performance-{int(activity_id)}-{period["period_start"]}-{period["period_end"]}.xlsx"'
        return stream.getvalue(), disposition


_default_promotion_catalog_store: PromotionCatalogStore | None = None


def default_promotion_catalog_store() -> PromotionCatalogStore:
    global _default_promotion_catalog_store
    if _default_promotion_catalog_store is None:
        _default_promotion_catalog_store = PromotionCatalogStore()
    return _default_promotion_catalog_store
