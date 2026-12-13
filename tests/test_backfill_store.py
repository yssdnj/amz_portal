from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import sqlite3
from threading import Barrier

import pytest

from backfill.store import PlanStore, StoreError


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 23, 4, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


def preview(*, steps=True):
    return {
        "protocol": 1,
        "task_key": "ads-sp-us",
        "checked_at_utc": "2026-11-23T04:00:00Z",
        "scope_digest": sha256(b"empty-scope").hexdigest(),
        "days": [{"date": "2026-11-22", "state": "missing"}] if steps else [],
        "steps": [{"operation": "reports", "dates": ["2026-11-22"]}] if steps else [],
        "disclosure": [],
        "private_scope": {"record_ids": ["12345678-1234-1234-1234-123456789abc"]},
        "error_codes": [],
    }


@pytest.fixture
def db(tmp_path):
    clock = Clock()
    path = tmp_path / "runtime" / "jobs.sqlite3"
    return path, clock, PlanStore(path, clock=clock)


def queued(store):
    plan = store.create_plan("primary", "ads-sp-us", preview())
    return store.confirm(plan["plan_id"], owner="primary", text="Confirm")


def race(first, second):
    barrier = Barrier(2)

    def execute(action):
        barrier.wait(timeout=5)
        return action()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(execute, action) for action in (first, second)]
        return [future.result(timeout=10) for future in futures]


def test_confirmation_is_idempotent_and_empty_plan_never_launches(db):
    path, clock, store = db
    plan = store.create_plan("primary", "ads-sp-us", preview(steps=False))
    first = store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    second = PlanStore(path, clock=clock).confirm(
        plan["plan_id"], owner="primary", text="Confirm"
    )
    assert first == second
    assert first["status"] == "succeeded"
    assert "private_scope" not in first
    assert store.reserve_launch(first["run_id"]) is False


def test_plan_is_detached_durable_and_public(db):
    path, clock, store = db
    original = preview()
    plan = store.create_plan("primary", "ads-sp-us", original)
    assert set(plan) == {
        "protocol", "plan_id", "task_key", "created_at_utc", "expires_at_utc",
        "checked_at_utc", "scope_digest", "days", "steps", "disclosure", "error_codes",
    }
    original["steps"].clear()
    plan["steps"].clear()
    result = PlanStore(path, clock=clock).confirm(
        plan["plan_id"], owner="primary", text="Confirm"
    )
    assert result["status"] == "queued"
    assert result["steps"] == [{"operation": "reports", "dates": ["2026-11-22"]}]


@pytest.mark.parametrize("steps", [False, True])
def test_first_confirmation_validator_precedes_insert_under_write_lock(db, steps):
    path, clock, store = db
    plan = store.create_plan("primary", "ads-sp-us", preview(steps=steps))
    def reject(saved, now):
        assert now == clock.now
        assert saved["days"] == plan["days"] and "private_scope" not in saved
        with sqlite3.connect(path, timeout=0) as other:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
        raise StoreError("SCOPE_CHANGED")

    with pytest.raises(StoreError, match="^SCOPE_CHANGED$"):
        store.confirm(plan["plan_id"], owner="primary", text="Confirm", validate_new=reject)
    with sqlite3.connect(path) as other:
        assert other.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
    assert store.active_run() is None
    assert queued(store)["status"] == "queued"


def test_first_confirmation_validator_not_called_on_denial_or_replay(db):
    _, clock, store = db
    plan_id, expired_id = [store.create_plan("primary", "ads-sp-us", preview())["plan_id"]
                           for _ in range(2)]
    def forbidden(*args):
        pytest.fail("validation ran on denial or replay")

    for owner, text, error in [("other", "Confirm", "PLAN_OWNER_MISMATCH"),
                               ("primary", "confirm", "INVALID_CONFIRMATION")]:
        with pytest.raises(StoreError, match=f"^{error}$"):
            store.confirm(plan_id, owner=owner, text=text, validate_new=forbidden)
    run = store.confirm(plan_id, owner="primary", text="Confirm")
    with pytest.raises(StoreError, match="^BACKFILL_BUSY$"):
        store.confirm(expired_id, owner="primary", text="Confirm", validate_new=forbidden)
    clock.now += timedelta(minutes=15)
    with pytest.raises(StoreError, match="^PLAN_EXPIRED$"):
        store.confirm(expired_id, owner="primary", text="Confirm", validate_new=forbidden)
    assert store.confirm(plan_id, owner="primary", text="Confirm", validate_new=forbidden) == run


