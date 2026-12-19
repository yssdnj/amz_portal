"""Use real selection tables, scope, lock, parser and fetch checkpoints without paid requests."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from scheduler.repairs import extras, native


NOW = datetime(2026, 12, 15, 17, 0, tzinfo=timezone(timedelta(hours=8)))
DOGS = dict(key="selection-weekly", country="US", dates=[], contents=["missing_nodes"], budget=30)
THIS_WEEK = "2026-W51"


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2] / "selection_platform"
    if not (root / "selection/weekly/fetch.py").is_file():
        pytest.skip("Requires sibling selection_platform")
    monkeypatch.syspath_prepend(str(root))
    from selection import config, db
    from selection.weekly import fetch, schema
    from selection.weekly.scope import DOGS_ID
    from selection.sources import mcp_client

    def forbidden(*args, **kwargs):
        pytest.fail("Real network or initialization is forbidden")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    engine = db.make_engine(url="sqlite:///" + str(tmp_path / "selection.sqlite3"))
    db.create_all(engine)
    with engine.begin() as conn:
        for node in ("11", "22", "33", "44", "55"):
            conn.execute(db.browse_node.insert().values(
                node_id=node, source="sorftime_only" if node == "55" else "amazon", path_names=node))
            conn.execute(db.browse_edge.insert().values(parent_id=DOGS_ID, child_id=node, source="amazon"))
        conn.execute(schema.issue.insert().values(week=THIS_WEEK, status="published", note="keep me"))
    env = SimpleNamespace(root=root, db=db, fetch=fetch, schema=schema, engine=engine, calls=[], clients=[],
                          reads=0, balance=3200, budget=100, floor=3000, cost=10, mode="normal", extra=False)
    def settings(*args, **kwargs):
        return SimpleNamespace(root=root, fetch_sleep=0, weekly_budget=env.budget, credit_floor=env.floor,
                               dogs_exclude=("44", "22") if env.extra else ("44",),
                               mcp_amazon_url="https://fake.invalid/?key=SECRET",
                               db=dict(host="localhost", database="isolation", port=3306))

    class FakeClient:
        def __init__(self, url, *, retries=3, session=None, **kwargs):
            env.clients.append(retries)
            if session is not None:
                # A paid request must not follow a 307 redirect and be billed twice.
                assert session.max_redirects == 0

        def credits(self):
            env.reads += 1
            return env.balance

        def call_tool(self, name, args):
            env.calls.append((name, args))
            env.balance -= env.cost
            if env.mode == "error":
                raise mcp_client.SorftimeCallError("network", "SECRET")
            if env.mode == "malformed":
                return "SECRET"
            if env.mode == "invalid":
                return '{"data":[{}]}'
            if env.mode == "no_data":
                return '{"data":[]}'
            if env.mode == "two":
                return '{"data":[{"asin":"A"},{"asin":"B"}]}'
            return json.dumps({"data": [{"asin": "EXAMPLE" + args["node_id"]}]})

    monkeypatch.setattr(config, "load_settings", settings)
    monkeypatch.setattr(db, "create_all", forbidden)
    monkeypatch.setattr(db, "make_engine", lambda *a, **kw: engine)
    monkeypatch.setattr(mcp_client, "McpClient", FakeClient)
    yield env
    engine.dispose()


def rows(env, table):
    with env.engine.connect() as conn:
        return conn.execute(select(table)).all()


def insert_result(env, node, *, status="no_data", snapshot=False, running=False):
    with env.engine.begin() as conn:
        identity = conn.execute(env.db.fetch_batch.insert().values(
            scope="weekly:" + THIS_WEEK, status="running" if running else "done",
            mode="missing", credits_end=3400)).inserted_primary_key[0]
        if status:
            conn.execute(env.db.fetch_item.insert().values(
                node_id=node, batch_id=identity, tool="category_products", status=status))
        if snapshot:
            conn.execute(env.schema.product_snapshot.insert().values(
                node_id=node, asin="SAVED", parent_asin="SAVED", week=THIS_WEEK, batch_id=identity))


@pytest.mark.parametrize("mode", ["normal", "no_data"])
def test_missing_only_confirmed_no_publishing_paid_calls_or_cross_week(project, mode):
    insert_result(project, "11", status="ok", snapshot=True)
    insert_result(project, "22")
    project.mode = mode
    params = dict(DOGS, budget=10)
    reply = native.action(extras, "preview", params, project.root, NOW)
    item, = reply["items"]
    assert item["state"] == "ready" and "10" in item["note"] and THIS_WEEK in item["note"]
    assert "category_products" in str(reply["disclosure"]) and "SECRET" not in str(reply)
    assert project.clients == [] and not project.reads and not project.calls
    result = native.action(extras, "execute", params, project.root, NOW, expected=item["digest"])
    assert result["state"] == "succeeded" and "10" in result["note"] and "SECRET" not in str(result)
    assert project.clients == [1]
    assert project.calls == [("category_products", dict(amz_site="US", node_id="33"))]
    assert rows(project, project.schema.issue)[0].note == "keep me"
    saved = rows(project, project.schema.product_snapshot)
    assert saved[0].asin == "SAVED" and len(saved) == (1 if mode == "no_data" else 2)
    assert native.action(extras, "preview", params, project.root, NOW)["items"][0]["state"] == "skip"
    assert len(project.clients) == 1


@pytest.mark.parametrize("case", ["budget", "floor_config", "record", "old_snapshot", "busy", "cap"])
def test_unsafe_or_expensive_previews_no_debit(project, case):
    params = DOGS
    if case == "budget":
        params = dict(DOGS, budget=29)
    if case == "floor_config":
        project.floor = -1
    if case == "record":
        insert_result(project, "11", status="ok")
    if case == "old_snapshot":
        insert_result(project, "22", status=None, snapshot=True)
    if case == "busy":
        insert_result(project, "11", status=None, running=True)
    if case == "cap":
        project.budget = 15
    plan = extras.preview(params, project.root, NOW)
    assert plan["items"][0]["state"] == "blocked" and "SECRET" not in str(plan)
    assert not project.calls and not project.clients


@pytest.mark.parametrize("case", ["balance", "changed", "week", "budget", "target", "lock"])
def test_recheck_before_every_charge(project, monkeypatch, case):
    plan = extras.preview(DOGS, project.root, NOW)
    assert plan["items"][0]["state"] == "ready"
    params = DOGS
    instant = NOW
    if case == "balance":
        project.balance = 3029
    if case == "changed":
        insert_result(project, "11")
    if case == "week":
        instant += timedelta(days=7)
    if case == "budget":
        params = dict(DOGS, budget=300)
    if case == "target":
        project.extra = True
    if case == "lock":
        def busy(*args):
            raise project.fetch.WeeklyFetchBusy()
        monkeypatch.setattr(project.fetch, "weekly_fetch_lock", busy)
    result = extras.execute(params, project.root, instant, plan["binding"])
    assert result["state"] in ("failed", "needs_review") and not project.calls
    assert not rows(project, project.schema.product_snapshot)


@pytest.mark.parametrize("mode", ["error", "malformed", "invalid", "cost"])
def test_failed_paid_call_stops_before_next_node_and_is_not_retried(project, mode):
    plan = extras.preview(DOGS, project.root, NOW)
    project.mode = mode
    if mode == "cost":
        project.cost = 20
    result = extras.execute(DOGS, project.root, NOW, plan["binding"])
    assert result["state"] == "needs_review" and "SECRET" not in str(result)
    assert project.clients == [1] and len(project.calls) == 1
    if mode != "cost":
        assert not rows(project, project.schema.product_snapshot)
    assert rows(project, project.schema.issue)[0].note == "keep me"


def test_verify_actual_node_coverage_not_only_batch_code(project, monkeypatch):
    plan = extras.preview(DOGS, project.root, NOW)
    def incomplete(engine, *args, **kwargs):
        with engine.begin() as conn:
            return conn.execute(project.db.fetch_batch.insert().values(
                scope="weekly:" + THIS_WEEK, status="done", mode="missing",
                nodes_done=3, nodes_total=3, nodes_failed=0,
                credits_start=3200, credits_end=3170)).inserted_primary_key[0]
    monkeypatch.setattr(project.fetch, "run_locked_weekly_fetch", incomplete)
    result = extras.execute(DOGS, project.root, NOW, plan["binding"])
    assert result["state"] == "needs_review" and not project.calls


def test_incomplete_product_persistence_stops_before_another_debit(project, monkeypatch):
    project.mode = "two"
    plan = extras.preview(DOGS, project.root, NOW)
    save = project.fetch._write_products
    def partial(conn, period, node, batch, products):
        return save(conn, period, node, batch, products[:1])
    monkeypatch.setattr(project.fetch, "_write_products", partial)
    result = extras.execute(DOGS, project.root, NOW, plan["binding"])
    assert result["state"] == "needs_review"
    assert len(project.calls) == 1


@pytest.mark.parametrize("day,hour", [(14, 5), (14, 6), (20, 23)])
def test_no_paid_work_around_weekly_launch(project, day, hour):
    plan = extras.preview(DOGS, project.root, NOW)
    report = extras.execute(DOGS, project.root, NOW.replace(day=day, hour=hour), plan["binding"])
    assert report["state"] != "succeeded" and not project.clients and not project.calls


def test_stop_before_another_paid_node_if_week_rolls_over(project, monkeypatch):
    from scheduler.repairs import extras_selection
    sunday = NOW.replace(day=20, hour=22, minute=59)
    plan = extras.preview(DOGS, project.root, sunday)
    monkeypatch.setattr(extras_selection, "monotonic", lambda: 90 if project.calls else 0, raising=False)
    report = extras.execute(DOGS, project.root, sunday, plan["binding"])
    assert report["state"] == "needs_review" and len(project.calls) == 1


def test_multiple_missing_nodes_exact_total_no_extra_calls(project):
    result = native.action(extras, "preview", DOGS, project.root, NOW)
    report = native.action(extras, "execute", DOGS, project.root, NOW, expected=result["items"][0]["digest"])
    assert report["state"] == "succeeded"
    assert [request[1]["node_id"] for request in project.calls] == ["11", "22", "33"]
    assert project.balance == 3170 and "30" in report["note"]
