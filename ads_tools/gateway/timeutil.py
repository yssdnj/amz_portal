"""All gateway timestamps are naive UTC, matching ads_change_history.event_time."""
from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
