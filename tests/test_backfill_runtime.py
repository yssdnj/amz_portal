from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
from threading import Event as ThreadEvent
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backfill.bridge import BridgeClient, BridgeError
from backfill.catalog import task_for
from backfill.runtime import BackfillRuntime, ProcessInspector
from backfill.store import PlanStore
from backfill.worker import main


DAY = "2026-11-20"
STAMP = "2026-11-23T04:00:00Z"
DIGEST = sha256(b"frozen").hexdigest()
RECORD = "12345678-1234-1234-1234-123456789abc"


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 11, 23, 4, tzinfo=timezone.utc)
        self.sleeps = []
        self.after_sleep = None

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)
        if self.after_sleep:
            self.after_sleep()


def envelope(task=None, dates=(DAY,), operation="reports", state=None):
    task = task or task_for("ads-sp-us", Path("D:/unused"), {})
    step = {"operation": operation, "dates": list(dates)}
    if state:
        step["state"] = state
    return {
        "protocol": 1, "task_key": task.key, "checked_at_utc": STAMP,
        "days": [{"date": day, "state": "partial"} for day in dates],
        "steps": [step], "disclosure": [], "scope_digest": DIGEST,
        "private_scope": {"identities": [
            {"product": task.product, "country": task.country,
             "profile_id": task.profile_id, "date": day,
             "report_key": operation, "report_id": "original-report"}
            for day in dates
        ]}, "error_codes": [],
    }


class FakeBridge:
    def __init__(self, task):
        self.task = task
        self.calls = []
        self.completed = set()
        self.protocol = True
        self.execute_state = "succeeded"
        self.after_execute = None
        self.mutate_verify = None

    def check_protocol(self, task):
        self.calls.append(("self-check", task.key))
        return self.protocol

    def preview(self, task, dates, *, now_utc):
        raise AssertionError("Runtime must use scoped verify, not a new monthly plan")

    def verify(self, task, step, *, run_id, private_scope):
        self.calls.append(("verify", deepcopy(step), deepcopy(private_scope)))
        done = all((step["operation"], day) in self.completed for day in step["dates"] or [None])
        reply = envelope(task, tuple(step["dates"]), step["operation"], "succeeded" if done else "failed")
        reply["scope_digest"] = sha256(str(len(self.completed)).encode()).hexdigest()
        reply["private_scope"] = deepcopy(private_scope)
        if self.mutate_verify:
            self.mutate_verify(reply, done)
        return reply

    def execute(self, task, step, *, run_id, private_scope):
        self.calls.append(("execute", deepcopy(step), deepcopy(private_scope)))
        if self.execute_state == "succeeded":
            self.completed.update((step["operation"], day) for day in step["dates"] or [None])
        if self.after_execute:
            self.after_execute()
        reply = envelope(task, tuple(step["dates"]), step["operation"], self.execute_state)
        reply["private_scope"] = deepcopy(private_scope)
        return reply


class FakeScheduler:
    def __init__(self, task):
        self.task = task
        self.running = False
        self.available = True
        self.calls = 0

    def snapshot(self):
        self.calls += 1
        return {"supported": True, "available": self.available, "groups": [
            {"id": self.task.project_id, "tasks": [
                {"id": self.task.task_id, "project_ids": [self.task.project_id],
                 "state": "Running" if self.running else "Disabled",
                 "running": self.running, "info_available": True, "enabled": False}
            ]}
        ]}


class FakeInspector:
    def __init__(self):
        self.processes = {}
        self.busy = False
        self.current_pid = 101

    def current(self):
        return deepcopy(self.processes.get(self.current_pid))

    def inspect(self, pid):
        return self.processes.get(pid)

    def sync_busy(self, task):
        return self.busy


@pytest.fixture
def rig(tmp_path):
    clock = FakeClock()
    store = PlanStore(tmp_path / "runtime" / "jobs.sqlite3", clock=clock)
    task = task_for("ads-sp-us", tmp_path, {})
    bridge, scheduler, inspector = FakeBridge(task), FakeScheduler(task), FakeInspector()
    launches = []

    def launch(argv, **kwargs):
        launches.append((argv, kwargs))
        inspector.processes[101] = {"pid": 101, "created_at_utc": STAMP,
                                    "cmdline": argv, "cwd": str(Path(__file__).resolve().parents[1]),
                                    "executable": sys.executable}
        return SimpleNamespace(pid=101)

    runtime = BackfillRuntime(store=store, catalog=lambda key: task, bridge=bridge,
                              scheduler=scheduler, process_inspector=inspector,
                              clock=clock, sleeper=clock.sleep, launch_worker=launch)
    return SimpleNamespace(**locals())


def queue(rig, dates=(DAY,), operations=("reports",)):
    preview = envelope(rig.task, dates)
    preview["steps"] = [
        {"operation": operation, "dates": list(dates[offset:offset + 2])}
        for offset in range(0, len(dates), 2) for operation in operations
    ]
    preview["private_scope"]["identities"] = [
        {**identity, "report_key": operation}
        for identity in preview["private_scope"]["identities"] for operation in operations
    ]
    plan = rig.store.create_plan("primary", rig.task.key, preview)
    run = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    rig.runtime.start_once(run["run_id"])
    return run["run_id"]


