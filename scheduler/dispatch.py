"""Single-owner handover and first start. This module is not invoked in shadow mode."""

import os
import secrets
import sys
import time
from datetime import datetime, timedelta

from .actions import (
    assessment,
    expired_without_start,
    identity,
    pending,
    scope_issues,
    set_status,
)
from .calendar import DAY, ORDER, first_window, recent, retrying
from .evidence import PROFILES
from .overview import BY_KEY
from .store import encode, stamp


def _write(path, text, *, new=False):
    # Windows Python 3.13+ honors 0700 for new directories with a restricted DACL.
    if os.name == "nt" and sys.version_info < (3, 13):
        raise RuntimeError("Restricted state directory not supported")
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.parent.resolve() != path.parent.absolute() or path.is_symlink():
        raise RuntimeError("Invalid scheduler state path")
    if new:
        with path.open("x", encoding="ascii") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        return
    temp = path.with_suffix("." + secrets.token_hex(16) + ".tmp")
    with temp.open("x", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    try:
        for delay in (0.01, 0.03, 0.08, 0):
            try:
                os.replace(temp, path)
                return
            except PermissionError as exc:
                if not delay or getattr(exc, "winerror", None) not in (5, 32):
                    raise
                time.sleep(delay)
    finally:
        temp.unlink(missing_ok=True)


def _locations(store, key):
    if key not in ORDER:
        raise ValueError("Invalid task")
    directory = store.root / "scheduler-state"
    return directory / (key + ".managed"), directory / (key + ".json")


def _publish(store, binding, frame, reservation=None, *, until=None):
    key = binding.key
    marker, path = _locations(store, key)
    if marker.read_text(encoding="ascii") != str(binding.version):
        raise ValueError("Ownership changed")
    task = BY_KEY[key]
    slot = recent(task, frame.now)
    permit = None
    if (
        reservation
        and reservation["version"] == binding.version
        and reservation["planned"] == slot.planned.isoformat()
        and frame.now < slot.expires
    ):
        permit = dict(
            id=reservation["id"],
            key=key,
            version=binding.version,
            planned=reservation["planned"],
            anchor=slot.anchor.isoformat(),
            country=task.country,
            profile=PROFILES.get(task.country, ""),
            issued_at=reservation["issued"],
            expires_at=stamp(min(slot.expires, until)),
        )
    _write(
        path,
        encode(
            dict(
                key=key,
                version=binding.version,
                owner="portal",
                phase="active",
                enabled=True,
                calendar=False,
                fingerprint=binding.fingerprint,
                hour=task.hour,
                heartbeat=stamp(frame.now),
                next_run=stamp(slot.due + DAY),
                permit=permit,
            )
        ),
    )


def _verify_change(before, after, key, action):
    previous, updated = before.rows[key], after.rows[key]
    if any(identity(row) != identity(after.rows[k]) for k, row in before.rows.items() if k != key):
        raise RuntimeError("Unexpected change to another task")
    if (
        not updated.valid
        or updated.fingerprint != previous.fingerprint
        or updated.last != previous.last
        or updated.enabled != (action != "pause")
        or updated.calendar != (action != "takeover")
        or updated.state != ("Disabled" if action == "pause" else "Ready")
    ):
        raise RuntimeError("Unexpected state")
    if action in ("resume", "rollback"):
        expected = recent(BY_KEY[key], after.now).due + DAY
        if updated.next is None or abs(updated.next - expected) > timedelta(seconds=5):
            raise RuntimeError("Unexpected catch-up")
    elif updated.next is not None:
        raise RuntimeError("Unexpected pending trigger")


class Dispatcher:
    def __init__(self, store, adapter, capture, policy):
        if policy.mode != "managed":
            raise ValueError("Managed process required")
        self.store, self.adapter = store, adapter
        self.capture, self.policy = capture, policy

    def apply_next(self):
        with self.store.db() as tx:
            item = pending(tx)
            if not item or item["status"] != "queued":
                return
        frame = self.capture()
        key, action, token = item["key"], item["action"], item["id"]
        now, task = frame.now, BY_KEY[key]
        with self.store.db(write=True) as tx:
            current = pending(tx)
            if not current or current["id"] != token or current["status"] != "queued":
                return
            issues, signature = assessment(self.store, tx, frame, self.policy, key, action)
            binding = self.store.binding(tx, key)
            missed = action == "rollback" and expired_without_start(self.store, tx, frame, task)
            if (
                issues
                or signature != item["signature"]
                or item["version"] != binding.version
                or not item["created_at"] <= stamp(now) < item["expires"]
            ):
                set_status(self.store, tx, item, now, "rejected", "下发前复核未通过，未执行")
                return
            set_status(
                self.store,
                tx,
                item,
                now,
                "executing",
                "已记录操作意图",
                before=identity(frame.rows[key]),
                version=binding.version,
            )
        # Commit the intent before touching Windows. Never retry an ambiguous call.
        version = binding.version + 1
        try:
            marker, path = _locations(self.store, key)
            if action == "takeover":
                if path.exists():
                    raise RuntimeError("Unexpected existing ownership")
                _write(marker, str(version), new=True)
            elif action == "rollback":
                if marker.read_text(encoding="ascii") != str(binding.version):
                    raise RuntimeError("Unexpected marker")
                _write(marker, str(version))  # fence old permits before reinstalling a native trigger
            self.adapter.apply(key, action, frame.rows[key], token)
            check = self.capture()
            _verify_change(frame, check, key, action)
            if action == "rollback":
                path.unlink()
                marker.unlink()
            first_plan = (recent(task, now).planned + DAY).isoformat() if action == "takeover" else ""
            with self.store.db(write=True) as tx:
                modified = tx.execute(
                    """UPDATE bindings SET owner=?,version=?,first_plan=?,paused_by=?,change_id=?
                                     WHERE key=? AND version=? AND frozen=''""",
                    (
                        "portal" if action == "takeover" else "windows",
                        version,
                        first_plan,
                        token if action == "pause" else "",
                        token,
                        key,
                        binding.version,
                    ),
                )
                if modified.rowcount != 1:
                    raise RuntimeError("Ownership changed")
                if action == "takeover":
                    # Scope continuing dispatch authority to this approved version.
                    # A later operator policy for another key cannot renew or revoke it.
                    tx.execute(
                        "INSERT OR REPLACE INTO leases VALUES(?,?,?,?)",
                        (key, version, binding.fingerprint, stamp(datetime.fromisoformat(self.policy.until))),
                    )
                    _publish(self.store, self.store.binding(tx, key), check)
                elif action == "rollback":
                    tx.execute("DELETE FROM leases WHERE key=?", (key,))
                set_status(
                    self.store,
                    tx,
                    item,
                    check.now,
                    "succeeded",
                    "已执行并回读确认",
                    after=identity(check.rows[key]),
                    version=version,
                    backup=token,
                    missed_day=(now.date() - DAY).isoformat() if missed else None,
                )
        except Exception:
            with self.store.db(write=True) as tx:
                self.store.freeze(tx, key, "操作结果未知，等待人工核实")
                set_status(self.store, tx, item, now, "uncertain", "操作或回读未获确认，已冻结该项")

    def _freeze(self, key, message, now, op_id=None):
        # Revoke the on-disk lease before recording the error. The native guard
        # rejects a version mismatch even if replacing the JSON is interrupted.
        with self.store.db() as tx:
            binding = self.store.binding(tx, key)
        if binding.owner == "portal":
            self.revoke(key, binding.version + 1)
        with self.store.db(write=True) as tx:
            self.store.freeze(tx, key, message)
            if op_id:
                tx.execute("UPDATE dispatches SET status='uncertain' WHERE id=?", (op_id,))
                self.store.event(tx, op_id, now, "uncertain", {"message": message})
        return message

    def revoke(self, key, version):
        marker, path = _locations(self.store, key)
        try:
            _write(marker, str(version))
            _write(path, encode(dict(key=key, version=version, phase="frozen", permit=None)))
        except (OSError, RuntimeError):
            # If the volume is damaged the last lease must expire, never be renewed.
            try:
                if not path.is_symlink() and path.parent.resolve() == path.parent.absolute():
                    path.unlink(missing_ok=True)
            except OSError:
                pass

    def service(self, key, frame):
        """Check owner on every tick, including when not due. Never reproduce Windows retries."""
        task, now, row = BY_KEY[key], frame.now, frame.rows[key]
        batch = recent(task, now)
        plan = batch.planned.isoformat()
        with self.store.db() as tx:
            b = self.store.binding(tx, key)
            if b.owner != "portal" or b.frozen:
                return b.frozen or "由 Windows 定时"
            reservation = tx.execute(
                "SELECT * FROM dispatches WHERE key=? AND planned=?", (key, plan)
            ).fetchone()
            unresolved = tx.execute(
                """SELECT * FROM dispatches WHERE key=? AND
                                    (status='reserved' OR (planned<>? AND status='issued')) LIMIT 1""",
                (key, plan),
            ).fetchone()
            issues = scope_issues(self.store, tx, frame, task)
            working = pending(tx)
            expiry = self.store.lease(tx, b)
        if unresolved:
            return self._freeze(key, "存在未确认的首次启动，已冻结", now, unresolved["id"])
        if (
            key not in ORDER
            or not row.valid
            or not row.enabled
            or row.calendar
            or not b.fingerprint
            or row.fingerprint != b.fingerprint
            or not b.first_plan
        ):
            return self._freeze(key, "归属或 Windows 日历异常，已冻结", now)
        if reservation and reservation["status"] == "issued":
            issued = datetime.fromisoformat(reservation["issued"])
            if row.last and row.last >= issued.replace(microsecond=0):
                with self.store.db(write=True) as tx:
                    tx.execute("UPDATE dispatches SET status='observed' WHERE id=?", (reservation["id"],))
                    self.store.event(tx, reservation["id"], now, "observed", {"start": stamp(row.last)})
            elif now - issued > timedelta(minutes=3):
                return self._freeze(key, "派发后未确认启动，禁止重发", now, reservation["id"])
        if self.policy.target == key:
            limit = stamp(datetime.fromisoformat(self.policy.until))
            if self.policy.pins.get(key) != b.fingerprint:
                limit = stamp(now)
            if limit < expiry:
                expiry = limit
                with self.store.db(write=True) as tx:
                    tx.execute(
                        "UPDATE leases SET expires=? WHERE key=? AND version=?", (limit, key, b.version)
                    )
        if expiry <= stamp(now):
            # Expiry blocks starts, but unlike an ambiguous native action it
            # must not prevent an independently authorized calendar rollback.
            self.revoke(key, b.version)
            return "本项定时授权已到期，已停止派发"
        until = datetime.fromisoformat(expiry)
        try:
            _publish(self.store, b, frame, reservation, until=until)
        except (OSError, ValueError, RuntimeError):
            return self._freeze(key, "无法确认本机归属记录，已冻结", now)
        if plan < b.first_plan:
            return "等待首个交接日"
        if reservation:
            return "本轮已登记，不重复启动"
        if working or issues:
            return "现场待核实，停止派发"
        window = first_window(task, batch.planned, now)
        if window != "可首发":
            return window
        if (
            row.state != "Ready"
            or row.next is not None
            or retrying(task, row, now)
            or (row.last and row.last >= batch.due)
        ):
            return "已触发、在途或存在重试，不重复启动"
        if (not task.morning and frame.busy(task.product)) or (
            task.morning and task.product.lower() + "-morning" in frame.processes
        ):
            return "同项业务仍在运行"
        record = frame.cycle(task, batch.planned)
        if (
            record["execution"] != "未触发"
            or record["attempts"]
            or record["issues"]
            or record["days"]
            or record["delivery"] not in ("未生成", "—")
        ):
            return "已有本轮证据，停止派发"
        token = secrets.token_hex(16)
        with self.store.db(write=True) as tx:
            if (
                pending(tx)
                or self.store.binding(tx, key) != b
                or not self.store.reserve(tx, key, batch.planned, b.version, now, token)
            ):
                return "本轮已登记或归属变化"
            self.store.event(tx, token, now, "reserved", dict(key=key, planned=plan, version=b.version))
        try:
            permit = dict(id=token, issued=stamp(now), planned=plan, version=b.version)
            _publish(self.store, b, frame, permit, until=until)
            self.adapter.apply(key, "dispatch", row, token)
            with self.store.db(write=True) as tx:
                tx.execute("UPDATE dispatches SET status='issued' WHERE id=?", (token,))
                self.store.event(tx, token, now, "issued", dict(key=key))
        except Exception:
            return self._freeze(key, "派发结果未知，禁止重发", now, token)
        return "已向 Windows 请求本轮首次启动"
