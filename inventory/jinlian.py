"""Read-only Jinlian International API v1 integration for the inventory console."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from http.client import HTTPException, HTTPSConnection
import json
import math
import os
import time
from typing import Annotated, Any, Literal
from urllib.parse import urlencode
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from inventory.store import InventoryStore

_HOST = "prod.jlfba.com"
CARRIER_ID = "jinlian"
CARRIER_NAME = "锦联国际"
_MAX_RESPONSE = 8 * 1024 * 1024
_MAX_LIST_PAGES = 10
_MAX_WAYBILL_PAGES = 5
_BEIJING = timezone(timedelta(hours=8))
_COUNTRIES = {"US": "US", "UK": "GB", "DE": "DE"}
OrderNumber = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=100,
    pattern=r"^[\p{L}\p{N}._:/#() +\-]+$",
)]


class ShipmentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    marketplace: Literal["", "US", "UK", "DE"] = ""
    date_start: date | None = None
    date_end: date | None = None
    order_numbers: list[OrderNumber] = Field(default_factory=list, max_length=50)


class TrackingQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_number: OrderNumber


class RateQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    country: str = Field(pattern=r"^[A-Z]{2}$")
    weight: Decimal = Field(gt=0, le=100000, decimal_places=3)
    package_type: Literal["parcel", "bag", "document"] = "parcel"
    billing_location: int = Field(gt=0)
    has_battery: bool = False
    is_liquid: bool = False
    us_import_fee: bool = False


class CarrierError(Exception):
    """Only messages suitable for console users may cross this boundary."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> str:
    return str(value).strip() if isinstance(value, (int, float, str)) else ""


def _records(value: Any) -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise CarrierError("锦联返回的数据格式异常，请稍后重试")
    return value


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _query_batches(numbers: list[str]):
    """Keep multi-order GETs within the service's page and request-line limits."""
    batch = []
    length = 0
    for number in numbers:
        size = len(number.encode("utf-8")) * 3 + 1
        if batch and (len(batch) >= 50 or length + size > 6000):
            yield batch
            batch = []
            length = 0
        batch.append(number)
        length += size
    if batch:
        yield batch


def _trajectory(item: dict) -> dict:
    return {
        "time": _text(item.get("time")),
        "location": _text(item.get("location") or item.get("eventPlace")),
        "content": _text(item.get("content")),
    }


def _shipment(row: dict, waybill: dict) -> dict:
    # Only expose operational fields. Raw responses include names, addresses and file URLs.
    info = row["basicInfo"]
    receipt = _object(info.get("waybillBasicInfo"))
    recipient = _object(row.get("recipient"))
    product = _object(waybill.get("productSoldInfo")) or _object(info.get("productSoldInfo"))
    country = _object(info.get("destinationCountryInfo")) or _object(waybill.get("destinationCountryInfo"))
    history = _records(receipt.get("trajectory") or [])
    latest = next((event for event in history if not event.get("isInternal")), None)
    return {
        "order_number": _text(info.get("customerOrderNumber")),
        "service_number": _text(info.get("serviceOrderNumber") or waybill.get("serviceOrderNumber")),
        "transfer_number": _text(waybill.get("ChannelTransferMainOrder") or waybill.get("channelSalesNumber")
                                 or receipt.get("ChannelTransferMainOrder") or info.get("channelSalesNumber")),
        "created_at": _text(info.get("createdAt") or row.get("createdAt")),
        "country": _text(country.get("countryCode")),
        "country_name": _text(country.get("countryNameCn")),
        "warehouse": _text(recipient.get("fbaWarehouseCode") or _object(receipt.get("recipient")).get("fbaWarehouseCode")),
        "product": _text(product.get("productNameCN") or product.get("productNameCn")),
        "product_code": _text(product.get("productCode")),
        "order_status": _text(info.get("orderStatus")),
        "waybill_status": _text(waybill.get("orderStatus")),
        "has_waybill": bool(waybill or receipt),
        "quantity": _number(waybill.get("receiptQuantity", info.get("quantity"))),
        "weight": _number(waybill.get("receiptWeight", receipt.get("receiptWeight", info.get("cargoWeight")))),
        "charge_weight": _number(waybill.get("receiptChargeWeight",
                                             receipt.get("receiptChargeWeight", info.get("totalChargeableWeight")))),
        "latest": _trajectory(latest) if latest else None,
        "boxes": [{
            "box": _text(good.get("boxNo")),
            **{key: _number(good.get(key)) for key in ("length", "width", "height", "weight")},
            "volume_weight": _number(good.get("volumeWeight")),
            "charge_weight": _number(good.get("chargeWeight")),
        } for good in _records(waybill.get("receiptGoods") or [])],
    }


