"""Who is calling the Amazon Ads API, and with what authority."""
from __future__ import annotations

import socket
from dataclasses import dataclass, field

from .errors import CallerRejected

CALLER_TYPES = ("session", "script", "scheduled", "web")


@dataclass(frozen=True)
class CallerContext:
    caller_type: str
    caller_id: str
    purpose: str
    user_confirmed: bool = False
    machine: str = field(default_factory=socket.gethostname)
    batch_ref: str | None = None
    ack_recent_changes: bool = False
    override_reason: str | None = None
    ack_irreversible: bool = False

    def validate(self) -> None:
        if self.caller_type not in CALLER_TYPES:
            raise CallerRejected(f"caller_type 必须是 {CALLER_TYPES} 之一，当前为 {self.caller_type!r}")
        if not str(self.caller_id or "").strip():
            raise CallerRejected("caller_id 不能为空")
        if not str(self.purpose or "").strip():
            raise CallerRejected("purpose 不能为空")
        if self.caller_type == "session" and not self.user_confirmed:
            raise CallerRejected("会话写操作需要用户确认")
        if self.ack_recent_changes and not str(self.override_reason or "").strip():
            raise CallerRejected("确认继续覆盖近期修改时必须填写原因")

    def as_log_fields(self) -> dict:
        return {
            "caller_type": self.caller_type,
            "caller_id": self.caller_id,
            "purpose": self.purpose,
            "user_confirmed": int(bool(self.user_confirmed)),
            "machine": self.machine,
            "batch_ref": self.batch_ref,
            "override_reason": self.override_reason,
        }