def executions(rig):
    return [call[1] for call in rig.bridge.calls if call[0] == "execute"]


def test_second_batch_waits_300_seconds(rig):
    run_id = queue(rig, ("2026-11-18", "2026-11-19", DAY), ("reports", "history"))
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "succeeded"
    assert result["completed_dates"] == ["2026-11-18", "2026-11-19", DAY]
    assert sum(rig.clock.sleeps) == 300
    assert max(rig.clock.sleeps) <= 10
    assert [step["operation"] for step in executions(rig)] == ["reports", "history", "reports", "history"]
    assert all(step["expected_digest"] == DIGEST for step in executions(rig))
    assert rig.scheduler.calls >= 4
    assert sum(event["code"] == "WORKER_HEARTBEAT" for event in result["events"]) >= 30


def test_failure_stops_future_steps(rig):
    run_id = queue(rig, operations=("reports", "history"))
    rig.bridge.execute_state = "failed"
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "failed"
    assert len(executions(rig)) == 1
    assert not rig.clock.sleeps


def test_cancel_preserves_current_step(rig):
    run_id = queue(rig, operations=("reports", "history"))
    rig.bridge.after_execute = lambda: rig.store.cancel_after_current(run_id)
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "cancelled" and result["cancel_requested"]
    assert len(executions(rig)) == 1
    assert len([call for call in rig.bridge.calls if call[0] == "verify"]) == 2
    assert result["completed_dates"] == []  # History is still missing.
    assert any(event["code"] == "STEP_SUCCEEDED" for event in result["events"])


def test_cancel_during_wait_stops_without_clearing_intent(rig):
    run_id = queue(rig, ("2026-11-18", "2026-11-19", DAY))
    rig.clock.after_sleep = lambda: rig.store.cancel_after_current(run_id)
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "cancelled"
    assert rig.store.get_run(run_id)["cancel_requested"]
    assert len(executions(rig)) == 1 and sum(rig.clock.sleeps) == 10


def test_batch_wait_uses_elapsed_time_instead_of_fixed_sleep(rig):
    run_id = queue(rig, ("2026-11-18", "2026-11-19", DAY))

    def elapsed_elsewhere():
        rig.clock.now += timedelta(seconds=290)
        rig.clock.after_sleep = None

    rig.clock.after_sleep = elapsed_elsewhere
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "succeeded"
    assert rig.clock.sleeps == [10]
    assert rig.clock.now == datetime(2026, 11, 23, 4, 5, tzinfo=timezone.utc)


def test_heartbeat_continues_while_current_execution_is_blocked(rig, monkeypatch):
    import backfill.runtime as module

    reached = ThreadEvent()
    executing = ThreadEvent()
    intervals = []

    class VirtualHeartbeat:
        def __init__(self):
            self.stopped = ThreadEvent()

        def wait(self, seconds):
            assert executing.wait(2)
            intervals.append(seconds)
            if len(intervals) <= 2:
                rig.clock.now += timedelta(seconds=seconds)
                return False
            reached.set()
            return self.stopped.wait(2)

        def set(self):
            self.stopped.set()

    monkeypatch.setattr(module, "Event", VirtualHeartbeat)
    run_id = queue(rig)

    def blocked_execution():
        executing.set()
        assert reached.wait(2), "heartbeat stopped during execute"

    rig.bridge.after_execute = blocked_execution
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "succeeded" and intervals[:3] == [10, 10, 10]
    stamps = [event["created_at_utc"] for event in result["events"] if event["code"] == "WORKER_HEARTBEAT"]
    assert "2026-11-23T04:00:10Z" in stamps and "2026-11-23T04:00:20Z" in stamps


def test_automatic_sync_already_completed_scope_is_skipped(rig):
    run_id = queue(rig)
    rig.bridge.completed.add(("reports", DAY))
    rig.runtime.run_queue(run_id)
    assert not executions(rig)
    assert rig.store.get_run(run_id)["status"] == "succeeded"


def test_new_candidates_cannot_expand_scope(rig):
    run_id = queue(rig)

    def expand(reply, done):
        reply["private_scope"]["record_ids"] = [RECORD]

    rig.bridge.mutate_verify = expand
    rig.runtime.run_queue(run_id)
    assert not executions(rig)
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert rig.store.get_run(run_id)["error_codes"] == ["SCOPE_CHANGED"]


def test_changed_original_report_id_is_blocked(rig):
    run_id = queue(rig)
    rig.bridge.mutate_verify = lambda reply, done: reply["private_scope"]["identities"][0].update(report_id="replacement")
    rig.runtime.run_queue(run_id)
    assert not executions(rig)
    assert rig.store.get_run(run_id)["error_codes"] == ["SCOPE_CHANGED"]


