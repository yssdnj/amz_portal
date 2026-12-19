"""Frozen-clock tests. None of these fakes can reach a real Windows task."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from scheduler import calendar as cal
from scheduler.overview import BJ, BY_KEY

DAY = date(2026, 12, 13)
SB = BY_KEY["ads-sb-us"]
CHECK = BY_KEY["ads-sb-morning"]


def clock(day=13, hour=22, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=BJ)


def native(**kwargs):
    return SimpleNamespace(
        **dict(
            dict(
                enabled=True,
                calendar=True,
                valid=True,
                last=None,
                state="Ready",
                result=0x41303,
                next=clock(14),
            ),
            **kwargs,
        )
    )


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1), date(2026, 3, 29), date(2026, 10, 25)])
def test_both_timezones_keep_calendar_anchor_on_clock_changes(day):
    for task in BY_KEY.values():
        due = task.due(day)
        assert cal.slot(task, day).anchor == day
        assert cal.recent(task, due).planned == day
        assert cal.recent(task, due - timedelta(seconds=1)).planned == day - timedelta(days=1)
        assert [x["planned"] for x in cal.forecast(task, due)] == [
            (day + timedelta(days=i)).isoformat() for i in range(1, 4)
        ]
        assert cal.forecast(task, due - timedelta(seconds=1))[0]["at"] == due.isoformat()


def test_first_start_and_overnight_rules():
    assert cal.first_window(SB, DAY, clock(13, 21, 59)) == "未到期"
    assert cal.first_window(SB, DAY, clock(14, 6, 59)) == "可首发"
    assert cal.first_window(SB, DAY, clock(14, 7)) == "已过首发窗口"
    assert cal.first_window(CHECK, DAY, clock(14, 6, 59)) == "未到期"
    assert cal.first_window(CHECK, DAY, clock(14, 9)) == "可首发"
    assert cal.first_window(CHECK, DAY, clock(14, 15)) == "已过首发窗口"
    assert cal.first_window(BY_KEY["ads-sb-uk"], DAY, clock(13, 16)) == "英国站由 Windows 调度，仅供查看"
    assert cal.slot(SB, DAY).expires == clock(14, 15)
    assert cal.slot(CHECK, DAY).expires == clock(15, 7)


def test_shadow_verify_next_execution_and_detect_actual_retry():
    assert cal.compare(SB, native(), clock(13, 23))[0]
    assert not cal.compare(SB, native(next=None), clock(13, 23))[0]
    assert not cal.compare(SB, native(valid=False), clock(13, 23))[0]
    assert not cal.compare(SB, native(calendar=False), clock(13, 23))[0]
    assert not cal.compare(SB, native(enabled=False), clock(13, 23))[0]
    failed = native(result=1, last=clock(), next=clock(13, 23, 30))
    assert cal.retrying(SB, failed, clock(13, 23))
    assert not cal.retrying(SB, native(result=0xC000013A, last=clock()), clock(13, 23))
    assert cal.compare(SB, failed, clock(13, 23))[1] == "Windows 等待重试"
    assert not cal.compare(SB, native(next=clock(14, 21)), clock(13, 23))[0]
    assert not cal.compare(BY_KEY["ads-sp-uk"], native(), clock())[0]
    assert cal.compare(BY_KEY["ads-sp-uk"], native(next=clock(14, 15)), clock())[0]
    assert cal.compare(BY_KEY["ads-sp-uk"], native(state="Disabled", enabled=False, next=None), clock())[0]


def test_no_early_opening_even_if_uk_is_disabled():
    for product, hour in (("SP", 14), ("SB", 15)):
        assert cal.in_change_window(product, clock(14, hour, 29))
        assert not cal.in_change_window(product, clock(14, hour, 30))
        assert not cal.in_change_window(product, clock(14, 6, 59))
        assert not cal.in_change_window(product, clock(13, 23))


@pytest.mark.parametrize("uk_status,verified", [("已补齐", 1), ("有缺口", 1), ("已跳过", 0), ("待核实", 0)])
def test_shadow_observes_enabled_uk_without_granting_control(tmp_path, uk_status, verified):
    from dataclasses import replace
    from scheduler_samples import Sandbox
    from scheduler.engine import Engine

    env = Sandbox(tmp_path)
    key = "ads-sb-uk"
    env.rows[key] = replace(env.rows[key], enabled=True, state="Ready", result=0,
                            last=clock(13, 16), next=clock(14, 16))
    record = env.cycle(CHECK, DAY)
    record["countries"]["UK"] = uk_status
    env.evidence[CHECK.key, DAY] = record
    result = Engine(env.store, env, env.capture).tick()
    assert result[key]["comparison"] == "下次时间一致" and not result[key]["actions"]
    assert not result[key]["blockers"] and not result[CHECK.key]["blockers"]
    assert not env.writes and key not in cal.ORDER
    with env.store.db() as db:
        assert db.execute("SELECT verified FROM periods WHERE key=?", (CHECK.key,)).fetchone()[0] == verified


def test_read_only_local_guards_fail_closed(tmp_path):
    import sqlite3

    from scheduler.capture import backfill_active, locked

    jobs = tmp_path / "backfill"
    jobs.mkdir()
    assert backfill_active(tmp_path)
    db = sqlite3.connect(jobs / "jobs.sqlite3")
    assert backfill_active(tmp_path)
    db.execute("CREATE TABLE runs(status text)")
    assert not backfill_active(tmp_path)
    for state in ("queued", "running", "waiting", "needs_review"):
        db.execute("INSERT INTO runs VALUES(?)", (state,))
        db.commit()
        assert backfill_active(tmp_path)
        db.execute("DELETE FROM runs")
        db.commit()
    db.close()
    guard = tmp_path / "guard"
    assert not locked(guard)
    assert not guard.exists()
    guard.write_bytes(b"0")
    with guard.open("r+b") as handle:
        import os

        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        assert locked(guard)
    assert not locked(guard)


def test_same_group_residue_and_receipt_credible(tmp_path):
    from scheduler_samples import Sandbox

    env = Sandbox(tmp_path)
    assert env.capture().finished("SB")
    env.busy.add("sb-sync")
    assert env.capture().busy("SB")
    assert not env.capture().busy("SP")
    record = env.cycle(CHECK, DAY)
    record["delivery"] = "待发送"
    env.evidence[CHECK.key, DAY] = record
    assert not env.capture().finished("SB")
    env.evidence.clear()
    env.now = clock(14, 7)
    assert not env.capture().finished("SB")


def test_shape_and_progress_of_observation(tmp_path):
    from scheduler_samples import KEY, Sandbox

    from scheduler.engine import Engine

    env = Sandbox(tmp_path)
    engine = Engine(env.store, env, env.capture)
    for i in range(2):
        result = engine.tick()
        assert len(result) == 6 and not env.writes
        assert result[KEY]["comparison"] == "下次时间一致"
        assert result[KEY]["owner"] == "windows"
        assert result[KEY]["matched_days"] == 0
        assert len(result[KEY]["forecast"]) == 3
        assert result["ads-sb-uk"]["actions"] == []
        assert not list(env.root.iterdir())
        env.now += timedelta(minutes=1)
    with env.store.db() as db:
        assert db.execute("SELECT mode FROM worker").fetchone()[0] == "shadow"
        assert db.execute("SELECT count(*) FROM periods").fetchone()[0] == 6
        assert db.execute("SELECT count(*) FROM evidence").fetchone()[0] >= 4
        assert not db.execute("SELECT count(*) FROM dispatches").fetchone()[0]


@pytest.mark.parametrize("fault", ["interrupted", "late", "extra", "result", "duplicate", "none"])
def test_shadow_day_requires_complete_native_attempts(tmp_path, fault):
    from dataclasses import replace

    from scheduler_samples import Sandbox

    from scheduler.engine import Engine

    env = Sandbox(tmp_path)
    run = env.cycle(SB, DAY)
    env.evidence[SB.key, DAY] = run
    if fault == "interrupted":
        run["execution"] = "待核实"
        run["issues"] = ["外层结束时间未知"]
        run["attempts"][0].update(finished=None, code=None)
    if fault == "late":
        env.rows[SB.key] = replace(env.rows[SB.key], last=clock(14, 1))
    if fault in ("extra", "duplicate"):
        run["attempts"] *= 4 if fault == "extra" else 2
    if fault == "result":
        env.rows[SB.key] = replace(env.rows[SB.key], result=1)
    Engine(env.store, env, env.capture).tick()
    with env.store.db() as tx:
        seen = tx.execute("SELECT triggered,verified FROM periods WHERE key=?", (SB.key,)).fetchone()
        assert tuple(seen) == (1, int(fault == "none"))


@pytest.mark.parametrize("next_kind", ["missing", "normal", "retry"])
@pytest.mark.parametrize("attempts", [1, 2, 3])
def test_sync_recent_failure_reserves_native_retry_window(tmp_path, attempts, next_kind):
    from dataclasses import replace

    from scheduler_samples import Sandbox

    env = Sandbox(tmp_path, clock(14, 13, 35))
    start = clock(14, 13, 25)
    next_time = {"missing": None, "normal": clock(14), "retry": clock(14, 14, 30)}[next_kind]
    env.rows[SB.key] = replace(env.rows[SB.key], last=start, next=next_time, result=1)
    doc = env.cycle(SB, DAY)
    doc["attempts"] = []
    for index in reversed(range(attempts)):
        at = start - timedelta(minutes=65 * index)
        doc["attempts"].append(
            dict(started=at.isoformat(), finished=(at + timedelta(minutes=3)).isoformat(), code=1)
        )
    env.evidence[SB.key, DAY] = doc
    assert env.capture().waiting("SB") == (attempts < 3 or next_kind == "retry")
    assert not env.capture().waiting("SP")
    env.now = clock(14, 14, 34)
    assert not env.capture().waiting("SB")


def test_collector_does_not_mix_pre_and_post_trigger_rows(tmp_path, monkeypatch):
    from scheduler_samples import Sandbox, registered

    from scheduler import capture

    edge = clock(14, 7)
    env = Sandbox(tmp_path, edge)
    calls = []

    def snapshot():
        calls.append(1)
        instant = edge if len(calls) > 1 else edge - timedelta(seconds=1)
        return {k: registered(t, instant) for k, t in BY_KEY.items()}

    monkeypatch.setattr(env, "snapshot", snapshot)
    times = iter((edge - timedelta(seconds=1), edge + timedelta(seconds=1)))
    monkeypatch.setattr(capture, "now_bj", lambda: next(times, edge + timedelta(seconds=2)))
    monkeypatch.setattr(capture, "running", lambda root: (set(), []))
    monkeypatch.setattr(capture, "interactive", lambda: True)
    monkeypatch.setattr(capture, "backfill_active", lambda runtime: False)
    frame = capture.capture(env, env.root, env.store.root)
    assert frame.rows[CHECK.key].next == edge + timedelta(days=1)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "key,active",
    [
        ("sp-api-promotions", False),
        ("sp-api-influencer-amazon", False),
        ("ads-sp-us", True),
        ("ads-sb-us", True),
        ("unknown", True),
        (None, True),
    ],
)
def test_unrelated_backfill_does_not_stop_ads(tmp_path, key, active):
    import sqlite3

    from scheduler.capture import backfill_active

    (tmp_path / "backfill").mkdir()
    with sqlite3.connect(tmp_path / "backfill/jobs.sqlite3") as db:
        db.executescript(
            "CREATE TABLE runs(plan_id text, status text); CREATE TABLE plans(plan_id text, task_key text);"
        )
        db.execute("INSERT INTO runs VALUES('p','needs_review')")
        if key:
            db.execute("INSERT INTO plans VALUES('p',?)", (key,))
    db.close()
    assert backfill_active(tmp_path) is active


def test_no_windows_claim_for_an_unpaired_saved_report(tmp_path):
    from dataclasses import replace

    from scheduler_samples import Sandbox

    from scheduler.engine import Engine

    env = Sandbox(tmp_path)
    env.rows[CHECK.key] = replace(env.rows[CHECK.key], last=None, result=0x41303)
    view = Engine(env.store, env, env.capture).tick()[CHECK.key]
    assert "未匹配" in view["last_decision"]
    assert view["comparison_planned"] == DAY.isoformat()