@pytest.mark.parametrize("owner,text,code", [
    ("primary", "confirm", "INVALID_CONFIRMATION"),
    ("primary", "Confirm ", "INVALID_CONFIRMATION"),
    ("other", "Confirm", "PLAN_OWNER_MISMATCH"),
    ("", "Confirm", "INVALID_OWNER"),
])
def test_unapproved_confirmation_does_not_consume_plan(db, owner, text, code):
    path, _, store = db
    plan = store.create_plan("primary", "ads-sp-us", preview())
    with pytest.raises(StoreError) as error:
        store.confirm(plan["plan_id"], owner=owner, text=text)
    assert error.value.code == str(error.value) == code
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    assert store.confirm(plan["plan_id"], owner="primary", text="Confirm")["status"] == "queued"


def test_expiry_is_checked_at_plus_900_not_save_time(db):
    _, clock, store = db
    clock.now += timedelta(seconds=600)
    plan = store.create_plan("primary", "ads-sp-us", preview())
    assert plan["created_at_utc"] == "2026-11-23T04:10:00Z"
    assert plan["expires_at_utc"] == "2026-11-23T04:15:00Z"
    clock.now += timedelta(seconds=299)
    resaved = store.create_plan("primary", "ads-sp-us", preview())
    assert resaved["expires_at_utc"] == "2026-11-23T04:15:00Z"
    clock.now += timedelta(seconds=1)
    for plan_id in (plan["plan_id"], resaved["plan_id"], plan["plan_id"]):
        with pytest.raises(StoreError, match="^PLAN_EXPIRED$"):
            store.confirm(plan_id, owner="primary", text="Confirm")
    with pytest.raises(StoreError, match="^PLAN_EXPIRED$"):
        store.create_plan("primary", "ads-sp-us", preview())


def test_confirmation_just_before_expiry_and_replay_after_expiry(db):
    _, clock, store = db
    plan = store.create_plan("primary", "ads-sp-us", preview())
    clock.now += timedelta(seconds=899, microseconds=999999)
    first = store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    clock.now += timedelta(days=1)
    assert store.confirm(plan["plan_id"], owner="primary", text="Confirm") == first
    with pytest.raises(StoreError, match="^PLAN_OWNER_MISMATCH$"):
        store.confirm(plan["plan_id"], owner="other", text="Confirm")
    assert first["expires_at_utc"] == "2026-11-23T04:15:00Z"


@pytest.mark.parametrize("mutation", [
    {"protocol": True},
    {"task_key": "ads-sb-us"},
    {"checked_at_utc": "2026-11-23T04:00:01Z"},
    {"raw_error": "secret-token order-123"},
])
def test_invalid_preview_is_not_persisted(db, mutation):
    path, _, store = db
    payload = preview()
    payload.update(mutation)
    with pytest.raises(StoreError, match="^INVALID_PREVIEW$"):
        store.create_plan("primary", "ads-sp-us", payload)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 0


def test_unknown_task_is_fixed_error(db):
    _, _, store = db
    with pytest.raises(StoreError, match="^UNKNOWN_TASK$"):
        store.create_plan("primary", "secret/path; DROP TABLE plans", preview())


def test_native_promotion_request_body_survives_storage(db):
    _, _, store = db
    payload = preview(steps=False)
    payload.update({
        "task_key": "sp-api-promotions",
        "days": [{"date": "2026-11-23", "state": "missing"}],
        "steps": [{"operation": "promotions", "dates": ["2026-11-23"]}],
    })
    body = {
        "reportType": "GET_COUPON_PERFORMANCE_REPORT",
        "marketplaceIds": ["ATVPDKIKX0DER"],
        "reportOptions": {
            "couponStartDateFrom": "2026-01-01T00:00:00Z",
            "couponStartDateTo": "2026-11-23T04:00:00Z",
        },
    }
    payload["disclosure"] = [{
        "method": "POST", "path": "/reports/2021-06-30/reports", "query": {},
        "region": "NA", "marketplace": "ATVPDKIKX0DER", "environment": "production",
        "purpose": "promotions", "dates": ["2026-11-23"], "sensitive_fields": [],
        "storage": ["native-project"], "request_body": body,
    }]
    plan = store.create_plan("primary", "sp-api-promotions", payload)
    run = store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    assert run["disclosure"][0]["request_body"] == body


