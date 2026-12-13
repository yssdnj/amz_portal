"""Authenticated, portal-only HTTP boundary for the fixed backfill catalog."""

from calendar import monthrange
from collections.abc import Callable
from copy import copy
from datetime import date, datetime, timezone
import json
import re
from threading import Lock, Thread
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .bridge import BridgeError
from .catalog import task_keys
from .contracts import selected_dates, validate_bridge_reply
from .store import DEFAULT_STORE_PATH, PlanStore, StoreError
from .worker import build_runtime


class _Problem(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def _invalid():
    raise _Problem(422, "INVALID_REQUEST")


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Check(_Closed):
    task_key: str
    start_date: str | None = None
    end_date: str | None = None
    selected_dates: list[str] | None = Field(default=None, min_length=1, max_length=31)


class _Execute(_Closed):
    plan_id: str
    confirmation: str


def _uuid(value):
    try:
        if str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    _invalid()


def _today(task, now):
    if now.utcoffset() is None:
        raise ValueError("Clock must be timezone aware")
    return now.astimezone(ZoneInfo(task.timezone)).date().isoformat()


def _selection(task, check, now):
    fields = check.model_fields_set - {"task_key"}
    if task.kind == "influencer":
        if not fields:
            return ()
        _invalid()
    explicit = fields == {"selected_dates"}
    if explicit:
        dates = check.selected_dates
        if not dates or dates != sorted(set(dates)):
            _invalid()
        start, end = dates[0], dates[-1]
    elif fields == {"start_date", "end_date"} and check.start_date and check.end_date:
        start, end = check.start_date, check.end_date
    else:
        _invalid()
    if task.kind == "promotion":
        if start == end == _today(task, now):
            return (start,)
        _invalid()
    try:
        valid = selected_dates(start, end, country=task.country, now_utc=now)
    except ValueError:
        _invalid()
    if explicit:
        if not set(dates).issubset(valid):
            _invalid()
        return tuple(dates)
    return valid


def _day_state(day):
    state = day["state"]
    if state in {"unknown", "blocked", "not_available"}:
        return state
    # Evidence need not be exhaustive, but every reported layer of a complete day must agree.
    allowed = {"complete"} if state == "complete" else {"complete", "partial", "missing"}
    if day.get("error_codes") or any(item["state"] not in allowed or item.get("error_codes")
                                     for item in day.get("evidence", [])):
        return "unknown"
    return state


def _check_evidence(preview):
    """Never turn a partial answer (including absent work) into a runnable plan."""
    actionable = {"partial", "missing"}
    safe = actionable | {"complete"}
    days, steps = preview["days"], preview["steps"]
    if (preview["error_codes"]
            or any(_day_state(day) not in safe for day in days)
            or any(s.get("state", "queued") != "queued" or s.get("error_codes") for s in steps)
            or {d["date"] for d in days if d["state"] in actionable}
               != {day for s in steps for day in s["dates"]}
            or (steps and not preview["disclosure"])):
        raise _Problem(409, "SCOPE_BLOCKED")


_RECOVERY_ATTEMPT = "RECOVERY_STATUS_CHECK_STARTED"
_RECOVERY_CLAIM = "RECOVERY_CHECK_CLAIMED"
_RECOVERY_LOCK = Lock()


def _quarantined(run):
    return run["status"] == "needs_review" and run["recovery_required"] and run["cancel_requested"]


def _recoverable(run):
    return (_quarantined(run) and _RECOVERY_CLAIM not in run["error_codes"]
            and not any(e["code"] == _RECOVERY_ATTEMPT for e in run["events"]))


class _SavedRunStore:
    """Narrow the global reconciler to the already-quarantined row, even if the slot changes."""

    def __init__(self, store, run_id):
        self._store, self._id = store, run_id

    def mark_recovery_required(self):
        pass  # Startup already marked this run. Never mark a new occupant of the slot.

    def active_run(self):
        run = self._store.get_run(self._id)
        return run if _quarantined(run) else None

    def transition_run(self, run_id, *, expected_statuses, status, updates=None):
        if run_id != self._id:
            raise StoreError("RUN_NOT_FOUND")
        updates = dict(updates or {})
        codes = updates["error_codes"] if "error_codes" in updates else self._store.get_run(run_id)["error_codes"]
        codes = [code for code in codes if code != _RECOVERY_CLAIM]
        # The public event window can rotate while a child is alive. Keep the
        # one-shot claim on uncertain rows, but never label terminal success with it.
        updates["error_codes"] = (codes[:31] + [_RECOVERY_CLAIM]) if status == "needs_review" else codes
        return self._store.transition_run(run_id, expected_statuses=expected_statuses, status=status, updates=updates)

    def __getattr__(self, name):
        if name not in {"get_private_run", "cancel_after_current", "bind_report_ids",
                        "append_event"}:
            raise AttributeError(name)

        def for_saved(run_id, *args, **kwargs):
            if run_id != self._id:
                raise StoreError("RUN_NOT_FOUND")
            return getattr(self._store, name)(run_id, *args, **kwargs)
        return for_saved


class BackfillService:
    def __init__(self, *, runtime_factory=build_runtime, store_factory=PlanStore, store_path=DEFAULT_STORE_PATH,
                 clock=lambda: datetime.now(timezone.utc)):
        self._factory, self._path, self.clock = runtime_factory, store_path, clock
        self._store_factory, self._store = store_factory, None
        self._runtime = None
        self._recovery_id = None
        self._lock = Lock()
        self._started = self._failed = False
        self._months = {}

    def _open_store(self):
        store = self._store_factory(self._path, clock=self.clock)
        # Full runtime.reconcile() can inspect native tasks and verify business data.
        # Quarantine only: never query the bridge, resume, or release the slot here.
        store.mark_recovery_required()
        active = store.active_run()
        if active and active["status"] == "needs_review" and active["recovery_required"]:
            saved = store.cancel_after_current(active["run_id"])
            if _recoverable(saved):
                self._recovery_id = saved["run_id"]
        self._store = store

    def startup(self):
        with self._lock:
            if self._started:
                return
            self._started = True
            try:
                try:
                    self._path.stat()
                except FileNotFoundError:
                    return  # Fresh installation: don't create a DB merely by starting the portal.
                self._open_store()
            except Exception:
                self._failed = True

    @property
    def store(self):
        with self._lock:
            if not self._started or self._failed:
                raise _Problem(503, "BACKFILL_UNAVAILABLE")
            if self._store is None:
                try:
                    self._open_store()
                except Exception:
                    self._failed = True
                    raise _Problem(503, "BACKFILL_UNAVAILABLE") from None
            return self._store

    @property
    def runtime(self):
        directory = self.store.path.parent
        with self._lock:
            if self._runtime is None:
                self._runtime = self._factory(directory)
            return self._runtime

    def _task(self, key):
        if key not in task_keys():
            _invalid()
        return self.runtime.catalog(key)

    def _available(self, task):
        try:
            return task.bridge_files_available and self.runtime.bridge.check_protocol(task) is True
        except Exception:
            return False

    def capabilities(self, *, can_execute):
        active = self.store.active_run()
        now = self.clock()
        tasks = []
        for key in task_keys():
            task = self._task(key)
            tasks.append({"task_key": key, "project_id": task.project_id, "task_id": task.task_id,
                          "kind": task.kind, "product": task.product, "country": task.country,
                          "profile_id": task.profile_id, "timezone": task.timezone,
                          "local_today": _today(task, now), "available": self._available(task)})
        return {"tasks": tasks, "can_execute": can_execute, "active_run": active}

    def _preview(self, task, dates, now):
        if not self._available(task):
            raise _Problem(503, "BRIDGE_UNAVAILABLE")
        try:
            reply = self.runtime.bridge.preview(task, dates, now_utc=now)
        except BridgeError as exc:
            if exc.code == "SCOPE_CHANGED":
                raise _Problem(409, "SCOPE_CHANGED") from None
            raise _Problem(503, "PREVIEW_UNAVAILABLE") from None
        except Exception:
            raise _Problem(503, "PREVIEW_UNAVAILABLE") from None
        try:
            preview = validate_bridge_reply(reply, task=task)
        except ValueError:
            raise _Problem(503, "INVALID_PREVIEW") from None
        if tuple(day["date"] for day in preview["days"]) != dates:
            raise _Problem(409, "SCOPE_CHANGED")
        return preview

    def calendar(self, key, month):
        task = self._task(key)
        if task.kind == "influencer" or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            _invalid()
        try:
            first = date.fromisoformat(month + "-01")
        except ValueError:
            _invalid()
        now = self.clock()
        today = _today(task, now)
        days = [f"{month}-{i:02d}" for i in range(1, monthrange(first.year, first.month)[1] + 1)]
        dates = tuple(d for d in days if (d < today if task.kind == "ads" else d == today))
        by_date, errors = {}, []
        cache_key = (key, month, today)
        if dates:
            with self._lock:
                cached = self._months.get(cache_key)
            if cached and monotonic() < cached[0]:
                return cached[1]
            try:
                preview = self._preview(task, dates, now)
                errors = preview["error_codes"]
                if not errors:
                    by_date = {d["date"]: {**d, "state": _day_state(d)} for d in preview["days"]}
            except _Problem:
                errors = ["PREVIEW_UNAVAILABLE"]
        result = {"task_key": key, "month": month, "timezone": task.timezone, "local_today": today,
                  "days": [by_date.get(d, {"date": d, "state": "unknown" if d in dates else "not_available"})
                           for d in days], "error_codes": errors}
        if dates and not errors:
            with self._lock:
                if len(self._months) >= 32:
                    self._months.pop(next(iter(self._months)))
                self._months[cache_key] = (monotonic() + 15, result)
        return result

    def check(self, owner, body):
        task = self._task(body.task_key)
        now = self.clock()
        preview = self._preview(task, _selection(task, body, now), now)
        _check_evidence(preview)
        return self.store.create_plan(owner, task.key, preview)

    def execute(self, owner, plan_id, confirmation):
        store = self.store
        first_confirmation = False

        def validate_new(preview, now):
            nonlocal first_confirmation
            _check_evidence(preview)
            if preview["task_key"] == "sp-api-promotions":
                today = now.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
                if [day["date"] for day in preview["days"]] != [today]:
                    raise _Problem(409, "SCOPE_CHANGED")
            first_confirmation = True

        run = store.confirm(plan_id, owner=owner, text=confirmation, validate_new=validate_new)
        if first_confirmation and run["status"] == "queued":
            try:
                run = self.runtime.start_once(run["run_id"])
            except Exception:
                try:
                    store.transition_run(run["run_id"], expected_statuses=("queued", "running", "waiting", "needs_review"),
                                         status="needs_review", updates={"error_codes": ["WORKER_LAUNCH_UNCERTAIN"],
                                                                        "recovery_required": True, "cancel_requested": True})
                except Exception:
                    with self._lock:
                        self._failed = True
                raise _Problem(503, "BACKFILL_UNAVAILABLE") from None
        return run

    def get_run(self, run_id):
        store = self.store
        run = store.get_run(run_id)
        with self._lock:
            if run_id != self._recovery_id or not _quarantined(run):
                return run
            self._recovery_id = None
        with _RECOVERY_LOCK:
            run = store.get_run(run_id)
            if not _recoverable(run):
                return run
            if not store.transition_run(run_id, expected_statuses=("needs_review",), status="needs_review",
                                        updates={"error_codes": run["error_codes"][:31] + [_RECOVERY_CLAIM]}):
                return store.get_run(run_id)
            store.append_event(run_id, code=_RECOVERY_ATTEMPT)
        # Verify can wait on native read-only I/O. Never block HTTP polling on it,
        # and never submit another job on timeout, failure, or a second browser tab.
        Thread(target=self._recover, args=(store, run_id), daemon=True).start()
        return run

    def _recover(self, store, run_id):
        try:
            view = _SavedRunStore(store, run_id)
            if view.active_run() is None:
                return
            # Keep the runtime's scheduler/bridge/inspection DI. Only the recovery
            # invocation sees the pinned store, never start_once or an ordinary read.
            runtime = copy(self._factory(self._path.parent))
            runtime.store = view
            runtime.reconcile()
        except Exception:
            # The durable quarantine and attempt marker already prevent execution.
            try:
                store.append_event(run_id, code="RECOVERY_CHECK_UNAVAILABLE")
            except Exception:
                pass

    def cancel(self, run_id):
        return self.store.cancel_after_current(run_id)


_AUTHORITY = r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?"


def _origin(value):
    if re.fullmatch(r"https?://" + _AUTHORITY, value):
        try:
            url = urlsplit(value)
            default = 443 if url.scheme == "https" else 80
            return url.scheme, url.hostname, default if url.port is None else url.port
        except ValueError:
            pass
    raise _Problem(403, "CROSS_ORIGIN")


def _guard_post(request):
    headers = request.headers
    origins, hosts = headers.getlist("origin"), headers.getlist("host")
    if (headers.getlist("x-portal-backfill") != ["1"] or len(origins) != 1 or len(hosts) != 1
            or _origin(origins[0]) != _origin(f"{request.scope['scheme']}://{hosts[0]}")):
        raise _Problem(403, "CROSS_ORIGIN")


def _json_body(model, *, empty=False):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            _invalid()
        return obj

    async def read(request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 8192:
                _invalid()
            raw.extend(chunk)
        if not raw and empty:
            return model()
        if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
            _invalid()
        try:
            return model.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=unique))
        except (ValidationError, ValueError, RecursionError):
            _invalid()
    return read


