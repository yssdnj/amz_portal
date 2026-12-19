"""Local MySQL SP campaign performance metrics lookup for SPV Status."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Callable

import pymysql
import pymysql.cursors

from . import config

ALLOWED_DAYS = (7, 14, 30, 60)
DEFAULT_DAYS = 14


def _open_mysql_connection():
    cfg = config.load_gateway_db_config()
    return pymysql.connect(
        host=cfg.get("host", "127.0.0.1"),
        port=int(cfg.get("port", 3306)),
        user=cfg.get("user", "ads_user"),
        password=cfg.get("password", ""),
        database=cfg.get("database", "amazon_ads_db"),
        charset=cfg.get("charset", "utf8mb4"),
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        read_timeout=15,
        autocommit=True,
    )


def _normalize_days(days: Any) -> int:
    try:
        value = int(days)
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    if value in ALLOWED_DAYS:
        return value
    return min(ALLOWED_DAYS, key=lambda item: (abs(item - value), item))


def _coerce_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        return date.fromisoformat(text[:10])
    return None


def _compute_metrics(
    *,
    impressions: int,
    clicks: int,
    cost: float,
    sales7d: float,
    purchases7d: int,
    units_sold7d: int,
    active_days: int | None = None,
) -> dict[str, Any]:
    ctr = round(clicks / impressions, 6) if impressions > 0 else None
    cpc = round(cost / clicks, 4) if clicks > 0 else None
    cvr = round(purchases7d / clicks, 6) if clicks > 0 else None
    acos = round(cost / sales7d, 6) if sales7d > 0 else None
    roas = round(sales7d / cost, 4) if cost > 0 else None
    payload: dict[str, Any] = {
        "impressions": impressions,
        "clicks": clicks,
        "cost": round(cost, 2),
        "sales7d": round(sales7d, 2),
        "purchases7d": purchases7d,
        "unitsSold7d": units_sold7d,
        "ctr": ctr,
        "cpc": cpc,
        "cvr": cvr,
        "acos": acos,
        "roas": roas,
    }
    if active_days is not None:
        payload["activeDays"] = active_days
    return payload


def _empty_metrics() -> dict[str, Any]:
    return _compute_metrics(
        impressions=0,
        clicks=0,
        cost=0.0,
        sales7d=0.0,
        purchases7d=0,
        units_sold7d=0,
    )


def query_sp_campaign_metrics(
    profile_id: str,
    campaign_ids: list[str],
    days: int = DEFAULT_DAYS,
    *,
    connection_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Query aggregated SP campaign metrics from local MySQL sp_daily_report_rows."""
    pid = str(profile_id or "").strip()
    if not pid:
        raise ValueError("缺少广告账户 Profile ID")

    norm_days = _normalize_days(days)
    target_ids = list(
        dict.fromkeys(str(item).strip() for item in (campaign_ids or []) if str(item).strip())
    )
    if not target_ids:
        return {
            "available": True,
            "source": "local_sp_daily_report",
            "dateRange": None,
            "matchedCampaigns": 0,
            "requestedCampaigns": 0,
            "summary": _empty_metrics(),
            "metricsByCampaignId": {},
        }

    target_set = set(target_ids)
    conn = (connection_factory or _open_mysql_connection)()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT MAX(row_date) AS max_date
                FROM sp_daily_report_rows
                WHERE profile_id = %s AND report_key = 'campaigns'
                """,
                (pid,),
            )
            max_row = cur.fetchone() or {}
            end_date = _coerce_date(max_row.get("max_date"))
            if end_date is None:
                return {
                    "available": False,
                    "reason": "本地数据库暂无该账户的 SP 活动报表数据。",
                    "source": "local_sp_daily_report",
                    "dateRange": None,
                    "matchedCampaigns": 0,
                    "requestedCampaigns": len(target_ids),
                    "summary": _empty_metrics(),
                    "metricsByCampaignId": {},
                }

            start_date = end_date - timedelta(days=norm_days - 1)
            cur.execute(
                """
                SELECT
                    JSON_UNQUOTE(JSON_EXTRACT(raw_row_json, '$.campaignId')) AS campaign_id,
                    SUM(CAST(COALESCE(JSON_EXTRACT(raw_row_json, '$.impressions'), 0) AS UNSIGNED)) AS impressions,
                    SUM(CAST(COALESCE(JSON_EXTRACT(raw_row_json, '$.clicks'), 0) AS UNSIGNED)) AS clicks,
                    SUM(CAST(COALESCE(JSON_EXTRACT(raw_row_json, '$.cost'), 0) AS DECIMAL(18,4))) AS cost,
                    SUM(CAST(COALESCE(JSON_EXTRACT(raw_row_json, '$.sales7d'), 0) AS DECIMAL(18,4))) AS sales7d,
                    SUM(CAST(COALESCE(JSON_EXTRACT(raw_row_json, '$.purchases7d'), 0) AS UNSIGNED)) AS purchases7d,
                    SUM(CAST(COALESCE(JSON_EXTRACT(raw_row_json, '$.unitsSoldClicks7d'), 0) AS UNSIGNED)) AS units_sold7d,
                    COUNT(DISTINCT row_date) AS active_days
                FROM sp_daily_report_rows
                WHERE profile_id = %s
                  AND report_key = 'campaigns'
                  AND row_date BETWEEN %s AND %s
                GROUP BY campaign_id
                """,
                (pid, start_date.isoformat(), end_date.isoformat()),
            )
            rows = cur.fetchall() or []
    finally:
        conn.close()

    metrics_by_id: dict[str, dict[str, Any]] = {}
    sum_impressions = 0
    sum_clicks = 0
    sum_cost = 0.0
    sum_sales = 0.0
    sum_purchases = 0
    sum_units = 0

    for row in rows:
        cid = str(row.get("campaign_id") or "").strip()
        if not cid or cid not in target_set:
            continue
        impressions = int(row.get("impressions") or 0)
        clicks = int(row.get("clicks") or 0)
        cost = float(row.get("cost") or 0.0)
        sales7d = float(row.get("sales7d") or 0.0)
        purchases7d = int(row.get("purchases7d") or 0)
        units_sold7d = int(row.get("units_sold7d") or 0)
        active_days = int(row.get("active_days") or 0)

        metrics_by_id[cid] = _compute_metrics(
            impressions=impressions,
            clicks=clicks,
            cost=cost,
            sales7d=sales7d,
            purchases7d=purchases7d,
            units_sold7d=units_sold7d,
            active_days=active_days,
        )
        sum_impressions += impressions
        sum_clicks += clicks
        sum_cost += cost
        sum_sales += sales7d
        sum_purchases += purchases7d
        sum_units += units_sold7d

    return {
        "available": True,
        "source": "local_sp_daily_report",
        "dateRange": {
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
            "days": norm_days,
        },
        "matchedCampaigns": len(metrics_by_id),
        "requestedCampaigns": len(target_ids),
        "summary": _compute_metrics(
            impressions=sum_impressions,
            clicks=sum_clicks,
            cost=sum_cost,
            sales7d=sum_sales,
            purchases7d=sum_purchases,
            units_sold7d=sum_units,
        ),
        "metricsByCampaignId": metrics_by_id,
    }