def test_completed_result_cannot_substitute_new_records(rig):
    run_id = queue(rig)
    rig.bridge.completed.add(("reports", DAY))
    rig.bridge.mutate_verify = lambda reply, done: reply["private_scope"].update(record_ids=[RECORD])
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert not executions(rig)


def test_narrowed_records_are_the_only_records_sent_to_execute(rig):
    rig.task = task_for("sp-api-influencer-amazon", rig.store.path.parent, {})
    rig.bridge.task = rig.task
    rig.scheduler.task = rig.task
    rig.runtime.catalog = lambda key: rig.task
    payload = envelope(rig.task, (), "influencer")
    other = "12345678-1234-1234-1234-123456789abd"
    payload["private_scope"] = {"record_ids": [RECORD, other], "records": [
        {"record_id": record, "version": 1, "identity_digest": DIGEST} for record in (RECORD, other)
    ]}
    plan = rig.store.create_plan("primary", rig.task.key, payload)
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]
    rig.runtime.start_once(run_id)

    def narrow(reply, done):
        reply["private_scope"] = {"record_ids": [RECORD], "records": [
            {"record_id": RECORD, "version": 1, "identity_digest": DIGEST}
        ]}

    rig.bridge.mutate_verify = narrow
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "succeeded"
    call = next(call for call in rig.bridge.calls if call[0] == "execute")
    assert call[2]["record_ids"] == [RECORD]


@pytest.mark.parametrize("completed", [False, True])
def test_retained_record_id_cannot_drop_approved_version_guard(rig, completed):
    payload = envelope(rig.task)
    payload["private_scope"].update(record_ids=[RECORD], records=[
        {"record_id": RECORD, "version": 1, "identity_digest": DIGEST}
    ])
    plan = rig.store.create_plan("primary", rig.task.key, payload)
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]
    rig.runtime.start_once(run_id)
    if completed:
        rig.bridge.completed.add(("reports", DAY))
    rig.bridge.mutate_verify = lambda reply, done: reply["private_scope"].pop("records", None)
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "needs_review"
    assert result["error_codes"] == ["SCOPE_CHANGED"]
    assert not executions(rig)


def test_created_report_id_is_accepted_only_for_frozen_creation_permission(rig):
    payload = envelope(rig.task)
    identity = payload["private_scope"]["identities"][0]
    identity.pop("report_id")
    identity["request_hash"] = DIGEST
    payload["private_scope"]["creation_permissions"] = [DIGEST]
    plan = rig.store.create_plan("primary", rig.task.key, payload)
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]
    rig.runtime.start_once(run_id)

    def report_created(reply, done):
        if done:
            reply["private_scope"]["identities"][0]["report_id"] = "new-authorized-report"
            reply["private_scope"]["creation_permissions"] = []

    rig.bridge.mutate_verify = report_created
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "succeeded"


def created_report_flow(rig):
    payload = envelope(rig.task)
    identity = payload["private_scope"]["identities"][0]
    identity.pop("report_id")
    identity.update(report_key="campaigns", request_hash=DIGEST)
    payload["private_scope"]["creation_permissions"] = [DIGEST]
    payload["steps"].append({"operation": "history", "dates": [DAY]})
    plan = rig.store.create_plan("primary", rig.task.key, payload)
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]

    def observe_created_id(reply, done):
        if ("reports", DAY) in rig.bridge.completed:
            reply["private_scope"]["identities"][0]["report_id"] = "verified-first-report"
            reply["private_scope"]["creation_permissions"] = []

    rig.bridge.mutate_verify = observe_created_id
    rig.runtime.start_once(run_id)
    return run_id, payload, observe_created_id


def test_verified_first_report_binding_reaches_incomplete_history(rig):
    run_id, approved, _ = created_report_flow(rig)
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "succeeded"
    history = next(call for call in rig.bridge.calls if call[0] == "execute" and call[1]["operation"] == "history")
    assert history[2]["identities"][0]["report_id"] == "verified-first-report"
    assert history[2]["creation_permissions"] == []
    reopened = PlanStore(rig.store.path, clock=rig.clock)
    private = reopened.get_private_run(run_id)
    assert private["private_scope"] == approved["private_scope"]
    assert private["report_bindings"] == [{**approved["private_scope"]["identities"][0], "report_id": "verified-first-report"}]
    assert "report_bindings" not in reopened.get_run(run_id)


