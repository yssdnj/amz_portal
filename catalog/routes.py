"""Catalog service coordinator and FastAPI route registration."""
from __future__ import annotations

from datetime import datetime, timedelta
import logging
import threading
from typing import Any, Callable
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from catalog.store import ALLOWED_MARKETPLACES, ALLOWED_PERIODS, CatalogStore
from catalog.sync_lingxing import sync_marketplace_lingxing
from catalog.sync_sp import sync_marketplace_sp

ALLOWED_SOURCES = ("sp_api", "lingxing")
AUTO_SYNC_TZ = ZoneInfo("Asia/Shanghai")
AUTO_SYNC_HOURS_BJ: tuple[int, ...] = (3, 6, 9, 11, 13, 15, 17, 19, 21, 23)


def next_scheduled_sync_at(
    now: datetime | None = None,
    hours: tuple[int, ...] = AUTO_SYNC_HOURS_BJ,
) -> datetime:
    """Return the next Beijing-time scheduled sync timestamp strictly after `now`."""
    sorted_hours = sorted({int(h) for h in hours if 0 <= int(h) <= 23})
    if not sorted_hours:
        raise ValueError("hours must contain at least one valid hour (0-23)")
    ref = now.astimezone(AUTO_SYNC_TZ) if now is not None else datetime.now(AUTO_SYNC_TZ)
    day_base = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    for day_offset in (0, 1):
        day = day_base + timedelta(days=day_offset)
        for h in sorted_hours:
            cand = day.replace(hour=h)
            if cand > ref:
                return cand
    return (day_base + timedelta(days=1)).replace(hour=sorted_hours[0])


class SkuMetaPatch(BaseModel):
    product_line: str | None = None
    model_code: str | None = None
    color: str | None = None
    size: str | None = None
    lifecycle: str | None = None
    owner: str | None = None
    note: str | None = None


class SyncRequest(BaseModel):
    marketplaces: list[str] = Field(default_factory=lambda: list(ALLOWED_MARKETPLACES))
    sources: list[str] = Field(default_factory=lambda: list(ALLOWED_SOURCES))


class AutoSyncToggle(BaseModel):
    enabled: bool


class CatalogPresetPut(BaseModel):
    visible_cols: list[str] = Field(default_factory=list)
    layout: dict[str, Any] = Field(default_factory=dict)