@pytest.mark.parametrize("status", ["queued", "running", "waiting", "needs_review"])
def test_active_slot_blocks_new_confirmation_without_consuming_plan(db, status):
    _, _, store = db
    first = queued(store)
    assert store.transition_run(first["run_id"], expected_statuses=("queued",), status=status)
    plan = store.create_plan("primary", "ads-sp-us", preview(steps=False))
    with pytest.raises(StoreError, match="^BACKFILL_BUSY$"):
        store.confirm(plan["plan_id"], owner="primary", text="Confirm")
    assert store.confirm(first["plan_id"], owner="primary", text="Confirm")["run_id"] == first["run_id"]
    assert store.transition_run(first["run_id"], expected_statuses=(status,), status="succeeded")
    assert store.confirm(plan["plan_id"], owner="primary", text="Confirm")["status"] == "succeeded"


def test_two_connections_confirm_same_plan_once(db):
    path, clock, store = db
    other = PlanStore(path, clock=clock)
    plan = store.create_plan("primary", "ads-sp-us", preview())
    results = race(*[
        lambda target=target: target.confirm(plan["plan_id"], owner="primary", text="Confirm")
        for target in (store, other)
    ])
    assert results[0]["run_id"] == results[1]["run_id"]
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1


def test_two_connections_cannot_claim_global_slot_for_different_plans(db):
    path, clock, store = db
    other = PlanStore(path, clock=clock)
    plans = [store.create_plan("primary", "ads-sp-us", preview()) for _ in range(2)]

    def confirm(target, plan):
        try:
            return target.confirm(plan["plan_id"], owner="primary", text="Confirm")["status"]
        except StoreError as error:
            return error.code

    results = race(lambda: confirm(store, plans[0]), lambda: confirm(other, plans[1]))
    assert sorted(results) == ["BACKFILL_BUSY", "queued"]


def test_launch_reservation_is_atomic_durable_and_one_shot(db):
    path, clock, store = db
    run = queued(store)
    other = PlanStore(path, clock=clock)
    assert sorted(race(
        lambda: store.reserve_launch(run["run_id"]),
        lambda: other.reserve_launch(run["run_id"]),
    )) == [False, True]
    assert PlanStore(path, clock=clock).reserve_launch(run["run_id"]) is False


def test_transition_compare_and_swap_is_atomic(db):
    path, clock, store = db
    run = queued(store)
    other = PlanStore(path, clock=clock)
    results = race(*[
        lambda target=target, count=count: target.transition_run(
            run["run_id"], expected_statuses=("queued",), status="running",
            updates={"counts": {"saved": count}},
        )
        for target, count in ((store, 1), (other, 2))
    ])
    assert sorted(results) == [False, True]
    assert store.get_run(run["run_id"])["counts"] == {"saved": 1 if results[0] else 2}


def test_private_worker_identity_is_durable_but_public_projection_is_safe(db):
    path, clock, store = db
    run = queued(store)
    assert store.reserve_launch(run["run_id"])
    assert store.transition_run(
        run["run_id"], expected_statuses=("queued",), status="running",
        updates={
            "worker_pid": 1234, "worker_created_at_utc": "2026-11-23T04:00:00Z",
            "child_pid": 5678, "child_created_at_utc": "2026-11-23T04:00:01Z",
            "current_step": 0, "completed_dates": ["2026-11-22"],
            "counts": {"saved": 4}, "error_codes": ["LOCAL_CHECK_REQUIRED"],
        },
    )
    reopened = PlanStore(path, clock=clock)
    private = reopened.get_private_run(run["run_id"])
    assert private["owner"] == "primary"
    assert private["private_scope"] == preview()["private_scope"]
    assert private["worker_pid"] == 1234
    assert private["child_pid"] == 5678
    assert private["worker_created_at_utc"] == "2026-11-23T04:00:00Z"
    assert private["child_created_at_utc"] == "2026-11-23T04:00:01Z"
    assert private["launch_reserved"] is True
    public = reopened.get_run(run["run_id"])
    assert set(public) == {
        "protocol", "run_id", "plan_id", "task_key", "status", "created_at_utc",
        "updated_at_utc", "checked_at_utc", "expires_at_utc", "scope_digest", "days",
        "steps", "disclosure", "current_step", "completed_dates", "counts", "error_codes",
        "cancel_requested", "recovery_required", "events",
    }
    assert public["status"] == "running"
    assert public["counts"] == {"saved": 4}


