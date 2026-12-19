"""Amazon SP-API catalog & FBA inventory synchronizer for US / UK / DE."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
import gzip
import io
import json
import logging
import os
from pathlib import Path
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from catalog.store import CatalogStore


@dataclass(frozen=True)
class MarketplaceConfig:
    code: str
    marketplace_id: str
    endpoint: str
    token_key: str
    currency: str


MARKETPLACES: dict[str, MarketplaceConfig] = {
    "US": MarketplaceConfig(
        code="US",
        marketplace_id="ATVPDKIKX0DER",
        endpoint="https://sellingpartnerapi-na.amazon.com",
        token_key="北美令牌",
        currency="USD",
    ),
    "UK": MarketplaceConfig(
        code="UK",
        marketplace_id="A1F83G8C2ARO7P",
        endpoint="https://sellingpartnerapi-eu.amazon.com",
        token_key="欧洲和英国令牌",
        currency="GBP",
    ),
    "DE": MarketplaceConfig(
        code="DE",
        marketplace_id="A1PA6795UKMFR9",
        endpoint="https://sellingpartnerapi-eu.amazon.com",
        token_key="欧洲和英国令牌",
        currency="EUR",
    ),
}

_TOKEN_ENDPOINT = "https://api.amazon.com/auth/o2/token"


def _default_sp_info_path() -> Path:
    env_path = os.environ.get("PORTAL_SP_API_INFO_PATH", "").strip()
    if env_path:
        return Path(env_path)
    projects_root = Path(os.environ.get("PORTAL_PROJECTS_ROOT", Path(__file__).resolve().parents[2]))
    return projects_root / "amazon_sp_api" / "sp api info.txt"


def load_sp_credentials(marketplace: str, path: Path | str | None = None) -> dict[str, str]:
    mkt = marketplace.upper()
    if mkt not in MARKETPLACES:
        raise ValueError(f"Unsupported marketplace: {marketplace}")
    cfg = MARKETPLACES[mkt]
    target = Path(path) if path is not None else _default_sp_info_path()
    try:
        lines = target.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        raise RuntimeError(f"SP-API 凭据文件不可读: {target.name}") from None

    values: dict[str, str] = {}
    for raw in lines:
        if ":" in raw:
            k, v = raw.split(":", 1)
        elif "=" in raw:
            k, v = raw.split("=", 1)
        else:
            continue
        values[k.strip()] = v.strip()

    required = (cfg.token_key, "客户端编码", "客户端密钥")
    missing = [key for key in required if not values.get(key)]
    if missing:
        raise RuntimeError("SP-API 凭据缺少字段: " + ", ".join(missing))

    return {
        "refresh_token": values[cfg.token_key],
        "client_id": values["客户端编码"],
        "client_secret": values["客户端密钥"],
        "endpoint": cfg.endpoint,
        "marketplace_id": cfg.marketplace_id,
    }


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _to_int(value: Any) -> int:
    if value is None:
        return 0
    s = str(value).strip().replace(",", "")
    if not s:
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _pick(row: dict[str, Any], *candidates: str) -> str:
    lower_map = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    for name in candidates:
        val = lower_map.get(name.lower())
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    return ""


def _is_resale_msku(msku: str) -> bool:
    return msku.strip().lower().startswith("amzn.gr.")


def parse_listings_tsv(
    text: str,
    *,
    marketplace: str,
    marketplace_id: str,
    default_currency: str,
) -> list[dict[str, Any]]:
    """Parse GET_MERCHANT_LISTINGS_ALL_DATA TSV report."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter="\t")
    rows: list[dict[str, Any]] = []
    for raw in reader:
        msku = _pick(raw, "seller-sku", "sku", "卖家 sku")
        if not msku or _is_resale_msku(msku):
            continue
        asin = _pick(raw, "asin1", "asin", "product-id")
        title = _pick(raw, "item-name", "title", "商品名称")
        status = _pick(raw, "status", "状态")
        channel = _pick(raw, "fulfillment-channel", "配送方式")
        price = _to_float(_pick(raw, "price", "价格"))
        open_date = _pick(raw, "open-date", "开售日期")
        rows.append({
            "marketplace": marketplace.upper(),
            "marketplace_id": marketplace_id,
            "msku": msku,
            "asin": asin.upper(),
            "parent_asin": "",
            "fnsku": "",
            "title": title,
            "listing_status": status,
            "fulfillment_channel": channel,
            "price": price,
            "currency": default_currency,
            "open_date": open_date,
        })
    return rows


