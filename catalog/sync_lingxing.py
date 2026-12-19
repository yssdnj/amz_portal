"""Lingxing ERP API enrichment synchronizer for US / UK / DE."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any
from zoneinfo import ZoneInfo

from catalog.store import CatalogStore

LINGXING_SIDS: dict[str, int] = {
    "US": 26619,
    "UK": 28514,
    "DE": 28516,
}


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _is_resale_or_deleted(item: dict[str, Any]) -> bool:
    msku = str(item.get("seller_sku") or item.get("msku") or "").strip()
    if not msku or msku.lower().startswith("amzn.gr."):
        return True
    if str(item.get("is_delete") or "") == "1":
        return True
    if str(item.get("status") or "") == "2":
        return True
    return False


_MATURE_LINES = {"SL", "DL", "Toy", "ToyDH", "DSL", "MFL", "ShortL"}
_NEW_LINES = {"VHAN1", "VHAN2", "SC", "SC2", "DHL", "DHL2"}
_CLEARANCE_LINES = {"SFM"}
_KNOWN_LINES = _MATURE_LINES | _NEW_LINES | _CLEARANCE_LINES | {"WB"}
_COLORS = (
    "BlueYellowRed", "Multi-Colored", "MultiColor", "MintGreen", "BlueYellow",
    "BlueRed", "Lavender", "Black", "Green", "Pink", "Red", "Brown",
    "Orange", "Yellow", "Blue", "Purple", "Gray", "Grey", "White",
)
_COLOR_CODE_MAP = {
    "BK": "Black", "BL": "Blue", "GN": "Green", "DGN": "Green", "GR": "Gray",
    "MGN": "MintGreen", "MT": "MintGreen", "PK": "Pink", "FS": "Pink",
    "RD": "Red", "BN": "Brown", "BR": "Brown", "LA": "Lavender",
    "OG": "Orange", "OGS": "Orange", "YW": "Yellow", "PP": "Purple",
    "PPB": "Purple", "DS": "MultiColor", "WH": "White",
}


def _parse_color_size(msku: str, local_name: str, title: str, product_line: str) -> tuple[str, str]:
    color = ""
    size = ""
    ln = (local_name or "").strip()
    if ln and len(ln) <= 60:
        tokens = ln.split()
        if tokens and (tokens[0] in _KNOWN_LINES or tokens[0] == product_line):
            tokens = tokens[1:]
        rem = []
        for tok in tokens:
            matched_c = next((c for c in _COLORS if tok.lower() == c.lower()), None)
            if matched_c and not color:
                color = matched_c
            else:
                rem.append(tok)
        size = " ".join(rem).strip()
        if color or size:
            return color, size

    for grp in reversed(re.findall(r"\(([^()]{2,40})\)", title or "")):
        parts = [p.strip() for p in grp.split(",") if p.strip()]
        if len(parts) == 2:
            return parts[0], parts[1]
        if len(parts) == 1:
            matched_c = next((c for c in _COLORS if parts[0].lower() == c.lower()), None)
            if matched_c:
                return matched_c, ""

    for t in re.split(r"[-_]", msku or ""):
        if not t:
            continue
        matched_c = next((c for c in _COLORS if t.lower() == c.lower()), None)
        if matched_c and not color:
            color = matched_c
        elif t.upper() in _COLOR_CODE_MAP and not color:
            color = _COLOR_CODE_MAP[t.upper()]
        if t.upper() in ("XXS", "XS", "S", "M", "L", "XL", "XXL", "1.5", "2.0", "2.5", "5.0", "3FT", "6FT"):
            size = (size + " " + t.upper()).strip() if size else t.upper()
    return color, size


def _parse_bsr_categories(item: dict[str, Any]) -> tuple[str, int | None, str]:
    bsr_category = ""
    cat_rank = item.get("category_rank")
    if isinstance(cat_rank, dict) and cat_rank.get("category"):
        bsr_category = str(cat_rank["category"]).strip()
    elif isinstance(item.get("seller_category"), list) and item["seller_category"]:
        bsr_category = str(item["seller_category"][0]).strip()

    sub_rank = None
    sub_cat = ""
    raw_small = item.get("small_rank")
    if isinstance(raw_small, str) and raw_small.strip().startswith("["):
        try:
            raw_small = json.loads(raw_small)
        except (TypeError, ValueError):
            raw_small = None
    if isinstance(raw_small, list) and raw_small:
        first = raw_small[0] if isinstance(raw_small[0], dict) else None
        if first:
            sub_rank = _to_int(first.get("rank"))
            sub_cat = str(first.get("category") or "").strip()
    return bsr_category, sub_rank, sub_cat


def extract_sp_backfill_rows(listings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in listings or []:
        if _is_resale_or_deleted(item):
            continue
        msku = str(item.get("seller_sku") or item.get("msku") or "").strip()
        bsr_category, sub_bsr_rank, sub_bsr_category = _parse_bsr_categories(item)
        list_price = _to_float(item.get("list_price"))
        sale_price = _to_float(item.get("sale_price"))
        rows.append({
            "msku": msku,
            "parent_asin": str(item.get("parent_asin") or "").strip().upper(),
            "image_url": str(item.get("small_image_url") or item.get("image_url") or "").strip(),
            "brand": str(item.get("seller_brand") or item.get("brand") or "").strip(),
            "category": str(item.get("seller_category") or item.get("category") or "").strip(),
            "open_date": str(item.get("open_date_time") or "").strip(),
            "fba_fee": _to_float(item.get("fba_fee")),
            "referral_fee": _to_float(item.get("estimated_referral_fee")),
            "rating": _to_float(item.get("avg_star")),
            "review_count": _to_int(item.get("review_num")),
            "bsr_rank": _to_int(item.get("rank")),
            "bsr_category": bsr_category,
            "sub_bsr_rank": sub_bsr_rank,
            "sub_bsr_category": sub_bsr_category,
            "original_price": list_price if (list_price is not None and list_price > 0) else None,
            "sale_price": sale_price if (sale_price is not None and sale_price > 0) else None,
            "sale_start_date": str(item.get("sale_start_date") or "").strip(),
            "sale_end_date": str(item.get("sale_end_date") or "").strip(),
        })
    return rows


def infer_manual_meta_rows(listings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in listings or []:
        if _is_resale_or_deleted(item):
            continue
        msku = str(item.get("seller_sku") or item.get("msku") or "").strip()
        local_name = str(item.get("local_name") or "").strip()
        title = str(item.get("item_name") or "").strip()
        line = local_name.split()[0] if local_name and len(local_name) <= 60 else ""
        if not line:
            tl = title.lower()
            if "water bottle" in tl:
                line = "WB"
            elif "raincoat" in tl:
                line = "Raincoat"
            elif "flying disc" in tl or "flyer" in tl:
                line = "Flyer"
            elif "leather dog leash" in tl:
                line = "Leather"
            elif "bundle" in tl:
                line = "Bundle"
            elif "harness" in tl:
                line = "VHAN1"
        if line in _MATURE_LINES:
            lc = "mature"
        elif line in _NEW_LINES:
            lc = "new"
        elif line in _CLEARANCE_LINES:
            lc = "clearance"
        else:
            lc = "tail" if line else ""
        color, size = _parse_color_size(msku, local_name, title, line)
        rows.append({
            "msku": msku,
            "product_line": line,
            "lifecycle": lc,
            "color": color,
            "size": size,
        })
    return rows


def merge_lingxing_data(
    listings: list[dict[str, Any]],
    local_products: list[dict[str, Any]],
    *,
    marketplace: str,
    sid: int,
) -> list[dict[str, Any]]:
    """Combine Lingxing store listings with local product procurement/freight costs."""
    local_by_sku: dict[str, dict[str, Any]] = {}
    for prod in local_products or []:
        sku = str(prod.get("sku") or prod.get("local_sku") or "").strip()
        if sku:
            local_by_sku[sku] = prod

    rows: list[dict[str, Any]] = []
    for item in listings or []:
        if _is_resale_or_deleted(item):
            continue
        msku = str(item.get("seller_sku") or item.get("msku") or "").strip()
        local_sku = str(item.get("local_sku") or "").strip()
        prod = local_by_sku.get(local_sku) or local_by_sku.get(msku) or {}
        cost_rmb = _to_float(
            item.get("cg_price")
            or item.get("purchase_price")
            or prod.get("cg_price")
            or prod.get("purchase_price")
        )
        freight_usd = _to_float(
            item.get("cg_transport_costs")
            or item.get("freight_usd")
            or prod.get("cg_transport_costs")
        )
        local_name = str(item.get("local_name") or prod.get("product_name") or item.get("item_name") or "").strip()
        lx_available = _to_int(item.get("afn_fulfillable_quantity") or item.get("quantity"))
        lx_local_stock = _to_int(item.get("local_quantity") or prod.get("local_quantity"))
        sales_7d = _to_int(
            item.get("seven_volume")
            if item.get("seven_volume") not in (None, "")
            else (item.get("total_volume") if item.get("total_volume") not in (None, "") else item.get("sales_7d"))
        )
        sales_30d = _to_int(item.get("thirty_volume") or item.get("sales_30d"))
        revenue_30d = _to_float(item.get("thirty_amount") or item.get("revenue_30d"))
        ad_spend_30d = _to_float(item.get("thirty_spend") if item.get("thirty_spend") not in (None, "") else item.get("ad_spend_30d"))
        acos_30d = _to_float(item.get("acos_30d"))
        if acos_30d is None and ad_spend_30d is not None and revenue_30d and revenue_30d > 0:
            acos_30d = round(ad_spend_30d / revenue_30d, 4)
        return_rate_30d = _to_float(item.get("return_rate_30d"))
        rows.append({
            "marketplace": marketplace.upper(),
            "msku": msku,
            "sid": sid,
            "asin": str(item.get("asin") or "").upper(),
            "local_sku": local_sku,
            "local_name": local_name,
            "cost_rmb": cost_rmb,
            "freight_usd": freight_usd,
            "lx_available": lx_available,
            "lx_local_stock": lx_local_stock,
            "sales_7d": sales_7d,
            "sales_30d": sales_30d,
            "revenue_30d": revenue_30d,
            "ad_spend_30d": ad_spend_30d,
            "acos_30d": acos_30d,
            "return_rate_30d": return_rate_30d,
        })
    return rows


def _load_lingxing_client():
    projects_root = Path(os.environ.get("PORTAL_PROJECTS_ROOT", Path(__file__).resolve().parents[2]))
    lx_root = Path(os.environ.get("PORTAL_LINGXING_DIR") or (projects_root / "lingxing_api")).resolve()
    if not lx_root.is_dir():
        raise RuntimeError("未找到 lingxing_api 项目目录")
    lx_str = str(lx_root)
    if lx_str not in sys.path:
        sys.path.insert(0, lx_str)
    from dotenv import load_dotenv
    from lingxing import LingxingClient

    env_file = lx_root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)
    return LingxingClient()


def _fetch_paginated(client: Any, path: str, base_body: dict[str, Any], length: int = 200) -> list[dict[str, Any]]:
    offset = 0
    collected: list[dict[str, Any]] = []
    while True:
        body = {**base_body, "offset": offset, "length": length}
        resp = client.post(path, body)
        data = resp.get("data") if isinstance(resp, dict) else resp
        if not isinstance(data, list) or not data:
            break
        collected.extend(data)
        if len(data) < length:
            break
        offset += length
    return collected


def _shift_year(d: date, delta_years: int) -> date:
    try:
        return d.replace(year=d.year + delta_years)
    except ValueError:
        return d.replace(year=d.year + delta_years, day=28)


_MKT_TIMEZONES = {
    "US": "America/Los_Angeles",
    "UK": "Europe/London",
    "DE": "Europe/Berlin",
}


def _fetch_asin_list_window(
    client: Any,
    sid: int,
    start_date: date,
    end_date: date,
    *,
    summary_field: str = "msku",
) -> list[dict[str, Any]]:
    offset = 0
    length = 1000
    collected: list[dict[str, Any]] = []
    while True:
        body = {
            "sid": [sid],
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "summary_field": summary_field,
            "offset": offset,
            "length": length,
        }
        resp = None
        for attempt in range(3):
            try:
                resp = client.post("/bd/productPerformance/openApi/asinList", body)
                break
            except Exception as exc:
                if "103" in str(exc) and attempt < 2:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise
        data_obj = resp.get("data") if isinstance(resp, dict) else None
        rows = data_obj.get("list") if isinstance(data_obj, dict) else None
        if not isinstance(rows, list) or not rows:
            break
        collected.extend(rows)
        if len(rows) < length:
            break
        offset += length
        time.sleep(1.2)
    return collected


def _extract_msku_from_perf_row(row: dict[str, Any]) -> str:
    plist = row.get("price_list")
    if isinstance(plist, list) and plist and isinstance(plist[0], dict):
        msku = str(plist[0].get("seller_sku") or "").strip()
        if msku:
            return msku
    return str(row.get("sku") or "").strip()


def fetch_lingxing_comparisons(client: Any, sid: int, marketplace: str) -> list[dict[str, Any]]:
    """Fetch 7D/30D MoM & YoY comparison baselines + rating from Lingxing asinList."""
    tz_name = _MKT_TIMEZONES.get(marketplace.upper(), "America/Los_Angeles")
    today_local = datetime.now(ZoneInfo(tz_name)).date()
    end_30 = today_local - timedelta(days=1)
    start_30 = end_30 - timedelta(days=29)
    prev_end_30 = start_30 - timedelta(days=1)
    prev_start_30 = prev_end_30 - timedelta(days=29)
    yoy_start_30 = _shift_year(start_30, -1)
    yoy_end_30 = _shift_year(end_30, -1)

    end_7 = end_30
    start_7 = end_7 - timedelta(days=6)
    yoy_start_7 = _shift_year(start_7, -1)
    yoy_end_7 = _shift_year(end_7, -1)

    by_msku: dict[str, dict[str, Any]] = {}

    def ensure(msku: str) -> dict[str, Any]:
        entry = by_msku.get(msku)
        if entry is None:
            entry = {"msku": msku}
            by_msku[msku] = entry
        return entry

    # 1. Current 30D (includes volume_chain, amount_chain, avg_star, reviews_count)
    for row in _fetch_asin_list_window(client, sid, start_30, end_30):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["sales_30d"] = _to_int(row.get("volume"))
        ent["prev_sales_30d"] = _to_int(row.get("volume_chain"))
        ent["revenue_30d"] = _to_float(row.get("amount"))
        ent["prev_revenue_30d"] = _to_float(row.get("amount_chain"))
        ent["ad_spend_30d"] = _to_float(row.get("spend"))
        ent["rating"] = _to_float(row.get("avg_star"))
        ent["review_count"] = _to_int(row.get("reviews_count"))
        ent["orders_30d"] = _to_int(row.get("order_items"))
        ent["promo_amount_30d"] = _to_float(row.get("promotion_discount"))
        ent["net_revenue_30d"] = _to_float(row.get("net_amount"))
        ent["acoas_30d"] = _to_float(row.get("acoas"))
        ent["adv_order_rate_30d"] = _to_float(row.get("adv_rate"))
        ent["return_rate_30d"] = _to_float(row.get("return_rate"))
        ent["impressions_30d"] = _to_int(row.get("impressions"))
        ent["clicks_30d"] = _to_int(row.get("clicks"))
        ent["ad_orders_30d"] = _to_int(row.get("ad_order_quantity"))
        ent["ad_units_30d"] = _to_int(row.get("ads_sales_volume_quantity"))
        ent["ad_sales_30d"] = _to_float(row.get("ad_sales_amount"))
        ent["ctr_30d"] = _to_float(row.get("ctr"))
        ent["ad_cvr_30d"] = _to_float(row.get("ad_cvr"))
        ent["cpc_30d"] = _to_float(row.get("cpc"))
        ent["ad_acos_30d"] = _to_float(row.get("acos"))
        ent["roas_30d"] = _to_float(row.get("roas"))
        ent["bsr_rank"] = _to_int(row.get("cate_rank"))
        ent["prev_bsr_rank"] = _to_int(row.get("prev_cate_rank"))
        ent["bsr_category"] = str(row.get("rank_category") or "").strip()
        small_list = row.get("small_cate_rank")
        if isinstance(small_list, list) and small_list and isinstance(small_list[0], dict):
            ent["sub_bsr_rank"] = _to_int(small_list[0].get("rank"))
            ent["prev_sub_bsr_rank"] = _to_int(small_list[0].get("prev_rank"))
            ent["sub_bsr_category"] = str(small_list[0].get("category") or "").strip()

    time.sleep(1.2)
    # 2. Previous 30D (for prev_ad_spend_30d + fallback prev_sales_30d/prev_revenue_30d)
    for row in _fetch_asin_list_window(client, sid, prev_start_30, prev_end_30):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["prev_ad_spend_30d"] = _to_float(row.get("spend"))
        if ent.get("prev_sales_30d") is None:
            ent["prev_sales_30d"] = _to_int(row.get("volume"))
        if ent.get("prev_revenue_30d") is None:
            ent["prev_revenue_30d"] = _to_float(row.get("amount"))

    time.sleep(1.2)
    # 3. YoY 30D
    for row in _fetch_asin_list_window(client, sid, yoy_start_30, yoy_end_30):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["yoy_sales_30d"] = _to_int(row.get("volume"))
        ent["yoy_revenue_30d"] = _to_float(row.get("amount"))
        ent["yoy_ad_spend_30d"] = _to_float(row.get("spend"))

    time.sleep(1.2)
    # 4. Current 7D
    for row in _fetch_asin_list_window(client, sid, start_7, end_7):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["sales_7d"] = _to_int(row.get("volume"))
        ent["prev_sales_7d"] = _to_int(row.get("volume_chain"))

    time.sleep(1.2)
    # 5. YoY 7D
    for row in _fetch_asin_list_window(client, sid, yoy_start_7, yoy_end_7):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["yoy_sales_7d"] = _to_int(row.get("volume"))

    return list(by_msku.values())


def compute_period_window(
    period: str,
    today_local: date,
) -> tuple[date, date, tuple[date, date], tuple[date, date]]:
    """Return (start_d, end_d, (prev_start, prev_end), (yoy_start, yoy_end)) for a preset period."""
    per = period.lower().strip()
    yesterday = today_local - timedelta(days=1)
    if per in ("1d", "7d", "14d", "30d"):
        n_days = {"1d": 1, "7d": 7, "14d": 14, "30d": 30}[per]
        start_d = yesterday - timedelta(days=n_days - 1)
        end_d = yesterday
        prev_end = start_d - timedelta(days=1)
        prev_start = prev_end - timedelta(days=n_days - 1)
        return start_d, end_d, (prev_start, prev_end), (_shift_year(start_d, -1), _shift_year(end_d, -1))
    if per == "this_week":
        week_start = today_local - timedelta(days=today_local.weekday())
        end_d = max(week_start, yesterday)
        return week_start, end_d, (week_start - timedelta(days=7), end_d - timedelta(days=7)), (_shift_year(week_start, -1), _shift_year(end_d, -1))
    if per == "last_week":
        week_start = today_local - timedelta(days=today_local.weekday())
        end_d = week_start - timedelta(days=1)
        start_d = end_d - timedelta(days=6)
        return start_d, end_d, (start_d - timedelta(days=7), end_d - timedelta(days=7)), (_shift_year(start_d, -1), _shift_year(end_d, -1))
    if per == "this_month":
        month_start = today_local.replace(day=1)
        end_d = max(month_start, yesterday)
        prev_m_end = month_start - timedelta(days=1)
        prev_m_start = prev_m_end.replace(day=1)
        prev_end = min(prev_m_end, prev_m_start + timedelta(days=(end_d - month_start).days))
        return month_start, end_d, (prev_m_start, prev_end), (_shift_year(month_start, -1), _shift_year(end_d, -1))
    if per == "last_month":
        month_start = today_local.replace(day=1)
        end_d = month_start - timedelta(days=1)
        start_d = end_d.replace(day=1)
        prev_end = start_d - timedelta(days=1)
        prev_start = prev_end.replace(day=1)
        yoy_start = _shift_year(start_d, -1)
        yoy_end = _shift_year(month_start, -1) - timedelta(days=1)
        return start_d, end_d, (prev_start, prev_end), (yoy_start, yoy_end)
    raise ValueError(f"Unsupported period: {period}")


def fetch_lingxing_range_metrics(
    client: Any,
    sid: int,
    start_d: date,
    end_d: date,
    *,
    include_yoy: bool = True,
    prev_range: tuple[date, date] | None = None,
    yoy_range: tuple[date, date] | None = None,
) -> list[dict[str, Any]]:
    """Fetch complete business + ads metrics + MoM/YoY baselines for [start_d, end_d]."""
    span_days = max(1, (end_d - start_d).days + 1)
    if prev_range is not None:
        prev_start, prev_end = prev_range
    else:
        prev_end = start_d - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span_days - 1)
    if yoy_range is not None:
        yoy_start, yoy_end = yoy_range
    else:
        yoy_start = _shift_year(start_d, -1)
        yoy_end = _shift_year(end_d, -1)

    by_msku: dict[str, dict[str, Any]] = {}

    def ensure(msku: str) -> dict[str, Any]:
        ent = by_msku.get(msku)
        if ent is None:
            ent = {"msku": msku, "start_date": start_d.isoformat(), "end_date": end_d.isoformat()}
            by_msku[msku] = ent
        return ent

    for row in _fetch_asin_list_window(client, sid, start_d, end_d):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["sales"] = _to_int(row.get("volume"))
        ent["prev_sales"] = _to_int(row.get("volume_chain"))
        ent["orders"] = _to_int(row.get("order_items"))
        ent["revenue"] = _to_float(row.get("amount"))
        ent["prev_revenue"] = _to_float(row.get("amount_chain"))
        ent["promo_amount"] = _to_float(row.get("promotion_discount"))
        ent["net_revenue"] = _to_float(row.get("net_amount"))
        ent["ad_spend"] = _to_float(row.get("spend"))
        ent["tacos"] = _to_float(row.get("tacos"))
        ent["acoas"] = _to_float(row.get("acoas"))
        ent["adv_order_rate"] = _to_float(row.get("adv_rate"))
        ent["return_rate"] = _to_float(row.get("return_rate"))
        ent["impressions"] = _to_int(row.get("impressions"))
        ent["clicks"] = _to_int(row.get("clicks"))
        ent["ad_orders"] = _to_int(row.get("ad_order_quantity"))
        ent["ad_units"] = _to_int(row.get("ads_sales_volume_quantity"))
        ent["ad_sales"] = _to_float(row.get("ad_sales_amount"))
        ent["ctr"] = _to_float(row.get("ctr"))
        ent["ad_cvr"] = _to_float(row.get("ad_cvr"))
        ent["cpc"] = _to_float(row.get("cpc"))
        ent["ad_acos"] = _to_float(row.get("acos"))
        ent["roas"] = _to_float(row.get("roas"))

    time.sleep(1.2)
    for row in _fetch_asin_list_window(client, sid, prev_start, prev_end):
        msku = _extract_msku_from_perf_row(row)
        if not msku or msku.lower().startswith("amzn.gr."):
            continue
        ent = ensure(msku)
        ent["prev_ad_spend"] = _to_float(row.get("spend"))
        ent["prev_orders"] = _to_int(row.get("order_items"))
        ent["prev_promo_amount"] = _to_float(row.get("promotion_discount"))
        ent["prev_net_revenue"] = _to_float(row.get("net_amount"))
        ent["prev_return_rate"] = _to_float(row.get("return_rate"))
        ent["prev_impressions"] = _to_int(row.get("impressions"))
        ent["prev_clicks"] = _to_int(row.get("clicks"))
        ent["prev_ad_orders"] = _to_int(row.get("ad_order_quantity"))
        ent["prev_ad_units"] = _to_int(row.get("ads_sales_volume_quantity"))
        ent["prev_ad_sales"] = _to_float(row.get("ad_sales_amount"))
        if ent.get("prev_sales") is None:
            ent["prev_sales"] = _to_int(row.get("volume"))
        if ent.get("prev_revenue") is None:
            ent["prev_revenue"] = _to_float(row.get("amount"))

    if include_yoy:
        time.sleep(1.2)
        for row in _fetch_asin_list_window(client, sid, yoy_start, yoy_end):
            msku = _extract_msku_from_perf_row(row)
            if not msku or msku.lower().startswith("amzn.gr."):
                continue
            ent = ensure(msku)
            ent["yoy_sales"] = _to_int(row.get("volume"))
            ent["yoy_revenue"] = _to_float(row.get("amount"))
            ent["yoy_ad_spend"] = _to_float(row.get("spend"))
            ent["yoy_orders"] = _to_int(row.get("order_items"))
            ent["yoy_promo_amount"] = _to_float(row.get("promotion_discount"))
            ent["yoy_net_revenue"] = _to_float(row.get("net_amount"))
            ent["yoy_return_rate"] = _to_float(row.get("return_rate"))
            ent["yoy_impressions"] = _to_int(row.get("impressions"))
            ent["yoy_clicks"] = _to_int(row.get("clicks"))
            ent["yoy_ad_orders"] = _to_int(row.get("ad_order_quantity"))
            ent["yoy_ad_units"] = _to_int(row.get("ads_sales_volume_quantity"))
            ent["yoy_ad_sales"] = _to_float(row.get("ad_sales_amount"))

    return list(by_msku.values())


def fetch_lingxing_asin_session_baselines(
    client: Any,
    sid: int,
    start_d: date,
    end_d: date,
    *,
    prev_range: tuple[date, date] | None = None,
    yoy_range: tuple[date, date] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch ASIN-level session MoM/YoY baselines via summary_field=asin."""
    span_days = max(1, (end_d - start_d).days + 1)
    if prev_range is not None:
        prev_start, prev_end = prev_range
    else:
        prev_end = start_d - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span_days - 1)
    if yoy_range is not None:
        yoy_start, yoy_end = yoy_range
    else:
        yoy_start = _shift_year(start_d, -1)
        yoy_end = _shift_year(end_d, -1)

    by_asin: dict[str, dict[str, Any]] = {}

    def _asin_of(row: dict[str, Any]) -> str:
        asins = row.get("asins")
        if isinstance(asins, list) and asins and isinstance(asins[0], dict):
            return str(asins[0].get("asin") or "").strip().upper()
        return ""

    for row in _fetch_asin_list_window(client, sid, prev_start, prev_end, summary_field="asin"):
        asin = _asin_of(row)
        if not asin:
            continue
        ent = by_asin.setdefault(asin, {})
        ent["prev_sessions"] = _to_int(row.get("sessions_total"))
        ent["prev_mobile_sessions"] = _to_int(row.get("sessions_mobile"))
        ent["prev_pc_sessions"] = _to_int(row.get("sessions"))

    time.sleep(1.2)
    for row in _fetch_asin_list_window(client, sid, yoy_start, yoy_end, summary_field="asin"):
        asin = _asin_of(row)
        if not asin:
            continue
        ent = by_asin.setdefault(asin, {})
        ent["yoy_sessions"] = _to_int(row.get("sessions_total"))
        ent["yoy_mobile_sessions"] = _to_int(row.get("sessions_mobile"))
        ent["yoy_pc_sessions"] = _to_int(row.get("sessions"))

    return by_asin


