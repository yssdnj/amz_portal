"""FastAPI routes for Full-Funnel Campaigns (FFC)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

from .store import FfcStore, default_ffc_store

_ADS_PYTHON = Path(r"D:\python\amazon_ads_api\.venv312\Scripts\python.exe")
_ADS_SYNC_SCRIPT = Path(r"D:\python\amazon_ads_api\scripts\ffc_local_sync.py")


def _default_campaign_updater(
    *,
    country_code: str,
    campaign_id: str,
    name: str | None = None,
    state: str | None = None,
    budget_amount: float | None = None,
    end_date: str | None = None,
    clear_end_date: bool = False,
    goal: str | None = None,
    roas_threshold: float | None = None,
    clear_roas_threshold: bool = False,
    add_asins: list[str] | None = None,
    remove_asins: list[str] | None = None,
) -> dict[str, Any]:
    cmd = [
        str(_ADS_PYTHON),
        str(_ADS_SYNC_SCRIPT),
        "update-campaign",
        "--country-code",
        country_code,
        "--campaign-id",
        campaign_id,
    ]
    if name is not None:
        cmd.extend(["--name", name])
    if state is not None:
        cmd.extend(["--state", state])
    if budget_amount is not None:
        cmd.extend(["--budget-amount", str(budget_amount)])
    if clear_end_date:
        cmd.append("--clear-end-date")
    elif end_date is not None:
        cmd.extend(["--end-date", end_date])
    if goal is not None:
        cmd.extend(["--goal", goal])
    if clear_roas_threshold:
        cmd.append("--clear-roas-threshold")
    elif roas_threshold is not None:
        cmd.extend(["--roas-threshold", str(roas_threshold)])
    if add_asins:
        cmd.extend(["--add-asins", ",".join(add_asins)])
    if remove_asins:
        cmd.extend(["--remove-asins", ",".join(remove_asins)])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(err)
    return json.loads(proc.stdout)


def _default_target_manager(
    *,
    action: str,
    country_code: str,
    campaign_id: str,
    keywords: list[dict[str, str]] | None = None,
    target_id: str | None = None,
) -> dict[str, Any]:
    if action == "add":
        cmd = [
            str(_ADS_PYTHON),
            str(_ADS_SYNC_SCRIPT),
            "add-negatives",
            "--country-code",
            country_code,
            "--campaign-id",
            campaign_id,
            "--keywords-json",
            json.dumps(keywords or [], ensure_ascii=False),
        ]
    elif action == "delete":
        cmd = [
            str(_ADS_PYTHON),
            str(_ADS_SYNC_SCRIPT),
            "delete-target",
            "--country-code",
            country_code,
            "--campaign-id",
            campaign_id,
            "--target-id",
            str(target_id or ""),
        ]
    else:
        raise ValueError(f"Unsupported action: {action}")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(err)
    return json.loads(proc.stdout)


def install_ffc_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[..., str],
    require_admin: Callable[..., str] | None = None,
    record_audit: Callable[..., None] | None = None,
    is_admin_fn: Callable[[str], bool] | None = None,
    store_provider: Callable[[], FfcStore] = default_ffc_store,
    campaign_updater: Callable[..., dict[str, Any]] | None = None,
) -> None:
    router = APIRouter(prefix="/api/ffc", tags=["ffc"])
    admin_dep = require_admin or require_full_access

    @router.get("/summary")
    def ffc_summary(
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        state: str | None = Query(None),
        product_line: str | None = Query(None),
        parent_asin: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        res = store_provider().get_summary(
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            state=state,
            product_line=product_line,
            parent_asin=parent_asin,
        )
        res["can_edit"] = bool(is_admin_fn(_user)) if is_admin_fn else True
        return res

    @router.get("/campaigns")
    def ffc_campaigns(
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        state: str | None = Query(None),
        product_line: str | None = Query(None),
        parent_asin: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().list_campaigns(
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            state=state,
            product_line=product_line,
            parent_asin=parent_asin,
        )

    @router.get("/parent-asins")
    def ffc_parent_asins(
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        product_line: str | None = Query(None),
        parent_asin: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().list_parent_asins(
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            product_line=product_line,
            parent_asin=parent_asin,
        )

    @router.get("/campaigns/{campaign_id}")
    def ffc_campaign_detail(
        campaign_id: str,
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        detail = store_provider().get_campaign_detail(
            campaign_id,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
        )
        if detail is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return detail

    @router.get("/campaigns/{campaign_id}/products")
    def ffc_campaign_products(
        campaign_id: str,
        scope: str = Query("all"),
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        product_line: str | None = Query(None),
        parent_asin: str | None = Query(None),
        promo_status: str = Query("all"),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().list_campaign_products(
            campaign_id,
            scope=scope,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            product_line=product_line,
            parent_asin=parent_asin,
            promo_status=promo_status,
        )

    @router.get("/campaigns/{campaign_id}/advertised-products")
    def ffc_campaign_advertised_products(
        campaign_id: str,
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        promo_status: str = Query("all"),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().list_campaign_advertised_products(
            campaign_id,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            promo_status=promo_status,
        )

    @router.get("/campaigns/{campaign_id}/converted-products")
    def ffc_campaign_converted_products(
        campaign_id: str,
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        return store_provider().list_campaign_converted_products(
            campaign_id,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
        )

    @router.get("/export")
    def ffc_export(
        view: str = Query("campaigns"),
        campaign_id: str | None = Query(None),
        scope: str = Query("all"),
        country_code: str = Query("US"),
        start_date: str | None = Query(None),
        end_date: str | None = Query(None),
        search: str | None = Query(None),
        state: str | None = Query(None),
        product_line: str | None = Query(None),
        parent_asin: str | None = Query(None),
        _user: str = Depends(require_full_access),
    ):
        csv_text = store_provider().export_csv(
            view=view,
            campaign_id=campaign_id,
            scope=scope,
            country_code=country_code,
            start_date=start_date,
            end_date=end_date,
            search=search,
            state=state,
            product_line=product_line,
            parent_asin=parent_asin,
        )
        filename = f"ffc_{view}_{country_code.lower()}.csv"
        return PlainTextResponse(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.get("/preferences/columns")
    def ffc_get_columns_pref(user: str = Depends(require_full_access)):
        cols = store_provider().get_user_columns(user)
        return {"columns": cols}

    @router.put("/preferences/columns")
    def ffc_save_columns_pref(
        payload: dict = Body(...),
        user: str = Depends(require_full_access),
    ):
        cols = payload.get("columns")
        if not isinstance(cols, list) or not cols:
            raise HTTPException(status_code=400, detail="至少选择一列指标")
        try:
            saved = store_provider().save_user_columns(user, cols)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"columns": saved}

    @router.get("/catalog-asins")
    def ffc_catalog_asins(
        country_code: str = Query("US"),
        q: str = Query(""),
        limit: int = Query(30, ge=1, le=100),
        _user: str = Depends(require_full_access),
    ):
        return {"items": store_provider().search_catalog_asins(country_code=country_code, q=q, limit=limit)}

    @router.patch("/campaigns/{campaign_id}")
    def ffc_update_campaign(
        campaign_id: str,
        payload: dict = Body(...),
        user: str = Depends(admin_dep),
    ):
        country_code = str(payload.get("country_code") or "US").strip().upper()
        name = payload.get("name")
        state = payload.get("state")
        budget_amount = payload.get("budget_amount")
        end_date = payload.get("end_date")
        clear_end_date = bool(payload.get("clear_end_date"))
        goal = payload.get("goal")
        roas_threshold = payload.get("roas_threshold")
        clear_roas_threshold = bool(payload.get("clear_roas_threshold"))
        add_asins = payload.get("add_asins")
        remove_asins = payload.get("remove_asins")
        reason = str(payload.get("reason") or "").strip()

        has_any = any([
            name is not None,
            state is not None,
            budget_amount is not None,
            end_date is not None,
            clear_end_date,
            goal is not None,
            roas_threshold is not None,
            clear_roas_threshold,
            bool(add_asins),
            bool(remove_asins),
        ])
        if not has_any:
            raise HTTPException(status_code=400, detail="请至少修改一项活动设置或商品")

        clean_name: str | None = None
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name or len(clean_name) > 255:
                raise HTTPException(status_code=400, detail="活动名称长度需在 1~255 个字符之间")

        clean_state: str | None = None
        if state is not None:
            clean_state = str(state).strip().upper()
            if clean_state not in {"ENABLED", "PAUSED"}:
                raise HTTPException(status_code=400, detail="活动状态仅支持 ENABLED 或 PAUSED")

        clean_budget: float | None = None
        if budget_amount is not None:
            try:
                clean_budget = round(float(budget_amount), 2)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="每日预算必须是有效数字") from exc
            if clean_budget < 1.0 or clean_budget > 5000.0:
                raise HTTPException(status_code=400, detail="每日预算需在 1.00 ~ 5000.00 之间")

        clean_roas: float | None = None
        if roas_threshold is not None and not clear_roas_threshold:
            try:
                clean_roas = round(float(roas_threshold), 2)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="ROAS 阈值必须是有效数字") from exc
            if clean_roas <= 0 or clean_roas > 100.0:
                raise HTTPException(status_code=400, detail="ROAS 阈值需在 0.01 ~ 100.00 之间")

        clean_add = [str(a).strip().upper() for a in (add_asins or []) if str(a).strip()] or None
        clean_remove = [str(a).strip().upper() for a in (remove_asins or []) if str(a).strip()] or None

        updater = campaign_updater or getattr(app.state, "ffc_campaign_updater", None) or _default_campaign_updater
        try:
            result = updater(
                country_code=country_code,
                campaign_id=campaign_id,
                name=clean_name,
                state=clean_state,
                budget_amount=clean_budget,
                end_date=str(end_date).strip() if end_date is not None else None,
                clear_end_date=clear_end_date,
                goal=str(goal).strip().upper() if goal is not None else None,
                roas_threshold=clean_roas,
                clear_roas_threshold=clear_roas_threshold,
                add_asins=clean_add,
                remove_asins=clean_remove,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"同步修改亚马逊广告失败: {exc}") from exc

        if record_audit is not None:
            record_audit(
                user,
                f"ffc:{country_code}:{campaign_id}",
                "ffc_campaign_update",
                "ok",
                json.dumps(
                    {
                        "reason": reason,
                        "before": result.get("before"),
                        "after": result.get("after"),
                        "add_asins": clean_add,
                        "remove_asins": clean_remove,
                    },
                    ensure_ascii=False,
                ),
            )
        return {"status": "ok", **result}

    @router.post("/campaigns/{campaign_id}/negatives")
    def ffc_add_negatives(
        campaign_id: str,
        payload: dict = Body(...),
        user: str = Depends(admin_dep),
    ):
        country_code = str(payload.get("country_code") or "US").strip().upper()
        keywords = payload.get("keywords")
        if not isinstance(keywords, list) or not keywords:
            raise HTTPException(status_code=400, detail="请至少填写一个否定关键词")
        mgr = getattr(app.state, "ffc_target_manager", None) or _default_target_manager
        try:
            res = mgr(action="add", country_code=country_code, campaign_id=campaign_id, keywords=keywords)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"添加否定关键词失败: {exc}") from exc
        if record_audit is not None:
            record_audit(user, f"ffc:{country_code}:{campaign_id}", "ffc_add_negatives", "ok", json.dumps(keywords, ensure_ascii=False))
        return {"status": "ok", **res}

    @router.delete("/campaigns/{campaign_id}/negatives/{target_id}")
    def ffc_delete_negative(
        campaign_id: str,
        target_id: str,
        country_code: str = Query("US"),
        user: str = Depends(admin_dep),
    ):
        mgr = getattr(app.state, "ffc_target_manager", None) or _default_target_manager
        try:
            res = mgr(action="delete", country_code=country_code, campaign_id=campaign_id, target_id=target_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"删除否定关键词失败: {exc}") from exc
        if record_audit is not None:
            record_audit(user, f"ffc:{country_code}:{campaign_id}", "ffc_delete_negative", "ok", target_id)
        return {"status": "ok", **res}

    app.include_router(router)
