"""Bounded Windows observations, independent of the Ads dispatch and control ledger."""

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
import json
import logging
import os
import re
from tempfile import NamedTemporaryFile

from .inventory import RESULTS, latest, registrations, task_id
from .overview import _stamp, now_bj

FILENAME = "scheduler-windows-runs.json"
LIMIT = 7
MAX_BYTES = 1024 * 1024
ERRORS = (OSError, ValueError, TypeError, OverflowError, RecursionError, KeyError)


def _path(root):
    path = root / FILENAME
    if path.is_symlink() or path.absolute() != path.resolve():
        raise ValueError("Unexpected history path")
    return path


def _read(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("History file too large")
    doc = json.loads(raw)
    collected = _stamp(doc.get("collected")) if isinstance(doc, dict) else None
    if not collected or not isinstance(doc.get("items"), dict):
        raise ValueError("Invalid Windows history")
    for key, entries in doc["items"].items():
        if not re.fullmatch("[0-9a-f]{32}", key) or not isinstance(entries, list) or len(entries) > LIMIT:
            raise ValueError("Invalid history index")
        for run in entries:
            if (not isinstance(run, dict) or set(run) != {"at", "result", "code"}
                    or run["result"] not in RESULTS.values()
                    or (run["code"] is not None and not re.fullmatch(r"0x[0-9A-F]{8}|[0-9]{1,5}", run["code"]))):
                raise ValueError("Invalid process result")
            at = _stamp(run["at"])
            if at is None or at > collected or at.isoformat() != run["at"]:
                raise ValueError("Invalid run time")
    return doc


def _merge(entries, current, *, never=False):
    if never:
        return []
    # A stale cache or clock adjustment must not erase a newer start or undo
    # an observed terminal result for the very same start.
    by_time = {run["at"]: run for run in entries}
    if current:
        old = by_time.get(current["at"])
        pending = {"运行中", "待核实"}
        if not old or old["result"] in pending or current["result"] not in pending:
            by_time[current["at"]] = current
    ordered = sorted(by_time.values(), key=lambda run: _stamp(run["at"]), reverse=True)[:LIMIT]
    for i, run in enumerate(ordered):
        if run["result"] == "运行中" and (i or run != current):
            ordered[i] = dict(at=run["at"], result="待核实", code=None)
    return ordered


def attach(data, root):
    """A GET can include a fresher last run, but cannot create or update history."""
    try:
        previous = _read(_path(root))["items"]
    except ERRORS:
        data["history_available"] = False
        return
    data["history_available"] = True
    for item in data["tasks"]:
        current = item["history"][0] if item["history"] else None
        item["history"] = _merge(previous.get(item["id"], []), current, never=item["last_result"] == "未运行")


def record(root, snapshot, now):
    collected = _stamp(snapshot.get("collected_at"))
    if not snapshot.get("available") or not collected or abs(now - collected) > timedelta(minutes=3):
        return
    path = _path(root)
    try:
        saved = _read(path)
    except (FileNotFoundError, ValueError, TypeError, RecursionError):
        saved = None
    if saved and _stamp(saved["collected"]) >= collected:
        return
    previous = saved["items"] if saved else {}
    items = previous.copy() if snapshot.get("partial") else {}
    for pilot, group, task in registrations(snapshot):
        if pilot:
            continue
        key = task_id(group, task)
        current = latest(task, collected)
        items[key] = _merge(previous.get(key, []), current, never=task["last_outcome"] == "never")
    if items == previous:
        return
    payload = json.dumps(dict(collected=collected.isoformat(), items=items), ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("Too many Windows observations")
    target = NamedTemporaryFile(dir=root, prefix="scheduler-runs-", suffix=".tmp", delete=False)
    try:
        with target:
            target.write(payload)
        os.replace(target.name, path)
    except OSError:
        os.unlink(target.name)
        raise


def watch(monitor):
    """Share the existing, cached monitor. No new Windows job, trigger, or business process."""
    @asynccontextmanager
    async def lifespan(app):
        root = app.state.scheduler_actions.store.root
        flag = root / "scheduler.shadow.enabled"
        stop = asyncio.Event()

        def collect():
            snapshot = monitor.snapshot()
            if flag.is_file():
                record(root, snapshot, now_bj())

        async def poll():
            while not stop.is_set():
                if flag.is_file() and monitor.system() == "Windows":
                    try:
                        await asyncio.to_thread(collect)
                    except Exception:
                        # Losing a sample may not interrupt Portal or the independent Ads worker.
                        logging.getLogger(__name__).warning("Windows 观察记录暂不可用，将在下轮重试")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass

        task = asyncio.create_task(poll())
        try:
            yield
        finally:
            stop.set()
            await task

    return lifespan