def test_report_binding_survives_worker_loss_for_readonly_recovery(rig):
    run_id, approved, observe = created_report_flow(rig)

    def lose_worker_before_history(reply, done):
        observe(reply, done)
        if reply["steps"][0]["operation"] == "history":
            raise RuntimeError("inert worker loss")

    rig.bridge.mutate_verify = lose_worker_before_history
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert len(executions(rig)) == 1
    rig.inspector.processes.clear()
    reopened = PlanStore(rig.store.path, clock=rig.clock)
    rig.bridge.mutate_verify = observe
    recovered = BackfillRuntime(store=reopened, catalog=lambda key: rig.task, bridge=rig.bridge,
        scheduler=rig.scheduler, process_inspector=rig.inspector, clock=rig.clock,
        sleeper=rig.clock.sleep, launch_worker=rig.launch)
    recovered.reconcile()
    assert reopened.get_run(run_id)["status"] == "partial"
    assert reopened.get_private_run(run_id)["private_scope"] == approved["private_scope"]
    history = [call for call in rig.bridge.calls if call[0] == "verify" and call[1]["operation"] == "history"][-1]
    assert history[2]["identities"][0]["report_id"] == "verified-first-report"
    assert history[2]["creation_permissions"] == []
    assert len(executions(rig)) == 1 and len(rig.launches) == 1


@pytest.mark.parametrize("weaken", ["replace_id", "drop_id", "restore_permission"])
def test_history_cannot_weaken_a_verified_first_report_binding(rig, weaken):
    run_id, _, observe = created_report_flow(rig)

    def weaken_history(reply, done):
        observe(reply, done)
        if reply["steps"][0]["operation"] == "history":
            if weaken == "replace_id":
                reply["private_scope"]["identities"][0]["report_id"] = "replacement-report"
            elif weaken == "drop_id":
                reply["private_scope"]["identities"][0].pop("report_id")
            else:
                reply["private_scope"]["creation_permissions"] = [DIGEST]

    rig.bridge.mutate_verify = weaken_history
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert rig.store.get_run(run_id)["error_codes"] == ["SCOPE_CHANGED"]
    assert len(executions(rig)) == 1


def test_cancel_before_launch_finishes_without_child(rig):
    payload = envelope(rig.task)
    plan = rig.store.create_plan("primary", rig.task.key, payload)
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]
    rig.store.cancel_after_current(run_id)
    assert rig.runtime.start_once(run_id)["status"] == "cancelled"
    assert not rig.launches


def test_unknown_failure_is_fixed_and_never_retried(rig):
    run_id = queue(rig)
    rig.bridge.after_execute = lambda: (_ for _ in ()).throw(RuntimeError("secret-order"))
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "needs_review" and result["error_codes"] == ["RUNTIME_UNCERTAIN"]
    rig.runtime.start_once(run_id)
    assert len(rig.launches) == 1 and "secret-order" not in json.dumps(result)


def test_child_identity_is_durable_and_wrong_finish_cannot_clear_it(rig):
    run_id = queue(rig)
    rig.store.transition_run(run_id, expected_statuses=("queued",), status="running", updates={"current_step": 0})
    argv = [str(rig.task.python_executable), "-X", "utf8", "-B", str(rig.task.bridge_script),
            "execute", "--confirm", "Confirm"]
    rig.inspector.processes[202] = {"pid": 202, "created_at_utc": STAMP, "cmdline": argv,
                                   "cwd": str(rig.task.project_dir), "parent_pid": 101,
                                   "executable": str(rig.task.python_executable)}
    rig.runtime.child_started(run_id, 202, STAMP)
    rig.runtime.child_finished(run_id, 202, "2026-11-23T04:00:01Z")
    persisted = PlanStore(rig.store.path, clock=rig.clock).get_private_run(run_id)
    assert persisted["child_pid"] == 202 and persisted["child_created_at_utc"] == STAMP
    rig.inspector.processes.pop(101)
    rig.runtime.reconcile()
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert not [call for call in rig.bridge.calls if call[0] == "verify"]


def test_child_parent_must_match_worker(rig):
    run_id = queue(rig)
    rig.store.transition_run(run_id, expected_statuses=("queued",), status="running")
    rig.inspector.processes[202] = {"pid": 202, "created_at_utc": STAMP,
        "cmdline": [str(rig.task.python_executable), "-X", "utf8", "-B", str(rig.task.bridge_script),
                    "execute", "--confirm", "Confirm"], "cwd": str(rig.task.project_dir), "parent_pid": 999,
        "executable": str(rig.task.python_executable)}
    with pytest.raises(BridgeError, match="^PROCESS_IDENTITY_UNCERTAIN$"):
        rig.runtime.child_started(run_id, 202, STAMP)
    assert rig.store.get_private_run(run_id)["child_pid"] is None


def test_unconfirmed_launch_identity_keeps_recovery_slot(rig):
    plan = rig.store.create_plan("primary", rig.task.key, envelope(rig.task))
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]
    assert rig.store.reserve_launch(run_id)
    rig.runtime.reconcile()
    assert rig.store.active_run()["status"] == "needs_review"
    assert rig.store.get_run(run_id)["cancel_requested"]
    assert not rig.launches and not executions(rig)


def test_process_inspector_detects_module_sync_in_same_project(rig, monkeypatch):
    import backfill.runtime as module

    info = {"exe": str(rig.task.python_executable), "cwd": str(rig.task.project_dir),
            "cmdline": [str(rig.task.python_executable), "-m", "scripts.sp_local_sync", "reports"]}
    monkeypatch.setattr(module.psutil, "process_iter", lambda attrs: [SimpleNamespace(info=info)])
    assert ProcessInspector().sync_busy(rig.task) is True


