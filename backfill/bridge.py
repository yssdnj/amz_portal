"""Bounded protocol-v1 transport to a fixed, project-owned Python bridge."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
from threading import Thread
import time
from uuid import UUID
from zoneinfo import ZoneInfo

import psutil

from .contracts import TaskSpec, selected_dates, validate_bridge_reply


MAX_BYTES = 4 * 1024 * 1024


class BridgeError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _decode(raw: bytes):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise BridgeError("BRIDGE_INVALID_REPLY") from None


def validated_step_reply(payload: object, *, task: TaskSpec, step: dict) -> tuple[dict, str]:
    """Interpret only explicit results for the requested stage, not day totals."""
    try:
        reply = validate_bridge_reply(payload, task=task)
        dates = step["dates"]
        if [day["date"] for day in reply["days"]] != dates:
            raise ValueError()
        matching = [item for item in reply["steps"] if item["operation"] == step["operation"]]
        if not matching or sorted(day for item in matching for day in item["dates"]) != dates:
            raise ValueError()
        if not dates and len(matching) != 1:
            raise ValueError()
        states = [item.get("state") for item in matching]
        if any(state not in {"succeeded", "failed", "needs_review"} for state in states):
            raise ValueError()
        state = "needs_review" if "needs_review" in states else "failed" if "failed" in states else "succeeded"
        if reply["error_codes"] or any(item.get("error_codes") for item in matching):
            state = "needs_review"
        return reply, state
    except (ValueError, TypeError, KeyError):
        raise BridgeError("BRIDGE_INVALID_REPLY") from None


class BridgeClient:
    def __init__(self, *, popen=subprocess.Popen, clock=time.monotonic, system=platform.system):
        self.popen, self.clock, self.system = popen, clock, system
        self.on_child_started = None
        self.on_child_finished = None
        self._protocol_cache = {}

    def _paths(self, task):
        try:
            project = task.project_dir.resolve()
            if (self.system() != "Windows" or not task.bridge_files_available
                    or task.python_executable.resolve() != project / ".venv" / "Scripts" / "python.exe"
                    or task.bridge_script.resolve() != project / "scripts" / "portal_backfill.py"):
                raise ValueError()
            return project
        except (ValueError, OSError, AttributeError, RuntimeError):
            raise BridgeError("BRIDGE_UNAVAILABLE") from None

    def check_protocol(self, task: TaskSpec) -> bool:
        try:
            self._paths(task)
            stat = task.bridge_script.stat()
            key = (str(task.python_executable), str(task.bridge_script), task.key, stat.st_mtime_ns, stat.st_size)
            cached = self._protocol_cache.get(key)
            if cached and self.clock() < cached[0]:
                return cached[1]
            reply = self._call(task, "--self-check", None)
            valid = (type(reply) is dict and set(reply) == {"protocol", "task_keys"}
                     and type(reply["protocol"]) is int and reply["protocol"] == 1
                     and type(reply["task_keys"]) is list and 1 <= len(reply["task_keys"]) <= 6
                     and all(type(key) is str and 0 < len(key) <= 128 for key in reply["task_keys"])
                     and len(set(reply["task_keys"])) == len(reply["task_keys"])
                     and task.key in reply["task_keys"])
        except (BridgeError, OSError):
            valid = False
            if "key" not in locals():
                return False
        self._protocol_cache = {key: (self.clock() + 30, valid)}
        return valid

    @staticmethod
    def _scope_request(task, step, run_id, private_scope):
        try:
            if (type(step) is not dict or set(step) != {"operation", "dates", "expected_digest"}
                    or type(run_id) is not str or str(UUID(run_id)) != run_id):
                raise ValueError()
            request = {"protocol": 1, "task_key": task.key, "operation": step["operation"],
                       "dates": step["dates"], "expected_digest": step["expected_digest"],
                       "run_id": run_id, "private_scope": private_scope}
            validate_bridge_reply({
                "protocol": 1, "task_key": task.key, "checked_at_utc": "2000-01-01T00:00:00Z",
                "days": [{"date": day, "state": "unknown"} for day in step["dates"]],
                "steps": [{"operation": step["operation"], "dates": step["dates"]}],
                "disclosure": [], "scope_digest": step["expected_digest"],
                "private_scope": private_scope, "error_codes": [],
            }, task=task)
            return request
        except (ValueError, TypeError, KeyError, AttributeError):
            raise BridgeError("BRIDGE_INVALID_REQUEST") from None

    def preview(self, task: TaskSpec, dates: tuple[str, ...], *, now_utc: datetime) -> dict:
        try:
            if (type(dates) is not tuple or len(dates) > 31 or list(dates) != sorted(set(dates))
                    or not isinstance(now_utc, datetime) or now_utc.utcoffset() is None):
                raise ValueError()
            if task.kind == "ads":
                if not dates:
                    raise ValueError()
                selected_dates(dates[0], dates[-1], country=task.country, now_utc=now_utc)
                for day in dates:
                    datetime.strptime(day, "%Y-%m-%d")
            elif task.kind == "promotion":
                if dates != (now_utc.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat(),):
                    raise ValueError()
            elif dates:
                raise ValueError()
        except (ValueError, TypeError):
            raise BridgeError("BRIDGE_INVALID_REQUEST") from None
        if not self.check_protocol(task):
            raise BridgeError("BRIDGE_UNAVAILABLE")
        reply = self._call(task, "preview", {"protocol": 1, "task_key": task.key, "dates": list(dates)})
        try:
            reply = validate_bridge_reply(reply, task=task)
            if [day["date"] for day in reply["days"]] != list(dates):
                raise ValueError()
            return reply
        except ValueError:
            raise BridgeError("BRIDGE_INVALID_REPLY") from None

    def execute(self, task: TaskSpec, step: dict, *, run_id: str, private_scope: dict) -> dict:
        return self._step(task, "execute", step, run_id, private_scope)

    def verify(self, task: TaskSpec, step: dict, *, run_id: str, private_scope: dict) -> dict:
        return self._step(task, "verify", step, run_id, private_scope)

    def _step(self, task, action, step, run_id, private_scope):
        request = self._scope_request(task, step, run_id, private_scope)
        if not self.check_protocol(task):
            raise BridgeError("BRIDGE_UNAVAILABLE")
        reply = self._call(task, action, request)
        return validated_step_reply(reply, task=task, step=step)[0]

    @staticmethod
    def _owned_preview(process, created, argv, project):
        try:
            current = psutil.Process(process.pid)
            cwd, executable = current.cwd(), current.exe()
            return (created is not None and current.pid == process.pid
                    and current.create_time() == created and current.ppid() == os.getpid()
                    and current.cmdline() == argv
                    and type(cwd) is str and Path(cwd).is_absolute() and Path(cwd).resolve() == project
                    and type(executable) is str and Path(executable).is_absolute()
                    and Path(executable).resolve() == Path(argv[0]).resolve())
        except (psutil.Error, OSError, ValueError, TypeError, AttributeError):
            return False

    def _call(self, task, action, request):
        project = self._paths(task)
        try:
            raw = b"" if request is None else json.dumps(
                request, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
            if len(raw) > MAX_BYTES:
                raise ValueError()
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise BridgeError("BRIDGE_INVALID_REQUEST") from None
        argv = [str(task.python_executable), "-X", "utf8", "-B", str(task.bridge_script), action]
        if action == "execute":
            argv += ["--confirm", "Confirm"]
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            process = self.popen(argv, cwd=str(project), shell=False, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **options)
        except (OSError, ValueError):
            raise BridgeError("BRIDGE_START_FAILED") from None
        created = None
        identity = None
        try:
            native = psutil.Process(process.pid)
            created = native.create_time()
            identity = datetime.fromtimestamp(created, timezone.utc).isoformat().replace("+00:00", "Z")
        except psutil.Error:
            pass
        registered = False
        output, failures = bytearray(), []

        def read():
            try:
                while block := process.stdout.read(65536):
                    room = MAX_BYTES - len(output)
                    output.extend(block[:room])
                    if len(block) > room and "BRIDGE_OUTPUT_LIMIT" not in failures:
                        failures.append("BRIDGE_OUTPUT_LIMIT")
            except (OSError, ValueError):
                failures.append("BRIDGE_TRANSPORT_FAILED")

        def write():
            try:
                process.stdin.write(raw)
                process.stdin.close()
            except (OSError, ValueError):
                failures.append("BRIDGE_TRANSPORT_FAILED")

        try:
            if action == "execute" and self.on_child_started:
                if identity is None:
                    raise BridgeError("PROCESS_IDENTITY_UNCERTAIN")
                self.on_child_started(request["run_id"], process.pid, identity)
                registered = True
            reader, writer = Thread(target=read, daemon=True), Thread(target=write, daemon=True)
            reader.start()
            writer.start()
            deadline = self.clock() + 30 if action in {"preview", "--self-check"} else None
            while True:
                remaining = None if deadline is None else max(0, deadline - self.clock())
                try:
                    code = process.wait(timeout=10 if remaining is None else min(10, remaining))
                    break
                except subprocess.TimeoutExpired:
                    if deadline is not None and self.clock() >= deadline:
                        if self._owned_preview(process, created, argv, project):
                            process.terminate()
                            try:
                                process.wait(timeout=1)
                            except subprocess.TimeoutExpired:
                                pass
                        raise BridgeError("BRIDGE_PREVIEW_TIMEOUT") from None
            reader.join(timeout=1)
            writer.join(timeout=1)
            if reader.is_alive() or writer.is_alive():
                raise BridgeError("BRIDGE_TRANSPORT_FAILED")
            if code != 0:
                raise BridgeError("BRIDGE_EXIT_FAILED")
            if failures:
                raise BridgeError(failures[0])
            return _decode(bytes(output))
        finally:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass
            if process.poll() is not None:
                process.stdout.close()
                if registered and self.on_child_finished:
                    self.on_child_finished(request["run_id"], process.pid, identity)