def parse_fba_inventory_tsv(text: str) -> dict[str, dict[str, Any]]:
    """Parse GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA TSV report keyed by msku."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter="\t")
    result: dict[str, dict[str, Any]] = {}
    for raw in reader:
        msku = _pick(raw, "sku", "seller-sku", "msku")
        if not msku or _is_resale_msku(msku):
            continue
        result[msku] = {
            "fnsku": _pick(raw, "fnsku"),
            "asin": _pick(raw, "asin").upper(),
            "fba_available": _to_int(_pick(raw, "afn-fulfillable-quantity", "available")),
            "fba_inbound": (
                _to_int(_pick(raw, "afn-inbound-working-quantity"))
                + _to_int(_pick(raw, "afn-inbound-shipped-quantity"))
                + _to_int(_pick(raw, "afn-inbound-receiving-quantity"))
            ),
            "fba_reserved": _to_int(_pick(raw, "afn-reserved-quantity")),
            "fba_unfulfillable": _to_int(_pick(raw, "afn-unsellable-quantity")),
        }
    return result


def parse_fba_fees_tsv(text: str) -> dict[str, dict[str, Any]]:
    """Parse GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA TSV report keyed by msku."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter="\t")
    result: dict[str, dict[str, Any]] = {}
    for raw in reader:
        msku = _pick(raw, "sku", "seller-sku", "msku")
        if not msku or _is_resale_msku(msku):
            continue
        fba_fee = _to_float(_pick(raw, "expected-fulfillment-fee-per-unit", "estimated-pick-pack-fee-per-unit"))
        referral_fee = _to_float(_pick(raw, "estimated-referral-fee-per-unit"))
        sales_price = _to_float(_pick(raw, "sales-price"))
        your_price = _to_float(_pick(raw, "your-price"))
        sale_price = sales_price if (sales_price is not None and sales_price > 0 and sales_price != your_price) else None
        result[msku] = {
            "fba_fee": fba_fee,
            "referral_fee": referral_fee,
            "sale_price": sale_price,
        }
    return result


