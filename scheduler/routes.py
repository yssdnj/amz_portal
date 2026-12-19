"""Session-bound, same-origin control APIs. The web process has no writable task adapter."""

import json
import re
import secrets
import sqlite3
from datetime import datetime, time, timedelta
from hmac import compare_digest
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .actions import OPERATIONS, Actions, Conflict, fresh, public
from .calendar import forecast
from .capture import capture
from .native import Windows
from .overview import BJ, BY_KEY, PROJECT
from .store import FRESH_SECONDS, Store, stamp

FAILURES = (sqlite3.Error, OSError, RuntimeError, KeyError, TypeError, ValueError, OverflowError)
IDENTIFIER = re.compile(r"[0-9a-f]{32}")
SESSION_KEY = "scheduler_nonce"


def _origin(url):
    if not re.fullmatch(r"https?://(?:[a-z0-9.\-]+|\[[0-9a-f:]+\])(?::[0-9]+)?", url, re.I):
        raise ValueError()
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def _guard(request):
    headers = request.headers
    nonce = request.session.get(SESSION_KEY)
    try:
        if (
            not nonce
            or len(headers.getlist("host")) != 1
            or len(headers.getlist("origin")) != 1
            or headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or _origin(headers["origin"]) != _origin(request.scope["scheme"] + "://" + headers["host"])
            or len(headers.getlist("x-scheduler-csrf")) != 1
            or not compare_digest(nonce, headers["x-scheduler-csrf"])
        ):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(403, "请刷新页面并核对来源") from None
    return nonce


async def read_object(request):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError()
        return result

    try:
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise ValueError()
        payload = bytearray()
        async for part in request.stream():
            if len(payload) + len(part) > 4096:
                raise ValueError()
            payload.extend(part)
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(obj, dict):
            raise ValueError()
        return obj
    except (TypeError, ValueError, RecursionError):
        raise HTTPException(422, "请核对操作内容") from None


async def _body(request, preview):
    obj = await read_object(request)
    try:
        if preview:
            if (
                set(obj) != {"key", "action", "reason"}
                or not all(type(v) is str for v in obj.values())
                or obj["key"] not in BY_KEY
                or obj["action"] not in OPERATIONS
                or len(obj["reason"]) > 120
            ):
                raise ValueError()
            return obj["key"], obj["action"], obj["reason"]
        if (
            set(obj) != {"id", "token", "version"}
            or not IDENTIFIER.fullmatch(obj["id"])
            or not re.fullmatch("[a-f0-9]{64}", obj["token"])
            or type(obj["version"]) is not int
            or obj["version"] < 1
        ):
            raise ValueError()
        return obj["id"], obj["token"], obj["version"]
    except (TypeError, ValueError, RecursionError):
        raise HTTPException(422, "请核对操作内容") from None


def managed_keys(api):
    try:
        with api.store.db() as tx:
            worker = tx.execute("SELECT * FROM worker WHERE id=1").fetchone()
            if fresh(worker, api.clock()) and worker["mode"] == "managed":
                tasks = json.loads(worker["payload"])
                return {
                    r["key"]
                    for r in tx.execute("SELECT * FROM bindings WHERE owner='portal' AND frozen=''")
                    if tasks[r["key"]]["owner"] == "portal" and tasks[r["key"]]["version"] == r["version"]
                }
    except FAILURES:
        pass
    return set()


def _read_state(api, planned):
    start = datetime.combine(planned, time(), BJ)
    with api.store.db() as tx:
        worker = tx.execute("SELECT * FROM worker WHERE id=1").fetchone()
        if not worker:
            raise RuntimeError("Offline")
        tasks = json.loads(worker["payload"])
        history = [
            public(tx, row)
            for row in tx.execute(
                """SELECT * FROM actions
                   WHERE status IN ('queued','executing','succeeded','rejected','uncertain')
                   AND created_at >= ? AND created_at < ? ORDER BY updated DESC LIMIT 30""",
                (stamp(start), stamp(start + timedelta(days=1))),
            )
        ]
        return worker, tasks, history


