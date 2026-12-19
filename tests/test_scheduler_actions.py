from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest
from scheduler_samples import AT, KEY, Sandbox

from scheduler.actions import Actions, Conflict, Policy
from scheduler.engine import Engine
from scheduler.overview import BY_KEY

WHO = ("admin", "session-1")


def setup(env, key=KEY, *, managed=True, operations=("pause", "resume"), **options):
    policy = (
        Policy(
            target=key,
            pins={key: env.rows[key].fingerprint},
            operations=operations,
            until=(env.now + timedelta(days=10)).isoformat(),
            **options,
        )
        if managed
        else Policy()
    )
    engine = Engine(env.store, env, env.capture, policy=policy)
    env.passed_days(key)
    engine.tick()
    return engine, Actions(env.store, env.capture, lambda: env.now)


def plan(api, key=KEY, action="pause"):
    return api.preview(*WHO, key, action, "维护时段核对")


def confirm(api, p, who=WHO):
    return api.confirm(*who, p["id"], p["token"], p["version"])


def test_shadow_never_writes_native_even_if_all_checks_pass(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = setup(env, managed=False)
    p = plan(api)
    assert not p["allowed"] and p["blockers"] and not p["token"]
    assert p["before_enabled"] is True and p["after_enabled"] is False
    assert any("飞书" in s for s in p["impacts"])
    with pytest.raises(Conflict):
        confirm(api, p)
    engine.tick()
    assert not env.writes


def test_controller_session_expiry_and_replay(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = setup(env)
    p = plan(api)
    assert p["allowed"], p["blockers"]
    for who in (("other", "session-1"), ("admin", "other")):
        with pytest.raises(Conflict):
            confirm(api, p, who)
    for wrong in ({"token": "deadbeef"}, {"version": 2}):
        with pytest.raises(Conflict):
            confirm(api, {**p, **wrong})
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert {x["id"] for x in pool.map(lambda _: confirm(api, p), range(4))} == {p["id"]}
    assert not env.writes
    engine.tick()
    assert env.writes == [(KEY, "pause")]
    assert confirm(api, p)["status"] == "succeeded"
    assert api.result("admin", p["id"])["status"] == "succeeded"
    engine.tick()
    assert len(env.writes) == 1
    assert not plan(api, KEY, "resume")["allowed"]  # no isolated catch-up approval


def test_reject_expired_confirmation_and_recheck_on_worker(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = setup(env)
    p = plan(api)
    env.now += timedelta(seconds=121)
    with pytest.raises(Conflict):
        confirm(api, p)
    p = plan(api)
    env.rows[KEY] = replace(env.rows[KEY], fingerprint="b" * 64)
    with pytest.raises(Conflict):
        confirm(api, p)
    env.rows[KEY] = replace(env.rows[KEY], fingerprint="a" * 64)
    p = plan(api)
    assert confirm(api, p)["status"] == "queued"
    env.busy.add("sb-sync")
    engine.tick()
    assert api.result("admin", p["id"])["status"] == "rejected" and not env.writes


@pytest.mark.parametrize(
    "cause", ["backfill", "offline", "busy", "late", "uk", "invalid", "scope", "retry", "late_heartbeat"]
)
def test_block_reasons(tmp_path, cause):
    env = Sandbox(tmp_path)
    engine, api = setup(env)
    if cause == "backfill":
        env.pending = True
    elif cause == "offline":
        env.online = False
    elif cause == "busy":
        env.busy.add("sb-morning")
    elif cause == "late":
        env.now = env.now.replace(hour=15, minute=31)
        engine.tick()
    elif cause == "uk":
        env.rows["ads-sb-uk"] = replace(env.rows["ads-sb-uk"], enabled=True, state="Ready")
    elif cause == "invalid":
        env.rows[KEY] = replace(env.rows[KEY], valid=False)
    elif cause == "scope":
        env.rows["ads-sb-us"] = replace(env.rows["ads-sb-us"], fingerprint="f" * 64)
    elif cause == "retry":
        env.rows["ads-sb-us"] = replace(env.rows["ads-sb-us"], result=1, next=AT + timedelta(minutes=20))
    elif cause == "late_heartbeat":
        env.now += timedelta(seconds=181)
    p = plan(api)
    assert not p["allowed"] and p["blockers"]
    assert not plan(api, "ads-sp-us")["allowed"]
    assert not plan(api, "ads-sb-uk", "resume")["allowed"]
    assert not env.writes


@pytest.mark.parametrize("failure", ["timeout", "bad_read", "side_effect"])
def test_uncertain_change_is_never_retried(tmp_path, failure):
    env = Sandbox(tmp_path)
    engine, api = setup(env)
    p = plan(api)
    confirm(api, p)
    env.interrupt = failure
    engine.tick()
    assert api.result("admin", p["id"])["status"] == "uncertain"
    env.interrupt = None
    engine.tick()
    assert len(env.writes) == 1
    with env.store.db() as db:
        assert env.store.binding(db, KEY).frozen
    assert not plan(api, KEY, "resume")["allowed"]


def test_resume_only_own_pause_in_safe_window(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = setup(env, resume_verified=True)
    assert not plan(api, KEY, "resume")["allowed"]
    p = plan(api)
    confirm(api, p)
    engine.tick()
    env.now = env.now.replace(hour=15, minute=5)
    engine.tick()
    p = plan(api, KEY, "resume")
    assert p["allowed"], p["blockers"]
    confirm(api, p)
    engine.tick()
    assert env.writes == [(KEY, "pause"), (KEY, "resume")]
    assert env.rows[KEY].enabled
    assert api.result("admin", p["id"])["status"] == "succeeded"


def test_interrupted_ledger_change_and_old_queue_fail_closed(tmp_path):
    env = Sandbox(tmp_path)
    engine, api = setup(env)
    p = plan(api)
    confirm(api, p)
    with env.store.db(write=True) as tx:
        tx.execute("UPDATE actions SET status='executing' WHERE id=?", (p["id"],))
    engine.recover()
    assert api.result("admin", p["id"])["status"] == "uncertain"
    assert not env.writes


@pytest.mark.parametrize("product", ["sp", "sb"])
def test_resume_paused_morning_needs_definitive_prior_sync(tmp_path, product):
    key = f"ads-{product}-morning"
    env = Sandbox(tmp_path)
    engine, api = setup(env, key, resume_verified=True)
    confirm(api, plan(api, key))
    engine.tick()
    # A same-window undo is possible after the day already has its receipt.
    assert plan(api, key, "resume")["allowed"]
    env.now = AT + timedelta(days=1, hours=3)
    day = env.now.date() - timedelta(days=1)
    env.evidence[key, day] = {
        "execution": "未触发",
        "delivery": "未生成",
        "attempts": [],
        "data": "证据不足",
        "issues": [],
        "days": [],
    }
    sync = f"ads-{product}-us"
    task = BY_KEY[sync]
    native = env.rows[sync]
    env.rows[sync] = replace(native, last=native.next, next=native.next + timedelta(days=1))
    evidence = env.cycle(task, day)
    evidence["data"] = "待核验"
    env.evidence[sync, day] = evidence
    engine.tick()
    preview = plan(api, key, "resume")
    assert preview["allowed"], preview["blockers"]
    evidence["attempts"][-1]["finished"] = None
    assert not plan(api, key, "resume")["allowed"]
    evidence["attempts"][-1]["finished"] = env.now.isoformat()
    confirm(api, plan(api, key, "resume"))
    engine.tick()
    assert env.writes == [(key, "pause"), (key, "resume")]


def test_disabled_us_has_explicit_skip_from_authenticated_morning(tmp_path):
    env = Sandbox(tmp_path)
    env.rows["ads-sb-us"] = replace(env.rows["ads-sb-us"], enabled=False, state="Disabled", next=None)
    record = env.cycle(BY_KEY[KEY], AT.date() - timedelta(days=1))
    record.update(countries={"US": "已跳过", "UK": "已跳过"}, data="证据不足", days=[])
    env.evidence[KEY, AT.date() - timedelta(days=1)] = record
    assert env.capture().finished("SB")
    env.rows["ads-sb-us"] = replace(env.rows["ads-sb-us"], enabled=True, state="Ready")
    assert not env.capture().finished("SB")


@pytest.mark.parametrize("us,uk", [("待核验", "已跳过"), ("完整", "证据不足"), ("已跳过", "完整")])
def test_delivered_report_cannot_hide_missing_country_evidence(tmp_path, us, uk):
    env = Sandbox(tmp_path)
    day = AT.date() - timedelta(days=1)
    record = env.cycle(BY_KEY[KEY], day)
    record.update(countries={"US": us, "UK": uk}, data="有缺口")
    env.evidence[KEY, day] = record
    assert not env.capture().finished("SB")
