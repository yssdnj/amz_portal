"""Only temporary ledgers, fake schedules and offline providers in this suite."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from backfill.store import PlanStore
from scheduler.evidence import BJ
from scheduler.repairs.catalog import eligibility, validate, describe, Problem
from scheduler.repairs.native import action
from scheduler.repairs.service import Repairs
from scheduler.repairs.store import Ledger


NOW = datetime(2026, 12, 15, 17, 30, tzinfo=BJ)
ADS = dict(key="ads-sp-us", country="US", dates=["2026-12-13"], contents=["reports"], budget=0)
OWNER, SESSION = "test-owner", "fake-session"


def windows(now=NOW):
    stamp = now.isoformat()
    row = dict(id="\\AmazonAdsApiDailySpSync", name="AmazonAdsApiDailySpSync", running=False,
               project_ids=["amazon_official_ads"], enabled=True, state="Ready", info_available=True,
               ads_key="ads-sp-us", retry_count=2, retry_interval="1 小时", schedule=["每日 21:00"],
               next_run=now.replace(hour=21).isoformat())
    return dict(available=True, supported=True, collected_at=stamp, groups=[
        dict(id="amazon_official_ads", name="Ads", tasks=[row])])


def test_calendar_timezone_selection_and_exact_whitelist():
    assert validate(ADS, NOW) == ADS
    assert describe("ads-sp-us", NOW.replace(hour=8))["latest"] == "2026-12-13"
    assert describe("ads-sp-uk", NOW.replace(hour=7))["latest"] == "2026-12-13"
    assert describe("ads-sp-uk", NOW.replace(hour=8))["latest"] == "2026-12-14"
    for key in ["ads-sp-morning", "ads-web", "product-refresh", "shell", "../ads-sp-us", None]:
        assert describe(key, NOW) is None
    validate(dict(ADS, key="weekly-us", contents=["weekly"], dates=["2026-12-07"]), NOW)
    validate(dict(ADS, key="sp-api-promotions", contents=["promotions"], dates=["2026-12-15"]), NOW)
    validate(dict(ADS, key="sp-api-influencer-amazon", contents=["logistics"], dates=[]), NOW)
    validate(dict(ADS, key="tiktok-market", contents=["products", "videos"]), NOW)
    validate(dict(ADS, key="selection-weekly", contents=["missing_nodes"], dates=[], budget=30), NOW)


@pytest.mark.parametrize("override", [
    dict(key="ads-web"), dict(country="UK"), dict(contents=["history", "history"]),
    dict(contents=["settings"]), dict(contents=[]), dict(dates=["2026-12-15"]),
    dict(dates=["2026-12-11", "2026-12-11"]), dict(dates=["20261210"]), dict(dates=[True]),
    dict(dates=["2026-10-30", "2026-12-10"]), dict(dates=[]), dict(budget=True), dict(budget=12),
    dict(key="weekly-uk", country="UK", contents=["weekly"], dates=["2026-12-14"]),
    dict(key="weekly-us", contents=["weekly"], dates=["2026-12-08"]),
    dict(key="sp-api-promotions", contents=["promotions"]), dict(key=["ads-sp-us"]),
    dict(key="selection-weekly", contents=["missing_nodes"], dates=[], budget=0),
    dict(key="selection-weekly", contents=["missing_nodes"], dates=[], budget=5001),
    dict(contents=[{"anything": 1}]), dict(command="powershell.exe"), dict(dates=["../../file"]),
])
def test_deny_invalid_and_overbroad_parameters(override):
    with pytest.raises(Problem):
        validate({**ADS, **override}, NOW)


def test_registration_cannot_be_borrowed_or_overlap():
    snap = windows()
    assert not eligibility(ADS["key"], snap, NOW, busy=False)
    assert eligibility(ADS["key"], snap, NOW, busy=True)
    assert eligibility(ADS["key"], snap, NOW, busy=None)
    assert eligibility(ADS["key"], snap, NOW + timedelta(minutes=4), busy=False)
    groups = snap["groups"]
    row = groups[0]["tasks"][0]
    for change in [dict(ads_key=None), dict(id="\\fake\\AmazonAdsApiDailySpSync"), dict(state="Running"),
                   dict(enabled=False), dict(next_run=(NOW + timedelta(minutes=2)).isoformat())]:
        alt = dict(snap, groups=[dict(groups[0], tasks=[dict(row, **change)])])
        assert eligibility(ADS["key"], alt, NOW, busy=False)
    groups[0]["tasks"].append(deepcopy(row))
    assert eligibility(ADS["key"], snap, NOW, busy=False)


def extra_window(key, schedule, *, now=NOW, **change):
    from scheduler.repairs.catalog import CATALOG
    spec = CATALOG[key]
    row = dict(id=spec.registration, name=spec.registration.split("\\")[-1], country=spec.country,
               project_ids=[spec.project], state="Ready", running=False, enabled=True, info_available=True,
               schedule=schedule, repair_key=key, next_run=(now + timedelta(days=1)).isoformat())
    return dict(available=True, collected_at=now.isoformat(),
                groups=[dict(id=spec.project, tasks=[dict(row, **change)])])


def test_weekly_only_exempts_verified_wakeup():
    key = "weekly-uk"
    soon = (NOW + timedelta(minutes=2)).isoformat()
    def check(**changes):
        snap = extra_window(key, ["每周五 03:00", "每 5 分钟"], next_run=soon)
        snap["groups"][0]["tasks"][0].update(changes)
        return eligibility(key, snap, NOW, busy=False)
    assert not check()
    for change in (dict(country="US"), dict(product="SP"), dict(schedule=["按需触发"]),
                   dict(schedule=["每周五 03:00（触发器已禁用）", "每 5 分钟"]), dict(next_run=None),
                   dict(schedule=["每周五 03:00"]), dict(repair_key=None), dict(repair_key="weekly-us"),
                   dict(state="Disabled")):
        assert check(**change)


@pytest.mark.parametrize("hour,minute", [(2, 30), (3, 20), (3, 45), (3, 52), (4, 10)])
def test_weekly_protects_all_automatic_retries(hour, minute):
    key = "weekly-uk"
    now = NOW.replace(day=18, hour=hour, minute=minute)
    snap = extra_window(key, ["每周五 03:00", "每 5 分钟"], now=now, next_run=(now + timedelta(minutes=3)).isoformat())
    assert eligibility(key, snap, now, busy=False)


def test_protect_today_promotions_before_due_and_startup():
    key = "sp-api-promotions"
    for hour, minute in ((9, 12), (16, 10), (16, 35), (16, 59), (17, 1)):
        now = NOW.replace(hour=hour, minute=minute)
        reason = eligibility(key, extra_window(key, ["每日 16:30"], now=now), now, busy=False)
        assert bool(reason) == (hour < 17)


def test_registration_rechecked_on_confirm_even_if_borrowed_name_matches(env):
    plan = preview(env)
    row = env.source["groups"][0]["tasks"][0]
    row.update(product="SB", country="UK")
    with pytest.raises(Problem):
        confirm(env, plan)
    assert not env.queue


@pytest.mark.parametrize("minutes", [40, 90, 105])
def test_reserve_advertising_report_time_for_automatic_runs(minutes):
    snap = windows()
    snap["groups"][0]["tasks"][0]["next_run"] = (NOW + timedelta(minutes=minutes)).isoformat()
    assert eligibility("ads-sp-us", snap, NOW, busy=False)


class Offline:
    def __init__(self):
        self.scope = "opaque-secret"
        self.state = "ready"
        self.executed = []
        self.outcome = "succeeded"
        self.notes = []
        self.version = 1

    def preview(self, selection, root, now):
        items, private = [], []
        for d in selection["dates"] or [""]:
            for c in selection["contents"]:
                items.append(dict(date=d, content=c, note="原记录核对结果", state=self.state))
                private.append(dict(date=d, content=c, fingerprint=self.scope + str(self.version)))
        return dict(items=items, disclosure=["仅使用已选业务数据"], binding=dict(items=private))

    def execute(self, selection, root, now, binding):
        self.executed.append((deepcopy(selection), binding))
        return dict(state=self.outcome, note="已在本地核对完成")

    def invoke(self, verb, selection, *, expected=None, **kwargs):
        return action(self, verb, selection, Path("."), NOW, expected=expected)


def test_native_verifies_fixed_single_scope_and_does_not_leak():
    backend = Offline()
    selection = dict(ADS, contents=["history", "reports"])
    reply = backend.invoke("preview", selection)
    assert backend.scope not in str(reply)
    assert len(reply["items"]) == 2
    token = reply["items"][1]["digest"]
    backend.version += 1
    assert backend.invoke("execute", ADS, expected=token)["state"] == "needs_review"
    assert backend.executed == []
    backend.version -= 1
    backend.state = "skip"
    assert backend.invoke("execute", ADS, expected=token)["state"] == "skipped"
    backend.state = "ready"
    assert backend.invoke("execute", ADS, expected=token)["state"] == "succeeded"
    assert backend.executed[0][0] == ADS
    assert backend.scope in str(backend.executed[0][1])
    with pytest.raises(ValueError):
        backend.invoke("execute", selection, expected=token)


@pytest.fixture
def env(tmp_path):
    clock, queue = [NOW], []
    backend = Offline()
    source = windows()
    legacy = PlanStore(tmp_path / "jobs.sqlite3", clock=lambda: clock[0])
    ledger = Ledger(legacy.path)
    srv = Repairs(ledger, backend.invoke, lambda key, now: eligibility(key, source, now, busy=False),
                  clock=lambda: clock[0], dispatch=queue.append, pause=lambda seconds: None)
    return SimpleNamespace(api=srv, legacy=legacy, clock=clock, source=source, queue=queue, backend=backend)


def preview(e, **extra):
    return e.api.preview(OWNER, SESSION, dict(ADS, **extra))


def confirm(e, plan, phrase="Confirm"):
    return e.api.confirm(OWNER, SESSION, plan["plan_id"], phrase)


def test_only_preview_until_exact_confirm_and_replay_once(env):
    plan = preview(env)
    assert plan["can_execute"] and env.queue == []
    assert "digest" not in str(plan) and env.backend.scope not in str(plan)
    for phrase in ("confirm", "Confirm ", True, ""):
        with pytest.raises(Problem):
            confirm(env, plan, phrase)
    for owner, session in [("other", SESSION), (OWNER, "another")]:
        with pytest.raises(Problem):
            env.api.confirm(owner, session, plan["plan_id"], "Confirm")
    assert not env.queue
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: confirm(env, plan), range(2)))
    assert results[0]["run_id"] == results[1]["run_id"] and len(env.queue) == 1
    assert env.backend.executed == []
    env.queue[0]()
    run, = env.api.history()["runs"]
    assert run["status"] == "succeeded" and len(env.backend.executed) == 1
    assert env.backend.scope not in json.dumps(run)
    assert confirm(env, plan)["status"] == "succeeded" and len(env.queue) == 1


def test_conflict_expired_busy_skip_and_writes_off(env):
    plan = preview(env)
    env.clock[0] += timedelta(minutes=10)
    with pytest.raises(Problem):
        confirm(env, plan)
    env.clock[0] = NOW
    for state in ("skip", "blocked"):
        env.backend.state = state
        result = preview(env)
        assert result["plan_id"] is None and not result["can_execute"]
    env.backend.state = "ready"
    plan = preview(env)
    env.source["groups"][0]["tasks"][0].update(running=True, state="Running")
    with pytest.raises(Problem):
        confirm(env, plan)
    assert not preview(env)["can_execute"] and not env.queue and not env.backend.executed


def test_stop_queued_and_keep_one_slot(env):
    first, second = preview(env), preview(env)
    run = confirm(env, first)
    with pytest.raises(Problem):
        confirm(env, second)
    with pytest.raises(Problem):
        env.api.cancel("other", SESSION, run["run_id"])
    env.api.cancel(OWNER, SESSION, run["run_id"])
    env.queue[0]()
    assert not env.backend.executed and env.api.history()["runs"][0]["status"] == "cancelled"
    assert confirm(env, second)["status"] == "queued"


@pytest.mark.parametrize("outcome", ["needs_review", "failed"])
def test_stop_after_first_failure_does_not_replay(env, outcome):
    env.backend.outcome = outcome
    result = preview(env, contents=["history", "reports"])
    confirm(env, result)
    env.queue[0]()
    assert len(env.backend.executed) == 1
    record = env.api.history()["runs"][0]
    assert record["status"] == outcome
    assert record["items"][1]["state"] == "cancelled"


def test_content_or_concurrent_source_drift_does_not_start(env):
    plan = preview(env)
    confirm(env, plan)
    env.backend.version += 1
    env.queue[0]()
    assert not env.backend.executed and env.api.history()["runs"][0]["status"] == "needs_review"


def test_conflict_with_legacy_queue(env):
    plan = preview(env)
    with env.legacy._connection(write=True) as db:
        stamp = NOW.isoformat()
        db.execute("INSERT INTO plans VALUES(?,?,?,?,?,?)", ("legacy", "other", "ads-sp-uk", "{}", stamp, stamp))
        db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)", ("old", "legacy", "running", "{}", 1, stamp, stamp))
    with pytest.raises(Problem):
        confirm(env, plan)
    assert not env.queue


def test_legacy_queue_cannot_jump_new_job_or_vice_versa(env):
    from backfill.store import StoreError
    from test_backfill_store import preview as old_preview
    plan = preview(env)
    old = env.legacy.create_plan("primary", "ads-sp-us",
                                 dict(old_preview(), checked_at_utc="2026-12-15T09:30:00Z"))
    confirm(env, plan)
    with pytest.raises(StoreError, match="BACKFILL_BUSY"):
        env.legacy.confirm(old["plan_id"], owner="primary", text="Confirm")
    env.queue[0]()
    assert env.legacy.confirm(old["plan_id"], owner="primary", text="Confirm")["status"] == "queued"
    assert not preview(env)["can_execute"]


def test_orphan_never_replays_and_keeps_live_child_slot(env, monkeypatch):
    from scheduler.repairs import store
    run = confirm(env, preview(env))
    ledger = env.api.ledger
    _, items, _ = ledger.current(run["run_id"])
    items[0]["state"] = "running"
    ledger.progress(run["run_id"], "running", items, "进行中", NOW)
    with ledger._db(write=True) as db:
        db.execute("UPDATE scheduler_repairs SET started=0")
    child = SimpleNamespace(info=dict(name="python.exe"), cmdline=lambda: ["native.py", "--run-id", run["run_id"]])
    monkeypatch.setattr(store.psutil, "process_iter", lambda fields: [child])
    assert env.api.history()["active"] == run["run_id"]
    monkeypatch.setattr(store.psutil, "process_iter", lambda fields: [])
    record = env.api.history()["runs"][0]
    assert record["status"] == record["items"][0]["state"] == "needs_review"
    assert not env.backend.executed and not env.api.history()["active"]


def test_store_failure_at_worker_exit_can_recover_under_same_pid(env, monkeypatch):
    first = confirm(env, preview(env))
    ledger = env.api.ledger
    with monkeypatch.context() as broken:
        def unavailable(*args, **kwargs):
            raise Problem("测试暂不可用", 503)
        broken.setattr(ledger, "current", unavailable)
        broken.setattr(ledger, "progress", unavailable)
        env.queue.pop()()
        assert ledger.history()["active"] == first["run_id"]
    # The next request opens another Ledger on the same path.
    env.api.ledger = Ledger(ledger.path)
    history = env.api.history()
    assert history["active"] is None and history["runs"][0]["status"] == "needs_review"
    assert history["runs"][0]["run_id"] == first["run_id"]
    assert preview(env)["can_execute"] and not env.backend.executed


def test_guard_rechecked_after_queueing_and_between_dates(env):
    dates = ["2026-12-10", "2026-12-11", "2026-12-12"]
    pauses = []
    def tick(seconds):
        pauses.append(seconds)
        if sum(pauses) >= 300:
            env.source["groups"][0]["tasks"][0]["running"] = True
    env.api.pause = tick
    confirm(env, preview(env, dates=dates))
    env.queue.pop()()
    assert [entry[0]["dates"][0] for entry in env.backend.executed] == dates[:2]
    assert sum(pauses) == 300
    assert env.api.history()["runs"][0]["status"] == "needs_review"


def test_cancel_during_guard_and_failed_dispatch(env):
    run = confirm(env, preview(env))
    def cancel_while_checking(*args):
        env.api.cancel(OWNER, SESSION, run["run_id"])
    env.api.guard = cancel_while_checking
    env.queue.pop()()
    assert not env.backend.executed
    assert env.api.history()["runs"][0]["status"] == "cancelled"
    env.api.guard = lambda *args: None
    env.api.dispatch = lambda work: 1 / 0
    with pytest.raises(Problem):
        confirm(env, preview(env))
    assert not env.api.history()["active"]
    assert env.api.history()["runs"][0]["status"] == "needs_review"


def test_truncated_or_extra_unsafe_result_cannot_form_plan(env):
    valid = env.backend.invoke("preview", ADS)
    row, = valid["items"]
    for bad in [[], [row, row], [dict(row, content="profile")], [dict(row, digest=None)],
                [dict(row, note="Bearer AAAAAAAAAAAAAA")], [dict(row, note="432-7654321-7654321")]]:
        env.api.invoke = lambda *args: dict(valid, items=bad)
        with pytest.raises(Problem):
            preview(env)
    assert not env.queue


def test_discrete_dates_are_sorted_and_never_auto_expanded(env):
    record = preview(env, dates=["2026-12-11", "2026-12-08"])
    assert [v["date"] for v in record["items"]] == ["2026-12-08", "2026-12-11"]
    confirm(env, record)
    env.queue.pop()()
    assert [call[0]["dates"] for call in env.backend.executed] == [["2026-12-08"], ["2026-12-11"]]