class CatalogService:
    """Coordinates SKU queries, manual metadata edits, and background sync."""

    def __init__(self, store: CatalogStore) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._running = False
        self._last_error: str | None = None
        self._auto_enabled = True
        self._auto_hours: tuple[int, ...] = AUTO_SYNC_HOURS_BJ
        self._auto_stop = threading.Event()
        self._auto_wake = threading.Event()
        self._auto_thread: threading.Thread | None = None
        self._last_auto_run_at: str | None = None
        self._next_auto_run_at: str | None = None

    def status(self) -> dict[str, Any]:
        runs = self.store.recent_sync_runs(12)
        latest_finished_at: str | None = None
        for r in runs:
            ts = r.get("finished_at") or r.get("started_at")
            if ts:
                latest_finished_at = str(ts)
                break
        with self._lock:
            running = self._running
            last_error = self._last_error
            auto_enabled = self._auto_enabled
            auto_hours = list(self._auto_hours)
            last_auto = self._last_auto_run_at
            next_auto = (
                next_scheduled_sync_at(hours=self._auto_hours).isoformat(timespec="seconds")
                if auto_enabled
                else None
            )
        return {
            "running": running,
            "last_error": last_error,
            "backend": self.store.backend,
            "marketplaces": list(ALLOWED_MARKETPLACES),
            "runs": runs,
            "latest_finished_at": latest_finished_at,
            "auto_sync": {
                "enabled": auto_enabled,
                "timezone": "Asia/Shanghai",
                "hours": auto_hours,
                "next_run_at": next_auto,
                "last_auto_run_at": last_auto,
            },
        }

    def set_auto_sync(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self._auto_enabled = bool(enabled)
            self._next_auto_run_at = (
                next_scheduled_sync_at(hours=self._auto_hours).isoformat(timespec="seconds")
                if self._auto_enabled
                else None
            )
        self._auto_wake.set()
        return self.status()

    def start_auto_scheduler(
        self,
        *,
        sp_runner: Callable[[CatalogStore, str], int] = sync_marketplace_sp,
        lx_runner: Callable[[CatalogStore, str], int] = sync_marketplace_lingxing,
    ) -> None:
        with self._lock:
            if self._auto_thread is not None and self._auto_thread.is_alive():
                return
            self._auto_stop.clear()
            self._auto_wake.clear()
            self._next_auto_run_at = (
                next_scheduled_sync_at(hours=self._auto_hours).isoformat(timespec="seconds")
                if self._auto_enabled
                else None
            )

            def _loop() -> None:
                while not self._auto_stop.is_set():
                    with self._lock:
                        enabled = self._auto_enabled
                        hours = self._auto_hours
                    if not enabled:
                        self._auto_wake.wait(timeout=60.0)
                        self._auto_wake.clear()
                        continue
                    target = next_scheduled_sync_at(hours=hours)
                    with self._lock:
                        self._next_auto_run_at = target.isoformat(timespec="seconds")
                    while not self._auto_stop.is_set():
                        with self._lock:
                            if not self._auto_enabled:
                                break
                        now_bj = datetime.now(AUTO_SYNC_TZ)
                        remaining = (target - now_bj).total_seconds()
                        if remaining <= 0:
                            break
                        if self._auto_wake.wait(timeout=min(remaining, 60.0)):
                            self._auto_wake.clear()
                            break
                    if self._auto_stop.is_set():
                        break
                    with self._lock:
                        still_enabled = self._auto_enabled
                    if not still_enabled:
                        continue
                    if datetime.now(AUTO_SYNC_TZ) < target:
                        continue
                    try:
                        self.start_sync(
                            marketplaces=list(ALLOWED_MARKETPLACES),
                            sources=list(ALLOWED_SOURCES),
                            sp_runner=sp_runner,
                            lx_runner=lx_runner,
                        )
                        with self._lock:
                            self._last_auto_run_at = datetime.now(AUTO_SYNC_TZ).isoformat(timespec="seconds")
                    except RuntimeError:
                        logging.info("Scheduled catalog sync skipped: sync already running")
                    except Exception:
                        logging.exception("Scheduled catalog sync failed to start")

            self._auto_thread = threading.Thread(target=_loop, name="catalog-auto-sync", daemon=True)
            self._auto_thread.start()

    def stop_auto_scheduler(self) -> None:
        self._auto_stop.set()
        self._auto_wake.set()
        t = self._auto_thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        self._auto_thread = None

    def start_sync(
        self,
        *,
        marketplaces: list[str],
        sources: list[str],
        sp_runner: Callable[[CatalogStore, str], int] = sync_marketplace_sp,
        lx_runner: Callable[[CatalogStore, str], int] = sync_marketplace_lingxing,
    ) -> dict[str, Any]:
        mkts = [m.upper() for m in marketplaces if m.upper() in ALLOWED_MARKETPLACES]
        srcs = [s for s in sources if s in ALLOWED_SOURCES]
        if not mkts:
            raise ValueError("请至少选择一个有效站点（US / UK / DE）")
        if not srcs:
            raise ValueError("请至少选择一个有效数据源（sp_api / lingxing）")

        with self._lock:
            if self._running:
                raise RuntimeError("商品运营同步正在进行中，请稍后再试")
            self._running = True
            self._last_error = None

        def _worker() -> None:
            errors: list[str] = []
            try:
                for mkt in mkts:
                    if "sp_api" in srcs:
                        try:
                            sp_runner(self.store, mkt)
                        except Exception as exc:
                            logging.exception("SP-API sync failed for %s", mkt)
                            errors.append(f"{mkt} SP-API: {exc}")
                    if "lingxing" in srcs:
                        try:
                            lx_runner(self.store, mkt)
                        except Exception as exc:
                            logging.exception("Lingxing sync failed for %s", mkt)
                            errors.append(f"{mkt} 领星: {exc}")
            finally:
                with self._lock:
                    self._running = False
                    self._last_error = "；".join(errors) if errors else None

        threading.Thread(target=_worker, daemon=True).start()
        return {"accepted": True, "marketplaces": mkts, "sources": srcs}


def _check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.headers.get("x-portal-control") != "1" or (
        origin and urlsplit(origin).hostname != request.url.hostname
    ):
        raise HTTPException(403, "不允许跨站操作")


def install_catalog_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[[Request], str],
    require_admin: Callable[[Request], str],
    can_toggle: Callable[[str], bool],
    record_audit: Callable[[str, str, str, str, str], None],
) -> None:
    """Register SKU master catalog API routes onto FastAPI."""

    def _svc(request: Request) -> CatalogService:
        return request.app.state.catalog_service

    @app.get("/api/catalog/skus")
    def list_skus(
        request: Request,
        marketplace: str | None = None,
        status: str | None = None,
        lifecycle: str | None = None,
        low_stock: bool = False,
        q: str | None = None,
        period: str = "30d",
        limit: int = 200,
        offset: int = 0,
    ):
        require_full_access(request)
        svc = _svc(request)
        per = (period or "30d").lower().strip()
        if per not in ALLOWED_PERIODS:
            raise HTTPException(400, "周期仅支持 1d / 7d / 14d / 30d / this_week / last_week / this_month / last_month")
        payload = svc.store.query_skus(
            marketplace=marketplace,
            status=status,
            lifecycle=lifecycle,
            low_stock=low_stock,
            q=q,
            period=per,
            limit=min(max(limit, 1), 1000),
            offset=max(offset, 0),
        )
        payload["sync"] = svc.status()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/api/catalog/export")
    def export_skus(
        request: Request,
        marketplace: str | None = None,
        status: str | None = None,
        lifecycle: str | None = None,
        low_stock: bool = False,
        q: str | None = None,
    ):
        require_full_access(request)
        data = _svc(request).store.export_csv(
            marketplace=marketplace,
            status=status,
            lifecycle=lifecycle,
            low_stock=low_stock,
            q=q,
        )
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="sku_master.csv"',
                "Cache-Control": "no-store",
            },
        )

    @app.patch("/api/catalog/skus/{marketplace}/{msku:path}")
    def patch_sku_meta(
        marketplace: str,
        msku: str,
        payload: SkuMetaPatch,
        request: Request,
    ):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        svc = _svc(request)
        try:
            updated = svc.store.update_manual_meta(
                marketplace,
                msku,
                payload.model_dump(exclude_unset=True),
                username,
            )
        except ValueError as exc:
            record_audit(username, f"{marketplace}:{msku}", "edit_sku", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        record_audit(username, f"{marketplace}:{msku}", "edit_sku", "submitted", "")
        return JSONResponse(updated, headers={"Cache-Control": "no-store"})

    @app.get("/api/catalog/presets")
    def get_user_presets(request: Request):
        username = require_full_access(request)
        core = _svc(request).store.get_user_preset(username, "core")
        return JSONResponse(
            {"username": username, "core": core},
            headers={"Cache-Control": "no-store"},
        )

    @app.put("/api/catalog/presets/core")
    def put_user_core_preset(payload: CatalogPresetPut, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        try:
            saved = _svc(request).store.save_user_preset(
                username,
                payload.visible_cols,
                payload.layout,
                "core",
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return JSONResponse(
            {"ok": True, "username": username, "core": saved},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/catalog/sync/status")
    def sync_status(request: Request):
        require_full_access(request)
        return JSONResponse(_svc(request).status(), headers={"Cache-Control": "no-store"})

    @app.post("/api/catalog/sync/auto")
    def toggle_auto_sync(payload: AutoSyncToggle, request: Request):
        username = require_admin(request)
        _check_same_origin(request)
        res = _svc(request).set_auto_sync(payload.enabled)
        record_audit(
            username,
            "catalog",
            "toggle_catalog_auto_sync",
            "submitted",
            "enabled" if payload.enabled else "paused",
        )
        return JSONResponse(res, headers={"Cache-Control": "no-store"})

    @app.post("/api/catalog/sync", status_code=202)
    def trigger_sync(payload: SyncRequest, request: Request):
        username = require_admin(request)
        _check_same_origin(request)
        svc = _svc(request)
        try:
            res = svc.start_sync(marketplaces=payload.marketplaces, sources=payload.sources)
        except ValueError as exc:
            record_audit(username, "catalog", "sync", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        except RuntimeError as exc:
            record_audit(username, "catalog", "sync", "rejected", str(exc))
            raise HTTPException(409, str(exc)) from None
        record_audit(
            username,
            ",".join(res["marketplaces"]),
            "sync_catalog",
            "submitted",
            ",".join(res["sources"]),
        )
        return res
