"""Admin desk and same-origin, session-bound manual repairs."""
from datetime import date

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from scheduled_tasks import ScheduledTaskMonitor

from . import inventory_history
from .desk import desk
from .desk_sources import log, source
from .inventory import inventory
from .overview import _stamp
from .product_evidence import ProductEvidence
from .repairs.catalog import CATALOG, Problem, describe, registered
from .repairs.runner import NativeRunner
from .repairs.service import Repairs
from .repairs.store import Ledger
from .routes import SESSION_KEY, _guard, read_object
from .weekly_catalog import ReportCatalog

NO_STORE = {"Cache-Control": "no-store"}
OUTCOMES = {"queued": "排队中", "running": "执行中", "waiting": "等待中", "succeeded": "已核验",
            "failed": "失败", "cancelled": "已取消", "partial": "部分成功", "needs_review": "待复核"}


def repair_hint(task):
    key = task["key"]
    if task["repair"]:
        return ""
    if key in ("ads-sp-morning", "ads-sb-morning"):
        return "晨检覆盖美国和英国。请从对应日报分站补拉，补拉不会重发晨检消息。"
    if task["source"] == "Codex":
        return "仅展示已登记的自动化信息。没有独立的数据补拉接口，调度中心不会恢复或重跑会话。"
    if key == "product-refresh":
        return "商品目录的保存接口需要原始数据。已有的检查配置和保存记录无法重建历史数据。"
    if task["kind"] == "on_demand":
        return "按需服务不生成定时数据，无需补拉。"
    if task["enabled"] is False:
        return "计划已暂停，不能发起补拉。"
    return "任务身份、运行环境或计划未能完整核实，仅供查看。"


def manual_logs(table, ledger, now):
    """Manual events supplement the timeline. Never replace a scheduled outcome or infer a retry."""
    tasks = {t["key"]: t for t in table["tasks"] if t["key"] in CATALOG}
    try:
        for record in ledger.history()["runs"]:
            task = tasks.get(record["key"])
            stamp = _stamp(record["updated_at"])
            if not task or not stamp or stamp > now or record["status"] not in OUTCOMES:
                continue
            selected = record["selection"]
            spec = CATALOG[record["key"]]
            dates = [date.fromisoformat(v).isoformat() for v in selected["dates"]]
            period = "、".join(dates[:3])
            if len(dates) > 3:
                period += f" 等 {len(dates)} 个日期"
            names = "、".join(spec.labels[k] for k in selected["contents"])
            states = [step["state"] for step in record["items"]]
            note = (f"{spec.country} {period} {names}，完成 {states.count('succeeded')} 项，"
                    f"跳过 {states.count('skipped') + states.count('skip')} 项。详见补拉记录。")
            task["logs"].append(log(stamp, "手动补拉", OUTCOMES[record["status"]], note))
    except (Problem, KeyError, ValueError, TypeError, AttributeError):
        table["sources"].append(source("手动补拉", False, "补拉历史暂不可用，定时记录仍可查看。"))
    for task in tasks.values():
        task["logs"].sort(key=lambda entry: entry["at"] or "", reverse=True)


def install_desk_routes(app, router, controller, monitor, require_admin, snapshot, response):
    reports = ReportCatalog()
    products = ProductEvidence()

    def service():
        supplied = getattr(app.state, "scheduler_repairs", None)
        if supplied is not None:
            return supplied
        runner = NativeRunner(controller.project_dir, ScheduledTaskMonitor(monitor.projects, ttl=0).snapshot)

        def invoke(verb, selection, **kwargs):
            try:
                return runner.invoke(verb, selection, **kwargs)
            finally:
                if verb == "execute" and selection["key"].startswith("weekly-"):
                    reports.invalidate()

        return Repairs(Ledger(app.state.backfill_service._path), invoke, runner.guard)

    @router.get("/api/scheduler/workspace")
    def workspace():
        windows = monitor.snapshot()
        view = snapshot(windows)
        data = view.summary(view.default_plan())
        data["inventory"] = inventory(windows, data)
        inventory_history.attach(data["inventory"], app.state.scheduler_actions.store.root)
        roots = {project: controller.project_dir(project) for project in monitor.projects}
        table = desk(windows, data, roots, view.now, codex_home=getattr(app.state, "scheduler_codex_home", None))
        if "ads" in roots:
            reports.attach(table, roots["ads"], view.now)
        if "products" in roots:
            products.attach(table, roots["products"], view.now)
        for task in table["tasks"]:
            task["repair"] = (describe(task["key"], view.now)
                              if task["enabled"] and registered(task["key"], windows) else None)
            task["repair_note"] = repair_hint(task)
        manual_logs(table, service().ledger, view.now)
        table.update(collected_at=windows.get("collected_at"), as_of=view.now.isoformat())
        return response(table)

    def call(fn, *args):
        try:
            return response(fn(*args))
        except Problem as exc:
            raise HTTPException(exc.status, str(exc), headers=NO_STORE) from None
        except Exception:
            raise HTTPException(503, "无法核实补拉状态，请先查看作业记录。", headers=NO_STORE) from None

    @router.get("/api/scheduler/repairs")
    def history(request: Request):
        return call(service().history, require_admin(request), request.session.get(SESSION_KEY))

    async def submit(request, verb):
        actor, session = require_admin(request), _guard(request)
        body = await read_object(request)
        api = service()
        if verb == "preview":
            fn, args = api.preview, (body,)
        elif verb == "confirm" and set(body) == {"plan_id", "confirmation"}:
            fn, args = api.confirm, (body["plan_id"], body["confirmation"])
        elif verb == "cancel" and set(body) == {"run_id"}:
            fn, args = api.cancel, (body["run_id"],)
        else:
            raise HTTPException(422, "请核对补拉参数。", headers=NO_STORE)
        return await run_in_threadpool(call, fn, actor, session, *args)

    @router.post("/api/scheduler/repairs/preview")
    async def preview(request: Request):
        return await submit(request, "preview")

    @router.post("/api/scheduler/repairs/confirm")
    async def confirm(request: Request):
        return await submit(request, "confirm")

    @router.post("/api/scheduler/repairs/cancel")
    async def cancel(request: Request):
        return await submit(request, "cancel")
