"""Lightweight plugin routes for the unified management console (/console/)."""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import platform
from typing import Any, Callable
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from console.page import render_console_page

_STATIC_DIR = Path(__file__).resolve().with_name("static")


def _scan_client_outputs(project_dir: Path, outputs_rel: str, limit: int = 8) -> list[dict[str, Any]]:
    target = project_dir / outputs_rel
    if not target.is_dir():
        return []
    entries: list[tuple[float, dict[str, Any]]] = []
    for root, dirs, files in os.walk(target):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        root_path = Path(root)
        for fname in files:
            if fname.startswith("."):
                continue
            fpath = root_path / fname
            try:
                st = fpath.stat()
            except OSError:
                continue
            rel = fpath.relative_to(target).as_posix()
            mtime = datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
            entries.append((
                st.st_mtime,
                {"name": rel, "size": st.st_size, "mtime": mtime},
            ))
    entries.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in entries[:limit]]


def _summarize_schedules(snapshot: dict[str, Any]) -> dict[str, Any]:
    by_project: dict[str, dict[str, int]] = {}
    for group in snapshot.get("groups") or []:
        gid = group.get("id")
        if not gid:
            continue
        tasks = group.get("tasks") or []
        by_project[gid] = {
            "total": len(tasks),
            "failed": sum(1 for t in tasks if t.get("last_outcome") == "failed"),
            "running": sum(1 for t in tasks if t.get("running")),
        }
    return {
        "available": bool(snapshot.get("available")),
        "supported": bool(snapshot.get("supported")),
        "summary": snapshot.get("summary"),
        "by_project": by_project,
    }


def install_console_routes(
    app: FastAPI,
    *,
    registry: dict[str, Any],
    controller: Any,
    schedule_monitor: Any,
    is_port_open: Callable[[int], bool],
    session_username: Callable[[Request], str | None],
    require_full_access: Callable[[Request], str],
    is_admin: Callable[[str], bool],
    can_toggle: Callable[[str], bool],
    external_prefix: Callable[[Request], str],
    limited_user: str,
) -> None:
    """Register console pages, static assets, and overview API onto FastAPI."""

    @app.get("/console")
    def console_redirect(request: Request):
        prefix = external_prefix(request)
        return RedirectResponse(f"{prefix}/console/", status_code=308)

    @app.get("/console/", response_class=HTMLResponse)
    def console_index(request: Request):
        prefix = external_prefix(request)
        username = session_username(request)
        if username is None:
            suffix = "?inventory=carriers" if request.query_params.get("inventory") == "carriers" else ""
            next_url = quote(f"{prefix}/console/{suffix}", safe="/")
            return RedirectResponse(f"{prefix}/login?next={next_url}", status_code=302)
        if username == limited_user:
            return RedirectResponse(f"{prefix}/" if prefix else "/", status_code=302)
        html = render_console_page(username, is_admin=is_admin(username))
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/api/console/overview")
    def console_overview(request: Request):
        username = require_full_access(request)
        admin = is_admin(username)

        projects_payload: list[dict[str, Any]] = []
        web_total = 0
        web_online = 0
        client_total = 0
        mcp_total = 0

        for proj in registry["projects"]:
            ptype = proj["type"]
            item: dict[str, Any] = {
                "id": proj["id"],
                "name": proj["name"],
                "platform": proj["platform"],
                "layer": proj["layer"],
                "type": ptype,
                "access": list(proj.get("access") or []),
                "usage_hint": proj.get("usage_hint"),
                "data_sources": list(proj.get("data_sources") or []),
                "status_note": proj.get("status_note"),
                "mcp_server": proj.get("mcp_server"),
                "mcp_servers": list(proj.get("mcp_servers") or []),
                "capabilities": list(proj.get("capabilities") or []),
                "entry": proj.get("entry"),
                "local_url": proj.get("local_url"),
                "links": list(proj.get("links") or []),
                "port": proj.get("port"),
            }
            if ptype == "web":
                web_total += 1
                online = bool(is_port_open(proj["port"]))
                if online:
                    web_online += 1
                details = controller.details(proj["id"])
                item.update(
                    online=online,
                    busy=bool(details.get("busy")),
                    action=details.get("action"),
                    error=details.get("error"),
                    can_start=bool(details.get("can_start")),
                )
            elif ptype == "client":
                client_total += 1
                override = os.environ.get(f"PORTAL_{proj['id'].upper()}_DIR")
                proj_dir = Path(override or (controller.projects_root / proj["project"])).resolve()
                dir_exists = proj_dir.is_dir()
                outputs_rel = proj.get("outputs_dir") or "outputs"
                outputs = _scan_client_outputs(proj_dir, outputs_rel) if dir_exists else []
                item.update(dir_exists=dir_exists, outputs=outputs)
            elif ptype == "mcp":
                mcp_total += 1
            projects_payload.append(item)

        platforms = registry["platforms"]
        platforms_active = sum(1 for p in platforms if not p.get("planned"))
        planned_platforms = sum(1 for p in platforms if p.get("planned"))

        schedules_payload = _summarize_schedules(schedule_monitor.snapshot()) if admin else None
        audit_log = getattr(app.state, "audit_log", None)
        if audit_log is None:
            audit_entries: list[dict[str, Any]] = []
        elif admin:
            audit_entries = audit_log.recent(20)
        else:
            audit_entries = audit_log.recent(20, username=username)

        payload = {
            "user": {"name": username, "admin": admin},
            "controls": {"enabled": can_toggle(username), "platform": platform.system()},
            "layers": registry["layers"],
            "platforms": platforms,
            "projects": projects_payload,
            "schedules": schedules_payload,
            "audit": audit_entries,
            "summary": {
                "web_total": web_total,
                "web_online": web_online,
                "client_total": client_total,
                "mcp_total": mcp_total,
                "platforms_active": platforms_active,
                "planned_platforms": planned_platforms,
            },
        }
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    app.mount("/console/static", StaticFiles(directory=str(_STATIC_DIR)), name="console_static")


register = install_console_routes
