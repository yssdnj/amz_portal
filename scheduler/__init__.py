"""Admin desk and operator repairs. Existing scheduled tasks retain their owners."""
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from . import inventory_history
from .desk_routes import install_desk_routes
from .gaps import gap_report
from .inventory import inventory
from .overview import BY_KEY, HISTORY_DAYS, PROJECT, Overview
from .routes import attach_status, install_controls, managed_keys, observation

STATIC = Path(__file__).with_name("static")
NO_STORE = {"Cache-Control": "no-store"}


def _day(view, value):
    if value is None:
        return view.default_plan()
    try:
        planned = date.fromisoformat(value)
        if planned.isoformat() == value and 0 <= (view.now.date() - planned).days < HISTORY_DAYS:
            return planned
    except ValueError:
        pass
    raise HTTPException(400, "请选择最近 90 天内的计划日")


def _task(key):
    if key not in BY_KEY:
        raise HTTPException(404, "未找到任务")
    return BY_KEY[key]


def _result(data):
    return JSONResponse(jsonable_encoder(data), headers=NO_STORE)


def install_scheduler_routes(app, *, controller, monitor, require_admin, session_username, external_prefix):
    @app.get("/scheduler", include_in_schema=False)
    def redirect(request: Request):
        return RedirectResponse(f"{external_prefix(request)}/scheduler/", status_code=308)

    @app.get("/scheduler/", include_in_schema=False)
    def index(request: Request):
        if session_username(request) is None:
            prefix = external_prefix(request)
            target = quote(prefix + "/scheduler/", safe="/")
            return RedirectResponse(f"{prefix}/login?next={target}", status_code=302)
        require_admin(request)
        return FileResponse(STATIC / "index.html", headers=NO_STORE)

    router = APIRouter(dependencies=[Depends(require_admin)], lifespan=inventory_history.watch(monitor))

    @router.get("/scheduler/static/{name}", include_in_schema=False)
    def asset(name: str):
        if name not in {"scheduler.css", "scheduler.js", "workspace.css", "workspace.js"}:
            raise HTTPException(404)
        return FileResponse(STATIC / name, headers=NO_STORE)

    def snapshot(windows):
        return Overview(controller.project_dir(PROJECT), windows, managed_keys(app.state.scheduler_actions))

    @router.get("/api/scheduler/overview")
    def overview(request: Request, planned: str | None = None):
        windows = monitor.snapshot()
        view = snapshot(windows)
        data = attach_status(request, view.summary(_day(view, planned)))
        data["workspace_version"] = 1
        data["inventory"] = inventory(windows, data)
        inventory_history.attach(data["inventory"], app.state.scheduler_actions.store.root)
        return _result(data)

    @router.get("/api/scheduler/gaps")
    def gaps():
        api = app.state.scheduler_actions
        return _result(gap_report(controller.project_dir(PROJECT), api.store, api.clock()))

    @router.get("/api/scheduler/tasks/{key}/cycles")
    def history(key: str, planned: str | None = None):
        task = _task(key)
        view = snapshot(monitor.snapshot())
        end = _day(view, planned)
        count = min(7, HISTORY_DAYS - (view.now.date() - end).days)
        return _result({"cycles": [view.cycle(task, end - timedelta(days=i)) for i in range(count)]})

    @router.get("/api/scheduler/cycles/{cycle_id}")
    def detail(cycle_id: str):
        key, _, value = cycle_id.partition(".")
        task = _task(key)
        view = snapshot(monitor.snapshot())
        planned = _day(view, value)
        record = view.cycle(task, planned)
        seen = observation(app.state.scheduler_actions, task, planned)
        if seen:
            record["observation"] = seen
        return _result(record)

    install_controls(app, router, controller, require_admin, _result)
    install_desk_routes(app, router, controller, monitor, require_admin, snapshot, _result)
    app.include_router(router)