def merge_sp_reports(
    listings: list[dict[str, Any]],
    inventory: dict[str, dict[str, Any]],
    *,
    marketplace: str,
    marketplace_id: str,
    default_currency: str,
    fees: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    by_msku: dict[str, dict[str, Any]] = {}
    fees_map = fees or {}
    for row in listings:
        item = dict(row)
        inv = inventory.get(row["msku"])
        if inv:
            item["fnsku"] = inv.get("fnsku") or item.get("fnsku") or ""
            item["asin"] = item.get("asin") or inv.get("asin") or ""
            item["fba_available"] = inv.get("fba_available", 0)
            item["fba_inbound"] = inv.get("fba_inbound", 0)
            item["fba_reserved"] = inv.get("fba_reserved", 0)
            item["fba_unfulfillable"] = inv.get("fba_unfulfillable", 0)
        fee_info = fees_map.get(row["msku"])
        if fee_info:
            if fee_info.get("fba_fee") is not None:
                item["fba_fee"] = fee_info["fba_fee"]
            if fee_info.get("referral_fee") is not None:
                item["referral_fee"] = fee_info["referral_fee"]
            if fee_info.get("sale_price") is not None:
                item["sale_price"] = fee_info["sale_price"]
        is_empty_shell = (
            (item.get("listing_status") or "").strip().lower() == "incomplete"
            and item.get("price") is None
            and int(item.get("fba_available") or 0) == 0
            and int(item.get("fba_inbound") or 0) == 0
        )
        if is_empty_shell:
            continue
        by_msku[row["msku"]] = item

    for msku, inv in inventory.items():
        if msku not in by_msku:
            by_msku[msku] = {
                "marketplace": marketplace.upper(),
                "marketplace_id": marketplace_id,
                "msku": msku,
                "asin": inv.get("asin") or "",
                "parent_asin": "",
                "fnsku": inv.get("fnsku") or "",
                "title": "",
                "listing_status": "",
                "fulfillment_channel": "AMAZON",
                "price": None,
                "currency": default_currency,
                "fba_available": inv.get("fba_available", 0),
                "fba_inbound": inv.get("fba_inbound", 0),
                "fba_reserved": inv.get("fba_reserved", 0),
                "fba_unfulfillable": inv.get("fba_unfulfillable", 0),
                "open_date": "",
            }
    return list(by_msku.values())


class SpApiReportClient:
    """Minimal SP-API Reports client using LWA refresh tokens."""

    def __init__(self, creds: dict[str, str], *, timeout: float = 45.0) -> None:
        self._creds = creds
        self._timeout = timeout
        self._token: str | None = None

    def _get_token(self) -> str:
        if self._token:
            return self._token
        body = urllib.parse.urlencode({
            "grant_type": "refresh_token",
            "refresh_token": self._creds["refresh_token"],
            "client_id": self._creds["client_id"],
            "client_secret": self._creds["client_secret"],
        }).encode("utf-8")
        req = urllib.request.Request(_TOKEN_ENDPOINT, data=body, method="POST")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        token = payload.get("access_token")
        if not token:
            raise RuntimeError("SP-API LWA 鉴权未返回 access_token")
        self._token = token
        return token

    def _api_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(4):
            token = self._get_token()
            url = self._creds["endpoint"].rstrip("/") + path
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {
                "x-amz-access-token": token,
                "Accept": "application/json",
            }
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 3:
                    wait_s = 20.0 * (attempt + 1)
                    time.sleep(wait_s)
                    continue
                raise
        raise RuntimeError("SP-API 请求重试次数耗尽")

    def download_report(
        self,
        report_type: str,
        marketplace_id: str,
        *,
        max_wait_sec: float = 180.0,
        extra_body: dict[str, Any] | None = None,
    ) -> str:
        body: dict[str, Any] = {"reportType": report_type, "marketplaceIds": [marketplace_id]}
        if extra_body:
            body.update(extra_body)
        created = self._api_json(
            "POST",
            "/reports/2021-06-30/reports",
            body,
        )
        report_id = created["reportId"]
        deadline = time.monotonic() + max_wait_sec
        doc_id = None
        while time.monotonic() < deadline:
            info = self._api_json("GET", f"/reports/2021-06-30/reports/{report_id}")
            status = info.get("processingStatus")
            if status == "DONE":
                doc_id = info.get("reportDocumentId")
                break
            if status in {"FATAL", "CANCELLED"}:
                raise RuntimeError(f"SP-API 报告 {report_type} 失败: {status}")
            time.sleep(3.0)
        if not doc_id:
            raise RuntimeError(f"SP-API 报告 {report_type} 等待超时")

        doc_info = self._api_json("GET", f"/reports/2021-06-30/documents/{doc_id}")
        req = urllib.request.Request(doc_info["url"], method="GET")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            raw_bytes = resp.read()
        if str(doc_info.get("compressionAlgorithm") or "").upper() == "GZIP":
            raw_bytes = gzip.decompress(raw_bytes)
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                return raw_bytes.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="replace")