def test_successful_verify_cannot_replace_old_id_after_execute(rig):
    run_id = queue(rig)
    rig.bridge.mutate_verify = lambda reply, done: reply["private_scope"]["identities"][0].update(
        report_id="replacement") if done else None
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert len(executions(rig)) == 1


@pytest.mark.parametrize("mutation", [
    lambda reply: reply["steps"].clear(),
    lambda reply: reply["steps"][0].pop("state"),
    lambda reply: reply["steps"][0].update(operation="history"),
    lambda reply: reply.update(status="succeeded"),
])
def test_success_requires_exact_verified_protocol_step(rig, mutation):
    run_id = queue(rig)
    rig.bridge.mutate_verify = lambda reply, done: mutation(reply) if done else None
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert len(executions(rig)) == 1


@pytest.mark.parametrize("source", ["scheduler", "process", "unknown"])
def test_busy_or_unknown_sync_blocks_execution(rig, source):
    run_id = queue(rig)
    if source == "scheduler":
        rig.scheduler.running = True
    elif source == "process":
        rig.inspector.busy = True
    else:
        rig.scheduler.available = False
    rig.runtime.run_queue(run_id)
    assert not executions(rig)
    assert rig.store.get_run(run_id)["status"] == "needs_review"


def test_start_once_is_durable_and_returns_public_run(rig):
    run_id = queue(rig)
    result = rig.runtime.start_once(run_id)
    assert len(rig.launches) == 1
    argv, options = rig.launches[0]
    assert argv[-5:] == ["backfill.worker", "--run-id", run_id, "--runtime-dir", str(rig.store.path.parent.resolve())]
    assert options["shell"] is False
    assert "private_scope" not in result and "worker_pid" not in result
    reopened = PlanStore(rig.store.path, clock=rig.clock).get_private_run(run_id)
    assert reopened["worker_pid"] == 101 and reopened["worker_created_at_utc"] == STAMP


@pytest.mark.parametrize("field,value", [
    ("cmdline", None), ("cmdline", ["untrusted-worker"]),
    ("cwd", None), ("cwd", "D:/untrusted-worker"),
    ("executable", None), ("executable", ""), ("executable", "D:/untrusted-python.exe"),
])
def test_worker_adoption_requires_complete_matching_identity(rig, field, value):
    run_id = queue(rig)
    rig.inspector.processes[101][field] = value
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "needs_review"
    assert result["error_codes"] == ["PROCESS_IDENTITY_UNCERTAIN"]
    assert not executions(rig)
    assert not [call for call in rig.bridge.calls if call[0] == "verify"]


def test_parent_rechecks_fast_self_registered_worker_identity(rig):
    plan = rig.store.create_plan("primary", rig.task.key, envelope(rig.task))
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]

    def fast_child(argv, **options):
        child = rig.launch(argv, **options)
        rig.inspector.processes[101]["cmdline"] = ["untrusted-worker"]
        rig.store.transition_run(run_id, expected_statuses=("queued",), status="running", updates={
            "worker_pid": 101, "worker_created_at_utc": STAMP,
        })
        return child

    rig.runtime.launch_worker = fast_child
    assert rig.runtime.start_once(run_id)["status"] == "needs_review"
    assert not executions(rig)


def test_valid_fast_self_registered_worker_is_not_relaunched(rig):
    plan = rig.store.create_plan("primary", rig.task.key, envelope(rig.task))
    run_id = rig.store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]

    def fast_child(argv, **options):
        child = rig.launch(argv, **options)
        rig.runtime.run_queue(run_id)
        return child

    rig.runtime.launch_worker = fast_child
    assert rig.runtime.start_once(run_id)["status"] == "succeeded"
    rig.runtime.start_once(run_id)
    assert len(rig.launches) == 1 and len(executions(rig)) == 1


def test_failed_self_check_never_launches_or_previews(rig):
    rig.bridge.protocol = False
    run_id = queue(rig)
    assert rig.launches == [] and not executions(rig)
    assert rig.store.get_run(run_id)["status"] == "needs_review"


def test_restart_never_relaunches_active_child(rig):
    run_id = queue(rig)
    rig.store.transition_run(run_id, expected_statuses=("queued",), status="running", updates={
        "current_step": 0, "child_pid": 202, "child_created_at_utc": STAMP,
    })
    rig.inspector.processes[202] = {"pid": 202, "created_at_utc": STAMP,
                                   "cmdline": ["unverified-child"], "cwd": "unverified"}
    rig.runtime.reconcile()
    rig.runtime.start_once(run_id)
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "needs_review"
    assert result["cancel_requested"] and result["recovery_required"]
    assert len(rig.launches) == 1 and not executions(rig)