def sync_lingxing_preset_periods(
    store: CatalogStore,
    client: Any,
    sid: int,
    marketplace: str,
    periods: tuple[str, ...] = ("1d", "7d", "14d", "30d", "this_week", "last_week", "this_month", "last_month"),
) -> dict[str, int]:
    tz_name = _MKT_TIMEZONES.get(marketplace.upper(), "America/Los_Angeles")
    today_local = datetime.now(ZoneInfo(tz_name)).date()
    counts: dict[str, int] = {}
    for idx, per in enumerate(periods):
        start_d, end_d, prev_rng, yoy_rng = compute_period_window(per, today_local)
        if idx > 0:
            time.sleep(1.2)
        rows = fetch_lingxing_range_metrics(
            client, sid, start_d, end_d, include_yoy=True, prev_range=prev_rng, yoy_range=yoy_rng
        )
        if rows:
            counts[per] = store.upsert_period_metrics(
                marketplace, per, rows, start_date=start_d.isoformat(), end_date=end_d.isoformat()
            )
        time.sleep(1.2)
        sess_base = fetch_lingxing_asin_session_baselines(
            client, sid, start_d, end_d, prev_range=prev_rng, yoy_range=yoy_rng
        )
        if sess_base:
            store.update_period_asin_session_baselines(
                marketplace, per, sess_base, start_date=start_d.isoformat(), end_date=end_d.isoformat()
            )
    return counts