def _first_attr_val(attrs: dict[str, Any], key: str) -> str:
    entries = attrs.get(key)
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and entry.get("value") not in (None, ""):
                return str(entry["value"]).strip()
    return ""


def parse_catalog_item_attributes(item: dict[str, Any]) -> dict[str, str]:
    """Extract official parent_asin, color, size, and 3rd variation dimension from SP-API Catalog Item."""
    attrs = item.get("attributes") or {}
    summaries = item.get("summaries") or []
    s0 = summaries[0] if summaries and isinstance(summaries[0], dict) else {}

    parent_asin = ""
    theme_attrs: list[str] = []
    for rel_group in (item.get("relationships") or []):
        for rel in (rel_group.get("relationships") or []):
            if rel.get("type") == "VARIATION":
                if rel.get("parentAsins") and not parent_asin:
                    parent_asin = str(rel["parentAsins"][0] or "").strip().upper()
                vt = rel.get("variationTheme") or {}
                if isinstance(vt.get("attributes"), list) and not theme_attrs:
                    theme_attrs = [str(a).strip().lower() for a in vt["attributes"] if str(a).strip()]

    sp_color = _first_attr_val(attrs, "color") or str(s0.get("color") or "").strip()
    sp_size = _first_attr_val(attrs, "size") or str(s0.get("size") or "").strip()
    extra_dims = [a for a in theme_attrs if a not in ("color", "size")]
    sp_style = ""
    for dim in extra_dims:
        val = _first_attr_val(attrs, dim)
        if val:
            sp_style = val
            break
    bullets: list[str] = []
    for entry in (attrs.get("bullet_point") or []):
        if isinstance(entry, dict) and entry.get("value") is not None:
            txt = str(entry["value"]).strip()
            if txt:
                bullets.append(txt)
    return {
        "parent_asin": parent_asin,
        "sp_color": sp_color,
        "sp_size": sp_size,
        "sp_style": sp_style,
        "bullet_points": json.dumps(bullets, ensure_ascii=False) if bullets else "",
    }


def fetch_catalog_attributes_batch(
    client: Any,
    marketplace_id: str,
    asins: list[str],
    *,
    batch_size: int = 20,
) -> dict[str, dict[str, str]]:
    """Batch-fetch official variation attributes from SP-API Catalog Items v2022-04-01."""
    unique_asins: list[str] = []
    seen: set[str] = set()
    for a in asins:
        clean = str(a or "").strip().upper()
        if clean and clean not in seen:
            seen.add(clean)
            unique_asins.append(clean)

    results: dict[str, dict[str, str]] = {}
    for idx in range(0, len(unique_asins), batch_size):
        chunk = unique_asins[idx:idx + batch_size]
        query = urllib.parse.urlencode({
            "marketplaceIds": marketplace_id,
            "identifiers": ",".join(chunk),
            "identifiersType": "ASIN",
            "includedData": "attributes,summaries,relationships",
            "pageSize": str(len(chunk)),
        })
        path = f"/catalog/2022-04-01/items?{query}"
        payload = None
        for attempt in range(2):
            try:
                payload = client._api_json("GET", path)
                break
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt == 0:
                    time.sleep(0.8)
                else:
                    raise
        for item in (payload or {}).get("items") or []:
            asin = str(item.get("asin") or "").strip().upper()
            if asin:
                results[asin] = parse_catalog_item_attributes(item)
        if idx + batch_size < len(unique_asins):
            time.sleep(0.35)
    return results


