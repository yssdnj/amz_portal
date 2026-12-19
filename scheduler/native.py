"""Restricted, uncached Windows Task Scheduler boundary for the six Ads tasks."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import time
from zoneinfo import ZoneInfo

from .overview import BY_KEY


SHANGHAI = ZoneInfo("Asia/Shanghai")
_TRANSITIONS = {
    "pause": (True, True, "Ready"),
    "resume": (False, True, "Disabled"),
    "takeover": (True, True, "Ready"),
    "rollback": (True, False, "Ready"),
    "dispatch": (True, False, "Ready"),
}
_REASONS = {
    "missing": "未注册",
    "conflict": "存在多个任务或别名",
    "identity": "任务路径、运行身份或动作异常",
    "settings": "重试、时限或运行策略异常",
    "calendar": "日历或本机时区异常",
    "security": "任务权限无法核实",
    "state": "任务开关或运行状态异常",
    "time": "最近或下次执行时间异常",
    "unavailable": "无法完整读取任务定义",
}


@dataclass(frozen=True)
class Native:
    key: str
    fingerprint: str
    enabled: bool
    calendar: bool
    state: str
    last: datetime | None
    next: datetime | None
    result: int | None
    valid: bool
    reason: str


def _timestamp(value):
    if value is None:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError
    return stamp.astimezone(SHANGHAI)


def _decode(key, row):
    if (row["key"] != key or any(type(row[f]) is not bool for f in ("valid", "calendar", "enabled"))
            or (row["result"] is not None and type(row["result"]) is not int)):
        raise ValueError
    if not row["valid"]:
        return Native(key, "", False, False, "Unknown", None, None, None, False, _REASONS[row["reason"]])
    if (row["reason"] != "" or not re.fullmatch("[a-f0-9]{64}", row["fingerprint"])
            or row["state"] not in {"Ready", "Disabled", "Running", "Queued"}
            or row["enabled"] == (row["state"] == "Disabled") or row["result"] is None
            or (row["next"] is not None and not row["enabled"])
            or (row["next"] is None and row["enabled"] and row["calendar"])):
        raise ValueError
    return Native(key, row["fingerprint"], row["enabled"], row["calendar"], row["state"],
                  _timestamp(row["last"]), _timestamp(row["next"]), row["result"] & 0xFFFFFFFF, True, "")


def _powershell():
    # Avoid resolving a privileged operation against PATH or the current directory.
    for path in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PowerShell/7/pwsh.exe",
                 Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/native/powershell/pwsh.exe"):
        if path.is_file():
            return path
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


class Windows:
    def __init__(self, root: Path, runtime: Path, *, writable=False):
        self.root = Path(root)
        self.runtime = Path(runtime)
        self.writable = writable is True
        self.read_retries = 0

    def _invoke(self, request=None):
        command = [str(_powershell()), "-NoProfile", "-NonInteractive", "-File",
                   str(Path(__file__).with_suffix(".ps1")), "-AdsRoot", str(self.root)]
        options = {"stdin": subprocess.DEVNULL}
        if request is not None:
            if not self.writable:
                raise PermissionError("当前只读")
            command.extend(("-Writable", "-Runtime", str(self.runtime)))
            options = {"input": json.dumps(request)}
        try:
            deadline = time.monotonic() + 20
            options.update(capture_output=True, check=True, encoding="utf-8",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                result = subprocess.run(command, timeout=20, **options)
            except subprocess.CalledProcessError as exc:
                remaining = deadline - time.monotonic()
                # Only the known read-only pwsh crash can be retried. This
                # includes neither privileged snapshots nor change readbacks.
                if (request is not None or self.writable or remaining < 1
                        or (exc.returncode & 0xffffffff) != 0xC0000005):
                    raise
                self.read_retries += 1
                result = subprocess.run(command, timeout=remaining, **options)
            return json.loads(result.stdout.lstrip("\ufeff"))
        except (OSError, ValueError, subprocess.SubprocessError):
            # Never forward a PowerShell command line, stderr, XML or partial output.
            raise RuntimeError("无法确认 Windows 计划任务操作结果") from None

    def snapshot(self) -> dict[str, Native]:
        data = self._invoke()
        try:
            if not isinstance(data, dict) or data.keys() != BY_KEY.keys():
                raise ValueError
            return {key: _decode(key, row) for key, row in data.items()}
        except (ValueError, TypeError, KeyError, OverflowError):
            raise RuntimeError("Windows 计划任务采集结果不完整") from None

    def apply(self, key: str, operation: str, expected: Native, token: str) -> None:
        if not self.writable or key not in BY_KEY or BY_KEY[key].country == "UK":
            raise PermissionError("该任务不允许操作")
        if (not isinstance(expected, Native) or key != expected.key or expected.valid is not True
                or expected.result == 0x41301
                or not isinstance(expected.fingerprint, str) or not re.fullmatch("[a-f0-9]{64}", expected.fingerprint)
                or not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token)
                or (expected.enabled, expected.calendar, expected.state) != _TRANSITIONS.get(operation)
                or (not expected.calendar and expected.next is not None)):
            raise ValueError("操作或任务前置状态不符")
        row = asdict(expected)
        for field in ("last", "next"):
            if row[field] is not None:
                row[field] = row[field].isoformat()
        if _decode(key, row) != expected:
            raise ValueError("无效的执行证据")
        response = self._invoke(dict(key=key, operation=operation, token=token, expected=row))
        if not isinstance(response, dict) or response.get("applied") is not True:
            raise RuntimeError("Windows 计划任务操作未确认")