def attach_status(request, data):
    api = request.app.state.scheduler_actions
    now = api.clock()
    nonce = request.session.setdefault(SESSION_KEY, secrets.token_hex(24))
    try:
        worker, tasks, history = _read_state(api, data["planned"])
        stale = not fresh(worker, now)
        mode, heartbeat = worker["mode"], worker["heartbeat"]
        note = (
            "Windows 负责定时和重试。中台只做对照，不更改任务。"
            if mode == "shadow"
            else "按单项授权管理，操作前将重新核实 Windows 状态。"
        )
        if stale:
            note = "采集心跳过期，停止操作，请核查本机观察进程。"
    except FAILURES:
        tasks, history, mode, heartbeat, stale = {}, [], "offline", None, True
        note = "未取得本机观察记录，保留 Windows 只读视图。"
    data["control"] = dict(
        mode=mode, heartbeat=heartbeat, stale=stale, note=note, csrf=nonce, history=history
    )
    for group in data["groups"]:
        for entry in group["tasks"]:
            key = entry["key"]
            control = tasks.get(key)
            if not control:
                control = dict(
                    owner="unknown",
                    version=0,
                    matched_days=0,
                    required_days=7,
                    forecast=forecast(BY_KEY[key], now),
                    comparison="等待采集",
                    blockers=[note],
                    actions=[],
                    last_decision="仅展示计划时间",
                )
            if stale or data["stale"] or entry["registration"] != "正常":
                control["actions"] = []
            entry["control"] = control
    return data


def observation(api, task, planned):
    """Display archived observations separately. They never authorize any action."""
    key = (task.key, planned.isoformat())
    try:
        with api.store.db() as tx:
            period = tx.execute("SELECT * FROM periods WHERE key=? AND planned=?", key).fetchone()
            attempts = (
                tx.execute(
                    """SELECT max(json_array_length(payload,'$.attempts'))
                FROM evidence WHERE key=? AND planned=?""",
                    key,
                ).fetchone()[0]
                or 0
            )
            if not period and not attempts:
                return None
            details = []
            for row in tx.execute(
                """SELECT seen,payload FROM changes WHERE key=? AND planned=?
                                     ORDER BY seq DESC LIMIT 10""",
                key,
            ):
                sample = json.loads(row["payload"])
                code = sample["code"]
                details.append(
                    dict(
                        at=row["seen"],
                        code=f"0x{code:08X}" if type(code) is int else "—",
                        comparison=sample["comparison"],
                        decision=sample["decision"],
                    )
                )
        due = task.due(planned).timestamp()
        if not period:
            verdict = "只有历史归档，未做连续对照"
        elif task.country == "UK" and not period["triggered"]:
            verdict = "未观察到英国站启动，请核对当日 Windows 任务状态"
        elif period["first"] > due + FRESH_SECONDS:
            verdict = "本轮中途开始观察，不计入完整对照日"
        elif not period["good"]:
            verdict = "本轮存在异常或采集间断，不计入完整对照日"
        elif not period["triggered"] or not period["verified"]:
            verdict = "尚未取得可核实的完整执行记录"
        elif api.clock().timestamp() < due + 86400:
            verdict = "已取得执行记录，仍在观察本轮"
        elif period["last"] < due + 86400 - FRESH_SECONDS:
            verdict = "末段采集缺失，不计入完整对照日"
        else:
            verdict = "本轮对照完整"
        return dict(verdict=verdict, changes=details, archived_attempts=attempts)
    except FAILURES:
        return None


def install_controls(app, router, controller, require_admin, response):
    store = Store()

    def snapshot():
        root = controller.project_dir(PROJECT)
        return capture(Windows(root, store.root), root, store.root)

    app.state.scheduler_actions = Actions(store, snapshot)

    async def submit(request, *, preview):
        actor = require_admin(request)
        session = _guard(request)
        parts = await _body(request, preview)
        api = request.app.state.scheduler_actions
        try:
            fn = api.preview if preview else api.confirm
            return response(await run_in_threadpool(fn, actor, session, *parts))
        except Conflict:
            raise HTTPException(409, "现场或会话已变化，请重新预览") from None
        except FAILURES:
            raise HTTPException(503, "调度信息暂不可用，未确认执行结果") from None

    @router.post("/api/scheduler/actions/preview")
    async def preview(request: Request):
        return await submit(request, preview=True)

    @router.post("/api/scheduler/actions/confirm")
    async def confirm(request: Request):
        return await submit(request, preview=False)

    @router.get("/api/scheduler/actions/{op_id}")
    def result(request: Request, op_id: str):
        try:
            actor = require_admin(request)
            api = request.app.state.scheduler_actions
            item = api.result(actor, op_id) if IDENTIFIER.fullmatch(op_id) else None
            if not item:
                raise HTTPException(404, "未找到操作")
            return response(item)
        except FAILURES:
            raise HTTPException(503, "暂时无法查询操作") from None