def parse_listings_item_pricing(item: dict[str, Any]) -> dict[str, Any]:
    """Extract list_price, our_price, discounted_price and schedule validity from Listings Item."""
    attrs = item.get("attributes") or {}
    original_price = None
    lp_entries = attrs.get("list_price")
    if isinstance(lp_entries, list) and lp_entries and isinstance(lp_entries[0], dict):
        lp_val = _to_float(lp_entries[0].get("value"))
        if lp_val is not None and lp_val > 0:
            original_price = lp_val

    offers = attrs.get("purchasable_offer")
    chosen_offer = None
    if isinstance(offers, list):
        for off in offers:
            if isinstance(off, dict) and str(off.get("audience") or "").upper() == "ALL":
                chosen_offer = off
                break
        if chosen_offer is None:
            for off in offers:
                if isinstance(off, dict) and str(off.get("audience") or "").upper() not in ("B2B", "FULFILLMENTONLY"):
                    chosen_offer = off
                    break

    price = None
    sale_price = None
    sale_start_date = ""
    sale_end_date = ""
    if isinstance(chosen_offer, dict):
        our_list = chosen_offer.get("our_price")
        if isinstance(our_list, list) and our_list and isinstance(our_list[0], dict):
            sched = our_list[0].get("schedule")
            if isinstance(sched, list) and sched and isinstance(sched[0], dict):
                p_val = _to_float(sched[0].get("value_with_tax"))
                if p_val is not None and p_val > 0:
                    price = p_val
        disc_list = chosen_offer.get("discounted_price")
        if isinstance(disc_list, list) and disc_list and isinstance(disc_list[0], dict):
            sched = disc_list[0].get("schedule")
            if isinstance(sched, list) and sched and isinstance(sched[0], dict):
                sp_val = _to_float(sched[0].get("value_with_tax"))
                if sp_val is not None and sp_val > 0:
                    sale_price = sp_val
                sale_start_date = str(sched[0].get("start_at") or "").strip()
                sale_end_date = str(sched[0].get("end_at") or "").strip()

    return {
        "original_price": original_price,
        "price": price,
        "sale_price": sale_price,
        "sale_start_date": sale_start_date,
        "sale_end_date": sale_end_date,
    }


def resolve_seller_id(marketplace: str) -> str:
    mkt = marketplace.upper()
    env_val = (
        os.environ.get(f"PORTAL_SP_SELLER_ID_{mkt}")
        or os.environ.get("SP_API_SELLER_ID")
        or os.environ.get("AMAZON_SELLER_ID")
        or ""
    ).strip()
    if env_val:
        return env_val
    from catalog.sync_lingxing import LINGXING_SIDS, _load_lingxing_client

    sid = LINGXING_SIDS.get(mkt)
    if not sid:
        return ""
    lx = _load_lingxing_client()
    resp = lx.post("/erp/sc/data/seller/lists", {})
    for row in (resp.get("data") or []):
        if int(row.get("sid") or 0) == sid:
            cand = str(row.get("seller_id") or "").strip()
            if cand.startswith("A"):
                return cand
    return ""