def test_pid_reuse_keeps_slot_and_does_not_verify_or_signal(rig):
    run_id = queue(rig)
    rig.inspector.processes[101]["created_at_utc"] = "2026-11-23T04:00:01Z"
    rig.runtime.reconcile()
    assert rig.store.active_run()["run_id"] == run_id
    assert rig.store.get_run(run_id)["status"] == "needs_review"
    assert not [call for call in rig.bridge.calls if call[0] == "verify"]


def test_recovery_verifies_dead_child_without_reexecution(rig):
    run_id = queue(rig)
    rig.store.transition_run(run_id, expected_statuses=("queued",), status="running", updates={
        "current_step": 0, "child_pid": 202, "child_created_at_utc": STAMP,
    })
    rig.inspector.processes.clear()
    rig.bridge.completed.add(("reports", DAY))
    rig.runtime.reconcile()
    result = rig.store.get_run(run_id)
    assert result["status"] == "succeeded" and result["recovery_required"]
    assert result["cancel_requested"] and not executions(rig)
    assert len(rig.launches) == 1


def test_recovery_during_current_step_finishes_verify_only(rig):
    run_id = queue(rig, operations=("reports", "history"))
    rig.bridge.after_execute = rig.runtime.reconcile
    rig.runtime.run_queue(run_id)
    result = rig.store.get_run(run_id)
    assert result["status"] == "cancelled" and result["recovery_required"]
    assert len(executions(rig)) == 1


@pytest.fixture
def bridge_task(tmp_path):
    tmp_path = tmp_path / "\u6865\u63a5"
    python = tmp_path / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"inert-test-marker")
    script = tmp_path / "scripts" / "portal_backfill.py"
    script.parent.mkdir()
    script.write_text("# inert test bridge\n", encoding="utf-8")
    return replace(task_for("ads-sp-us", tmp_path, {}), project_dir=tmp_path,
                   python_executable=python, bridge_script=script)


class FakeProcess:
    pid = 303

    def __init__(self, output, code=0):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(output)
        self.returncode = code

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode


def transport(task, responses, **kwargs):
    calls = []

    def popen(argv, **options):
        calls.append((argv, options))
        return FakeProcess(responses.pop(0))

    client = BridgeClient(popen=popen, **kwargs)
    return client, calls


def handshake(task):
    return json.dumps({"protocol": 1, "task_keys": [task.key]}).encode()


@pytest.mark.parametrize("raw", [
    b'{"protocol":1,"protocol":1,"task_keys":["ads-sp-us"]}',
    b'{"protocol":true,"task_keys":["ads-sp-us"]}',
    b'{"protocol":1,"task_keys":["ads-sp-us"],"extra":1}',
    b'{"protocol":1,"task_keys":["ads-sp-us","ads-sp-us"]}',
])
def test_self_check_is_closed_and_never_falls_back_to_preview(bridge_task, raw):
    client, calls = transport(bridge_task, [raw])
    assert client.check_protocol(bridge_task) is False
    assert calls[0][0][-1] == "--self-check" and len(calls) == 1


def test_failed_handshake_disables_preview_without_fallback(bridge_task):
    client, calls = transport(bridge_task, [b'{"protocol":2,"task_keys":["ads-sp-us"]}'])
    with pytest.raises(BridgeError, match="^BRIDGE_UNAVAILABLE$"):
        client.preview(bridge_task, (DAY,), now_utc=datetime.fromisoformat(STAMP))
    assert len(calls) == 1 and calls[0][0][-1] == "--self-check"


def test_business_child_is_registered_before_any_request_bytes(bridge_task, monkeypatch):
    import backfill.bridge as module

    reply = envelope(bridge_task, state="succeeded")
    client, _ = transport(bridge_task, [handshake(bridge_task)])
    assert client.check_protocol(bridge_task)
    process = FakeProcess(json.dumps(reply).encode())
    client.popen = lambda argv, **kwargs: process
    monkeypatch.setattr(module.psutil, "Process", lambda pid: SimpleNamespace(create_time=lambda: 123.0))
    observed = []

    def started(run_id, pid, created):
        assert process.stdin.getvalue() == b""
        observed.append((run_id, pid, created))

    client.on_child_started = started
    client.on_child_finished = lambda *args: observed.append(args)
    run_id = str(uuid4())
    client.execute(bridge_task, {"operation": "reports", "dates": [DAY], "expected_digest": DIGEST},
                   run_id=run_id, private_scope=reply["private_scope"])
    assert observed == [(run_id, 303, "1970-01-01T00:02:03Z")] * 2


@pytest.mark.parametrize("step", [
    {"operation": "date", "dates": [DAY], "expected_digest": DIGEST},
    {"operation": "reports", "dates": ["2026-11-18", "2026-11-19", DAY], "expected_digest": DIGEST},
    {"operation": "reports", "dates": [DAY]},
])
def test_invalid_execution_actions_batches_or_digest_never_launch(bridge_task, step):
    client, calls = transport(bridge_task, [])
    with pytest.raises(BridgeError, match="^BRIDGE_INVALID_REQUEST$"):
        client.execute(bridge_task, step, run_id=str(uuid4()), private_scope=envelope(bridge_task)["private_scope"])
    assert not calls