_STORE_STATUS = {
    "PLAN_EXPIRED": 409, "BACKFILL_BUSY": 409, "SCOPE_CHANGED": 409,
    "PLAN_OWNER_MISMATCH": 403, "PLAN_NOT_FOUND": 404, "RUN_NOT_FOUND": 404,
    "INVALID_CONFIRMATION": 422, "STORE_UNAVAILABLE": 503,
}


def install_backfill_routes(app: FastAPI, *, require_session: Callable, primary_username: str,
                            service: BackfillService) -> None:
    """Mount under the gateway-stripped prefix. The host lifespan calls service.startup()."""
    app.state.backfill_service = service
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @api.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        if exc.status_code in (404, 405):
            code = "NOT_FOUND" if exc.status_code == 404 else "METHOD_NOT_ALLOWED"
            return JSONResponse({"detail": code}, status_code=exc.status_code)
        return JSONResponse({"detail": "BACKFILL_UNAVAILABLE"}, status_code=503)

    @api.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({"detail": "INVALID_REQUEST"}, status_code=422)

    @api.middleware("http")
    async def boundary(request, call_next):
        try:
            try:
                username = require_session(request)
            except HTTPException as exc:
                if exc.status_code == 401:
                    raise _Problem(401, "LOGIN_REQUIRED") from None
                raise _Problem(403, "FORBIDDEN") from None
            if (username != primary_username
                    or request.scope.get("session", {}).get("scope") in ("tiktok_only", "tiktok-only")):
                raise _Problem(403, "FORBIDDEN")
            request.state.username = username
            if request.method == "POST":
                _guard_post(request)
            elif request.method == "GET":
                async for chunk in request.stream():
                    if chunk:
                        _invalid()
            query = request.query_params
            allowed = {"task_key", "month"} if request.url.path.endswith("/calendar") else set()
            if set(query) != allowed or len(query.multi_items()) != len(allowed):
                _invalid()
            response = await call_next(request)
        except _Problem as exc:
            response = JSONResponse({"detail": exc.code}, status_code=exc.status)
        except StoreError as exc:
            code = exc.code if exc.code in _STORE_STATUS else "BACKFILL_UNAVAILABLE"
            response = JSONResponse({"detail": code}, status_code=_STORE_STATUS.get(code, 503))
        except Exception:
            response = JSONResponse({"detail": "BACKFILL_UNAVAILABLE"}, status_code=503)
        response.headers["Cache-Control"] = "no-store"
        return response

    def primary(request: Request):
        if request.state.username != primary_username:
            raise _Problem(403, "FORBIDDEN")
        return primary_username

    @api.get("/capabilities")
    def capabilities(request: Request):
        return app.state.backfill_service.capabilities(can_execute=request.state.username == primary_username)

    @api.get("/calendar")
    def calendar(task_key: str, month: str):
        return app.state.backfill_service.calendar(task_key, month)

    @api.post("/check")
    def check(request: Request, body=Depends(_json_body(_Check))):
        return app.state.backfill_service.check(request.state.username, body)

    @api.post("/execute")
    def execute(owner=Depends(primary), body=Depends(_json_body(_Execute))):
        if body.confirmation != "Confirm":
            _invalid()
        plan_id = _uuid(body.plan_id)
        return app.state.backfill_service.execute(owner, plan_id, body.confirmation)

    @api.get("/runs/{run_id}")
    def get_run(run_id: str):
        rid = _uuid(run_id)
        return app.state.backfill_service.get_run(rid)

    @api.post("/runs/{run_id}/cancel")
    def cancel(run_id: str, owner=Depends(primary), body=Depends(_json_body(_Closed, empty=True))):
        rid = _uuid(run_id)
        return app.state.backfill_service.cancel(rid)

    app.mount("/api/backfill", api)
