import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta, timezone

import pytest

from scheduler.calendar import DAY
from scheduler.overview import BY_KEY
from scheduler.store import Store, stamp

KEY = "ads-sb-morning"
DATE = date(2026, 12, 13)
DUE = BY_KEY[KEY].due(DATE)


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path)
    db.initialize()
    return db


def test_durable_binding_and_failed_transaction(store):
    assert stamp(DUE).endswith("+00:00")
    assert stamp(DUE.astimezone(timezone.utc)) == stamp(DUE)
    with pytest.raises(RuntimeError):
        with store.db(write=True) as tx:
            store.pin(tx, KEY, "a" * 64)
            raise RuntimeError()
    with store.db() as tx:
        assert store.binding(tx, KEY).fingerprint == ""
        with pytest.raises(sqlite3.OperationalError):
            tx.execute("DELETE FROM bindings")
    with store.db(write=True) as tx:
        store.pin(tx, KEY, "a" * 64)
        store.pin(tx, KEY, "b" * 64)
    with Store(store.root).db() as tx:
        assert store.binding(tx, KEY).fingerprint == "a" * 64


def test_heartbeat_gaps_and_restarts_do_not_invent_days(store):
    # One late-start day and one nominal whole day with a blind spot.
    with store.db(write=True) as tx:
        for i in range(3 * 24 * 60):
            if i < 60 or 1540 <= i < 1545:
                continue
            store.observe(
                tx,
                KEY,
                DATE + (i // 1440) * DAY,
                DUE + timedelta(minutes=i),
                "windows",
                "a" * 64,
                good=True,
                triggered=True,
                verified=True,
            )
    with store.db() as tx:
        assert store.streak(tx, KEY, DATE + DAY * 3, "windows", "a" * 64) == 1
        assert store.streak(tx, KEY, DATE + DAY * 3, "windows", "b" * 64) == 0
        assert store.streak(tx, KEY, DATE + DAY * 3, "portal", "a" * 64) == 0
        assert store.streak(tx, KEY, DATE + DAY * 4, "windows", "a" * 64) == 0


def test_streak_requires_first_trigger_and_verified_end(store):
    with store.db(write=True) as tx:
        for i in range(1440):
            for key, triggered, verified in [(KEY, True, False), ("ads-sp-morning", False, True)]:
                store.observe(
                    tx,
                    key,
                    DATE,
                    DUE + timedelta(minutes=i),
                    "windows",
                    "a" * 64,
                    good=True,
                    triggered=triggered,
                    verified=verified,
                )
        for key in (KEY, "ads-sp-morning"):
            assert store.streak(tx, key, DATE + DAY, "windows", "a" * 64) == 0


def test_evidence_append_only_dedup_and_retention(store):
    with store.db(write=True) as tx:
        for i, state in enumerate(("待核验", "待核验", "已完成")):
            store.remember(tx, KEY, DATE, DUE + timedelta(minutes=i), {"data": state})
        assert tx.execute("SELECT count(*) FROM evidence").fetchone()[0] == 2
        store.prune(tx, DUE + DAY * 91)
        assert tx.execute("SELECT count(*) FROM evidence").fetchone()[0] == 0


def test_single_reserved_intent_across_concurrent_workers(store):
    def race(index):
        with store.db(write=True) as tx:
            return store.reserve(tx, KEY, DATE, 3, DUE, str(index) * 32)

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(race, range(4))) == 1
    with Store(store.root).db(write=True) as tx:
        assert not store.reserve(tx, KEY, DATE, 4, DUE + timedelta(minutes=1), "d" * 32)
        assert store.reserve(tx, KEY, DATE + DAY, 3, DUE + DAY, "c" * 32)


def test_sampling_gap_across_calendar_boundary_invalidates_both_days(store):
    with store.db(write=True) as tx:
        for i in (0, 1):
            minutes = range(1438) if i == 0 else range(3, 1440)
            for minute in minutes:
                store.observe(
                    tx,
                    KEY,
                    DATE + i * DAY,
                    DUE + i * DAY + timedelta(minutes=minute),
                    "windows",
                    "a" * 64,
                    good=True,
                    triggered=True,
                    verified=True,
                )
        assert store.streak(tx, KEY, DATE + 2 * DAY, "windows", "a" * 64) == 0
        assert store.streak(tx, KEY, DATE + DAY, "windows", "a" * 64) == 0