def test_self_check_cache_expires_and_invalidates_on_script_mtime(bridge_task):
    now = [0.0]
    client, calls = transport(bridge_task, [handshake(bridge_task)] * 3, clock=lambda: now[0])
    assert client.check_protocol(bridge_task) and client.check_protocol(bridge_task)
    assert len(calls) == 1
    bridge_task.bridge_script.write_text("# changed inert bridge\n", encoding="utf-8")
    assert client.check_protocol(bridge_task) and len(calls) == 2
    now[0] = 31
    assert client.check_protocol(bridge_task) and len(calls) == 3


def test_duplicate_nested_json_keys_are_rejected_before_contract_validation(bridge_task):
    raw = json.dumps(envelope(bridge_task)).replace('"report_id": "original-report"', '"report_id":"first","report_id":"second"').encode()
    client, _ = transport(bridge_task, [handshake(bridge_task), raw])
    with pytest.raises(BridgeError, match="^BRIDGE_INVALID_REPLY$"):
        client.preview(bridge_task, (DAY,), now_utc=datetime.fromisoformat(STAMP))


@pytest.mark.parametrize("change", [
    {"record_ids": ["not-a-uuid"]},
    {"raw_order": "do-not-leak"},
])
def test_malformed_scope_never_starts_execute(bridge_task, change):
    client, calls = transport(bridge_task, [])
    with pytest.raises(BridgeError, match="^BRIDGE_INVALID_REQUEST$"):
        client.execute(bridge_task, {"operation": "reports", "dates": [DAY], "expected_digest": DIGEST},
                       run_id=str(uuid4()), private_scope=change)
    assert calls == []


def test_bridge_uses_fixed_argv_utf8_and_execute_only_confirmation(bridge_task):
    reply = envelope(bridge_task, state="succeeded")
    client, calls = transport(bridge_task, [handshake(bridge_task), json.dumps(reply).encode(), json.dumps(reply).encode()])
    step = {"operation": "reports", "dates": [DAY], "expected_digest": DIGEST}
    run_id = str(uuid4())
    assert client.execute(bridge_task, step, run_id=run_id, private_scope=reply["private_scope"]) == reply
    assert client.verify(bridge_task, step, run_id=run_id, private_scope=reply["private_scope"]) == reply
    assert calls[1][0] == [str(bridge_task.python_executable), "-X", "utf8", "-B", str(bridge_task.bridge_script), "execute", "--confirm", "Confirm"]
    assert calls[2][0][-1] == "verify" and "Confirm" not in calls[2][0]
    assert all(options["shell"] is False and options["cwd"] == str(bridge_task.project_dir) for _, options in calls)


def test_worker_rejects_arbitrary_runtime_directory_without_constructing_runtime(tmp_path):
    calls = []
    assert main(["--run-id", str(uuid4()), "--runtime-dir", str(tmp_path / "arbitrary")],
                runtime_factory=lambda path: calls.append(path)) == 2
    assert calls == []


def test_worker_entry_uses_verified_directory_and_uuid(rig):
    run_id = queue(rig)
    assert main(["--run-id", run_id, "--runtime-dir", str(rig.store.path.parent)],
                runtime_factory=lambda path: rig.runtime,
                trusted_runtime_dir=rig.store.path.parent) == 0
    assert rig.store.get_run(run_id)["status"] == "succeeded"


def test_real_inert_bridge_transports_stdin_unicode_and_hides_exit_output(bridge_task):
    script = '''import json, sys
if "--self-check" in sys.argv:
    print(json.dumps({"protocol":1,"task_keys":["ads-sp-us"]}))
    raise SystemExit(0)
request = json.load(sys.stdin)
assert request["task_key"] == "ads-sp-us"
assert request["dates"] == ["2026-11-20"]
if sys.argv[-1] == "preview":
    print("\\u79d8\\u5bc6 raw-order", file=sys.stderr)
    print(json.dumps(REPLY, ensure_ascii=False))
else:
    print("secret raw-order")
    raise SystemExit(7)
'''.replace("REPLY", repr(envelope(bridge_task)))
    bridge_task.bridge_script.write_text(script, encoding="utf-8")

    def inert_python(argv, **kwargs):
        return subprocess.Popen([sys.executable, *argv[1:]], **kwargs)

    client = BridgeClient(popen=inert_python)
    assert client.preview(bridge_task, (DAY,), now_utc=datetime.fromisoformat(STAMP))["task_key"] == "ads-sp-us"
    with pytest.raises(BridgeError, match="^BRIDGE_EXIT_FAILED$"):
        client.execute(bridge_task, {"operation": "reports", "dates": [DAY], "expected_digest": DIGEST},
                       run_id=str(uuid4()), private_scope=envelope(bridge_task)["private_scope"])