def _map_upstream_error(message: str) -> tuple[str, int]:
    """Map upstream business error keywords to safe user-facing Chinese messages."""
    low = message.lower()
    if "签名" in message or "apikey" in low or "partnercode" in low:
        return "锦联验证失败，请联系管理员检查凭据和服务器时间", 502
    if "频繁" in message or "rate limit" in low or "too many" in low:
        return "锦联查询过于频繁，请稍后重试", 429
    if any(k in message or k in low for k in ("重量", "超重", "weight")):
        return "货物重量超出渠道限制，请调整重量后重试", 400
    if any(k in message or k in low for k in ("电池", "液体", "违禁", "battery", "liquid")):
        return "当前货物属性（带电/液体等）暂不支持报价，请核对后重试", 400
    if any(k in message or k in low for k in ("收货点", "billinglocation", "warehouse")):
        return "所选收货点不可用，请更换收货点后重试", 400
    if any(k in message or k in low for k in ("日期", "时间范围", "datestart", "dateend")):
        return "查询日期格式或范围不符合锦联要求，请调整后重试", 400
    return "锦联未能完成查询，请核对条件后重试", 502


class JinlianClient:
    def __init__(self) -> None:
        self._key = os.getenv("PORTAL_JINLIAN_API_KEY", "").strip()
        self._partner = os.getenv("PORTAL_JINLIAN_PARTNER_CODE", "").strip()
        self._secret = os.getenv("PORTAL_JINLIAN_APP_SECRET", "").strip()

    @property
    def configured(self) -> bool:
        return bool(all((self._key, self._partner, self._secret)))

    def _request(self, action: str, params: dict | None = None, *, body: dict | None = None):
        if not all((self._key, self._partner, self._secret)):
            raise CarrierError("锦联国际尚未配置，请联系管理员配置物流商凭据", 503)
        stamp = str(time.time_ns() // 1_000_000)
        path = "/api/v1/shipment/" + action
        payload = None
        if body is not None:
            content = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
            payload = content.encode("utf-8")
        else:
            # The signature uses decoded values in wire order, including Chinese order numbers.
            content = "&".join(f"{key}={value}" for key, value in (params or {}).items())
            if params:
                path += "?" + urlencode(params, safe=",")
        signature = hashlib.md5((content + stamp + self._secret).encode("utf-8"), usedforsecurity=False).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "apikey": self._key,
            "partnercode": self._partner,
            "requestid": str(uuid4()),
            "timestamps": stamp,
            "sign": signature,
        }
        # Fixed HTTPS origin. Never forward credentials to a redirect or proxy URL from the client.
        try:
            with closing(HTTPSConnection(_HOST, timeout=12)) as conn:
                conn.request("POST" if payload else "GET", path, body=payload, headers=headers)
                response = conn.getresponse()
                if response.status == 429:
                    raise CarrierError("锦联查询过于频繁，请稍后重试", 429)
                if response.status in (401, 403):
                    raise CarrierError("锦联验证失败，请联系管理员检查接口权限和凭据")
                if response.status >= 500 or 300 <= response.status < 400:
                    raise CarrierError("锦联服务暂时不可用，请稍后重试")
                raw = response.read(_MAX_RESPONSE + 1)
                if len(raw) > _MAX_RESPONSE:
                    raise CarrierError("返回记录过多，请缩短查询日期或分批查询")
                result = json.loads(raw)
        except TimeoutError:
            raise CarrierError("锦联响应超时，请稍后重试", 504) from None
        except (OSError, HTTPException, ValueError, RecursionError):
            raise CarrierError("未能获取锦联数据，请稍后重试") from None
        if not isinstance(result, dict):
            raise CarrierError("锦联返回的数据格式异常，请稍后重试")
        # Jinlian returns HTTP 201 for a successful rate simulation, 200 for reads.
        if not 200 <= response.status < 300 or result.get("code") not in (0, "0"):
            # Upstream errors can contain credentials or order details. Do not pass them through.
            message = _text(result.get("message"))
            if action == "trackings" and ("未查询到" in message or "不存在" in message):
                return []
            friendly, status = _map_upstream_error(message)
            raise CarrierError(friendly, status)
        return result.get("data")

    def shipments(self, query: ShipmentQuery, store: InventoryStore) -> dict:
        params = {}
        if query.marketplace:
            params["destinationCountry"] = _COUNTRIES[query.marketplace]
        numbers = list(dict.fromkeys(query.order_numbers))
        if not numbers:
            end = query.date_end or datetime.now(_BEIJING).date()
            start = query.date_start or date.fromordinal(max(1, end.toordinal() - 29))
            if not 0 <= (end - start).days < 90:
                raise CarrierError("结束日期不能早于开始日期，单次最多查询 90 天", 400)
            params.update(dateStart=f"{start} 00:00:00", dateEnd=f"{end} 23:59:59")
        rows = []
        seen_rows = set()
        warnings = []
        for batch in _query_batches(numbers) if numbers else [[]]:
            batch_params = dict(params)
            if batch:
                batch_params["customerOrderNumber"] = ",".join(batch)
            data = self._request("list", batch_params)
            if not isinstance(data, dict):
                raise CarrierError("锦联预报单格式异常，请稍后重试")
            entries = _records(data.get("rows"))
            if any(not isinstance(row.get("basicInfo"), dict) for row in entries):
                raise CarrierError("锦联预报单缺少基本信息，请稍后重试")
            total = int(_number(data.get("count")) or 0)
            collected = list(entries)
            page = 2
            page_size = max(len(entries), 50)
            while total > len(collected) and entries and page <= _MAX_LIST_PAGES:
                next_params = {**batch_params, "page": page, "limit": page_size}
                next_data = self._request("list", next_params)
                if not isinstance(next_data, dict):
                    break
                next_entries = _records(next_data.get("rows"))
                if not next_entries:
                    break
                if any(not isinstance(row.get("basicInfo"), dict) for row in next_entries):
                    break
                collected.extend(next_entries)
                entries = next_entries
                page += 1
            if total > len(collected):
                warnings.append(f"锦联共 {total} 票预报单，已拉取 {len(collected)} 票，请缩短查询日期或分批查询。")
            for row in collected:
                num = _text(row["basicInfo"].get("customerOrderNumber"))
                key = num or id(row)
                if key not in seen_rows:
                    seen_rows.add(key)
                    rows.append(row)

        active = dict.fromkeys(
            _text(row["basicInfo"].get("customerOrderNumber")) for row in rows
            if row["basicInfo"].get("orderStatus") not in ("DELETED", "CANCELLED", "CANCELED")
        )
        active.pop("", None)
        bills = {}
        for batch in _query_batches(list(active)):
            try:
                page = 1
                collected_bills = []
                total_bills = 0
                while page <= _MAX_WAYBILL_PAGES:
                    data = self._request("waybillList", {
                        "customerOrderNumber": ",".join(batch), "page": page, "limit": 50,
                    })
                    success = data.get("success") if isinstance(data, dict) else None
                    if not isinstance(success, dict):
                        raise CarrierError("未能获取实际运单")
                    matched = _records(success.get("rows"))
                    total_bills = int(_number(success.get("count")) or 0)
                    collected_bills.extend(matched)
                    if total_bills <= len(collected_bills) or not matched:
                        break
                    page += 1
                if total_bills > len(collected_bills):
                    warnings.append(f"锦联共 {total_bills} 票运单明细，已拉取 {len(collected_bills)} 票，请按单号分批查询。")
                for bill in collected_bills:
                    bills[_text(bill.get("customerOrderNumber"))] = bill
            except CarrierError:
                warnings.append("部分运单状态和箱规暂时不可用，已保留预报单信息。")
                break

        progress = store.fba_shipment_progress(list(active))
        items = []
        for row in rows:
            number = _text(row["basicInfo"].get("customerOrderNumber"))
            item = _shipment(row, bills.get(number, {}))
            mkt = "UK" if item["country"] == "GB" else item["country"]
            item["fba"] = progress.get((mkt, number))
            items.append(item)
        if numbers:
            matched_numbers = {item["order_number"] for item in items}
            missing = [num for num in numbers if num not in matched_numbers]
            if missing:
                sample = "、".join(missing[:5])
                suffix = f" 等 {len(missing)} 个" if len(missing) > 5 else ""
                warnings.append(f"有 {len(missing)} 个客户单号未匹配：{sample}{suffix}，请核对单号和站点。")
        items.sort(key=lambda item: (item["order_number"] in active, item["created_at"]), reverse=True)
        return {"items": items, "warnings": warnings}

    def tracking(self, query: TrackingQuery) -> list[dict]:
        data = self._request("trackings", {"customerOrderNumber": query.order_number})
        events = [_trajectory(item) for item in _records(data) if not item.get("isInternal")]
        return sorted(events, key=lambda event: event["time"], reverse=True)

    def products(self) -> list[dict]:
        return [{
            "code": _text(item.get("productCode")),
            "name": _text(item.get("productNameCn") or item.get("productNameCN")),
        } for item in _records(self._request("products"))]

    def pickup_points(self) -> list[dict]:
        return [{"id": item["id"], "name": _text(item.get("name"))}
                for item in _records(self._request("pickupPoints")) if isinstance(item.get("id"), int)]

    def rates(self, query: RateQuery) -> list[dict]:
        data = self._request("rate", body={
            "countryCode": query.country,
            "weight": format(query.weight, "f"),
            "packageType": query.package_type,
            "hasBattery": query.has_battery,
            "isCounterfeit": False,
            "isLiquid": query.is_liquid,
            "isUSImportHandlingFee": query.us_import_fee and query.country == "US",
            "billingLocation": query.billing_location,
        })
        return [{
            "code": _text(item.get("productCode")),
            "name": _text(item.get("productNameCN") or item.get("productNameCn")),
            "total": _number(item.get("totalPrice")),
            "currency": _text(item.get("currencyCode") or item.get("currency")),
            "fuel": _number(item.get("fuelPrice")),
            "charge_weight": _number(item.get("chargingWeight")),
            "min_days": _number(item.get("minDeliveryTime")),
            "max_days": _number(item.get("maxDeliveryTime")),
        } for item in _records(data)]
