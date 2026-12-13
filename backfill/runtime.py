"""One-slot durable orchestration. Business facts remain in the native bridge."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time

import psutil

from .bridge import BridgeClient, BridgeError, validated_step_reply
from .store import StoreError


_ACTIVE = ("queued", "running", "waiting", "needs_review")
_ROOT = Path(__file__).resolve().parents[1]


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class ProcessInspector:
    """Read-only process observations; never signals or launches a process."""

    def current(self):
        return self.inspect(os.getpid())

    def inspect(self, pid):
        try:
            process = psutil.Process(pid)
            with process.oneshot():
                return {"pid": pid, "created_at_utc": _stamp(datetime.fromtimestamp(process.create_time(), timezone.utc)),
                        "cmdline": process.cmdline(), "cwd": process.cwd(),
                        "executable": process.exe(), "parent_pid": process.ppid()}
        except psutil.NoSuchProcess:
            return None
        except (psutil.Error, OSError):
            raise BridgeError("PROCESS_IDENTITY_UNCERTAIN") from None

    def sync_busy(self, task):
        names = {"sp_local_sync", "sb_local_sync", "sync_promotions", "sync_influencers",
                 "sync_influencer_orders", "portal_backfill"}
        try:
            for process in psutil.process_iter(["exe", "cmdline", "cwd"]):
                info = process.info
                args = info.get("cmdline")
                executable = info.get("exe")
                same_python = executable and Path(executable).resolve() == task.python_executable
                if not args:
                    if same_python:
                        return None
                    continue
                scripts = []
                for index, arg in enumerate(args[1:], start=1):
                    name = arg.rsplit(".", 1)[-1] if args[index - 1] == "-m" else Path(arg.replace("\\", "/")).stem
                    if name in names:
                        scripts.append(arg)
                if not scripts:
                    continue
                cwd = info.get("cwd")
                same_cwd = cwd and Path(cwd).resolve().is_relative_to(task.project_dir)
                same_script = any(Path(arg).is_absolute() and Path(arg).resolve().is_relative_to(task.project_dir)
                                  for arg in scripts)
                if same_python or same_cwd or same_script:
                    return True
            return False
        except (psutil.Error, OSError, ValueError, TypeError):
            return None


class BackfillRuntime:
    def __init__(self, *, store, catalog, bridge, scheduler, process_inspector,
                 clock=lambda: datetime.now(timezone.utc), sleeper=time.sleep,
                 launch_worker=subprocess.Popen):
        self.store, self.catalog, self.bridge = store, catalog, bridge
        self.scheduler, self.process_inspector = scheduler, process_inspector
        self.clock, self.sleeper, self.launch_worker = clock, sleeper, launch_worker
        self.runtime_dir = store.path.parent.resolve()
        if store.path.name != "jobs.sqlite3":
            raise ValueError("INVALID_RUNTIME_DIRECTORY")
        if isinstance(bridge, BridgeClient):
            bridge.on_child_started = self.child_started
            bridge.on_child_finished = self.child_finished

    def _worker_argv(self, run_id):
        return [sys.executable, "-X", "utf8", "-B", "-m", "backfill.worker",
                "--run-id", run_id, "--runtime-dir", str(self.runtime_dir)]

    @staticmethod
    def _same_stamp(first, second):
        try:
            return datetime.fromisoformat(first) == datetime.fromisoformat(second)
        except (ValueError, TypeError):
            return False

    def _identity(self, run, prefix, task):
        pid, created = run[f"{prefix}_pid"], run[f"{prefix}_created_at_utc"]
        if pid is None and created is None:
            return "absent"
        if pid is None or created is None:
            return "unknown"
        try:
            process = self.process_inspector.inspect(pid)
            if process is None:
                return "gone"
            if prefix == "worker":
                argv, cwd = self._worker_argv(run["run_id"]), _ROOT
            else:
                argv = [str(task.python_executable), "-X", "utf8", "-B", str(task.bridge_script),
                        "execute", "--confirm", "Confirm"]
                cwd = task.project_dir
            observed_cwd, executable = process.get("cwd"), process.get("executable")
            owned = (type(process.get("pid")) is int and process["pid"] == pid
                     and self._same_stamp(process.get("created_at_utc"), created)
                     and process.get("cmdline") == argv
                     and type(observed_cwd) is str and Path(observed_cwd).is_absolute()
                     and Path(observed_cwd).resolve() == cwd
                     and type(executable) is str and Path(executable).is_absolute()
                     and Path(executable).resolve() == Path(argv[0]).resolve())
            if prefix == "child":
                owned = owned and process.get("parent_pid") == run["worker_pid"]
            return "owned" if owned else "unknown"
        except (BridgeError, OSError, ValueError, TypeError):
            return "unknown"

    def _event(self, run_id, code, counts=None):
        counts = {} if counts is None else counts
        if len(json.dumps({"code": code, "counts": counts, "created_at_utc": _stamp(self.clock())}).encode("utf-8")) > 4096:
            raise BridgeError("EVENT_LIMIT")
        self.store.append_event(run_id, code=code, counts=counts)

    def heartbeat(self, run_id):
        if self.store.get_run(run_id)["status"] in _ACTIVE:
            self._event(run_id, "WORKER_HEARTBEAT")

    def _review(self, run_id, code):
        self.store.transition_run(run_id, expected_statuses=_ACTIVE, status="needs_review",
                                  updates={"error_codes": [code]})
        self._event(run_id, code)

    def start_once(self, run_id: str) -> dict:
        run = self.store.get_private_run(run_id)
        if run["status"] != "queued" or run["launch_reserved"]:
            return self.store.get_run(run_id)
        if run["cancel_requested"] and not run["recovery_required"]:
            self._finish(run_id, "cancelled")
            return self.store.get_run(run_id)
        if run["recovery_required"]:
            return self.store.get_run(run_id)
        try:
            task = self.catalog(run["task_key"])
            if not self.bridge.check_protocol(task):
                self._review(run_id, "BRIDGE_UNAVAILABLE")
                return self.store.get_run(run_id)
            if not self.store.reserve_launch(run_id):
                return self.store.get_run(run_id)
            options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS} if os.name == "nt" else {}
            process = self.launch_worker(self._worker_argv(run_id), cwd=str(_ROOT), shell=False,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, **options)
            identity = self.process_inspector.inspect(process.pid)
            if not identity:
                raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
            latest = self.store.get_private_run(run_id)
            candidate = {**latest, "worker_pid": process.pid,
                         "worker_created_at_utc": identity["created_at_utc"]}
            if self._identity(candidate, "worker", task) != "owned":
                raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
            if latest["worker_pid"] is not None:
                if (latest["worker_pid"] != process.pid
                        or not self._same_stamp(latest["worker_created_at_utc"], identity["created_at_utc"])):
                    raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
            else:
                self.store.transition_run(run_id, expected_statuses=(latest["status"],), status=latest["status"], updates={
                    "worker_pid": process.pid, "worker_created_at_utc": identity["created_at_utc"],
                })
        except Exception:
            self._review(run_id, "WORKER_LAUNCH_UNCERTAIN")
        return self.store.get_run(run_id)

    def child_started(self, run_id, pid, created_at_utc):
        run = self.store.get_private_run(run_id)
        task = self.catalog(run["task_key"])
        candidate = {**run, "child_pid": pid, "child_created_at_utc": created_at_utc}
        if (run["status"] != "running" or run["cancel_requested"] or run["recovery_required"]
                or self._identity(candidate, "child", task) != "owned"):
            raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
        if not self.store.transition_run(run_id, expected_statuses=("running",), status="running", updates={
            "child_pid": pid, "child_created_at_utc": created_at_utc,
        }):
            raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")

    def child_finished(self, run_id, pid, created_at_utc):
        run = self.store.get_private_run(run_id)
        if run["child_pid"] == pid and self._same_stamp(run["child_created_at_utc"], created_at_utc):
            self.store.transition_run(run_id, expected_statuses=_ACTIVE, status=run["status"], updates={
                "child_pid": None, "child_created_at_utc": None,
            })

    def _idle(self, task):
        try:
            snapshot = self.scheduler.snapshot()
            if snapshot.get("available") is not True or snapshot.get("supported") is not True:
                return False
            found = False
            for group in snapshot["groups"]:
                for item in group["tasks"]:
                    if item["id"] == task.task_id:
                        found = True
                    if item["id"] != task.task_id and task.project_id not in item.get("project_ids", []):
                        continue
                    if (item.get("info_available") is not True or item.get("running") is not False
                            or item.get("state") not in {"Ready", "Disabled"}):
                        return False
            return found and self.process_inspector.sync_busy(task) is False
        except Exception:
            return False

    def _scope(self, run, step):
        run = self.store.get_private_run(run["run_id"])
        scope = deepcopy(run["private_scope"])
        for identity in scope.get("identities", []):
            for binding in run["report_bindings"]:
                if identity == {key: value for key, value in binding.items() if key != "report_id"}:
                    identity["report_id"] = binding["report_id"]
                    break
        if "creation_permissions" in scope:
            consumed = {binding["request_hash"] for binding in run["report_bindings"]}
            scope["creation_permissions"] = [permit for permit in scope["creation_permissions"] if permit not in consumed]
        if "identities" in scope:
            scope["identities"] = [item for item in scope["identities"]
                                   if "date" not in item or item["date"] in step["dates"]]
        return scope

    @staticmethod
    def _narrowed(original, current, *, completed=False):
        retained_ids = set(current.get("record_ids", [])) | {
            record["record_id"] for record in current.get("records", [])
        }
        if any(record["record_id"] in retained_ids and record not in current.get("records", [])
               for record in original.get("records", [])):
            return False
        for identity in current.get("identities", []):
            if identity in original.get("identities", []):
                continue
            # A completed create may bind its first ID, never replace an old ID.
            without_id = {key: value for key, value in identity.items() if key != "report_id"}
            if not (completed and "report_id" in identity
                    and without_id in original.get("identities", [])
                    and identity.get("request_hash") in original.get("creation_permissions", [])):
                return False
        for key in ("records", "record_ids", "creation_permissions"):
            allowed = {json.dumps(item, sort_keys=True, separators=(",", ":")) for item in original.get(key, [])}
            if any(json.dumps(item, sort_keys=True, separators=(",", ":")) not in allowed for item in current.get(key, [])):
                return False
        return True

    def _verify(self, task, step, run_id, scope):
        reply = self.bridge.verify(task, step, run_id=run_id, private_scope=deepcopy(scope))
        reply, state = validated_step_reply(reply, task=task, step=step)
        if not self._narrowed(scope, reply["private_scope"], completed=state == "succeeded"):
            raise BridgeError("SCOPE_CHANGED")
        bindings = [identity for identity in reply["private_scope"].get("identities", [])
                    if "report_id" in identity and identity not in scope.get("identities", [])]
        if bindings:
            try:
                self.store.bind_report_ids(run_id, bindings)
            except StoreError as error:
                if error.code != "INVALID_REPORT_BINDING":
                    raise
                raise BridgeError("SCOPE_CHANGED") from None
        return reply, state

    def _stop_requested(self, run_id):
        run = self.store.get_run(run_id)
        return run["cancel_requested"] or run["recovery_required"] or run["status"] == "needs_review"

    def _finish(self, run_id, status, *, completed=None, counts=None):
        updates = {"current_step": None}
        if completed is not None:
            updates["completed_dates"] = completed
        if counts is not None:
            updates["counts"] = counts
        self.store.transition_run(run_id, expected_statuses=_ACTIVE, status=status, updates=updates)
        self._event(run_id, f"RUN_{status.upper()}")

    def _wait(self, run_id, batch_finished):
        self.store.transition_run(run_id, expected_statuses=("running",), status="waiting")
        while not self._stop_requested(run_id):
            remaining = max(0, 300 - (self.clock() - batch_finished).total_seconds())
            if remaining == 0:
                return self.store.transition_run(run_id, expected_statuses=("waiting",), status="running")
            self.sleeper(min(10, remaining))
            self.heartbeat(run_id)
        return False

    def run_queue(self, run_id: str) -> None:
        run = self.store.get_private_run(run_id)
        if run["status"] != "queued" or not run["launch_reserved"]:
            return
        if self._stop_requested(run_id):
            if not run["recovery_required"]:
                self._finish(run_id, "cancelled")
            return
        stop = Event()

        def heartbeat_loop():
            while not stop.wait(10):
                try:
                    self.heartbeat(run_id)
                except Exception:
                    return

        thread = None
        try:
            task = self.catalog(run["task_key"])
            identity = self.process_inspector.current()
            if (not identity or run["worker_pid"] not in {None, identity["pid"]}
                    or run["worker_pid"] is not None
                    and not self._same_stamp(run["worker_created_at_utc"], identity["created_at_utc"])):
                raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
            candidate = {**run, "worker_pid": identity["pid"],
                         "worker_created_at_utc": identity["created_at_utc"]}
            if self._identity(candidate, "worker", task) != "owned":
                raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
            if not self.store.transition_run(run_id, expected_statuses=("queued",), status="running", updates={
                "worker_pid": identity["pid"], "worker_created_at_utc": identity["created_at_utc"],
            }):
                return
            self.heartbeat(run_id)
            thread = Thread(target=heartbeat_loop, daemon=True)
            thread.start()
            if not self.bridge.check_protocol(task):
                raise BridgeError("BRIDGE_UNAVAILABLE")
            done, batch, batch_finished, counts = set(), set(), None, {}
            for index, saved_step in enumerate(run["steps"]):
                if self._stop_requested(run_id):
                    self._finish(run_id, "cancelled")
                    return
                dates = set(saved_step["dates"])
                if len(batch | dates) > 2:
                    if not self._wait(run_id, batch_finished):
                        self._finish(run_id, "cancelled")
                        return
                    batch = set()
                batch |= dates
                if not self._idle(task):
                    raise BridgeError("SYNC_BUSY_OR_UNKNOWN")
                step = {"operation": saved_step["operation"], "dates": saved_step["dates"],
                        "expected_digest": run["scope_digest"]}
                scope = self._scope(run, step)
                reply, state = self._verify(task, step, run_id, scope)
                if state == "needs_review":
                    raise BridgeError("VERIFICATION_UNCERTAIN")
                if state != "succeeded":
                    scope = reply["private_scope"]
                    if not any(scope.values()):
                        raise BridgeError("SCOPE_CHANGED")
                    if self._stop_requested(run_id):
                        self._finish(run_id, "cancelled")
                        return
                    if not self._idle(task):
                        raise BridgeError("SYNC_BUSY_OR_UNKNOWN")
                    if not self.store.transition_run(run_id, expected_statuses=("running",), status="running", updates={"current_step": index}):
                        return
                    result = self.bridge.execute(task, step, run_id=run_id, private_scope=deepcopy(scope))
                    _, executed_state = validated_step_reply(result, task=task, step=step)
                    if executed_state == "failed":
                        self._finish(run_id, "failed")
                        return
                    if executed_state != "succeeded":
                        raise BridgeError("EXECUTION_UNCERTAIN")
                    reply, state = self._verify(task, step, run_id, scope)
                    if state != "succeeded":
                        raise BridgeError("VERIFICATION_UNCERTAIN")
                done.update((step["operation"], day) for day in step["dates"] or [None])
                completed = sorted(day["date"] for day in run["days"] if all(
                    (item["operation"], day["date"]) in done
                    for item in run["steps"] if day["date"] in item["dates"]
                ))
                for item in reply["steps"]:
                    if item["operation"] == step["operation"]:
                        for key, value in item.get("counts", {}).items():
                            counts[key] = None if value is None or counts.get(key, 0) is None else min(2**63 - 1, counts.get(key, 0) + value)
                latest = self.store.get_run(run_id)
                self.store.transition_run(run_id, expected_statuses=(latest["status"],), status=latest["status"], updates={
                    "completed_dates": completed, "counts": counts,
                })
                self._event(run_id, "STEP_SUCCEEDED", counts)
                batch_finished = self.clock()
            self._finish(run_id, "cancelled" if self._stop_requested(run_id) else "succeeded")
        except BridgeError as error:
            self._review(run_id, error.code)
        except Exception:
            self._review(run_id, "RUNTIME_UNCERTAIN")
        finally:
            stop.set()
            if thread:
                thread.join()

    def reconcile(self) -> None:
        self.store.mark_recovery_required()
        public = self.store.active_run()
        if public is None:
            return
        run_id = public["run_id"]
        self.store.cancel_after_current(run_id)
        run = self.store.get_private_run(run_id)
        try:
            task = self.catalog(run["task_key"])
            worker = self._identity(run, "worker", task)
            child = self._identity(run, "child", task)
            if worker in {"owned", "unknown"} or child in {"owned", "unknown"}:
                self._review(run_id, "RECOVERY_PROCESS_PENDING")
                return
            if worker == "absent" and run["launch_reserved"]:
                self._review(run_id, "PROCESS_IDENTITY_UNCERTAIN")
                return
            if not run["launch_reserved"]:
                self._finish(run_id, "cancelled")
                return
            if not self._idle(task) or not self.bridge.check_protocol(task):
                self._review(run_id, "RECOVERY_CHECK_UNAVAILABLE")
                return
            done = set()
            for item in run["steps"]:
                step = {"operation": item["operation"], "dates": item["dates"], "expected_digest": run["scope_digest"]}
                _, state = self._verify(task, step, run_id, self._scope(run, step))
                if state == "needs_review":
                    raise BridgeError("VERIFICATION_UNCERTAIN")
                if state == "succeeded":
                    done.update((item["operation"], day) for day in item["dates"] or [None])
            expected = {(item["operation"], day) for item in run["steps"] for day in item["dates"] or [None]}
            completed = sorted(day["date"] for day in run["days"] if all(
                (item["operation"], day["date"]) in done for item in run["steps"] if day["date"] in item["dates"]
            ))
            self._finish(run_id, "succeeded" if done == expected else "partial" if done else "cancelled", completed=completed)
        except BridgeError as error:
            self._review(run_id, error.code)
        except Exception:
            self._review(run_id, "RECOVERY_CHECK_UNAVAILABLE")
