"""Jinlian contract tests. No live credentials or outbound network access."""
import hashlib
import json
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from inventory import jinlian

ROOT = "/api/inventory/carriers/jinlian/"
HEADERS = {"x-portal-control": "1"}
RATE = {"country": "US", "weight": "20.5", "billing_location": 3}


@pytest.fixture
def provider(monkeypatch):
    import portal

    for key, value in (("API_KEY", "api-placeholder"), ("PARTNER_CODE", "demo-partner"),
                       ("APP_SECRET", "secret-placeholder")):
        monkeypatch.setenv("PORTAL_JINLIAN_" + key, value)
    client = jinlian.JinlianClient()
    monkeypatch.setattr(portal.app.state.inventory_service, "jinlian", client)
    calls = []
    replies = {}

    class Connection:
        def __init__(self, host, timeout):
            assert host == "prod.jlfba.com"
            assert 0 < timeout <= 15

        def request(self, method, path, body, headers):
            calls.append((method, path, body, headers))
            self.action = urlsplit(path).path.split("/")[-1]

        def getresponse(self):
            value = replies[self.action]
            if isinstance(value, Exception):
                raise value
            if isinstance(value, tuple):
                self.status, self.data = value
            else:
                self.status = 201 if self.action == "rate" else 200
                self.data = json.dumps({"data": value, "code": 0}).encode()
            return self

        def read(self, limit):
            return self.data[:limit]

        def close(self):
            pass

    monkeypatch.setattr(jinlian, "HTTPSConnection", Connection)
    return replies, calls


def order(number, country="US", status="SHIPPED"):
    return {
        "basicInfo": {
            "customerOrderNumber": number, "serviceOrderNumber": "J100",
            "orderStatus": status, "createdAt": "2026-12-07T09:10:11Z",
            "destinationCountryInfo": {"countryCode": country}, "quantity": 1,
            "productSoldInfo": {"productNameCN": "测试运输渠道"},
            "cargoWeight": "16.4", "totalChargeableWeight": "18.0",
            "waybillBasicInfo": None if status == "DELETED" else {
                "trajectory": [{"time": "2026-12-11 12:15:30", "content": "货物离港"}],
                "customRemark": "private-note",
            },
        },
        "recipient": {"senderName": "private-name", "fbaWarehouseCode": "ONT8"},
        "sender": {"address": "private-address"},
    }


def assert_signed(call, content):
    method, path, body, headers = call
    assert path.startswith("/api/v1/shipment/")
    assert headers["apikey"] == "api-placeholder" and headers["partnercode"] == "demo-partner"
    assert len(headers["timestamps"]) == 13
    assert UUID(headers["requestid"]).version == 4
    raw = (content + headers["timestamps"] + "secret-placeholder").encode()
    assert headers["sign"] == hashlib.md5(raw, usedforsecurity=False).hexdigest()
    if method == "POST":
        assert body.decode() == content
    else:
        assert body is None


def test_permissions_and_direct_link(client, monkeypatch, provider):
    import portal

    def check(status):
        for path in ("products", "pickup-points"):
            assert client.get(ROOT + path).status_code == status
        for path, data in (("shipments", {}), ("rates", RATE), ("tracking", {"order_number": "FBA001"})):
            assert client.post(ROOT + path, headers=HEADERS, json=data).status_code == status

    check(401)
    location = client.get("/console/?inventory=carriers", headers={"X-Forwarded-Prefix": "/amazon"},
                          follow_redirects=False).headers["location"]
    assert parse_qs(urlsplit(location).query)["next"] == ["/amazon/console/?inventory=carriers"]
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "limited-password")
    client.post("/api/auth/login", json={"username": "howgo05", "password": "limited-password"})
    check(403)
    assert not provider[1]


def test_ordinary_user_queries_but_no_cross_origin_or_order_writes(client, monkeypatch, provider):
    import portal

    monkeypatch.setattr(portal, "EXTRA_USERS", {"operator": "test-operator"})
    client.post("/api/auth/login", json={"username": "operator", "password": "test-operator"})
    provider[0]["list"] = {"count": 0, "rows": []}
    assert client.post(ROOT + "shipments", json={}).status_code == 403
    assert client.post(ROOT + "rates", headers={**HEADERS, "Origin": "https://other.test"}, json=RATE).status_code == 403
    assert client.delete(ROOT + "shipments", headers=HEADERS).status_code == 405
    res = client.post(ROOT + "shipments", json={}, headers=HEADERS)
    assert res.status_code == 200 and res.json()["items"] == []
    assert len(provider[1]) == 1
    assert_signed(provider[1][0], urlsplit(provider[1][0][1]).query.replace("+", " ").replace("%3A", ":"))


