"""Operator plans in the existing local backfill ledger, never a business database."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import secrets
import sqlite3
from threading import Lock

import psutil

from .catalog import Problem

ACTIVE = ("queued", "running", "waiting")
BUSY = "已有补拉作业占用通道，请先查看作业记录。"
LOST = "后台执行中断，结果需复核。未自动重放剩余内容。"
# A thread can exit while its parent process lives and the database is locked.
# Remember failed finalizations until the next successful status read.
_EXITED = set()
_LOCK = Lock()


def _encode(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _create(db):
    db.execute("""CREATE TABLE IF NOT EXISTS scheduler_repairs(
        plan_id TEXT PRIMARY KEY, owner TEXT NOT NULL, expires TEXT NOT NULL,
        selection TEXT NOT NULL, items TEXT NOT NULL, disclosure TEXT NOT NULL,
        run_id TEXT UNIQUE, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
        created TEXT, updated TEXT, cancel INTEGER NOT NULL DEFAULT 0, pid INTEGER, started REAL)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS scheduler_one_active ON scheduler_repairs((1))
                  WHERE status IN ('queued','running','waiting')""")


def _run(row, owner=None):
    selection = json.loads(row["selection"])
    items = json.loads(row["items"])
    return dict(run_id=row["run_id"], status=row["status"], key=selection["key"], selection=selection,
                created_at=row["created"], updated_at=row["updated"], note=row["note"],
                can_cancel=bool(owner and owner == row["owner"] and row["status"] in ACTIVE and not row["cancel"]),
                cancel_requested=bool(row["cancel"]), disclosure=json.loads(row["disclosure"]),
                items=[{k: step[k] for k in ("date", "content", "state", "note")} for step in items])


def _check(row, owner):
    if not row or row["owner"] != owner:
        raise Problem("预览或作业不属于本次登录，请重新预览。", 403)


def _plan(db, identity, owner):
    if not _exists(db, "scheduler_repairs"):
        raise Problem("未找到预览，请重新预览。", 404)
    row = db.execute("SELECT * FROM scheduler_repairs WHERE plan_id=?", (identity,)).fetchone()
    _check(row, owner)
    return row


def _active(db):
    if not _exists(db, "scheduler_repairs"):
        return None
    return db.execute("SELECT * FROM scheduler_repairs WHERE status IN (?,?,?)", ACTIVE).fetchone()


def _legacy_active(db):
    return _exists(db, "runs") and db.execute(
        "SELECT 1 FROM runs WHERE status IN ('queued','running','waiting','needs_review')").fetchone()


def _orphan(row):
    """Any uncertainty, including a live native child after a reload, keeps the slot."""
    try:
        try:
            if psutil.Process(row["pid"]).create_time() == row["started"]:
                with _LOCK:
                    if row["pid"] != os.getpid() or row["run_id"] not in _EXITED:
                        return False
        except psutil.NoSuchProcess:
            pass
        for proc in psutil.process_iter(["name"]):
            if (proc.info["name"] or "").lower() not in {"python", "python.exe", "pythonw.exe", "python3"}:
                continue
            try:
                command = proc.cmdline()
                if "--run-id" in command and row["run_id"] in command:
                    return False
            except psutil.NoSuchProcess:
                continue
    except (psutil.Error, OSError, ValueError):
        return False
    return True


def unfinished(items, note):
    for step in items:
        if step["state"] == "running":
            step.update(state="needs_review", note=note)
        elif step["state"] == "ready":
            step.update(state="cancelled", note="尚未启动，已停止。")


class Ledger:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def _db(self, write=False):
        con = None
        try:
            if write:
                self.path.parent.mkdir(exist_ok=True, parents=True)
            target = str(self.path) if write else self.path.resolve().as_uri() + "?mode=ro"
            con = sqlite3.connect(target, isolation_level=None, timeout=5, uri=not write)
            con.row_factory = sqlite3.Row
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
            con.commit()
        except (sqlite3.Error, OSError, json.JSONDecodeError):
            raise Problem("本机补拉记录暂时不可用，未自动重试。", 503) from None
        finally:
            if con is not None:
                con.close()

    def recover(self, now):
        if not self.path.exists():
            return
        with self._db() as db:
            row = _active(db)
        if row and _orphan(row):
            items = json.loads(row["items"])
            unfinished(items, LOST)
            self.progress(row["run_id"], "needs_review", items, LOST, now)
            with _LOCK:
                _EXITED.discard(row["run_id"])

    def interrupted(self, run_id, now):
        with _LOCK:
            _EXITED.add(run_id)
        try:
            self.recover(now)
        except Problem:
            # No business retry. Only the interrupted status is pending.
            pass

    def busy(self):
        if not self.path.exists():
            return False
        with self._db() as db:
            return bool(_legacy_active(db) or _active(db))

    def save(self, owner, selection, items, disclosure, now):
        identity = secrets.token_hex(16)
        deadline = (now + timedelta(minutes=10)).isoformat()
        with self._db(write=True) as db:
            _create(db)
            db.execute("DELETE FROM scheduler_repairs WHERE run_id IS NULL AND expires <= ?", (now.isoformat(),))
            db.execute("""INSERT INTO scheduler_repairs(plan_id,owner,expires,selection,items,disclosure,status)
                          VALUES(?,?,?,?,?,?,'preview')""",
                       (identity, owner, deadline, _encode(selection), _encode(items), _encode(disclosure)))
        return identity, deadline

    def inspect(self, plan_id, owner, now):
        if not self.path.exists():
            raise Problem("未找到预览，请重新预览。", 404)
        with self._db() as db:
            row = _plan(db, plan_id, owner)
            if row["run_id"]:
                return None, _run(row, owner)
            if now >= datetime.fromisoformat(row["expires"]):
                raise Problem("预览已过期，请重新预览。")
            return json.loads(row["selection"]), None

    def confirm(self, plan_id, owner, now):
        """Short, atomic check against BOTH queues. No business calls in this transaction."""
        with self._db(write=True) as db:
            row = _plan(db, plan_id, owner)
            if row["run_id"]:
                return _run(row, owner), False
            if now >= datetime.fromisoformat(row["expires"]):
                raise Problem("预览已过期，请重新预览。")
            if _active(db) or _legacy_active(db):
                raise Problem(BUSY)
            timestamp = now.isoformat()
            db.execute("""UPDATE scheduler_repairs SET run_id=?,status='queued',created=?,updated=?,
                          pid=?,started=?,note='已确认，等待执行。' WHERE plan_id=?""",
                       (secrets.token_hex(16), timestamp, timestamp, os.getpid(), psutil.Process().create_time(),
                        plan_id))
            return _run(_plan(db, plan_id, owner), owner), True

    def cancel(self, run_id, owner, now):
        if not self.path.exists():
            raise Problem("未找到作业。", 404)
        with self._db(write=True) as db:
            if not _exists(db, "scheduler_repairs"):
                raise Problem("未找到作业。", 404)
            row = db.execute("SELECT * FROM scheduler_repairs WHERE run_id=?", (run_id,)).fetchone()
            _check(row, owner)
            record = _run(row)
            if row["status"] in ACTIVE:
                stamp = now.isoformat()
                db.execute("UPDATE scheduler_repairs SET cancel=1,updated=? WHERE run_id=?", (stamp, run_id))
                record.update(cancel_requested=True, updated_at=stamp)
            return record

    def current(self, run_id):
        with self._db() as db:
            row = _active(db)
            if not row or row["run_id"] != run_id:
                raise Problem("作业已结束。")
            return json.loads(row["selection"]), json.loads(row["items"]), bool(row["cancel"])

    def progress(self, run_id, status, items, note, now, *, start=False):
        with self._db(write=True) as db:
            row = _active(db)
            if not row or row["run_id"] != run_id or (start and row["cancel"]):
                return False
            db.execute("""UPDATE scheduler_repairs SET items=?,status=?,updated=?,note=? WHERE run_id=?""",
                       (_encode(items), status, now.isoformat(), note, run_id))
            return True

    def history(self, owner=None):
        if self.path.exists():
            with self._db() as db:
                if _exists(db, "scheduler_repairs"):
                    rows = db.execute("""SELECT * FROM scheduler_repairs WHERE run_id IS NOT NULL
                                         ORDER BY created DESC, rowid DESC LIMIT 30""").fetchall()
                    active = _active(db)
                    return dict(runs=[_run(row, owner) for row in rows], active=active and active["run_id"])
        return dict(runs=[], active=None)
