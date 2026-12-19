"""End-to-end task hand-off and restart drill. All task I/O goes to Sandbox."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from scheduler_samples import AT, KEY, Sandbox
from test_scheduler_actions import confirm, plan, setup

from scheduler.calendar import DAY, ORDER
from scheduler.engine import Engine
from scheduler.overview import BY_KEY


def transfer(env):
    engine, api = setup(env, operations=("takeover", "rollback"), resume_verified=True, retry_verified=True)
    preview = plan(api, action="takeover")
    assert preview["allowed"], preview["blockers"]
    confirm(api, preview)
    engine.tick()
    assert api.result("admin", preview["id"])["status"] == "succeeded"
    assert env.writes == [(KEY, "takeover")]
    return engine, api


def projection(env, key=KEY):
    target = env.store.root / "scheduler-state"
    expected = (target / (key + ".managed")).read_text(encoding="ascii")
    data = json.loads((target / (key + ".json")).read_text(encoding="utf8"))
    assert str(data["version"]) == expected.strip()
    return data


def test_short_native_read_does_not_break_atomic_publication(tmp_path, monkeypatch):
    from scheduler import dispatch

    path = tmp_path / "lease.json"
    path.write_text("first")
    calls = []
    original = dispatch.os.replace

    def replace_once(src, dst):
        assert path.read_text() == "first"
        calls.append(True)
        if len(calls) == 1:
            pending = PermissionError()
            pending.winerror = 32
            raise pending
        original(src, dst)

    monkeypatch.setattr(dispatch.os, "replace", replace_once)
    dispatch._write(path, "second")
    assert path.read_text() == "second"
    assert len(calls) == 2


def advance(env, delta=DAY):
    env.now = AT.replace(hour=7) + delta
    for key, t in BY_KEY.items():
        row = env.rows[key]
        if row.enabled and row.calendar:
            env.rows[key] = replace(row, next=row.next + DAY, last=row.next, state="Ready", result=0)
    blank = env.cycle(BY_KEY[KEY], env.now.date())
    env.evidence[KEY, env.now.date() - DAY] = blank


def test_handover_preserves_five_definitions_and_one_trigger(tmp_path):
    env = Sandbox(tmp_path)
    original = env.snapshot()
    engine, api = transfer(env)
    assert env.rows[KEY].enabled and not env.rows[KEY].calendar
    assert projection(env)["permit"] is None
    assert all(n == original[k] for k, n in env.rows.items() if k != KEY)
    advance(env)
    engine.tick()
    assert env.writes[-1] == (KEY, "dispatch")
    assert projection(env)["permit"]["planned"] == "2026-12-14"
    env.now += timedelta(minutes=1)
    other = Engine(env.store, env, env.capture, policy=engine.policy)
    other.recover()
    other.tick()
    assert env.writes.count((KEY, "dispatch")) == 1
    assert all(e.enabled == original[k].enabled for k, e in env.rows.items())
    assert all(e.calendar == original[k].calendar for k, e in env.rows.items() if k != KEY)


def test_rollback_before_first_run_and_replayed_confirm(tmp_path):
    env = Sandbox(tmp_path)
    before = env.snapshot()
    engine, api = transfer(env)
    r = plan(api, action="rollback")
    assert r["allowed"], r["blockers"]
    confirm(api, r)
    engine.tick()
    assert env.writes == [(KEY, "takeover"), (KEY, "rollback")]
    assert env.snapshot() == before
    assert confirm(api, r)["status"] == "succeeded"
    assert not list((env.store.root / "scheduler-state").glob("ads*.managed"))
    engine.tick()
    assert len(env.writes) == 2


@pytest.mark.parametrize(
    "case",
    ["clock", "standby", "busy", "backfill", "offline", "late", "outbox", "native", "expired", "drift"],
)
def test_protect_first_start_and_no_replay(tmp_path, case):
    env = Sandbox(tmp_path)
    engine, api = transfer(env)
    advance(env)
    if case == "clock":
        env.now -= timedelta(minutes=1)
    elif case == "standby":
        env.online = False
    elif case == "busy":
        env.busy.add("sb-morning")
    elif case == "backfill":
        env.pending = True
    elif case == "offline":
        env.blockers.append("存在不可识别的进程")
    elif case == "late":
        env.now = env.now.replace(hour=15)
    elif case == "outbox":
        env.evidence.clear()
    elif case == "native":
        env.rows[KEY] = replace(env.rows[KEY], last=env.now)
    elif case == "expired":
        env.rows[KEY] = replace(env.rows[KEY], calendar=True)
    elif case == "drift":
        env.rows[KEY] = replace(env.rows[KEY], fingerprint="7" * 64)
    engine.tick()
    assert len(env.writes) == 1
    if case in ("expired", "drift"):
        with env.store.db() as tx:
            assert env.store.binding(tx, KEY).frozen


def test_ambiguous_delivery_freezes_instead_of_retry(tmp_path):
    env = Sandbox(tmp_path)
    engine, _ = transfer(env)
    advance(env)
    env.interrupt = "timeout"
    engine.tick()
    env.interrupt = None
    engine.tick()
    with env.store.db() as tx:
        assert env.store.binding(tx, KEY).frozen
    assert env.writes.count((KEY, "dispatch")) == 1
    assert projection(env)["phase"] == "frozen"
    assert projection(env)["permit"] is None


@pytest.mark.parametrize("days", [0, 1])
def test_crash_before_native_call_no_authorization_on_restart(tmp_path, days):
    env = Sandbox(tmp_path)
    engine, _ = transfer(env)
    advance(env)
    with env.store.db(write=True) as tx:
        b = env.store.binding(tx, KEY)
        env.store.reserve(tx, KEY, env.now.date() - DAY, b.version, env.now, "b" * 32)
    env.now += DAY * days
    engine.recover()
    engine.tick()
    assert len(env.writes) == 1
    assert projection(env)["phase"] == "frozen"
    assert projection(env)["permit"] is None


def test_expired_grant_fences_new_dispatch(tmp_path):
    env = Sandbox(tmp_path)
    engine, _ = transfer(env)
    advance(env)
    shortened = replace(engine.policy, until=(env.now - timedelta(seconds=1)).isoformat())
    restored = Engine(env.store, env, env.capture, policy=shortened)
    state = restored.tick()[KEY]
    assert env.writes == [(KEY, "takeover")]
    assert projection(env)["phase"] == "frozen"
    assert state["suspended"] and state["owner"] == "portal"
    with env.store.db() as tx:
        assert not env.store.binding(tx, KEY).frozen


def test_cannot_dark_launch_with_authority_expiring_before_next_first_start(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = setup(env, operations=("takeover",), resume_verified=True, retry_verified=True)
    short = replace(engine.policy, until=env.now.replace(hour=16).isoformat())
    Engine(env.store, env, env.capture, policy=short).tick()
    preview = plan(api, action="takeover")
    assert not preview["allowed"]
    assert not env.writes


def test_expired_grant_can_be_rolled_back_after_proven_missed_morning(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = transfer(env)
    advance(env)
    shortened = replace(engine.policy, until=(env.now - timedelta(seconds=5)).isoformat())
    Engine(env.store, env, env.capture, policy=shortened).tick()
    authorized = Engine(env.store, env, env.capture, policy=replace(engine.policy, operations=("rollback",)))
    env.now = env.now.replace(hour=12)
    authorized.tick()
    assert not plan(api, action="rollback")["allowed"]
    env.now = env.now.replace(hour=14)
    status = authorized.tick()[KEY]
    assert status["suspended"] and not status["blockers"]
    restore = plan(api, action="rollback")
    assert restore["allowed"], restore["blockers"]
    confirm(api, restore)
    authorized.tick()
    assert env.writes == [(KEY, "takeover"), (KEY, "rollback")]
    assert env.rows[KEY].enabled and env.rows[KEY].calendar


def test_expired_grant_refuses_rollback_on_an_unknown_attempt(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = transfer(env)
    advance(env)
    expired = replace(engine.policy, until=(env.now - timedelta(seconds=1)).isoformat())
    Engine(env.store, env, env.capture, policy=expired).tick()
    env.now = env.now.replace(hour=14)
    with env.store.db(write=True) as tx:
        env.store.reserve(tx, KEY, env.now.date() - DAY, 2, env.now, "9" * 32)
        tx.execute("UPDATE dispatches SET status='observed'")
    engine.tick()
    assert not plan(api, action="rollback")["allowed"]


def test_another_task_policy_cannot_revoke_or_extend_prior_dispatch(tmp_path):
    from scheduler.actions import Policy

    env = Sandbox(tmp_path)
    previous, _ = transfer(env)
    advance(env)
    sp = "ads-sp-morning"
    policy = Policy(
        target=sp,
        pins={sp: env.rows[sp].fingerprint},
        operations=("pause",),
        until=(env.now + 20 * DAY).isoformat(),
    )
    engine = Engine(env.store, env, env.capture, policy=policy)
    engine.recover()
    engine.tick()
    assert env.writes == [(KEY, "takeover"), (KEY, "dispatch")]
    engine.tick()
    assert projection(env)["phase"] == "active"
    assert not previous.policy.until == policy.until
    env.now += 11 * DAY
    state = engine.tick()[KEY]
    assert state["suspended"] and state["owner"] == "portal"
    assert projection(env)["permit"] is None
    assert len(env.writes) == 2


def test_confirmed_retry_kept_separate_from_next_first_start(tmp_path):
    env = Sandbox(tmp_path)
    engine, _ = transfer(env)
    advance(env)
    engine.tick()
    retry = env.now + timedelta(minutes=15)
    env.rows[KEY] = replace(env.rows[KEY], result=1, next=retry, state="Ready")
    env.now += timedelta(minutes=1)
    info = engine.tick()[KEY]
    assert info["retry_at"] == retry.isoformat()
    assert info["last_decision"] == "等待 Windows 自身重试"
    assert info["forecast"][0]["at"] == (retry.replace(minute=0) + DAY).isoformat()
    assert env.writes == [(KEY, "takeover"), (KEY, "dispatch")]


def test_native_night_is_verified_by_same_plan_morning(tmp_path):
    from test_scheduler_evidence import PLAN, digest, night, save

    from scheduler.evidence import read_cycle

    env = Sandbox(tmp_path, AT - DAY)
    logs = env.root / "logs"
    logs.mkdir()
    night(logs, "SP", start="20261212_210002")
    path, report = digest(logs, "SP")
    report["deliveredAt"] = "2026-12-13T07:10:00+08:00"
    save(path, report)
    env.cycle = lambda task, day: read_cycle(env.root, task.key, day, now=env.now)
    assert env.cycle(BY_KEY["ads-sp-us"], PLAN)["data"] == "待核验"
    from scheduler.engine import verified_business

    assert verified_business(BY_KEY["ads-sp-us"], PLAN, env.capture())
    assert not verified_business(BY_KEY["ads-sp-us"], PLAN - DAY, env.capture())
    report.pop("deliveredAt")
    save(path, report)
    assert not verified_business(BY_KEY["ads-sp-us"], PLAN, env.capture())


def test_cannot_switch_later_task_first(tmp_path):
    env = Sandbox(tmp_path)
    for key in ORDER[1:]:
        engine, api = setup(env, key=key, operations=("takeover",), resume_verified=True, retry_verified=True)
        assert not plan(api, key, "takeover")["allowed"]
    assert env.writes == []


@pytest.fixture
def guard():
    # The sibling's production guard is pure stdlib. Only pass synthetic state and task identity.
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "amazon_ads_api/scripts/portal_schedule_guard.py"
    if not path.is_file():
        pytest.skip("Sibling Ads project required for the cross-project drill")
    spec = importlib.util.spec_from_file_location("isolated_entry_guard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def guarded(env, key, guard):
    task = BY_KEY[key]
    from scheduler.calendar import recent
    from scheduler.evidence import PROFILES

    row = env.rows[key]
    native = dict(
        key=key,
        valid=row.valid,
        enabled=row.enabled,
        calendar=row.calendar,
        invocation=True,
        fingerprint=row.fingerprint,
        state="Running",
        last=env.now.isoformat(),
        sync_idle=True,
    )
    return guard.claim(
        key,
        state_dir=env.store.root / "scheduler-state",
        logs=env.root / "logs",
        native=native,
        now=env.now,
        country=task.country,
        profile=PROFILES.get(task.country, ""),
        anchor=recent(task, env.now).anchor.isoformat(),
    )


def test_real_two_project_guard_failed_delivery_reuses_permit(tmp_path, guard):
    env = Sandbox(tmp_path)
    engine, _ = transfer(env)
    advance(env)
    engine.tick()
    logs = env.root / "logs"
    assert guarded(env, KEY, guard) == 1
    with pytest.raises(guard.GuardError):
        guarded(env, KEY, guard)
    report = {
        "planned": "2026-12-14",
        "product": "SB",
        "message": "isolated report",
        "deliveryError": "timeout",
    }
    path = logs / "sb_morning_check_20261214.json"
    path.write_text(json.dumps(report), encoding="utf8")
    for attempt in (1, 2):
        guard.finish(KEY, logs=logs, attempt=attempt, success=False, now=env.now)
        env.now += timedelta(minutes=14)
        engine.tick()
        with pytest.raises(guard.GuardError):
            guarded(env, KEY, guard)
        env.now += timedelta(minutes=1)
        engine.tick()
        assert guarded(env, KEY, guard) == attempt + 1
    del report["deliveryError"]
    report["deliveredAt"] = env.now.isoformat()
    path.write_text(json.dumps(report), encoding="utf8")
    guard.finish(KEY, logs=logs, attempt=3, success=True, now=env.now)
    env.now += timedelta(minutes=15)
    engine.tick()
    assert guarded(env, KEY, guard) == -1
    assert env.writes.count((KEY, "dispatch")) == 1
    assert env.rows["ads-sb-uk"].enabled is False


def switch_all(env):
    from scheduler.actions import Actions, Policy

    for index, key in enumerate(ORDER):
        for prior in ORDER[:index]:
            env.passed_days(prior, 3, "portal")
        env.passed_days(key)
        policy = Policy(
            target=key,
            pins={k: env.rows[k].fingerprint for k in ORDER[: index + 1]},
            operations=("takeover", "rollback"),
            until=(env.now + 10 * DAY).isoformat(),
            resume_verified=True,
            retry_verified=True,
        )
        engine = Engine(env.store, env, env.capture, policy=policy)
        api = Actions(env.store, env.capture, lambda: env.now)
        engine.tick()
        p = plan(api, key, "takeover")
        assert p["allowed"], p["blockers"]
        confirm(api, p)
        engine.tick()
        assert api.result("admin", p["id"])["status"] == "succeeded"
    assert [op for _, op in env.writes] == ["takeover"] * 4
    return engine


def test_can_restore_earlier_task_without_touching_five_others(tmp_path):
    from scheduler.actions import Actions

    env = Sandbox(tmp_path)
    current = switch_all(env)
    before = env.snapshot()
    policy = replace(current.policy, target=KEY, operations=("rollback",))
    engine = Engine(env.store, env, env.capture, policy=policy)
    api = Actions(env.store, env.capture, lambda: env.now)
    engine.tick()
    request = plan(api, KEY, "rollback")
    assert request["allowed"], request["blockers"]
    confirm(api, request)
    engine.tick()
    assert api.result("admin", request["id"])["status"] == "succeeded"
    assert env.writes[4:] == [(KEY, "rollback")]
    assert env.rows[KEY].calendar and env.rows[KEY].enabled
    assert all(env.rows[k] == before[k] for k in before if k != KEY)
    assert all(projection(env, k)["phase"] == "active" for k in ORDER if k != KEY)


@pytest.mark.parametrize("both,unknown", [(False, False), (True, False), (True, True)])
def test_expired_us_observed_by_actual_ads_reader_can_rollback_safely(
    tmp_path, monkeypatch, guard, both, unknown
):
    from pathlib import Path

    from scheduler.actions import Actions
    from scheduler.evidence import PROFILES, read_cycle
    from scheduler.store import stamp

    monkeypatch.syspath_prepend(str(Path(guard.__file__).parents[1]))
    from scripts import portal_schedule_guard, sb_morning_cycle

    env = Sandbox(tmp_path)
    initial = switch_all(env)
    api = Actions(env.store, env.capture, lambda: env.now)
    key = "ads-sb-us"
    due = AT.date()
    env.now = AT.replace(hour=14) + DAY
    logs = env.root / "logs"
    logs.mkdir()
    affected = (key, KEY) if both else (key,)
    with env.store.db(write=True) as tx:
        for k in affected:
            tx.execute("UPDATE leases SET expires=? WHERE key=?", (stamp(AT.replace(hour=18)), k))
        if unknown:
            env.store.reserve(tx, key, due, 2, AT.replace(hour=22), "8" * 32)
            tx.execute("UPDATE dispatches SET status='observed'")
    env.evidence[key, due] = read_cycle(env.root, key, due, now=env.now)
    if both:
        env.evidence[KEY, due] = read_cycle(env.root, KEY, due, now=env.now)
    else:
        env.rows[KEY] = replace(env.rows[KEY], last=env.now.replace(hour=7))
    initial.tick()
    assert projection(env, key)["phase"] == "frozen"
    monkeypatch.setattr(
        portal_schedule_guard,
        "_native",
        lambda *args, **kwargs: dict(
            key=key,
            valid=True,
            enabled=True,
            calendar=False,
            state="Ready",
            fingerprint=env.rows[key].fingerprint,
        ),
    )
    raw = dict(
        active=[],
        tasks={
            "US": dict(
                name=sb_morning_cycle.SCOPES["US"][0],
                profile=PROFILES["US"],
                state="Ready",
                enabled=True,
                calendar=False,
            )
        },
    )
    info, _ = sb_morning_cycle.scan_cycle(env.root, "US", due, raw, env.now)
    assert info["state"] == "UNVERIFIED"
    if not both:
        morning = env.now.replace(hour=7)
        doc = dict(
            planned=due.isoformat(),
            product="SB",
            startedAt=morning.isoformat(),
            checkedAt=(morning + timedelta(minutes=1)).isoformat(),
            deliveredAt=(morning + timedelta(minutes=2)).isoformat(),
            countries={
                "US": info,
                "UK": dict(country="UK", profile=PROFILES["UK"], anchor=due.isoformat(), state="PAUSED"),
            },
        )
        (logs / f"sb_morning_check_{due:%Y%m%d}.json").write_text(json.dumps(doc), encoding="utf8")
        env.evidence[KEY, due] = read_cycle(env.root, KEY, due, now=env.now)
        assert env.evidence[KEY, due]["countries"]["US"] == "待核实"
    for k in affected:
        policy = replace(initial.policy, target=k, operations=("rollback",))
        engine = Engine(env.store, env, env.capture, policy=policy)
        engine.tick()
        p = plan(api, k, "rollback")
        if unknown:
            assert not p["allowed"]
            break
        assert p["allowed"] and p["rollback_verified"], p["blockers"]
        confirm(api, p)
        engine.tick()
        assert env.rows[k].calendar
    assert env.writes[4:] == ([] if unknown else [(k, "rollback") for k in affected])


def test_interrupted_rollback_revokes_residual_disk_lease_before_recovery(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = transfer(env)
    request = plan(api, action="rollback")
    confirm(api, request)
    with env.store.db(write=True) as tx:
        tx.execute("UPDATE actions SET status='executing' WHERE id=?", (request["id"],))
    assert projection(env)["phase"] == "active"
    engine.recover()
    assert projection(env)["phase"] == "frozen"
    assert projection(env)["permit"] is None
    assert api.result("admin", request["id"])["status"] == "uncertain"
    assert env.writes == [(KEY, "takeover")]


@pytest.mark.parametrize("intent", ["dispatch", "rollback"])
def test_frozen_sp_change_does_not_hold_sb_hostage(tmp_path, intent):
    env = Sandbox(tmp_path)
    initial, api = transfer(env)
    sp = "ads-sp-morning"
    env.passed_days(sp)
    policy = replace(
        initial.policy, target=sp, pins={k: env.rows[k].fingerprint for k in (KEY, sp)}, operations=("pause",)
    )
    sp_engine = Engine(env.store, env, env.capture, policy=policy)
    sp_engine.tick()
    pause = plan(api, sp)
    assert pause["allowed"], pause["blockers"]
    confirm(api, pause)
    env.interrupt = "timeout"
    sp_engine.tick()
    env.interrupt = None
    assert api.result("admin", pause["id"])["status"] == "uncertain"
    assert not plan(api, sp)["allowed"]
    if intent == "dispatch":
        advance(env)
        sp_engine.tick()
    else:
        initial.tick()
        restore = plan(api, KEY, "rollback")
        assert restore["allowed"], restore["blockers"]
        assert confirm(api, restore)["status"] == "queued"
        initial.tick()
    assert env.writes == [(KEY, "takeover"), (sp, "pause"), (KEY, intent)]
    assert api.result("admin", pause["id"])["status"] == "uncertain"


@pytest.mark.parametrize("hour,count", [(1, 2), (9, 2), (15, 0)])
def test_resume_after_outage_business_calendar_and_no_duplicate(tmp_path, guard, hour, count):
    env = Sandbox(tmp_path)
    engine = switch_all(env)
    env.now = AT.replace(hour=hour) + DAY
    for key in ORDER:
        blank = env.cycle(BY_KEY[key], env.now.date() + DAY)
        env.evidence[key, AT.date()] = blank
    for _ in range(2):
        engine.tick()
    called = [k for k, op in env.writes if op == "dispatch"]
    assert len(called) == count
    assert all(k.endswith("-morning" if hour == 9 else "-us") for k in called)
    assert not any(r.enabled for k, r in env.rows.items() if k.endswith("-uk"))
    for k in called:
        assert guarded(env, k, guard) == 1
        with pytest.raises(guard.GuardError):
            guarded(env, k, guard)


def test_cross_midnight_under_real_guard_and_exhausted_retry_budget(tmp_path, guard):
    env = Sandbox(tmp_path)
    engine = switch_all(env)
    env.now = AT.replace(hour=23, minute=45)
    k = "ads-sb-us"
    env.evidence[k, env.now.date()] = env.cycle(BY_KEY[k], env.now.date() + DAY)
    engine.tick()
    start_id = projection(env, k)["permit"]["id"]
    for n in range(1, 4):
        engine.tick()
        assert projection(env, k)["permit"]["id"] == start_id
        assert guarded(env, k, guard) == n
        guard.finish(k, logs=env.root / "logs", attempt=n, success=False, now=env.now)
        env.now += timedelta(hours=1)
    engine.tick()
    with pytest.raises(guard.GuardError):
        guarded(env, k, guard)
    assert env.writes.count((k, "dispatch")) == 1
