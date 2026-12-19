"""FastAPI routes and background sync/auto-scan service for Inventory Management."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Literal
import urllib.parse
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from catalog.sync_sp import MARKETPLACES, SpApiReportClient, load_sp_credentials
from inventory.jinlian import CARRIER_ID, CARRIER_NAME, CarrierError, JinlianClient, RateQuery, ShipmentQuery, TrackingQuery
from inventory.parsers import (
    detect_storage_csv_kind,
    parse_ais_csv,
    parse_inventory_planning_tsv,
    parse_msf_csv,
    parse_umsf_comparison_csv,
    read_csv_headers,
)
from inventory.store import (
    DEFAULT_STORAGE_FEE_DIR,
    InventoryStore,
    default_plan_code,
    parse_shipment_month_and_date,
)

ALLOWED_MARKETPLACES = ("US", "UK", "DE")
STORAGE_FEE_DIRS: dict[str, str] = {
    "US": DEFAULT_STORAGE_FEE_DIR,
    "UK": os.environ.get("PORTAL_STORAGE_FEE_DIR_UK", r"D:\Dropbox\Amazon\howgo\店铺数据\英国\仓储费"),
    "DE": os.environ.get("PORTAL_STORAGE_FEE_DIR_DE", r"D:\Dropbox\Amazon\howgo\店铺数据\德国\仓储费"),
}
SCAN_MIN_INTERVAL_SEC = 60.0


class PlanningSyncRequest(BaseModel):
    marketplace: str = Field(default="US")


class RestockSettingsRequest(BaseModel):
    marketplace: str = Field(default="US")
    plan_code: str = Field(default_factory=default_plan_code)
    target_days: int = Field(default=80, ge=1, le=365)
    weight_30d: float = Field(default=0.3, ge=0.0, le=10.0)
    weight_14d: float = Field(default=0.3, ge=0.0, le=10.0)
    weight_7d: float = Field(default=0.4, ge=0.0, le=10.0)
    growth_factor: float = Field(default=1.0, ge=0.1, le=5.0)
    daily_basis: Literal["weighted", "max", "max_of_both"] = Field(default="weighted")


class RestockItemPayload(BaseModel):
    msku: str = Field(min_length=1, max_length=64)
    carryover_pending: int = Field(default=0, ge=0, le=1_000_000)
    final_ship_qty: int | None = Field(default=None, ge=0, le=1_000_000)
    shipped_this_week: int = Field(default=0, ge=0, le=1_000_000)
    note: str = Field(default="", max_length=512)


class RestockItemRequest(RestockItemPayload):
    marketplace: str = Field(default="US")
    plan_code: str = Field(default_factory=default_plan_code)


class ShipmentSyncRequest(BaseModel):
    marketplace: str = Field(default="US")
    plan_code: str = Field(default_factory=default_plan_code)


class RestockBatchItemsRequest(BaseModel):
    marketplace: str = Field(default="US")
    plan_code: str = Field(default_factory=default_plan_code)
    items: list[RestockItemPayload] = Field(default_factory=list, max_length=500)


class InventoryService:
    """Coordinates SP-API planning sync and automatic incremental storage fee CSV scanning."""

    def __init__(
        self,
        store: InventoryStore,
        *,
        catalog_store=None,
        storage_dirs: dict[str, str] | None = None,
    ) -> None:
        self.store = store
        self.catalog_store = catalog_store
        self.jinlian = JinlianClient()
        self._storage_dirs = dict(STORAGE_FEE_DIRS if storage_dirs is None else storage_dirs)
        self._lock = threading.Lock()
        self._running = False
        self._last_error: str | None = None
        self._scan_lock = threading.Lock()
        self._last_scan: dict[str, dict[str, Any]] = {}
        self._last_scan_mono: dict[str, float] = {}
        self._ship_lock = threading.Lock()
        self._ship_running = False
        self._ship_last_error: str | None = None
        self._ship_progress: str = ""
        self._ship_last_summary: dict[str, Any] | None = None

    def shipment_sync_status(self) -> dict[str, Any]:
        with self._ship_lock:
            running = self._ship_running
            last_error = self._ship_last_error
            progress = self._ship_progress
            last_summary = self._ship_last_summary
        return {
            "running": running,
            "last_error": last_error,
            "progress": progress,
            "last_summary": last_summary,
        }

    def start_shipment_sync(self, marketplace: str = "US", plan_code: str | None = None) -> dict[str, Any]:
        mkt = (marketplace or "US").upper().strip()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"不支持的站点: {mkt}")
        pcode = (plan_code or "").strip() or default_plan_code()
        with self._ship_lock:
            if self._ship_running:
                raise RuntimeError("FBA 货件同步正在进行中，请稍后再试")
            self._ship_running = True
            self._ship_last_error = None
            self._ship_progress = "正在查询货件列表…"

        t = threading.Thread(
            target=self._shipment_worker,
            args=(mkt, pcode),
            name="inventory-shipment-sync",
            daemon=True,
        )
        t.start()
        return {"ok": True, "marketplace": mkt, "plan_code": pcode, "running": True}

    def _shipment_worker(self, mkt: str, pcode: str) -> None:
        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            creds = load_sp_credentials(mkt)
            client = SpApiReportClient(creds)
            cfg = MARKETPLACES[mkt]

            now_utc = datetime.now(timezone.utc)
            after_dt = datetime(now_utc.year, now_utc.month, 1, tzinfo=timezone.utc)
            before_dt = now_utc + timedelta(days=1)
            if len(pcode) == 7 and pcode[4] == "-" and pcode[:4].isdigit() and pcode[5:7].isdigit():
                y, m = int(pcode[:4]), int(pcode[5:7])
                if 1 <= m <= 12:
                    after_dt = datetime(y, m, 1, tzinfo=timezone.utc)
            if after_dt >= before_dt:
                after_dt = before_dt - timedelta(days=31)

            shipments: list[dict[str, Any]] = []
            seen_ship_ids: set[str] = set()
            seen_tokens: set[str] = set()
            next_token = None
            for _page in range(20):
                if next_token:
                    qs = urllib.parse.urlencode({
                        "MarketplaceId": cfg.marketplace_id,
                        "QueryType": "NEXT_TOKEN",
                        "NextToken": next_token,
                    })
                else:
                    qs = urllib.parse.urlencode({
                        "MarketplaceId": cfg.marketplace_id,
                        "QueryType": "DATE_RANGE",
                        "LastUpdatedAfter": after_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "LastUpdatedBefore": before_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "ShipmentStatusList": "WORKING,SHIPPED,RECEIVING,CLOSED,IN_TRANSIT,DELIVERED,CHECKED_IN",
                    })
                res = client._api_json("GET", f"/fba/inbound/v0/shipments?{qs}")
                payload = res.get("payload") or {}
                chunk = payload.get("ShipmentData") or []
                for s in chunk:
                    sid = str(s.get("ShipmentId") or "").strip()
                    if not sid or sid in seen_ship_ids:
                        continue
                    seen_ship_ids.add(sid)
                    sname = str(s.get("ShipmentName") or "")
                    parsed_month, parsed_date = parse_shipment_month_and_date(sname, "")
                    shipments.append({
                        "shipment_id": sid,
                        "shipment_name": sname,
                        "shipment_status": str(s.get("ShipmentStatus") or ""),
                        "destination_fc": str(s.get("DestinationFulfillmentCenterId") or ""),
                        "created_date": parsed_date,
                        "plan_month": parsed_month,
                    })
                next_token = payload.get("NextToken")
                if not next_token or not chunk or next_token in seen_tokens:
                    break
                seen_tokens.add(next_token)
                time.sleep(0.2)

            target_shipments = [
                sh for sh in shipments
                if not sh["plan_month"] or sh["plan_month"] == pcode
            ]
            all_items: list[dict[str, Any]] = []
            total_target = len(target_shipments)
            for idx, sh in enumerate(target_shipments, start=1):
                sid = sh["shipment_id"]
                with self._ship_lock:
                    self._ship_progress = f"正在拉取货件明细 {idx}/{total_target}: {sid}"
                # Note: GET /fba/inbound/v0/shipments/{id}/items returns all items for that shipment
                # in a single call; passing NextToken on this endpoint is ignored by SP-API and loops.
                iqs = urllib.parse.urlencode({"MarketplaceId": cfg.marketplace_id})
                ires = client._api_json("GET", f"/fba/inbound/v0/shipments/{urllib.parse.quote(sid)}/items?{iqs}")
                ipayload = ires.get("payload") or {}
                for it in ipayload.get("ItemData") or []:
                    msku = str(it.get("SellerSKU") or "").strip()
                    if not msku:
                        continue
                    all_items.append({
                        "shipment_id": sid,
                        "msku": msku,
                        "fnsku": str(it.get("FulfillmentNetworkSKU") or "").strip(),
                        "quantity_shipped": int(it.get("QuantityShipped") or 0),
                        "quantity_received": int(it.get("QuantityReceived") or 0),
                        "quantity_in_case": int(it.get("QuantityInCase") or 0),
                    })
                time.sleep(0.15)

            counts = self.store.upsert_fba_shipments(mkt, target_shipments, all_items)
            with self._ship_lock:
                self._ship_last_summary = {
                    "plan_code": pcode,
                    "shipments": counts["shipments"],
                    "items": counts["items"],
                }
                self._ship_progress = ""
            self.store.record_import_run(
                kind="shipment_sync",
                marketplace=mkt,
                status="ok",
                files_count=counts["shipments"],
                rows_count=counts["items"],
                detail=f"plan={pcode}, shipments={counts['shipments']}, items={counts['items']}",
                started_at=started_at,
            )
        except Exception as exc:
            logging.getLogger(__name__).exception("Inventory shipment sync failed for %s", mkt)
            with self._ship_lock:
                self._ship_last_error = str(exc)
                self._ship_progress = ""
            self.store.record_import_run(
                kind="shipment_sync",
                marketplace=mkt,
                status="error",
                files_count=0,
                rows_count=0,
                detail=str(exc),
                started_at=started_at,
            )
        finally:
            with self._ship_lock:
                self._ship_running = False

    def sync_status(self) -> dict[str, Any]:
        runs = self.store.recent_import_runs(10)
        with self._lock:
            running = self._running
            last_error = self._last_error
        return {
            "running": running,
            "last_error": last_error,
            "backend": self.store.backend,
            "runs": runs,
        }

    def start_planning_sync(self, marketplace: str = "US") -> dict[str, Any]:
        mkt = (marketplace or "US").upper().strip()
        if mkt not in ALLOWED_MARKETPLACES:
            raise ValueError(f"不支持的站点: {mkt}")
        with self._lock:
            if self._running:
                raise RuntimeError("实时库龄同步正在进行中，请稍后再试")
            self._running = True
            self._last_error = None

        t = threading.Thread(
            target=self._planning_worker,
            args=(mkt,),
            name="inventory-planning-sync",
            daemon=True,
        )
        t.start()
        return {"ok": True, "marketplace": mkt, "running": True}

    def _planning_worker(self, mkt: str) -> None:
        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            creds = load_sp_credentials(mkt)
            client = SpApiReportClient(creds)
            cfg = MARKETPLACES[mkt]
            tsv = client.download_report(
                "GET_FBA_INVENTORY_PLANNING_DATA",
                cfg.marketplace_id,
                max_wait_sec=180.0,
            )
            rows = parse_inventory_planning_tsv(tsv, marketplace=mkt)
            count = self.store.upsert_planning_rows(mkt, rows)
            self.store.record_import_run(
                kind="planning_sync",
                marketplace=mkt,
                status="ok",
                files_count=1,
                rows_count=count,
                detail=f"GET_FBA_INVENTORY_PLANNING_DATA ({count} SKUs)",
                started_at=started_at,
            )
        except Exception as exc:
            logging.getLogger(__name__).exception("Inventory planning sync failed for %s", mkt)
            with self._lock:
                self._last_error = str(exc)
            self.store.record_import_run(
                kind="planning_sync",
                marketplace=mkt,
                status="error",
                files_count=0,
                rows_count=0,
                detail=str(exc),
                started_at=started_at,
            )
        finally:
            with self._lock:
                self._running = False

    def _import_one(self, mkt: str, fname: str, raw: bytes) -> tuple[str, int]:
        headers = read_csv_headers(raw)
        kind = detect_storage_csv_kind(headers, fname)
        if kind == "msf":
            parsed = parse_msf_csv(raw, filename=fname, marketplace=mkt)
            return "msf", self.store.upsert_msf_rows(mkt, parsed, source_file=fname)
        if kind == "ais":
            parsed = parse_ais_csv(raw, filename=fname, marketplace=mkt)
            return "ais", self.store.upsert_ais_rows(mkt, parsed, source_file=fname)
        if kind == "umsf_comparison":
            parsed = parse_umsf_comparison_csv(raw, filename=fname, marketplace=mkt)
            return "umsf_comparison", self.store.upsert_umsf_comparison_rows(mkt, parsed)
        return "skipped", 0

    def auto_scan_storage_dir(self, marketplace: str = "US", *, force: bool = False) -> dict[str, Any]:
        mkt = (marketplace or "US").upper().strip()
        target_str = (self._storage_dirs.get(mkt) or "").strip()
        if not target_str:
            return {
                "configured": False,
                "directory": "",
                "exists": False,
                "files_total": 0,
                "files_imported": 0,
                "files_by_kind": {"msf": 0, "ais": 0, "umsf_comparison": 0, "skipped": 0},
                "errors": [],
                "last_scan_at": "",
                "scanning": False,
            }

        now_mono = time.monotonic()
        cached = self._last_scan.get(mkt)
        if cached is not None and not force and (now_mono - self._last_scan_mono.get(mkt, 0.0)) < SCAN_MIN_INTERVAL_SEC:
            return dict(cached)

        if not self._scan_lock.acquire(blocking=False):
            if cached is not None:
                busy = dict(cached)
                busy["scanning"] = True
                return busy
            return {
                "configured": True,
                "directory": target_str,
                "exists": True,
                "files_total": 0,
                "files_imported": 0,
                "files_by_kind": {"msf": 0, "ais": 0, "umsf_comparison": 0, "skipped": 0},
                "errors": [],
                "last_scan_at": "",
                "scanning": True,
            }

        try:
            started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            target = Path(target_str)
            if not target.exists() or not target.is_dir():
                status = {
                    "configured": True,
                    "directory": target_str,
                    "exists": False,
                    "files_total": 0,
                    "files_imported": 0,
                    "files_by_kind": {"msf": 0, "ais": 0, "umsf_comparison": 0, "skipped": 0},
                    "errors": [f"目录不存在: {target_str}"],
                    "last_scan_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "scanning": False,
                }
                self._last_scan[mkt] = status
                self._last_scan_mono[mkt] = time.monotonic()
                return dict(status)

            csv_paths = sorted(p for p in target.iterdir() if p.is_file() and p.suffix.lower() == ".csv")
            manifest = self.store.get_storage_file_manifest(mkt)
            files_imported = 0
            total_rows_imported = 0
            errors: list[str] = []

            for p in csv_paths:
                stat = p.stat()
                prev = manifest.get(p.name)
                if (
                    prev is not None
                    and int(prev.get("file_size") or 0) == stat.st_size
                    and abs(float(prev.get("file_mtime") or 0.0) - stat.st_mtime) < 1e-6
                ):
                    continue
                try:
                    raw = p.read_bytes()
                    kind, nrows = self._import_one(mkt, p.name, raw)
                    self.store.upsert_storage_file_manifest(
                        mkt,
                        p.name,
                        stat.st_size,
                        stat.st_mtime,
                        kind,
                        nrows,
                    )
                    manifest[p.name] = {
                        "file_name": p.name,
                        "file_size": stat.st_size,
                        "file_mtime": stat.st_mtime,
                        "kind": kind,
                        "rows_count": nrows,
                    }
                    if kind != "skipped":
                        files_imported += 1
                        total_rows_imported += nrows
                except Exception as exc:
                    logging.getLogger(__name__).warning("Auto-scan failed for %s: %s", p.name, exc)
                    errors.append(f"{p.name}: {exc}")

            present_names = {p.name for p in csv_paths}
            by_kind = {"msf": 0, "ais": 0, "umsf_comparison": 0, "skipped": 0}
            for fname in present_names:
                info = manifest.get(fname)
                if info:
                    k = str(info.get("kind") or "skipped")
                    by_kind[k] = by_kind.get(k, 0) + 1

            if files_imported > 0:
                self.store.record_import_run(
                    kind="storage_auto_scan",
                    marketplace=mkt,
                    status="ok" if not errors else "partial",
                    files_count=files_imported,
                    rows_count=total_rows_imported,
                    detail=f"dir={target_str}, imported={files_imported}, rows={total_rows_imported}",
                    started_at=started_at,
                )

            status = {
                "configured": True,
                "directory": str(target),
                "exists": True,
                "files_total": len(csv_paths),
                "files_imported": files_imported,
                "files_by_kind": by_kind,
                "errors": errors,
                "last_scan_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "scanning": False,
            }
            self._last_scan[mkt] = status
            self._last_scan_mono[mkt] = time.monotonic()
            return dict(status)
        finally:
            self._scan_lock.release()


def _check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.headers.get("x-portal-control") != "1" or (
        origin and urlsplit(origin).hostname != request.url.hostname
    ):
        raise HTTPException(403, "不允许跨站操作")


def install_inventory_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[[Request], str],
    require_admin: Callable[[Request], str],
    record_audit: Callable[[str, str, str, str, str], None],
) -> None:
    """Register Inventory Management API routes onto FastAPI."""

    def _svc(request: Request) -> InventoryService:
        return request.app.state.inventory_service

    def carrier_response(request: Request, load: Callable[[], dict]):
        require_full_access(request)
        if request.method == "POST":
            _check_same_origin(request)
        headers = {"Cache-Control": "no-store"}
        try:
            data = load()
        except CarrierError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status, headers=headers)
        return JSONResponse({**data, "queried_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                            headers=headers)

    @app.get("/api/inventory/carriers/jinlian/status")
    def carrier_status(request: Request):
        require_full_access(request)
        return JSONResponse(
            {"carrier": CARRIER_ID, "name": CARRIER_NAME, "configured": _svc(request).jinlian.configured},
            headers={"Cache-Control": "no-store"},
        )

    # Send customer order numbers in the body to keep them out of portal access logs.
    @app.post("/api/inventory/carriers/jinlian/shipments")
    def carrier_shipments(payload: ShipmentQuery, request: Request):
        svc = _svc(request)
        return carrier_response(request, lambda: svc.jinlian.shipments(payload, svc.store))

    @app.post("/api/inventory/carriers/jinlian/tracking")
    def carrier_tracking(payload: TrackingQuery, request: Request):
        return carrier_response(request, lambda: {"items": _svc(request).jinlian.tracking(payload)})

    @app.get("/api/inventory/carriers/jinlian/products")
    def carrier_products(request: Request):
        return carrier_response(request, lambda: {"items": _svc(request).jinlian.products()})

    @app.get("/api/inventory/carriers/jinlian/pickup-points")
    def carrier_pickup_points(request: Request):
        return carrier_response(request, lambda: {"items": _svc(request).jinlian.pickup_points()})

    @app.post("/api/inventory/carriers/jinlian/rates")
    def carrier_rates(payload: RateQuery, request: Request):
        return carrier_response(request, lambda: {"items": _svc(request).jinlian.rates(payload)})

    @app.get("/api/inventory/overview")
    def inventory_overview(
        request: Request,
        marketplace: str = "US",
        product_line: str | None = None,
        lifecycle: str | None = None,
        condition: str | None = None,
        diagnosis: str | None = None,
        alert: str | None = None,
        age_bucket: str | None = None,
        q: str | None = None,
        sort_by: str = "aged_181_plus",
        sort_dir: str = "desc",
        limit: int = 300,
        offset: int = 0,
    ):
        require_full_access(request)
        svc = _svc(request)
        payload = svc.store.query_overview(
            svc.catalog_store,
            marketplace=marketplace,
            product_line=product_line,
            lifecycle=lifecycle,
            alert=alert,
            age_bucket=age_bucket,
            q=q,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=min(max(limit, 1), 1000),
            offset=max(offset, 0),
        )
        payload["sync"] = svc.sync_status()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/api/inventory/sync-status")
    def inventory_sync_status(request: Request):
        require_full_access(request)
        return JSONResponse(_svc(request).sync_status(), headers={"Cache-Control": "no-store"})

    @app.post("/api/inventory/sync-planning", status_code=202)
    def inventory_sync_planning(payload: PlanningSyncRequest, request: Request):
        username = require_admin(request)
        _check_same_origin(request)
        svc = _svc(request)
        try:
            res = svc.start_planning_sync(payload.marketplace)
        except ValueError as exc:
            record_audit(username, "inventory", "sync_planning", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        except RuntimeError as exc:
            record_audit(username, "inventory", "sync_planning", "rejected", str(exc))
            raise HTTPException(409, str(exc)) from None
        record_audit(username, res["marketplace"], "sync_planning", "submitted", "GET_FBA_INVENTORY_PLANNING_DATA")
        return JSONResponse(res, status_code=202, headers={"Cache-Control": "no-store"})

    @app.get("/api/inventory/storage-fees")
    def inventory_storage_fees(
        request: Request,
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
        rescan: bool = False,
    ):
        require_full_access(request)
        svc = _svc(request)
        source = svc.auto_scan_storage_dir(marketplace, force=rescan)
        payload = svc.store.query_storage_fees(
            svc.catalog_store,
            marketplace=marketplace,
            month=month,
            fee_type=fee_type,
            group_by=group_by,
            size_tier=size_tier,
            product_line=product_line,
            age_tier=age_tier,
            lifecycle=lifecycle,
            condition=condition,
            diagnosis=diagnosis,
            refurbished=refurbished,
            q=q,
            sort_by=sort_by,
            limit=min(max(limit, 1), 1000),
        )
        payload["source"] = source
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/api/inventory/restock")
    def inventory_restock(
        request: Request,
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
    ):
        require_full_access(request)
        svc = _svc(request)
        payload = svc.store.query_restock(
            svc.catalog_store,
            marketplace=marketplace,
            plan_code=plan_code,
            scope=scope,
            target_days=target_days,
            weight_30d=weight_30d,
            weight_14d=weight_14d,
            weight_7d=weight_7d,
            growth_factor=growth_factor,
            daily_basis=daily_basis,
            aged_guard=aged_guard,
            aged_min_qty=aged_min_qty,
            aged_min_pct=aged_min_pct,
            aged_min_dos=aged_min_dos,
            product_line=product_line,
            lifecycle=lifecycle,
            only_need_restock=only_need_restock,
            only_remaining_to_ship=only_remaining_to_ship,
            only_exceed_plan=only_exceed_plan,
            q=q,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=min(max(limit, 1), 1000),
            offset=max(offset, 0),
        )
        payload["shipment_sync"] = svc.shipment_sync_status()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/api/inventory/shipments")
    def inventory_shipments(
        request: Request,
        marketplace: str = "US",
        plan_month: str | None = None,
        include_all: bool = False,
    ):
        require_full_access(request)
        svc = _svc(request)
        payload = svc.store.query_fba_shipments(
            marketplace=marketplace,
            plan_month=plan_month,
            include_all=include_all,
        )
        payload["sync"] = svc.shipment_sync_status()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/inventory/sync-shipments", status_code=202)
    def inventory_sync_shipments(payload: ShipmentSyncRequest, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        svc = _svc(request)
        try:
            res = svc.start_shipment_sync(payload.marketplace, payload.plan_code)
        except ValueError as exc:
            record_audit(username, "inventory", "sync_shipments", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        except RuntimeError as exc:
            record_audit(username, "inventory", "sync_shipments", "rejected", str(exc))
            raise HTTPException(409, str(exc)) from None
        record_audit(username, res["marketplace"], "sync_shipments", "submitted", f"plan={res['plan_code']}")
        return JSONResponse(res, status_code=202, headers={"Cache-Control": "no-store"})

    @app.put("/api/inventory/restock/settings")
    def inventory_restock_save_settings(payload: RestockSettingsRequest, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        mkt = (payload.marketplace or "US").upper().strip()
        if mkt not in ALLOWED_MARKETPLACES:
            raise HTTPException(400, f"不支持的站点: {mkt}")
        saved = _svc(request).store.save_restock_settings(
            mkt,
            payload.plan_code,
            payload.model_dump(),
            updated_by=username,
        )
        record_audit(
            username,
            mkt,
            "restock_settings",
            "ok",
            f"plan={saved['plan_code']} N={saved['target_days']} basis={saved['daily_basis']} gf={saved['growth_factor']}",
        )
        return JSONResponse({"ok": True, "settings": saved}, headers={"Cache-Control": "no-store"})

    def _dispatch_restock_finalized_notify(
        request: Request,
        mkt: str,
        plan_code: str,
        before_map: dict[str, dict[str, Any]],
        incoming_items: list[dict[str, Any]],
        username: str,
    ) -> bool:
        changed: list[dict[str, Any]] = []
        for raw in incoming_items:
            msku = str(raw.get("msku") or "").strip()
            if not msku:
                continue
            raw_final = raw.get("final_ship_qty")
            new_qty = None if raw_final is None or raw_final == "" else int(raw_final)
            prev_qty = before_map.get(msku, {}).get("final_ship_qty")
            if new_qty == prev_qty:
                continue
            changed.append({
                "msku": msku,
                "prev_qty": prev_qty,
                "final_ship_qty": new_qty,
                "note": str(raw.get("note") or "").strip(),
            })
        if not changed:
            return False

        notify_svc = getattr(request.app.state, "notify_service", None)
        if notify_svc is None:
            return False
        try:
            from inventory.store import load_restock_template

            tpl_map = {
                str(r.get("msku") or "").strip(): str(r.get("item_name") or r.get("group_name") or "").strip()
                for r in load_restock_template(mkt, plan_code)
                if r.get("msku")
            }
            for item in changed:
                if item["msku"] in tpl_map and tpl_map[item["msku"]]:
                    item["item_name"] = tpl_map[item["msku"]]
        except Exception:
            pass
        try:
            notify_svc.notify_restock_finalized(
                marketplace=mkt,
                plan_code=plan_code,
                items=changed,
                operator=username,
                async_send=True,
            )
            return True
        except Exception:
            logging.getLogger(__name__).warning("Restock finalized notification dispatch failed", exc_info=True)
            return False

    @app.put("/api/inventory/restock/item")
    def inventory_restock_save_item(payload: RestockItemRequest, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        mkt = (payload.marketplace or "US").upper().strip()
        if mkt not in ALLOWED_MARKETPLACES:
            raise HTTPException(400, f"不支持的站点: {mkt}")
        store = _svc(request).store
        before_map = store.get_restock_plan_items_map(mkt, payload.plan_code)
        item_dict = payload.model_dump()
        saved = store.upsert_restock_items(
            mkt,
            payload.plan_code,
            [item_dict],
            updated_by=username,
        )
        notified = _dispatch_restock_finalized_notify(
            request, mkt, payload.plan_code, before_map, [item_dict], username
        )
        record_audit(
            username,
            mkt,
            "restock_item",
            "ok",
            f"plan={payload.plan_code} msku={payload.msku} final={payload.final_ship_qty} shipped={payload.shipped_this_week}",
        )
        return JSONResponse({"ok": True, "saved": saved, "notified": notified}, headers={"Cache-Control": "no-store"})

    @app.put("/api/inventory/restock/items")
    def inventory_restock_save_items(payload: RestockBatchItemsRequest, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        mkt = (payload.marketplace or "US").upper().strip()
        if mkt not in ALLOWED_MARKETPLACES:
            raise HTTPException(400, f"不支持的站点: {mkt}")
        store = _svc(request).store
        before_map = store.get_restock_plan_items_map(mkt, payload.plan_code)
        items_list = [it.model_dump() for it in payload.items]
        saved = store.upsert_restock_items(
            mkt,
            payload.plan_code,
            items_list,
            updated_by=username,
        )
        notified = _dispatch_restock_finalized_notify(
            request, mkt, payload.plan_code, before_map, items_list, username
        )
        record_audit(
            username,
            mkt,
            "restock_items",
            "ok",
            f"plan={payload.plan_code} count={saved}",
        )
        return JSONResponse({"ok": True, "saved": saved, "notified": notified}, headers={"Cache-Control": "no-store"})

    @app.get("/api/inventory/export")
    def inventory_export(
        request: Request,
        tab: str = "overview",
        marketplace: str = "US",
        month: str | None = None,
        fee_type: str = "all",
        size_tier: str | None = None,
        product_line: str | None = None,
        age_tier: str | None = None,
        lifecycle: str | None = None,
        condition: str | None = None,
        diagnosis: str | None = None,
        alert: str | None = None,
        age_bucket: str | None = None,
        plan_code: str | None = None,
        scope: str = "template",
        sort_by: str = "template_order",
        sort_dir: str = "asc",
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
        only_need_restock: bool = False,
        only_remaining_to_ship: bool = False,
        only_exceed_plan: bool = False,
        refurbished: str = "all",
        q: str | None = None,
    ):
        require_full_access(request)
        svc = _svc(request)
        if tab == "storage_fees":
            svc.auto_scan_storage_dir(marketplace, force=False)
            data = svc.store.export_storage_fees_csv(
                svc.catalog_store,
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
            )
            prefix = f"storage_{fee_type.lower()}" if fee_type in ("msf", "ais") else "storage_fees"
            fname = f"{prefix}_{marketplace.lower()}.csv"
        elif tab == "restock":
            pcode = (plan_code or "").strip() or default_plan_code()
            data = svc.store.export_restock_csv(
                svc.catalog_store,
                marketplace=marketplace,
                plan_code=pcode,
                scope=scope,
                sort_by=sort_by,
                sort_dir=sort_dir,
                target_days=target_days,
                weight_30d=weight_30d,
                weight_14d=weight_14d,
                weight_7d=weight_7d,
                growth_factor=growth_factor,
                daily_basis=daily_basis,
                aged_guard=aged_guard,
                aged_min_qty=aged_min_qty,
                aged_min_pct=aged_min_pct,
                aged_min_dos=aged_min_dos,
                product_line=product_line,
                lifecycle=lifecycle,
                only_need_restock=only_need_restock,
                only_remaining_to_ship=only_remaining_to_ship,
                only_exceed_plan=only_exceed_plan,
                q=q,
            )
            fname = f"restock_plan_{marketplace.lower()}_{pcode}.csv"
        else:
            data = svc.store.export_overview_csv(
                svc.catalog_store,
                marketplace=marketplace,
                product_line=product_line,
                lifecycle=lifecycle,
                alert=alert,
                age_bucket=age_bucket,
                q=q,
            )
            fname = f"inventory_overview_{marketplace.lower()}.csv"
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "Cache-Control": "no-store",
            },
        )