def test_active_run_is_public_survives_reopen_and_clears_after_completion(db):
    path, clock, store = db
    assert store.active_run() is None
    run = queued(store)
    store.transition_run(
        run["run_id"], expected_statuses=("queued",), status="running",
        updates={"worker_pid": 1234, "worker_created_at_utc": "2026-11-23T04:00:00Z"},
    )
    reopened = PlanStore(path, clock=clock)
    assert reopened.active_run() == reopened.get_run(run["run_id"])
    assert {"owner", "private_scope", "worker_pid", "launch_reserved"}.isdisjoint(reopened.active_run())
    reopened.mark_recovery_required()
    assert reopened.active_run()["status"] == "needs_review"
    reopened.transition_run(run["run_id"], expected_statuses=("needs_review",), status="succeeded")
    assert reopened.active_run() is None


def test_updates_cannot_replace_scope_or_store_raw_errors(db):
    _, _, store = db
    run = queued(store)
    for updates in (
        {"task_key": "ads-sb-us"}, {"owner": "other"}, {"steps": []},
        {"scope_digest": "0" * 64}, {"private_scope": {}},
        {"error_codes": ["secret-token order-123"]},
        {"counts": {"saved": True}},
        {"completed_dates": ["2026-11-21"]},
        {"worker_pid": -1},
    ):
        with pytest.raises(StoreError, match="^INVALID_UPDATE$"):
            store.transition_run(
                run["run_id"], expected_statuses=("queued",), status="running", updates=updates
            )
    assert store.get_run(run["run_id"]) == run


def test_recovery_is_durable_blocks_launch_and_cannot_requeue(db):
    path, clock, store = db
    run = queued(store)
    store.reserve_launch(run["run_id"])
    store.mark_recovery_required()
    reopened = PlanStore(path, clock=clock)
    recovered = reopened.get_run(run["run_id"])
    assert recovered["status"] == "needs_review"
    assert recovered["recovery_required"] is True
    assert reopened.reserve_launch(run["run_id"]) is False
    assert reopened.transition_run(
        run["run_id"], expected_statuses=("needs_review",), status="queued",
        updates={"recovery_required": False},
    ) is False
    assert reopened.transition_run(
        run["run_id"], expected_statuses=("needs_review",), status="needs_review",
        updates={"recovery_required": False},
    ) is False
    plan = reopened.create_plan("primary", "ads-sp-us", preview())
    with pytest.raises(StoreError, match="^BACKFILL_BUSY$"):
        reopened.confirm(plan["plan_id"], owner="primary", text="Confirm")
    assert reopened.get_run(run["run_id"]) == recovered


def test_recovery_preserves_finished_business_result(db):
    _, _, store = db
    run = queued(store)
    store.transition_run(run["run_id"], expected_statuses=("queued",), status="succeeded")
    before = store.get_run(run["run_id"])
    store.mark_recovery_required()
    assert store.get_run(run["run_id"]) == before
    assert store.transition_run(
        run["run_id"], expected_statuses=("succeeded",), status="queued"
    ) is False


def test_cancellation_only_sets_flag_and_does_not_change_business_result(db):
    _, _, store = db
    run = queued(store)
    cancelled = store.cancel_after_current(run["run_id"])
    assert cancelled["status"] == "queued"
    assert cancelled["steps"] == run["steps"]
    assert cancelled["counts"] == run["counts"]
    assert cancelled["cancel_requested"] is True
    assert store.reserve_launch(run["run_id"]) is False
    assert store.cancel_after_current(run["run_id"]) == cancelled
    store.transition_run(run["run_id"], expected_statuses=("queued",), status="running")
    store.transition_run(run["run_id"], expected_statuses=("running",), status="succeeded")
    assert store.cancel_after_current(run["run_id"])["status"] == "succeeded"


def test_events_are_structured_safe_and_durable(db):
    path, clock, store = db
    run = queued(store)
    for code, counts in (("secret-token order-123", None), ("CHECKED", {"raw_response": 2})):
        with pytest.raises(StoreError, match="^INVALID_EVENT$"):
            store.append_event(run["run_id"], code=code, counts=counts)
    store.append_event(run["run_id"], code="LOCAL_CHECKED", counts={"saved": 2, "source": 2})
    assert PlanStore(path, clock=clock).get_run(run["run_id"])["events"] == [{
        "code": "LOCAL_CHECKED", "counts": {"saved": 2, "source": 2},
        "created_at_utc": "2026-11-23T04:00:00Z",
    }]


