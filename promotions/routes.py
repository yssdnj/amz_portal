"""FastAPI routes for Promotions Management (BTP & SP-API Promotion Catalog)."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.responses import Response

from .catalog_store import (
    PromotionCatalogNotFoundError,
    PromotionCatalogStore,
    PromotionCatalogUnavailableError,
    default_promotion_catalog_store,
)
from .store import PromotionsStore, default_promotions_store

_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _handle_catalog_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(422, str(exc))
    if isinstance(exc, PromotionCatalogNotFoundError):
        return HTTPException(404, str(exc))
    if isinstance(exc, PromotionCatalogUnavailableError):
        return HTTPException(503, str(exc))
    return HTTPException(500, str(exc))


def install_promotions_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[..., str],
    store_provider: Callable[[], PromotionsStore] = default_promotions_store,
    catalog_store_provider: Callable[[], PromotionCatalogStore] = default_promotion_catalog_store,
) -> None:
    router = APIRouter(prefix="/api/promotions", tags=["promotions"])

    @router.get("/btp/overview")
    def btp_overview(
        marketplace: str = Query("US"),
        batch: int | None = Query(None),
        goal: str | None = Query(None),
        product: str | None = Query(None),
        audience: str | None = Query(None),
        search: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().get_overview(
            marketplace=marketplace,
            batch=batch,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
        )

    @router.get("/btp/asin-detail")
    def btp_asin_detail(
        folder: str = Query(...),
        report: str = Query(...),
        marketplace: str = Query("US"),
        _user: str = Depends(require_full_access),
    ):
        try:
            return store_provider().get_asin_detail(folder, report, marketplace=marketplace)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None

    @router.get("/btp/asin-ranking")
    def btp_asin_ranking(
        marketplace: str = Query("US"),
        batch: int | None = Query(None),
        goal: str | None = Query(None),
        product: str | None = Query(None),
        audience: str | None = Query(None),
        search: str | None = Query(None),
        asin_search: str | None = Query(None),
        limit: int = Query(120, ge=1, le=500),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().get_asin_ranking(
            marketplace=marketplace,
            batch=batch,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
            asin_search=asin_search,
            limit=limit,
        )

    @router.get("/btp/product-summary")
    def btp_product_summary(
        marketplace: str = Query("US"),
        batch: int | None = Query(None),
        goal: str | None = Query(None),
        product: str | None = Query(None),
        audience: str | None = Query(None),
        search: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().get_product_summary(
            marketplace=marketplace,
            batch=batch,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
        )

    @router.post("/btp/reload")
    def btp_reload(_user: str = Depends(require_full_access)):
        store = store_provider()
        store.clear_cache()
        return {"reloaded": True}

    @router.get("/catalog/summary")
    def catalog_summary(_user: str = Depends(require_full_access)):
        return catalog_store_provider().get_summary()

    @router.get("/catalog/list")
    def catalog_list(
        activity_type: str = Query(...),
        page: int = Query(1, ge=1),
        page_size: int = Query(25, ge=1, le=100),
        query: str = Query(""),
        status: str = Query(""),
        sort: str = Query("end_at"),
        direction: str = Query("desc"),
        _user: str = Depends(require_full_access),
    ):
        try:
            return catalog_store_provider().list_records(
                activity_type,
                page=page,
                page_size=page_size,
                query=query,
                status=status,
                sort=sort,
                direction=direction,
            )
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None

    @router.get("/catalog/{activity_id}")
    def catalog_detail(
        activity_id: int,
        _user: str = Depends(require_full_access),
    ):
        try:
            return catalog_store_provider().get_detail(activity_id)
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None

    @router.get("/catalog/{activity_id}/items")
    def catalog_items(
        activity_id: int,
        snapshot_date: str = Query(...),
        _user: str = Depends(require_full_access),
    ):
        try:
            return catalog_store_provider().get_items(activity_id, snapshot_date)
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None

    @router.get("/catalog/{activity_id}/sales-traffic")
    def catalog_sales_traffic(
        activity_id: int,
        _user: str = Depends(require_full_access),
    ):
        try:
            return catalog_store_provider().get_sales_traffic(activity_id)
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None

    @router.get("/catalog/{activity_id}/orders")
    def catalog_orders(
        activity_id: int,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        query: str = Query(""),
        _user: str = Depends(require_full_access),
    ):
        try:
            return catalog_store_provider().get_orders(
                activity_id,
                page=page,
                page_size=page_size,
                query=query,
            )
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None

    @router.get("/catalog/{activity_id}/orders/export.xlsx")
    def catalog_export_orders_xlsx(
        activity_id: int,
        _user: str = Depends(require_full_access),
    ):
        try:
            data, disposition = catalog_store_provider().export_orders_xlsx(activity_id)
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None
        return Response(
            content=data,
            media_type=_XLSX_MEDIA_TYPE,
            headers={"Content-Disposition": disposition},
        )

    @router.get("/catalog/{activity_id}/export.xlsx")
    def catalog_export_xlsx(
        activity_id: int,
        snapshot_date: str = Query(...),
        _user: str = Depends(require_full_access),
    ):
        try:
            data, disposition = catalog_store_provider().export_activity_xlsx(activity_id, snapshot_date)
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None
        return Response(
            content=data,
            media_type=_XLSX_MEDIA_TYPE,
            headers={"Content-Disposition": disposition},
        )

    @router.get("/catalog/{activity_id}/sales-traffic/export.xlsx")
    def catalog_export_sales_traffic_xlsx(
        activity_id: int,
        _user: str = Depends(require_full_access),
    ):
        try:
            data, disposition = catalog_store_provider().export_sales_traffic_xlsx(activity_id)
        except (ValueError, PromotionCatalogNotFoundError, PromotionCatalogUnavailableError) as exc:
            raise _handle_catalog_error(exc) from None
        return Response(
            content=data,
            media_type=_XLSX_MEDIA_TYPE,
            headers={"Content-Disposition": disposition},
        )

    app.include_router(router)
