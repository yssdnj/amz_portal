import json
from pathlib import Path

import pytest
from scheduler_samples import KEY, Sandbox

from scheduler import worker


def test_worker_lock_and_release_after_exit(tmp_path):
    with worker.singleton(tmp_path) as acquired:
        assert acquired
        with worker.singleton(tmp_path) as other:
            assert not other
    with worker.singleton(tmp_path) as recovered:
        assert recovered


def test_shadow_cannot_read_policy_or_call_control(tmp_path):
    sample = Sandbox(tmp_path)
    root = sample.store.root
    (root / "scheduler-policy.json").write_text("broken", encoding="utf8")
    with pytest.raises(ValueError):
        worker.load_policy(root, managed=True)
    policy = worker.load_policy(root, managed=False)
    assert policy.mode == "shadow"
    engine = worker.Engine(sample.store, sample, sample.capture, policy=policy)
    assert engine.dispatcher is None
    worker.run(engine, once=True)
    assert not sample.writes
    with sample.store.db() as tx:
        assert tx.execute("SELECT mode FROM worker").fetchone()[0] == "shadow"
    assert worker.report(sample.store, sample.now)["mode"] == "shadow"
    assert not (root / "scheduler-state").exists()


def test_managed_requires_typed_grant(tmp_path):
    with pytest.raises(ValueError):
        worker.load_policy(tmp_path, managed=True)
    path = tmp_path / "scheduler-policy.json"
    for value in ({}, {"target": KEY}, {"target": "ads-sb-uk"}, {"approved": "true"}):
        path.write_text(json.dumps(value), encoding="utf8")
        with pytest.raises(ValueError):
            worker.load_policy(tmp_path, managed=True)
    policy = {
        "target": KEY,
        "pins": {KEY: "b" * 64},
        "operations": ["pause"],
        "until": "2026-12-14T14:00:00+08:00",
        "resume_verified": False,
        "retry_verified": False,
    }
    path.write_text(json.dumps(policy), encoding="utf8")
    assert worker.load_policy(tmp_path, managed=True).target == KEY


def test_cold_start_is_read_only_and_logs_no_error_details(tmp_path):
    env = Sandbox(tmp_path)
    env.interrupt = "offline"
    engine = worker.Engine(env.store, env, env.capture)
    with pytest.raises(OSError):
        worker.run(engine, once=True)
    note = (env.store.root / "scheduler-worker.json").read_text(encoding="utf8")
    assert "PRIVATE" not in note and "error" in note
    env.interrupt = None
    worker.run(engine, once=True)
    assert json.loads((env.store.root / "scheduler-worker.json").read_text(encoding="utf8"))["state"] == "ok"


def test_shadow_survives_transient_ledger_lock_and_rechecks_before_writing(tmp_path, monkeypatch):
    import sqlite3
    from itertools import count

    env = Sandbox(tmp_path)
    engine = worker.Engine(env.store, env, env.capture)
    original = env.store.db
    failures = []

    def contention(*, write=False):
        if write and len(failures) < 2:
            failures.append(True)
            raise sqlite3.OperationalError("test-only locked ledger")
        return original(write=write)

    monkeypatch.setattr(env.store, "db", contention)
    running = iter((True, True, False))
    monkeypatch.setattr(worker, "_enabled", lambda path: next(running))
    from types import SimpleNamespace

    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=count(step=61).__next__))
    worker.run(engine)
    assert worker.report(env.store, env.now)["mode"] == "shadow"
    assert len(failures) == 2 and not env.writes


def test_existing_startup_can_only_start_observation():
    root = Path(__file__).resolve().parents[1]
    startup = (root / "windows_startup.ps1").read_text(encoding="utf-8-sig")
    launcher = (root / "scheduler/start_shadow.ps1").read_text(encoding="utf-8-sig")
    assert "start_shadow.ps1" in startup
    assert startup.index("start_shadow.ps1") < startup.index("if (Test-LocalPort -Port 5000)")
    assert "--shadow" in launcher and "-WindowStyle Hidden" in launcher
    assert "--managed" not in startup + launcher and "Register-ScheduledTask" not in launcher


def test_error_stop_and_stale_mark_cli_and_worker_offline(tmp_path):
    from datetime import timedelta

    from scheduler.actions import fresh
    from scheduler.store import Store

    assert worker.report(Store(tmp_path / "not-created"))["mode"] == "offline"
    env = Sandbox(tmp_path)
    engine = worker.Engine(env.store, env, env.capture)
    engine.tick()
    assert worker.report(env.store, env.now + timedelta(seconds=181))["mode"] == "offline"
    for state in ("stopped", "error"):
        engine.tick()
        worker._status(engine, state)
        assert worker.report(env.store, env.now)["mode"] == "offline"
        with env.store.db() as tx:
            assert not fresh(tx.execute("SELECT * FROM worker").fetchone(), env.now)