def test_missing_rows_and_invalid_transitions_have_fixed_codes(db):
    _, _, store = db
    with pytest.raises(StoreError, match="^PLAN_NOT_FOUND$"):
        store.confirm("' OR 1=1 --", owner="primary", text="Confirm")
    for action in (
        lambda: store.get_run("missing"), lambda: store.get_private_run("missing"),
        lambda: store.cancel_after_current("missing"), lambda: store.reserve_launch("missing"),
        lambda: store.append_event("missing", code="CHECKED"),
        lambda: store.transition_run("missing", expected_statuses=("queued",), status="running"),
    ):
        with pytest.raises(StoreError, match="^RUN_NOT_FOUND$"):
            action()
    run = queued(store)
    with pytest.raises(StoreError, match="^INVALID_TRANSITION$"):
        store.transition_run(run["run_id"], expected_statuses=("queued",), status="raw error")
    with pytest.raises(StoreError, match="^INVALID_TRANSITION$"):
        store.transition_run(run["run_id"], expected_statuses=(), status="running")


def test_sqlite_failure_does_not_expose_path_or_sql(tmp_path):
    with pytest.raises(StoreError) as error:
        PlanStore(tmp_path, clock=Clock())
    assert error.value.code == str(error.value) == "STORE_UNAVAILABLE"


def binding_run(store, *, permission=True):
    payload = preview()
    identity = {"product": "SP", "country": "US", "profile_id": "411773750468707",
                "date": "2026-11-22", "report_key": "campaigns", "spec_version": 1,
                "request_hash": sha256(b"approved-create").hexdigest()}
    payload["private_scope"].update(identities=[identity], creation_permissions=[identity["request_hash"]] if permission else [])
    plan = store.create_plan("primary", "ads-sp-us", payload)
    run_id = store.confirm(plan["plan_id"], owner="primary", text="Confirm")["run_id"]
    store.reserve_launch(run_id)
    store.transition_run(run_id, expected_statuses=("queued",), status="running")
    return run_id, payload, {**identity, "report_id": "verified-report"}


def test_report_binding_is_durable_private_and_does_not_replace_approved_scope(db):
    path, clock, store = db
    run_id, approved, binding = binding_run(store)
    store.bind_report_ids(run_id, [binding])
    binding["report_id"] = "caller-mutated"
    reopened = PlanStore(path, clock=clock)
    private = reopened.get_private_run(run_id)
    assert private["report_bindings"][0]["report_id"] == "verified-report"
    assert private["private_scope"] == approved["private_scope"]
    assert private["scope_digest"] == approved["scope_digest"]
    assert "report_bindings" not in reopened.get_run(run_id)
    assert "report_bindings" not in reopened.active_run()
    store.mark_recovery_required()
    reopened.bind_report_ids(run_id, private["report_bindings"])
    reopened.bind_report_ids(run_id, [])
    assert reopened.get_private_run(run_id)["report_bindings"] == private["report_bindings"]
    with pytest.raises(StoreError, match="^INVALID_UPDATE$"):
        store.transition_run(run_id, expected_statuses=("needs_review",), status="needs_review",
                             updates={"report_bindings": []})


@pytest.mark.parametrize("mutation", [
    {"report_id": "replacement"}, {"date": "2026-11-21"}, {"spec_version": 2},
    {"request_hash": "0" * 64}, {"extra": "unapproved"}, {"report_id": None},
])
def test_report_binding_cannot_replace_or_expand_approved_identity(db, mutation):
    _, _, store = db
    run_id, _, binding = binding_run(store)
    store.bind_report_ids(run_id, [binding])
    with pytest.raises(StoreError, match="^INVALID_REPORT_BINDING$"):
        store.bind_report_ids(run_id, [{**binding, **mutation}])
    assert store.get_private_run(run_id)["report_bindings"] == [binding]


def test_report_binding_requires_frozen_creation_permission(db):
    _, _, store = db
    run_id, _, binding = binding_run(store, permission=False)
    with pytest.raises(StoreError, match="^INVALID_REPORT_BINDING$"):
        store.bind_report_ids(run_id, [binding])
    assert store.get_private_run(run_id)["report_bindings"] == []


def test_conflicting_first_report_bindings_are_atomic(db):
    path, clock, store = db
    run_id, _, binding = binding_run(store)
    other = PlanStore(path, clock=clock)

    def bind(target, report_id):
        try:
            target.bind_report_ids(run_id, [{**binding, "report_id": report_id}])
            return report_id
        except StoreError as error:
            return error.code

    results = race(lambda: bind(store, "report-a"), lambda: bind(other, "report-b"))
    winner = next(value for value in results if value != "INVALID_REPORT_BINDING")
    assert sorted(results) == sorted([winner, "INVALID_REPORT_BINDING"])
    assert PlanStore(path, clock=clock).get_private_run(run_id)["report_bindings"] == [{**binding, "report_id": winner}]
