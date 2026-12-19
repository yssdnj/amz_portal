"""FastAPI routes for the New Product Launch (Step 1-8) plugin."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from catalog.store import CatalogStore
from launch.workflow import (
    LaunchWorkflowStore,
    _launch_root,
    build_intake_workbook_bytes,
    build_project_export_zip,
    generate_launch_step_reply,
    get_launch_llm_config,
    get_launch_step_content,
    get_launch_workbench,
    get_project_intake,
    parse_intake_excel_bytes,
    render_fallback_aplus_preview_html,
    render_project_report_markdown,
    resolve_project_aplus_preview_file,
    resolve_project_artifact_file,
    resolve_project_media_file,
    resolve_project_workbook_file,
    save_project_sku_rows,
    scaffold_launch_workspace,
    sync_intake_workbook_to_disk,
    upload_project_workbook,
)


class LaunchProjectCreate(BaseModel):
    code: str
    name: str
    mode: str = "new_launch"
    brand: str = "HowGo"
    store_name: str = "HowGo US"
    marketplace: str = "US"
    language: str = "en-US"
    category: str = ""
    fulfillment: str = "FBA"
    variation_theme: str = ""
    owner: str = ""
    folder: str = ""
    workbook_hint: str = ""
    linked_line: str = ""
    current_step_id: str = "step1"
    init_workspace: bool = True


class LaunchProjectPatch(BaseModel):
    name: str | None = None
    mode: str | None = None
    brand: str | None = None
    store_name: str | None = None
    marketplace: str | None = None
    language: str | None = None
    category: str | None = None
    fulfillment: str | None = None
    variation_theme: str | None = None
    owner: str | None = None
    folder: str | None = None
    workbook_hint: str | None = None
    linked_line: str | None = None
    current_step_id: str | None = None
    archived: bool | None = None


class LaunchStepUpdate(BaseModel):
    status: str | None = None
    checked_items: list[str] = Field(default_factory=list)
    input_version: str = ""
    output_summary: str = ""
    decision_note: str = ""
    pending_items: str = ""
    advance: bool = False


class LaunchStepChatRequest(BaseModel):
    content: str
    mode: str = "ai"  # "ai" | "user_note" | "assistant_draft"
    version_label: str = ""


class LaunchIntakeUpdatePayload(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


class LaunchSkuRowsPayload(BaseModel):
    rows: list[dict[str, Any]] = Field(default_factory=list)




def _check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.headers.get("x-portal-control") != "1" or (
        origin and urlsplit(origin).hostname != request.url.hostname
    ):
        raise HTTPException(403, "不允许跨站操作")


def _launch_store(request: Request) -> LaunchWorkflowStore:
    return request.app.state.launch_store


def _catalog_store(request: Request) -> CatalogStore:
    return request.app.state.catalog_service.store


def install_launch_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[[Request], str],
    require_admin: Callable[[Request], str],
    can_toggle: Callable[[str], bool],
    record_audit: Callable[[str, str, str, str, str], None],
) -> None:
    """Register New Product Launch (Step 1-8) API routes onto FastAPI."""

    @app.get("/api/catalog/launch")
    def get_launch_workbench_route(request: Request, refresh: bool = False):
        require_full_access(request)
        payload = get_launch_workbench(
            _launch_store(request),
            _catalog_store(request),
            force_refresh=refresh,
        )
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})


    @app.post("/api/catalog/launch/projects", status_code=201)
    def create_launch_project(payload: LaunchProjectCreate, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        lstore = _launch_store(request)
        try:
            proj = lstore.create_project(payload.model_dump(), username)
        except ValueError as exc:
            record_audit(username, payload.code or "launch", "create_launch_project", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        except FileExistsError as exc:
            record_audit(username, payload.code, "create_launch_project", "rejected", str(exc))
            raise HTTPException(409, str(exc)) from None

        scaffold_res = None
        if payload.init_workspace:
            try:
                scaffold_res = scaffold_launch_workspace(
                    _launch_root(),
                    proj["folder"],
                    proj["code"],
                    name=proj["name"],
                    brand=proj["brand"],
                    marketplace=proj["marketplace"],
                    fulfillment=proj["fulfillment"],
                    mode=proj["mode"],
                )
            except Exception as exc:
                scaffold_res = {"error": str(exc)}
        record_audit(username, proj["code"], "create_launch_project", "submitted", proj["mode"])
        return JSONResponse(
            {"ok": True, "project": proj, "scaffold": scaffold_res},
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    @app.patch("/api/catalog/launch/projects/{code}")
    def patch_launch_project(code: str, payload: LaunchProjectPatch, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        try:
            updated = _launch_store(request).update_project(code, payload.model_dump(exclude_unset=True), username)
        except KeyError:
            raise HTTPException(404, "未找到该新品上新项目") from None
        except ValueError as exc:
            record_audit(username, code, "update_launch_project", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        record_audit(username, updated["code"], "update_launch_project", "submitted", "")
        return JSONResponse({"ok": True, "project": updated}, headers={"Cache-Control": "no-store"})

    @app.post("/api/catalog/launch/projects/{code}/init-workspace")
    def init_launch_project_workspace(code: str, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        proj = _launch_store(request).get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        try:
            scaffold_res = scaffold_launch_workspace(
                _launch_root(),
                proj["folder"],
                proj["code"],
                name=proj["name"],
                brand=proj["brand"],
                marketplace=proj["marketplace"],
                fulfillment=proj["fulfillment"],
                mode=proj["mode"],
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        record_audit(username, proj["code"], "init_launch_workspace", "submitted", scaffold_res.get("workbook", ""))
        return JSONResponse({"ok": True, "scaffold": scaffold_res}, headers={"Cache-Control": "no-store"})

    @app.put("/api/catalog/launch/projects/{code}/steps/{step_id}")
    def put_launch_step(code: str, step_id: str, payload: LaunchStepUpdate, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        try:
            rec, next_step_id = _launch_store(request).upsert_step_record(
                code,
                step_id,
                payload.model_dump(),
                username,
                advance=payload.advance,
            )
        except KeyError:
            raise HTTPException(404, "未找到该新品上新项目") from None
        except ValueError as exc:
            record_audit(username, f"{code}:{step_id}", "update_launch_step", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        record_audit(
            username,
            f"{code.upper()}:{step_id}",
            "update_launch_step",
            "submitted",
            f"status={rec['status']} next={next_step_id}",
        )
        return JSONResponse(
            {"ok": True, "record": rec, "current_step_id": next_step_id},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/catalog/launch/projects/{code}/steps/{step_id}/chat")
    def post_launch_step_chat(code: str, step_id: str, payload: LaunchStepChatRequest, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        lstore = _launch_store(request)
        proj = lstore.get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")

        mode = (payload.mode or "ai").strip()
        if mode not in {"ai", "user_note", "assistant_draft"}:
            raise HTTPException(400, "无效的对话模式")

        user_msg = None
        assistant_msg = None
        llm_error = ""
        llm_cfg = get_launch_llm_config()

        try:
            if mode == "assistant_draft":
                assistant_msg = lstore.add_step_message(
                    proj["code"],
                    step_id,
                    "assistant",
                    payload.content,
                    username,
                    version_label=payload.version_label,
                )
            else:
                history_before = lstore.list_step_messages(proj["code"], step_id)
                user_msg = lstore.add_step_message(
                    proj["code"],
                    step_id,
                    "user",
                    payload.content,
                    username,
                )
                if mode == "ai" and llm_cfg["configured"]:
                    wb = get_launch_workbench(lstore, _catalog_store(request), force_refresh=False)
                    proj_full = next((p for p in wb["projects"] if p["code"] == proj["code"]), proj)
                    step_obj = next(
                        (s for s in proj_full.get("steps", []) if s["id"] == step_id),
                        {"id": step_id, "code": step_id, "title": step_id},
                    )
                    try:
                        reply_text = generate_launch_step_reply(proj_full, step_obj, history_before, payload.content)
                        assistant_msg = lstore.add_step_message(
                            proj["code"],
                            step_id,
                            "assistant",
                            reply_text,
                            "ai",
                            version_label=payload.version_label,
                        )
                    except Exception as exc:
                        llm_error = str(exc)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except KeyError:
            raise HTTPException(404, "未找到该新品上新项目") from None

        msgs = lstore.list_step_messages(proj["code"], step_id)
        record_audit(username, f"{proj['code']}:{step_id}", "launch_step_chat", "submitted", mode)
        return JSONResponse(
            {
                "ok": True,
                "llm_configured": llm_cfg["configured"],
                "user_message": user_msg,
                "assistant_message": assistant_msg,
                "llm_error": llm_error,
                "messages": msgs,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/catalog/launch/projects/{code}/steps/{step_id}/messages/{msg_id}/finalize")
    def finalize_launch_step_version(code: str, step_id: str, msg_id: int, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        try:
            msg, rec = _launch_store(request).finalize_step_message(code, step_id, msg_id, username)
        except KeyError:
            raise HTTPException(404, "未找到对应的项目或版本消息") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        record_audit(
            username,
            f"{code.upper()}:{step_id}",
            "finalize_launch_step_version",
            "submitted",
            msg.get("version_label") or f"msg:{msg_id}",
        )
        return JSONResponse(
            {"ok": True, "message": msg, "record": rec},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/catalog/launch/projects/{code}/steps/{step_id}/content")
    def get_launch_step_content_route(code: str, step_id: str, request: Request):
        require_full_access(request)
        try:
            payload = get_launch_step_content(_launch_store(request), _catalog_store(request), code, step_id)
        except KeyError:
            raise HTTPException(404, "未找到该新品上新项目") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})


    @app.get("/api/catalog/launch/projects/{code}/aplus-preview")
    def redirect_launch_aplus_preview(code: str, request: Request):
        require_full_access(request)
        return RedirectResponse(url=f"{request.url.path}/", status_code=307)

    @app.get("/api/catalog/launch/projects/{code}/aplus-preview/")
    def get_launch_aplus_preview_index(code: str, request: Request):
        require_full_access(request)
        lstore = _launch_store(request)
        proj = lstore.get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        root = _launch_root()
        try:
            html_path = resolve_project_aplus_preview_file(root, proj, "双端预览.html")
            return FileResponse(
                html_path,
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-store"},
            )
        except (ValueError, FileNotFoundError):
            step8 = get_launch_step_content(lstore, _catalog_store(request), code, "step8", root_dir=root)
            aplus = step8.get("aplus") or {}
            if not aplus.get("exists"):
                raise HTTPException(404, "未找到 A+ 双端预览文件") from None
            return HTMLResponse(
                render_fallback_aplus_preview_html(aplus, proj),
                headers={"Cache-Control": "no-store"},
            )

    @app.get("/api/catalog/launch/projects/{code}/aplus-preview/{rel_path:path}")
    def get_launch_aplus_preview_asset(code: str, rel_path: str, request: Request):
        require_full_access(request)
        proj = _launch_store(request).get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        try:
            file_path = resolve_project_aplus_preview_file(_launch_root(), proj, rel_path)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None
        return FileResponse(file_path, headers={"Cache-Control": "private, max-age=60"})

    @app.put("/api/catalog/launch/projects/{code}/intake")
    def update_launch_intake(code: str, payload: LaunchIntakeUpdatePayload, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        lstore = _launch_store(request)
        try:
            lstore.upsert_intake_values(code, payload.values, username)
        except KeyError:
            raise HTTPException(404, "未找到该新品上新项目") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        proj = lstore.get_project(code)
        intake = get_project_intake(lstore, proj)
        synced_file = ""
        sync_error = ""
        try:
            synced_file = sync_intake_workbook_to_disk(_launch_root(), proj, intake)
        except OSError as exc:
            sync_error = str(exc)
        record_audit(username, code.upper(), "update_launch_intake", "submitted", f"{intake['filled_total']}/{intake['total']}")
        return JSONResponse(
            {"ok": True, "intake": intake, "synced_file": synced_file, "sync_error": sync_error},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/catalog/launch/projects/{code}/intake/import")
    async def import_launch_intake(code: str, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        lstore = _launch_store(request)
        proj = lstore.get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        raw = await request.body()
        if not raw or len(raw) > 10 * 1024 * 1024:
            raise HTTPException(400, "请上传 10MB 以内的有效 .xlsx 文件")
        try:
            values = parse_intake_excel_bytes(raw)
            lstore.upsert_intake_values(code, values, username)
        except KeyError:
            raise HTTPException(404, "未找到该新品上新项目") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        proj = lstore.get_project(code)
        intake = get_project_intake(lstore, proj)
        synced_file = ""
        sync_error = ""
        try:
            synced_file = sync_intake_workbook_to_disk(_launch_root(), proj, intake)
        except OSError as exc:
            sync_error = str(exc)
        imported_count = sum(1 for v in values.values() if str(v).strip())
        record_audit(username, code.upper(), "import_launch_intake", "submitted", f"{imported_count} items")
        return JSONResponse(
            {
                "ok": True,
                "imported_count": imported_count,
                "synced_file": synced_file,
                "sync_error": sync_error,
                "intake": intake,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.put("/api/catalog/launch/projects/{code}/skus")
    def update_launch_skus(code: str, payload: LaunchSkuRowsPayload, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        lstore = _launch_store(request)
        proj = lstore.get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        try:
            res = save_project_sku_rows(_launch_root(), proj, payload.rows)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except OSError as exc:
            raise HTTPException(409, f"写入运营表失败（可能文件正被 Excel 占用）：{exc}") from None
        step1 = get_launch_step_content(lstore, _catalog_store(request), code, "step1")
        record_audit(username, proj["code"], "update_launch_skus", "submitted", f"{res['saved_rows']} rows")
        return JSONResponse({"ok": True, **res, "step1": step1}, headers={"Cache-Control": "no-store"})

    @app.post("/api/catalog/launch/projects/{code}/upload/workbook")
    async def upload_launch_workbook_route(code: str, request: Request):
        username = require_full_access(request)
        if not can_toggle(username):
            raise HTTPException(403, "当前账号没有编辑权限")
        _check_same_origin(request)
        lstore = _launch_store(request)
        proj = lstore.get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        raw = await request.body()
        try:
            res = upload_project_workbook(_launch_root(), proj, raw)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except OSError as exc:
            raise HTTPException(409, f"保存运营表失败（可能文件正被 Excel 占用）：{exc}") from None
        step1 = get_launch_step_content(lstore, _catalog_store(request), code, "step1")
        record_audit(username, proj["code"], "upload_launch_workbook", "submitted", res["workbook"])
        return JSONResponse({"ok": True, **res, "step1": step1}, headers={"Cache-Control": "no-store"})

    @app.get("/api/catalog/launch/projects/{code}/download/intake")
    def download_launch_intake(code: str, request: Request):
        require_full_access(request)
        lstore = _launch_store(request)
        proj = lstore.get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        intake = get_project_intake(lstore, proj)
        xlsx_bytes = build_intake_workbook_bytes(intake, proj)
        fn = f"step1_intake_{proj['code']}.xlsx"
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fn)}",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/catalog/launch/projects/{code}/media")
    def get_launch_project_media(code: str, path: str, request: Request, download: bool = False):
        require_full_access(request)
        proj = _launch_store(request).get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        try:
            file_path = resolve_project_media_file(_launch_root(), proj["folder"], path)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except FileNotFoundError:
            raise HTTPException(404, "未找到指定图片") from None
        headers = {"Cache-Control": "no-store" if download else "private, max-age=60"}
        if download:
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(file_path.name)}"
        return FileResponse(file_path, headers=headers)

    @app.get("/api/catalog/launch/projects/{code}/download/workbook")
    def download_launch_workbook(code: str, request: Request):
        require_full_access(request)
        proj = _launch_store(request).get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        try:
            wb_path = resolve_project_workbook_file(_launch_root(), proj)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None
        return FileResponse(
            wb_path,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(wb_path.name)}",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/catalog/launch/projects/{code}/download/artifact")
    def download_launch_artifact(code: str, kind: str, name: str, request: Request):
        require_full_access(request)
        proj = _launch_store(request).get_project(code)
        if not proj:
            raise HTTPException(404, "未找到该新品上新项目")
        try:
            file_path = resolve_project_artifact_file(_launch_root(), proj, kind, name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from None
        return FileResponse(
            file_path,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file_path.name)}",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/catalog/launch/projects/{code}/export")
    def export_launch_project(
        code: str,
        request: Request,
        scope: str = "all",
        group: str = "all",
    ):
        username = require_full_access(request)
        lstore = _launch_store(request)
        proj_rec = lstore.get_project(code)
        if not proj_rec:
            raise HTTPException(404, "未找到该新品上新项目")
        wb = get_launch_workbench(lstore, _catalog_store(request), force_refresh=False)
        proj_full = next((p for p in wb["projects"] if p["code"] == proj_rec["code"]), None)
        if not proj_full:
            raise HTTPException(404, "未找到该新品上新项目")

        scope_clean = (scope or "all").strip().lower()
        if scope_clean == "report":
            md_text = render_project_report_markdown(proj_full)
            fname = f"{proj_rec['code']}_launch_report.md"
            record_audit(username, proj_rec["code"], "export_launch_project", "submitted", "report")
            return Response(
                content=md_text.encode("utf-8"),
                media_type="text/markdown; charset=utf-8",
                headers={
                    "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
                    "Cache-Control": "no-store",
                },
            )

        try:
            zip_bytes = build_project_export_zip(_launch_root(), proj_full, scope=scope_clean, media_group=group)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        fname = (
            f"{proj_rec['code']}_media_{group}.zip"
            if scope_clean == "media"
            else f"{proj_rec['code']}_launch_bundle.zip"
        )
        record_audit(username, proj_rec["code"], "export_launch_project", "submitted", f"{scope_clean}:{group}")
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
                "Cache-Control": "no-store",
            },
        )