def fetch_listings_pricing_and_skus(
    client: Any,
    seller_id: str,
    marketplace_id: str,
    *,
    page_size: int = 20,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Paginate SP-API searchListingsItems to fetch pricing and ASIN->SellerSKU map (including parents)."""
    pricing: dict[str, dict[str, Any]] = {}
    sku_by_asin: dict[str, str] = {}
    page_token: str | None = None
    while True:
        params: dict[str, str] = {
            "marketplaceIds": marketplace_id,
            "includedData": "attributes,summaries",
            "pageSize": str(page_size),
        }
        if page_token:
            params["pageToken"] = page_token
        path = f"/listings/2021-08-01/items/{urllib.parse.quote(seller_id, safe='')}?{urllib.parse.urlencode(params)}"
        payload = None
        for attempt in range(2):
            try:
                payload = client._api_json("GET", path)
                break
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt == 0:
                    time.sleep(0.8)
                else:
                    raise
        for item in (payload or {}).get("items") or []:
            msku = str(item.get("sku") or "").strip()
            if not msku or _is_resale_msku(msku):
                continue
            pricing[msku] = parse_listings_item_pricing(item)
            summaries = item.get("summaries") or []
            asin = str((summaries[0].get("asin") if summaries and isinstance(summaries[0], dict) else "") or "").strip().upper()
            if asin and asin not in sku_by_asin:
                sku_by_asin[asin] = msku
        page_token = ((payload or {}).get("pagination") or {}).get("nextToken")
        if not page_token:
            break
        time.sleep(0.25)
    return pricing, sku_by_asin


def fetch_listings_pricing_all(
    client: Any,
    seller_id: str,
    marketplace_id: str,
    *,
    page_size: int = 20,
) -> dict[str, dict[str, Any]]:
    """Paginate SP-API searchListingsItems to fetch list_price, price, sale_price & validity."""
    pricing, _ = fetch_listings_pricing_and_skus(client, seller_id, marketplace_id, page_size=page_size)
    return pricing


_SP_MKT_TZ = {
    "US": "America/Los_Angeles",
    "UK": "Europe/London",
    "DE": "Europe/Berlin",
}


def fetch_sp_sales_traffic_range(
    client: SpApiReportClient,
    marketplace_id: str,
    start_d: Any,
    end_d: Any,
) -> dict[str, dict[str, Any]]:
    """Fetch child-ASIN Sales & Traffic report for [start_d, end_d] from official SP-API."""
    raw_json = client.download_report(
        "GET_SALES_AND_TRAFFIC_REPORT",
        marketplace_id,
        extra_body={
            "dataStartTime": f"{start_d.isoformat()}T00:00:00Z",
            "dataEndTime": f"{end_d.isoformat()}T23:59:59Z",
            "reportOptions": {"dateGranularity": "DAY", "asinGranularity": "CHILD"},
        },
    )
    data = json.loads(raw_json)
    results: dict[str, dict[str, Any]] = {}
    for entry in data.get("salesAndTrafficByAsin") or []:
        if not isinstance(entry, dict):
            continue
        asin = str(entry.get("childAsin") or "").strip().upper()
        if not asin:
            continue
        sales = entry.get("salesByAsin") or {}
        traffic = entry.get("trafficByAsin") or {}
        sessions = int(traffic.get("sessions") or 0)
        orders = int(sales.get("totalOrderItems") or 0)
        units = int(sales.get("unitsOrdered") or 0)
        ops_sales = sales.get("orderedProductSales") or {}
        revenue = _to_float(ops_sales.get("amount"))
        if sessions > 0:
            cvr = round(orders / sessions, 4)
        else:
            usp = _to_float(traffic.get("unitSessionPercentage"))
            cvr = round(usp / 100.0, 4) if usp is not None else None
        results[asin] = {
            "sp_sessions_30d": sessions,
            "sp_mobile_sessions_30d": int(traffic.get("mobileAppSessions") or 0),
            "sp_pc_sessions_30d": int(traffic.get("browserSessions") or 0),
            "sp_orders_30d": orders,
            "sp_units_30d": units,
            "sp_revenue_30d": revenue,
            "sp_cvr_30d": cvr,
        }
    return results


def fetch_sp_sales_traffic_30d(
    client: SpApiReportClient,
    marketplace_id: str,
    marketplace: str,
) -> dict[str, dict[str, Any]]:
    """Fetch 30D child-ASIN Sales & Traffic report from official SP-API."""
    tz_name = _SP_MKT_TZ.get(marketplace.upper(), "America/Los_Angeles")
    end_d = datetime.now(ZoneInfo(tz_name)).date() - timedelta(days=1)
    start_d = end_d - timedelta(days=29)
    return fetch_sp_sales_traffic_range(client, marketplace_id, start_d, end_d)


def sync_sp_preset_periods(
    store: CatalogStore,
    client: SpApiReportClient,
    marketplace_id: str,
    marketplace: str,
    periods: tuple[str, ...] = ("1d", "7d", "14d", "30d", "this_week", "last_week", "this_month", "last_month"),
) -> dict[str, int]:
    from catalog.sync_lingxing import compute_period_window

    tz_name = _SP_MKT_TZ.get(marketplace.upper(), "America/Los_Angeles")
    today_local = datetime.now(ZoneInfo(tz_name)).date()
    counts: dict[str, int] = {}
    window_cache: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for per in periods:
        start_d, end_d, _, _ = compute_period_window(per, today_local)
        wkey = (start_d.isoformat(), end_d.isoformat())
        st_map = window_cache.get(wkey)
        if st_map is None:
            st_map = fetch_sp_sales_traffic_range(client, marketplace_id, start_d, end_d)
            window_cache[wkey] = st_map
        if st_map:
            if per == "30d":
                store.update_sp_sales_traffic(marketplace, st_map)
            counts[per] = store.update_period_sp_traffic(
                marketplace, per, st_map, start_date=wkey[0], end_date=wkey[1]
            )
    return counts


def sync_marketplace_sp(
    store: CatalogStore,
    marketplace: str,
    *,
    client: Any | None = None,
) -> int:
    mkt = marketplace.upper()
    cfg = MARKETPLACES[mkt]
    started = store._ts()
    try:
        if client is None:
            creds = load_sp_credentials(mkt)
            client = SpApiReportClient(creds)
        listings_tsv = client.download_report("GET_MERCHANT_LISTINGS_ALL_DATA", cfg.marketplace_id)
        inventory_tsv = client.download_report("GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA", cfg.marketplace_id)
        listings = parse_listings_tsv(
            listings_tsv,
            marketplace=mkt,
            marketplace_id=cfg.marketplace_id,
            default_currency=cfg.currency,
        )
        inventory = parse_fba_inventory_tsv(inventory_tsv)
        fees_map: dict[str, dict[str, Any]] = {}
        try:
            fees_tsv = client.download_report("GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA", cfg.marketplace_id)
            fees_map = parse_fba_fees_tsv(fees_tsv)
        except Exception:
            logging.getLogger(__name__).warning("SP-API FBA fees report failed for %s", mkt, exc_info=True)
        merged = merge_sp_reports(
            listings,
            inventory,
            marketplace=mkt,
            marketplace_id=cfg.marketplace_id,
            default_currency=cfg.currency,
            fees=fees_map,
        )
        count = store.upsert_sp_rows(mkt, merged)
        try:
            asins = [r.get("asin") or "" for r in merged]
            if any(asins) and hasattr(client, "_api_json"):
                attrs = fetch_catalog_attributes_batch(client, cfg.marketplace_id, asins)
                store.update_sp_catalog_attributes(mkt, attrs)
        except Exception:
            logging.getLogger(__name__).warning("SP-API catalog attributes enrichment failed for %s", mkt, exc_info=True)
        try:
            if hasattr(client, "_api_json"):
                seller_id = resolve_seller_id(mkt)
                if seller_id:
                    pricing, sku_by_asin = fetch_listings_pricing_and_skus(client, seller_id, cfg.marketplace_id)
                    store.update_sp_pricing(mkt, pricing)
                    store.update_sp_parent_skus(mkt, sku_by_asin)
        except Exception:
            logging.getLogger(__name__).warning("SP-API listings pricing enrichment failed for %s", mkt, exc_info=True)
        try:
            if hasattr(client, "download_report") and hasattr(client, "_api_json"):
                sync_sp_preset_periods(store, client, cfg.marketplace_id, mkt)
        except Exception:
            logging.getLogger(__name__).warning("SP-API sales & traffic report failed for %s", mkt, exc_info=True)
        store.record_sync_run(
            source="sp_api",
            marketplace=mkt,
            status="success",
            rows_count=count,
            started_at=started,
        )
        return count
    except Exception as exc:
        store.record_sync_run(
            source="sp_api",
            marketplace=mkt,
            status="failed",
            rows_count=0,
            detail=str(exc),
            started_at=started,
        )
        raise