def test_real_inert_bridge_output_cap_is_bounded_without_business_kill(bridge_task):
    bridge_task.bridge_script.write_text('''import json, sys
if "--self-check" in sys.argv:
    print(json.dumps({"protocol":1,"task_keys":["ads-sp-us"]}))
else:
    sys.stdout.write("x" * (4 * 1024 * 1024 + 1))
''', encoding="utf-8")
    processes = []

    def inert_python(argv, **kwargs):
        child = subprocess.Popen([sys.executable, *argv[1:]], **kwargs)
        processes.append(child)
        return child

    client = BridgeClient(popen=inert_python)
    with pytest.raises(BridgeError, match="^BRIDGE_OUTPUT_LIMIT$"):
        client.execute(bridge_task, {"operation": "reports", "dates": [DAY], "expected_digest": DIGEST},
                       run_id=str(uuid4()), private_scope=envelope(bridge_task)["private_scope"])
    assert all(child.poll() == 0 for child in processes)


@pytest.mark.parametrize("mismatch", [None, "parent", "missing_exe", "exe", "missing_cwd", "cwd", "missing_argv", "argv"])
def test_preview_deadline_signals_only_owned_readonly_child(bridge_task, monkeypatch, mismatch):
    import backfill.bridge as module

    now = [0.0]
    process = FakeProcess(b"")
    process.returncode = None
    process.terminated = False

    def wait(timeout=None):
        if process.terminated:
            process.returncode = -1
            return -1
        now[0] += timeout
        raise subprocess.TimeoutExpired("inert-preview", timeout)

    def terminate():
        process.terminated = True

    process.wait, process.terminate = wait, terminate
    argv = [str(bridge_task.python_executable), "-X", "utf8", "-B", str(bridge_task.bridge_script), "preview"]
    observation = {"pid": process.pid, "create_time": lambda: 123.0,
                   "ppid": lambda: module.os.getpid(), "cmdline": lambda: argv,
                   "cwd": lambda: str(bridge_task.project_dir), "exe": lambda: str(bridge_task.python_executable)}
    overrides = {"parent": ("ppid", -1), "missing_exe": ("exe", ""),
                 "exe": ("exe", "D:/untrusted-python.exe"), "missing_cwd": ("cwd", ""),
                 "cwd": ("cwd", "D:/untrusted-project"), "missing_argv": ("cmdline", []),
                 "argv": ("cmdline", ["untrusted-preview"])}
    if mismatch:
        field, value = overrides[mismatch]
        observation[field] = lambda: value
    monkeypatch.setattr(module.psutil, "Process", lambda pid: SimpleNamespace(**observation))
    client, calls = transport(bridge_task, [handshake(bridge_task)], clock=lambda: now[0])
    assert client.check_protocol(bridge_task)
    client.popen = lambda argv, **kwargs: process
    with pytest.raises(BridgeError, match="^BRIDGE_PREVIEW_TIMEOUT$"):
        client.preview(bridge_task, (DAY,), now_utc=datetime.fromisoformat(STAMP))
    assert now[0] == 30 and process.terminated is (mismatch is None)


def test_execute_has_no_timeout_or_termination_even_after_300_seconds(bridge_task):
    reply = envelope(bridge_task, state="succeeded")
    client, _ = transport(bridge_task, [handshake(bridge_task)])
    assert client.check_protocol(bridge_task)
    process = FakeProcess(json.dumps(reply).encode())
    waits = []

    def wait(timeout=None):
        waits.append(timeout)
        if len(waits) <= 31:
            raise subprocess.TimeoutExpired("inert-execution", timeout)
        return 0

    process.wait = wait
    client.popen = lambda argv, **kwargs: process
    assert client.execute(bridge_task, {"operation": "reports", "dates": [DAY], "expected_digest": DIGEST},
                          run_id=str(uuid4()), private_scope=reply["private_scope"])["steps"][0]["state"] == "succeeded"
    assert len(waits) == 32


def test_raw_output_cap_accepts_exact_boundary_and_rejects_next_byte(bridge_task):
    raw = json.dumps(envelope(bridge_task)).encode()
    raw += b" " * (4 * 1024 * 1024 - len(raw))
    client, _ = transport(bridge_task, [handshake(bridge_task), raw, raw + b" "])
    client.preview(bridge_task, (DAY,), now_utc=datetime.fromisoformat(STAMP))
    with pytest.raises(BridgeError, match="^BRIDGE_OUTPUT_LIMIT$"):
        client.preview(bridge_task, (DAY,), now_utc=datetime.fromisoformat(STAMP))


def test_stage_result_ignores_history_missing_for_reports(rig):
    run_id = queue(rig)

    def history_missing(reply, done):
        reply["steps"].append({"operation": "history", "dates": [DAY], "state": "failed"})

    rig.bridge.mutate_verify = history_missing
    rig.runtime.run_queue(run_id)
    assert rig.store.get_run(run_id)["status"] == "succeeded"
