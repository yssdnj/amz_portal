"""Builders for the CallerContext attached at each client construction site."""
from __future__ import annotations

from .caller import CallerContext


def web_caller(
    route: str,
    confirmed: bool,
    purpose: str | None = None,
    *,
    ack_recent_changes: bool = False,
    override_reason: str | None = None,
) -> CallerContext:
    reason = (override_reason or "").strip() or None
    return CallerContext(
        "web",
        f"web:{route}",
        purpose or f"web {route}",
        user_confirmed=bool(confirmed),
        ack_irreversible=bool(confirmed),
        ack_recent_changes=bool(ack_recent_changes and reason),
        override_reason=reason,
    )


def attach_caller(ads, caller: CallerContext):
    """Attach `caller` to an AmazonAds facade or an AmazonAdsClient."""
    target = getattr(ads, "_client", ads)
    if hasattr(target, "raw_request"):
        target.caller = caller
    return ads
