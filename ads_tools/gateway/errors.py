"""Errors raised by the Amazon Ads API gateway."""
from __future__ import annotations


class GatewayError(Exception):
    """Base class for every gateway refusal or failure."""


class CallerRejected(GatewayError):
    """The caller context is missing or invalid."""


class UnguardedWriteError(GatewayError):
    """A write was attempted without a caller context while the gateway is enforced."""


class GatewayUnavailable(GatewayError):
    """The log database could not be reached; writes fail closed."""


class EntityLocked(GatewayError):
    def __init__(self, holders: list[dict]):
        self.holders = holders
        super().__init__(f"{len(holders)} 个广告对象正被其他批次修改中，请稍后重试")


class RecentChangesNeedAck(GatewayError):
    def __init__(self, changes: list[dict]):
        self.changes = changes
        super().__init__(f"检测到 {len(changes)} 条近 7 天其他调用方修改记录，需人工核对后确认提交")


class IrreversibleNeedsAck(GatewayError):
    def __init__(self, entity_keys: list[str]):
        self.entity_keys = entity_keys
        super().__init__(f"不可逆操作需要确认：{entity_keys}")


class IdempotencyConflict(GatewayError):
    """The idempotency key was already used with a different request body."""


class BatchOutcomeUnknown(GatewayError):
    def __init__(self, batch_id: int, idempotency_key: str | None = None):
        self.batch_id = batch_id
        self.idempotency_key = idempotency_key
        super().__init__(f"批次 {batch_id}（幂等键 {idempotency_key}）结果尚未明确，请先核查线上状态后再重试")