def test_uk_and_all_day_date_filter_receipts_join_and_private_fields(authenticated_client, provider):
    replies, calls = provider
    replies["list"] = {"count": 2, "rows": [order("FBA001", "GB"), order("FBA002-作废", "GB", "DELETED")]}
    replies["waybillList"] = {"success": {"count": 1, "rows": [{
        "customerOrderNumber": "FBA001", "orderStatus": "ALREADY_SIGNED",
        "receiptWeight": "15.5", "receiptChargeWeight": "17.000", "receiptQuantity": 2,
        "productSoldInfo": {"productCode": "PK001", "productNameCN": "测试快线"},
        "receiptGoods": [{"boxNo": "B001", "weight": "15.500", "imgUrl": "private-file"}],
    }]}}
    store = authenticated_client.app.state.inventory_service.store
    for market, units in (("UK", 48), ("US", 7)):
        store.upsert_fba_shipments(market, [{
            "shipment_id": "FBA001", "shipment_status": "RECEIVING",
            "units_shipped": 50, "units_received": units,
        }], [])
    res = authenticated_client.post(ROOT + "shipments", headers=HEADERS, json={
        "marketplace": "UK", "date_start": "2026-12-07", "date_end": "2026-12-07",
    })
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert "private-" not in res.text and "placeholder" not in res.text
    item, deleted = res.json()["items"]
    assert (item["weight"], item["charge_weight"], item["quantity"]) == (15.5, 17, 2)
    assert item["latest"]["content"] == "货物离港" and item["product_code"] == "PK001"
    assert item["boxes"][0]["weight"] == 15.5 and item["warehouse"] == "ONT8"
    assert item["order_status"] == "SHIPPED" and item["waybill_status"] == "ALREADY_SIGNED"
    assert item["fba"]["units_received"] == 48 and deleted["fba"] is None
    assert_signed(calls[0], "destinationCountry=GB&dateStart=2026-12-07 00:00:00&dateEnd=2026-12-07 23:59:59")
    assert_signed(calls[1], "customerOrderNumber=FBA001&page=1&limit=50")


def test_batch_lookup_unicode_and_partial_failure(authenticated_client, provider):
    replies, calls = provider
    replies["list"] = {"count": 2, "rows": [order("FBA001-甲"), order("FBA002")]}
    replies["waybillList"] = TimeoutError()
    res = authenticated_client.post(ROOT + "shipments", headers=HEADERS, json={
        "order_numbers": ["FBA001-甲", "FBA002", "FBA002"],
    })
    assert res.status_code == 200 and len(res.json()["items"]) == 2
    assert res.json()["warnings"] and not res.json()["items"][0]["waybill_status"]
    assert_signed(calls[0], "customerOrderNumber=FBA001-甲,FBA002")
    assert "%E7%94%B2,FBA002" in calls[0][1]


def test_waybills_batched_for_long_period(authenticated_client, provider):
    replies, calls = provider
    replies["list"] = {"count": 76, "rows": [order("FBA" + str(n)) for n in range(76)]}
    replies["waybillList"] = {"success": {"rows": [], "count": 0}, "fail": []}
    res = authenticated_client.post(ROOT + "shipments", headers=HEADERS, json={})
    assert len(res.json()["items"]) == 76
    assert len(calls) == 3
    assert [len(parse_qs(urlsplit(call[1]).query)["customerOrderNumber"][0].split(",")) for call in calls[1:]] == [50, 26]


def test_tracking_and_reference_data(authenticated_client, provider):
    replies, calls = provider
    replies["trackings"] = [
        {"time": "2026-11-10 00:00:00", "content": "入库"},
        {"time": "2026-11-12 00:00:00", "content": "已签收", "operatorId": "private-id"},
        {"time": "2026-11-11 00:00:00", "content": "private-note", "isInternal": 1},
    ]
    res = authenticated_client.post(ROOT + "tracking", json={"order_number": "FBA001"}, headers=HEADERS)
    assert [i["content"] for i in res.json()["items"]] == ["已签收", "入库"]
    assert "private-" not in res.text
    assert_signed(calls[0], "customerOrderNumber=FBA001")
    replies["products"] = [{"productNameCn": "英国快线", "productCode": "JL-1"}]
    replies["pickupPoints"] = [{"id": 3, "name": "义乌锦联", "internal": "private"}]
    assert authenticated_client.get(ROOT + "products").json()["items"] == [{"name": "英国快线", "code": "JL-1"}]
    assert authenticated_client.get(ROOT + "pickup-points").json()["items"] == [{"id": 3, "name": "义乌锦联"}]
    assert_signed(calls[1], "")
    assert_signed(calls[2], "")
    assert calls[1][3]["requestid"] != calls[2][3]["requestid"]


