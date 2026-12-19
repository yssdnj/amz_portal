"""Only synthetic clock and task adapter. No Windows calls, data pulls or notifications."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from scheduler.calendar import DAY, recent
from scheduler.overview import BJ, BY_KEY
from scheduler.store import Store

KEY = "ads-sb-morning"
AT = datetime(2026, 12, 14, 11, tzinfo=BJ)


@dataclass(frozen=True)
class Row:
    key: str
    fingerprint: str
    enabled: bool
    calendar: bool
    state: str
    last: datetime | None
    next: datetime | None
    result: int | None
    valid: bool = True
    reason: str = ""


def registered(task, now):
    on = task.country != "UK"
    due = recent(task, now).due
    return Row(
        task.key,
        "a" * 64,
        on,
        True,
        "Ready" if on else "Disabled",
        due if on else None,
        due + DAY if on else None,
        0 if on else 0x41303,
    )


class Sandbox:
    def __init__(self, path, now=AT):
        self.now = now
        self.path = path
        self.root = path / "amazon_ads_api"
        self.root.mkdir()
        self.store = Store(path / "amz_portal" / ".portal-runtime")
        self.store.initialize()
        self.rows = {k: registered(t, now) for k, t in BY_KEY.items()}
        self.writes = []
        self.interrupt = None
        self.busy = set()
        self.pending = False
        self.online = True
        self.evidence = {}
        self.blockers = []

    def snapshot(self):
        if self.interrupt == "offline":
            raise OSError("TEST_PRIVATE")
        return self.rows.copy()

    def apply(self, key, operation, expected, token):
        assert self.rows[key] == expected
        assert key in BY_KEY and not key.endswith("-uk") and len(token) == 32
        self.writes.append((key, operation))
        if operation == "dispatch":
            self.rows[key] = replace(expected, state="Running", last=self.now, result=0x41301)
        else:
            enable = operation != "pause"
            calendar = operation != "takeover"
            self.rows[key] = replace(
                expected,
                enabled=enable,
                calendar=calendar,
                state="Ready" if enable else "Disabled",
                next=recent(BY_KEY[key], self.now).due + DAY if enable and calendar else None,
            )
        if self.interrupt == "timeout":
            raise TimeoutError("TEST_PRIVATE")
        if self.interrupt == "bad_read":
            self.rows[key] = replace(self.rows[key], valid=False)
        if self.interrupt == "side_effect":
            other = "ads-sp-us"
            self.rows[other] = replace(self.rows[other], enabled=False)

    def cycle(self, task, planned):
        if (task.key, planned) in self.evidence:
            return self.evidence[task.key, planned]
        due = task.due(planned)
        run = task.country != "UK" and due <= self.now
        attempts = (
            [dict(started=due.isoformat(), finished=(due + timedelta(minutes=2)).isoformat(), code=0)]
            if run
            else []
        )
        return dict(
            id=f"{task.key}.{planned}",
            planned=planned.isoformat(),
            attempts=attempts,
            days=[dict(role=k, country="US") for k in ("D-1", "D-8")] if run else [],
            execution="已结束" if run else "未触发",
            data="完整" if run else "证据不足",
            delivery="已送达" if run and task.morning else "—",
            countries={"US": "完整", "UK": "已跳过"} if task.morning and run else {},
            issues=[],
        )

    def capture(self):
        from scheduler.capture import Frame

        return Frame(
            self.now,
            self.snapshot(),
            self.cycle,
            self.online,
            self.pending,
            self.busy.copy(),
            self.blockers.copy(),
        )

    def passed_days(self, key=KEY, count=7, owner="windows"):
        current = recent(BY_KEY[key], self.now)
        with self.store.db(write=True) as tx:
            self.store.pin(tx, key, self.rows[key].fingerprint)
            # The simulated observation period extends through the current sample,
            # including the boundary between yesterday's slot and today's.
            tx.execute(
                "INSERT OR REPLACE INTO periods VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    current.planned.isoformat(),
                    owner,
                    self.rows[key].fingerprint,
                    current.due.timestamp(),
                    self.now.timestamp(),
                    1,
                    1,
                    1,
                ),
            )
            for n in range(1, count + 1):
                due = current.due - DAY * n
                tx.execute(
                    "INSERT OR REPLACE INTO periods VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        (current.planned - DAY * n).isoformat(),
                        owner,
                        self.rows[key].fingerprint,
                        due.timestamp(),
                        (due + DAY).timestamp() - 40,
                        1,
                        1,
                        1,
                    ),
                )