def sync_marketplace_lingxing(
    store: CatalogStore,
    marketplace: str,
    *,
    client: Any | None = None,
) -> int:
    mkt = marketplace.upper()
    if mkt not in LINGXING_SIDS:
        raise ValueError(f"Unsupported marketplace: {marketplace}")
    sid = LINGXING_SIDS[mkt]
    started = store._ts()
    try:
        if client is None:
            client = _load_lingxing_client()
        listings = _fetch_paginated(client, "/erp/sc/data/mws/listing", {"sid": sid})
        local_products = _fetch_paginated(client, "/erp/sc/routing/data/local_inventory/productList", {})
        merged = merge_lingxing_data(listings, local_products, marketplace=mkt, sid=sid)
        count = store.upsert_lingxing_rows(mkt, merged)
        store.backfill_sp_metadata(mkt, extract_sp_backfill_rows(listings))
        store.fill_blank_manual_meta(mkt, infer_manual_meta_rows(listings), updated_by="auto_sync")
        try:
            comp_rows = fetch_lingxing_comparisons(client, sid, mkt)
            if comp_rows:
                store.update_lingxing_comparisons(mkt, comp_rows)
                yest = (datetime.now(ZoneInfo(_MKT_TIMEZONES.get(mkt, "America/Los_Angeles"))).date() - timedelta(days=1)).isoformat()
                store.seed_prev_bsr_snapshots(mkt, comp_rows, snapshot_date=yest)
            sync_lingxing_preset_periods(store, client, sid, mkt)
        except Exception:
            pass
        store.record_sync_run(
            source="lingxing",
            marketplace=mkt,
            status="success",
            rows_count=count,
            started_at=started,
        )
        return count
    except Exception as exc:
        store.record_sync_run(
            source="lingxing",
            marketplace=mkt,
            status="failed",
            rows_count=0,
            detail=str(exc),
            started_at=started,
        )
        raise