def test_signed_rate_without_order_creation(authenticated_client, provider):
    replies, calls = provider
    replies["rate"] = [{"totalPrice": "39.50", "fuelPrice": 0, "chargingWeight": 21,
                        "productNameCN": "测试快线", "productCode": "JL-2", "minDeliveryTime": None}]
    res = authenticated_client.post(ROOT + "rates", json={**RATE, "has_battery": True}, headers=HEADERS)
    row = res.json()["items"][0]
    assert row["total"] == 39.5 and row["fuel"] == 0 and row["currency"] == ""
    assert row["min_days"] is None and row["name"] == "测试快线"
    assert calls[0][:2] == ("POST", "/api/v1/shipment/rate")
    assert_signed(calls[0], '{"countryCode":"US","weight":"20.5","packageType":"parcel","hasBattery":true,'
                            '"isCounterfeit":false,"isLiquid":false,"isUSImportHandlingFee":false,"billingLocation":3}')
    replies["rate"] = []
    assert authenticated_client.post(ROOT + "rates", json=RATE, headers=HEADERS).json()["items"] == []


def test_invalid_input_never_reaches_provider(authenticated_client, provider):
    for path, payload in [
        ("rates", {**RATE, "weight": 0}), ("rates", {**RATE, "package_type": "other"}),
        ("rates", {**RATE, "url": "https://other.test"}), ("rates", {**RATE, "country": "?"}),
        ("tracking", {"order_number": "abc&extra=1"}), ("tracking", {"order_number": "  "}),
        ("shipments", {"order_numbers": ["x"] * 51}), ("shipments", {"marketplace": "FR"}),
    ]:
        assert authenticated_client.post(ROOT + path, headers=HEADERS, json=payload).status_code == 422
    for end in ("2026-04-01", "2025-12-31"):
        response = authenticated_client.post(ROOT + "shipments", headers=HEADERS,
                                             json={"date_start": "2026-01-01", "date_end": end})
        assert response.status_code == 400
    assert not provider[1]


def test_upstream_errors_and_no_config(authenticated_client, provider, monkeypatch):
    replies, calls = provider
    for response, expected in [
        (TimeoutError(), 504), (OSError("private-info"), 502), ((301, b""), 502), ((429, b""), 429),
        ((200, b"not-json"), 502), ((400, b'{"message":"private-info","code":-1}'), 502),
        ((200, b'{"code":0,"data":{}}'), 502),
    ]:
        replies["products"] = response
        res = authenticated_client.get(ROOT + "products")
        assert res.status_code == expected and res.headers["cache-control"] == "no-store"
        assert "private" not in res.text and "placeholder" not in res.text
    calls.clear()
    monkeypatch.delenv("PORTAL_JINLIAN_APP_SECRET")
    monkeypatch.setattr(authenticated_client.app.state.inventory_service, "jinlian", jinlian.JinlianClient())
    res = authenticated_client.get(ROOT + "products")
    assert res.status_code == 503 and "尚未配置" in res.json()["detail"]
    assert not calls


def test_auto_pagination_missing_orders_error_mapping_and_status(authenticated_client, provider):
    replies, calls = provider
    # Status endpoint reports configured=True
    status_res = authenticated_client.get(ROOT + "status")
    assert status_res.status_code == 200
    assert status_res.json() == {"carrier": "jinlian", "name": "锦联国际", "configured": True}

    # All-missing order numbers produce explicit warning even when items is empty
    replies["list"] = {"count": 0, "rows": []}
    res = authenticated_client.post(ROOT + "shipments", headers=HEADERS, json={
        "order_numbers": ["MISSING-1", "MISSING-2"],
    })
    assert res.status_code == 200 and res.json()["items"] == []
    assert any("MISSING-1" in w and "MISSING-2" in w for w in res.json()["warnings"])

    # Auto-pagination fetches page 2 when count > len(rows)
    calls.clear()
    page_counter = {"list": 0}

    class PagedConnection:
        def __init__(self, host, timeout):
            pass

        def request(self, method, path, body, headers):
            calls.append((method, path, body, headers))
            self.action = urlsplit(path).path.split("/")[-1]
            self.qs = parse_qs(urlsplit(path).query)

        def getresponse(self):
            self.status = 200
            if self.action == "list":
                page_counter["list"] += 1
                if page_counter["list"] == 1:
                    data = {"count": 2, "rows": [order("FBA101")]}
                else:
                    assert self.qs.get("page") == ["2"]
                    data = {"count": 2, "rows": [order("FBA102")]}
            else:
                data = {"success": {"count": 0, "rows": []}}
            self.data = json.dumps({"data": data, "code": 0}).encode()
            return self

        def read(self, limit):
            return self.data[:limit]

        def close(self):
            pass

    monkeypatch_conn = jinlian.HTTPSConnection
    try:
        jinlian.HTTPSConnection = PagedConnection
        res = authenticated_client.post(ROOT + "shipments", headers=HEADERS, json={})
        assert len(res.json()["items"]) == 2
        assert not res.json()["warnings"]
        assert page_counter["list"] == 2
    finally:
        jinlian.HTTPSConnection = monkeypatch_conn

    # Friendly error mapping for common business errors
    replies["products"] = (400, json.dumps({"code": -1, "message": "货物超重"}).encode())
    err_res = authenticated_client.get(ROOT + "products")
    assert err_res.status_code == 400 and "重量" in err_res.json()["detail"]
