"""Exercise the actual project libraries with isolated databases and offline inputs only."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from scheduler.repairs import native

BASE = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 15, 17, 0, tzinfo=timezone(timedelta(hours=8)))
US = dict(key="weekly-us", country="US", dates=["2026-12-07"], contents=["weekly"], budget=0)
UK = dict(US, key="weekly-uk", country="UK")
MARKET = dict(US, key="tiktok-market", contents=["products"])
DOGS = dict(US, key="selection-weekly", dates=[], contents=["missing_nodes"], budget=50)


@pytest.fixture
def provider(monkeypatch):
    import socket
    def forbidden(*args, **kwargs):
        pytest.fail("Production networking forbidden")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    return importlib.import_module("scheduler.repairs.extras")


@pytest.mark.parametrize("selection", [
    dict(US, key="not-registered"), dict(US, country="UK"), dict(US, dates=["2026-12-14"]),
    dict(US, dates=["2026-12-08"]), dict(US, contents=["lingxing"]), dict(US, budget=1),
    dict(UK, dates=["2026-12-07"] * 2), dict(US, dates=["1999-12-27"]),
    dict(MARKET, country="UK"), dict(MARKET, dates=["2026-12-15"]), dict(MARKET, contents=["leads"]),
    dict(MARKET, dates=["2026-12-02", "2026-11-18"]), dict(MARKET, contents=["products", "products"]),
    dict(DOGS, budget=True), dict(DOGS, budget=0), dict(DOGS, budget=5001), dict(DOGS, country="UK"),
    dict(DOGS, dates=["2026-12-14"]), dict(DOGS, contents=["weekly-run"]),
    dict(US, path="private"), dict(US, key="ads-sp-us", contents=["reports"]),
])
def test_exact_project_bounds(provider, selection, tmp_path):
    with pytest.raises(ValueError):
        provider.preview(selection, tmp_path, NOW)


def test_reject_multistep_execute(provider, tmp_path):
    for params in [dict(US, dates=["2026-11-30", "2026-12-07"]), dict(MARKET, contents=["lives", "videos"])]:
        with pytest.raises(ValueError):
            provider.execute(params, tmp_path, NOW, {})


def test_missing_dependency_degrades_without_sensitive_detail(provider, tmp_path):
    for params in (US, MARKET, DOGS):
        reply = provider.preview(params, tmp_path, NOW)
        assert reply["items"][0]["state"] == "blocked"
        assert "tmp" not in str(reply).lower() and str(tmp_path) not in str(reply)
        assert provider.execute(params, tmp_path, NOW, {})["state"] == "failed"


@pytest.fixture
def market(tmp_path, monkeypatch):
    import sys
    root = BASE / "tiktok-dev-api"
    if not (root / "market/collect.py").is_file():
        pytest.skip("Requires sibling tiktok-dev-api")
    monkeypatch.syspath_prepend(str(root))
    # Preserve other projects' generically named module bindings, even in combined suites.
    for name in ("market", "market.collect", "market.store", "scheduler.repairs.extras_market"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delattr(sys.modules["scheduler.repairs"], "extras_market", raising=False)
    info = dict(shops=[dict(id="fake-private-id", region="US")], app_key="private-key",
                token_metadata=dict(access_token_expire_in=int(NOW.timestamp()) + 86400))
    auth = tmp_path / "fake-record"
    auth.write_text("synthetic", encoding="utf-8")
    path = tmp_path / "board.sqlite3"
    env = SimpleNamespace(root=root, path=path, calls=[], loads=[], auth=info, result="good", on_call=None)
    monkeypatch.setitem(sys.modules, "config", SimpleNamespace(
        ROOT=root, auth_record_path=lambda: auth, load_env_files=lambda: None))

    def credentials(path, record):
        env.loads.append("loaded")
        assert path == auth and record is info
        return dict(app_secret="stub", access_token="fake", shop_cipher="demo"), "fake"

    def sender(_credentials, method, uri, query, body):
        env.calls.append((method, uri, query, body))
        if env.on_call:
            env.on_call()
        board = uri.split("/")[-2]
        if env.result == "new":
            reply = dict(code=28001022, message="private on or before 2026-12-03")
        elif env.result == "error":
            reply = dict(code=12345, message="private")
        else:
            rows = [dict(rank=1, id="14", open_id="id-7", name="fixture")]
            if env.result == "empty":
                rows = []
            if env.result == "bad":
                rows.append(dict(rank=1, id="malformed"))
            if env.result == "truncated":
                rows.append(None)
            reply = dict(code=0, data={board: rows})
        return dict(http_status=200, response=reply)

    monkeypatch.setitem(sys.modules, "auth_record", SimpleNamespace(
        _read_record=lambda record: info, _read_secrets=credentials, SellerCredentials=lambda *args: "internal"))
    monkeypatch.setitem(sys.modules, "reference.probe", SimpleNamespace(send=sender))
    from market import store, collect
    monkeypatch.setattr(store, "backend_name", lambda: "sqlite")
    monkeypatch.setattr(store, "sqlite_path", lambda: path)
    monkeypatch.setattr(collect, "MIN_INTERVAL_SECONDS", 0)
    env.store = store.Store.open("sqlite", sqlite_file=path)
    monkeypatch.setattr(store.Store, "open", lambda *a, **kw: pytest.fail("Store.open runs DDL"))
    monkeypatch.setattr(store.Store, "ensure_schema", lambda *a: pytest.fail("DDL"))
    yield env
    env.store.close()
    for name in ("market.collect", "market.store", "market", "scheduler.repairs.extras_market"):
        sys.modules.pop(name, None)
    if hasattr(sys.modules["scheduler.repairs"], "extras_market"):
        delattr(sys.modules["scheduler.repairs"], "extras_market")


def board_rows(market):
    return market.store.rows("SELECT board,snapshot_date,time_slot,category_id,item_count,status FROM board_runs")


def insert_board(market, board="products", slot="1D", cat="", status="ok"):
    items = [dict(item_rank=1, item_id="before", raw="{}", metrics="{}")] if status == "ok" else []
    market.store.save_board(board, MARKET["dates"][0], slot, cat, "USD", status, items)


@pytest.mark.parametrize("board", ["products", "lives", "videos", "creators"])
def test_market_exact_site_day_board_no_auth_on_preview(provider, market, board):
    params = dict(MARKET, contents=[board])
    insert_board(market, board, "7D")
    insert_board(market, board, "1D", "specific")
    reply = native.action(provider, "preview", params, market.root, NOW)
    item, = reply["items"]
    assert item["state"] == "ready" and not market.calls and not market.loads
    assert "private" not in str(reply) and "1D" in str(reply)
    assert len(board_rows(market)) == 2
    result = native.action(provider, "execute", params, market.root, NOW, expected=item["digest"])
    assert result["state"] == "succeeded"
    query = dict(date="2026-12-07", time_slot="1D", currency="USD")
    if board == "creators":
        query.update(author_type="ALL")
    assert market.calls == [("GET", f"/analytics/202511/{board}/bestselling", query, None)]
    rows = board_rows(market)
    assert len(rows) == 3
    assert dict(board=board, snapshot_date="2026-12-07", time_slot="1D",
                category_id="", status="ok", item_count=1) in rows
    assert provider.preview(params, market.root, NOW)["items"][0]["state"] == "skip"


def test_market_skip_complete_and_preserve_mismatched_records(provider, market):
    insert_board(market)
    both = dict(MARKET, contents=["products", "videos"])
    result = native.action(provider, "preview", both, market.root, NOW)
    assert [i["state"] for i in result["items"]] == ["skip", "ready"]
    market.store.execute("UPDATE board_runs SET item_count=12")
    market.store.connection.commit()
    assert provider.preview(MARKET, market.root, NOW)["items"][0]["state"] == "blocked"
    market.store.execute("DELETE FROM board_runs")
    market.store.connection.commit()
    assert provider.preview(MARKET, market.root, NOW)["items"][0]["state"] == "blocked"
    assert not market.calls and not market.loads


@pytest.mark.parametrize("reason", ["wrong", "mixed", "unknown", "expired"])
def test_market_missing_us_proof_or_expired_credentials_never_call(provider, market, reason):
    if reason == "wrong":
        market.auth["shops"][0]["region"] = "CA"
    if reason == "mixed":
        market.auth["shops"].append(dict(region="UK", id="private2"))
    if reason == "unknown":
        market.auth["shops"] = []
    if reason == "expired":
        market.auth["token_metadata"]["access_token_expire_in"] = 99
    result = provider.preview(MARKET, market.root, NOW)
    assert result["items"][0]["state"] == "blocked" and "private" not in str(result)
    assert not market.calls and not market.loads


@pytest.mark.parametrize("kind", ["new", "error", "empty", "bad", "truncated"])
def test_market_empty_or_invalid_response_not_committed(provider, market, kind):
    market.result = kind
    insert_board(market, status="empty")
    before = board_rows(market)
    plan = provider.preview(MARKET, market.root, NOW)
    assert plan["items"][0]["state"] == "ready"
    result = provider.execute(MARKET, market.root, NOW, plan["binding"])
    assert result["state"] in ("failed", "needs_review") and "private" not in str(result)
    assert board_rows(market) == before


def test_market_lock_recheck_racing_collection_keeps_other_writer(provider, market):
    plan = provider.preview(MARKET, market.root, NOW)
    market.on_call = lambda: insert_board(market)
    assert provider.execute(MARKET, market.root, NOW, plan["binding"])["state"] == "skipped"
    assert market.store.rows("SELECT item_id FROM board_items") == [dict(item_id="before")]


def test_market_reject_changed_shop_before_decrypting(provider, market):
    plan = provider.preview(MARKET, market.root, NOW)
    market.auth["shops"][0]["id"] = "different"
    result = provider.execute(MARKET, market.root, NOW, plan["binding"])
    assert result["state"] in ("failed", "needs_review") and not market.loads and not market.calls


@pytest.mark.parametrize("change", ["saved", "file"])
def test_reauthorization_of_same_set_of_shops_revokes_market_preview(provider, market, change):
    import config
    market.auth["shops"].append(dict(id="another", region="US"))
    market.auth["saved_at_utc"] = "2026-12-11T10:30:00+00:00"
    plan = provider.preview(MARKET, market.root, NOW)
    assert plan["items"][0]["state"] == "ready" and not market.loads
    if change == "saved":
        market.auth["saved_at_utc"] = "2026-12-14T12:30:00+00:00"
    else:
        config.auth_record_path().write_text("different synthetic version", encoding="utf-8")
    result = provider.execute(MARKET, market.root, NOW, plan["binding"])
    assert result["state"] == "needs_review" and not market.calls and not market.loads


def test_market_shop_change_between_checked_plan_and_fetch_cannot_make_a_request(provider, market, monkeypatch):
    import auth_record
    plan = provider.preview(MARKET, market.root, NOW)
    first = [True]
    def metadata(_path):
        if first:
            first.pop()
            return market.auth
        return dict(market.auth, shops=[dict(region="US", id="different-account")])
    monkeypatch.setattr(auth_record, "_read_record", metadata)
    result = provider.execute(MARKET, market.root, NOW, plan["binding"])
    assert result["state"] in ("failed", "needs_review") and not market.calls


def test_maximum_mixed_market_preview_has_stable_single_step_binding(provider, market):
    params = dict(MARKET, dates=[f"2026-12-{day:02d}" for day in range(1, 15)],
                  contents=["creators", "lives", "products", "videos"])
    result = native.action(provider, "preview", params, market.root, NOW)
    assert len(result["items"]) == 56 and len(result["disclosure"]) <= 6
    assert all(item["state"] == "ready" for item in result["items"])
    assert result["items"][26] == native.action(provider, "preview", MARKET, market.root, NOW)["items"][0]
    assert not market.loads and not market.calls


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    root = BASE / "ads_dashboard"
    if not (root / "ads_funnel/api/db.py").is_file():
        pytest.skip("Requires sibling ads_dashboard")
    monkeypatch.syspath_prepend(str(root))
    import pandas as pd
    from sqlalchemy import create_engine, event
    from ads_funnel.api import db
    from ads_funnel.api.report_sources import scheduled_runner, scheduled_store, service, base, amazon_ads

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected real credentials, connection or initialization")
    monkeypatch.setattr(db, "_load_config", forbidden)
    monkeypatch.setattr(db, "init_db", forbidden)
    monkeypatch.setattr(amazon_ads, "get_amazon_ads_engine", forbidden)
    engine = create_engine("sqlite:///:memory:")
    monkeypatch.setattr(db, "get_engine", lambda: engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TABLE reports (
            id INTEGER PRIMARY KEY, data_source TEXT, title TEXT, country TEXT, week_key TEXT,
            week_start TEXT, week_end TEXT, weeks TEXT, wk_dates TEXT, data TEXT,
            camp_file TEXT, port_file TEXT, created_at TIMESTAMP,
            UNIQUE(data_source,country,week_key))""")
    sql = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, query, *args: sql.append(query.lower().strip()))
    settings = dict(host="localhost", port=3306, target_database="fixture", source_database="ads")
    monkeypatch.setattr(scheduled_runner, "current_target_identity", lambda: dict(settings))
    stores = {}
    for site in ("US", "UK"):
        monkeypatch.setitem(scheduled_store.DEFAULT_STATE_PATHS, site, tmp_path / site / "state.sqlite3")
        store = scheduled_store.ScheduledStore(country=site)
        with store.runner_lock(create=True):
            store.initialize(target_identity=settings, now_utc=NOW)
            store.activate(NOW)
        stores[site] = store
    env = SimpleNamespace(settings=settings, root=root, engine=engine, db=db, stores=stores, sql=sql,
                          missing=None, country=None, spend=3.25, service=service, loads=[], enabled=True)

    class Frames:
        @contextmanager
        def refresh_snapshot(self):
            yield self

        def selection_directory(self, country):
            return dict(coverage_start="2025-01-01", coverage_end="2026-12-13")

        def coverage(self, country):
            return base.SourceCoverage(date(2025, 1, 1), date(2026, 12, 13), None)

        def load_frames(self, country, start, end):
            env.loads.append((country, start, end))
            records = [(pd.Timestamp(start + timedelta(days=n)), env.country or country,
                        "example-" + kind, "SL_KW", kind, 20, 1, env.spend, 4.5, 1)
                       for n in range(7) for kind in ("SP", "SB2") if (n, kind) != env.missing]
            rows = pd.DataFrame(records, columns=base.CANONICAL_CAMPAIGN_COLUMNS)
            ports = rows.loc[:, list(base.CANONICAL_PORTFOLIO_COLUMNS)].copy()
            return base.SourceFrames(rows, ports, len(rows))

    def enabled(source, country):
        if not env.enabled:
            raise base.SourceUnavailableError("private 1234")
        assert source == "amazon_ads_api" and country in ("US", "UK")
    monkeypatch.setattr(service, "ensure_source_enabled", enabled)
    monkeypatch.setattr(service, "get_source", lambda source: Frames())
    yield env
    engine.dispose()


def weekly_rows(dashboard):
    with dashboard.engine.connect() as conn:
        return conn.exec_driver_sql(
            "SELECT data_source,country,week_key,week_start,week_end,title FROM reports ORDER BY id").all()


def existing(dashboard, *, key="26W50", country="US", source="amazon_ads_api"):
    with dashboard.engine.begin() as conn:
        conn.exec_driver_sql("""INSERT INTO reports(data_source,country,week_key,title,created_at)
            VALUES(?,?,?,'keep original','2026-01-20 12:30:00')""", (source, country, key))


@pytest.mark.parametrize("params,week", [(US, "26W50"), (UK, "26W50"), (dict(UK, dates=["2025-12-29"]), "26W01")])
def test_real_weekly_payload_and_project_lock_no_source_or_station_leak(provider, dashboard, params, week):
    existing(dashboard, key=week, country=params["country"], source="lingxing")
    existing(dashboard, key=week, country="UK" if params["country"] == "US" else "US")
    dashboard.sql.clear()
    result = native.action(provider, "preview", params, dashboard.root, NOW)
    item, = result["items"]
    assert item["state"] == "ready" and week in item["note"] and result["disclosure"]
    assert all(stmt.startswith(("select", "pragma")) for stmt in dashboard.sql)
    start = date.fromisoformat(params["dates"][0])
    end = start + timedelta(days=6)
    assert set(dashboard.loads) == {(params["country"], start, end)}
    report = native.action(provider, "execute", params, dashboard.root, NOW, expected=item["digest"])
    assert report["state"] == "succeeded"
    rows = weekly_rows(dashboard)
    assert len(rows) == 3
    assert rows[0][-1] == rows[1][-1] == "keep original"
    assert tuple(rows[-1][:5]) == ("amazon_ads_api", params["country"], week, str(start), str(end))
    assert provider.preview(params, dashboard.root, NOW)["items"][0]["state"] == "skip"


@pytest.mark.parametrize("case", ["missing", "country", "disabled", "ledger", "identity"])
def test_weekly_block_without_real_coverage_or_permission(provider, dashboard, case):
    if case == "missing":
        dashboard.missing = (6, "SB2")
    if case == "country":
        dashboard.country = "UK"
    if case == "disabled":
        dashboard.enabled = False
    if case == "ledger":
        dashboard.stores["US"].deactivate()
    if case == "identity":
        dashboard.settings["host"] = "other"
    reply = provider.preview(US, dashboard.root, NOW)
    assert reply["items"][0]["state"] == "blocked" and "private" not in str(reply)
    assert not weekly_rows(dashboard)


def test_alias_and_race_never_refresh_existing_week(provider, dashboard):
    params = dict(UK, dates=["2025-12-29"])
    plan = provider.preview(params, dashboard.root, NOW)
    assert plan["items"][0]["state"] == "ready"
    existing(dashboard, country="UK", key="26W1")
    reply = provider.execute(params, dashboard.root, NOW, plan["binding"])
    assert reply["state"] == "skipped"
    assert weekly_rows(dashboard)[0][-1] == "keep original" and len(weekly_rows(dashboard)) == 1


def test_weekly_source_drift_lock_contention_and_fake_success_are_not_success(provider, dashboard, monkeypatch):
    plan = provider.preview(US, dashboard.root, NOW)
    assert plan["items"][0]["state"] == "ready"
    dashboard.spend = 4.0
    assert provider.execute(US, dashboard.root, NOW, plan["binding"])["state"] != "succeeded"
    assert not weekly_rows(dashboard)
    dashboard.spend = 3.25
    with dashboard.db.report_refresh_lock("amazon_ads_api", "US"):
        assert provider.execute(US, dashboard.root, NOW, plan["binding"])["state"] != "succeeded"
    monkeypatch.setattr(dashboard.db, "upsert_week_report", lambda *a, **kw: 1)
    assert provider.execute(US, dashboard.root, NOW, plan["binding"])["state"] == "needs_review"
    assert not weekly_rows(dashboard)


@pytest.mark.parametrize("state", ["not_enqueued", "pending", "running", "retry_wait"])
def test_automatic_occurrence_owns_only_its_week(provider, dashboard, state):
    from ads_funnel.api.report_sources.scheduled_policy import due_occurrences
    later = NOW + timedelta(days=3)
    store = dashboard.stores["US"]
    plan = provider.preview(US, dashboard.root, NOW)
    with store.runner_lock():
        if state != "not_enqueued":
            store.enqueue(due_occurrences(NOW, later, country="US"))
        if state in ("running", "retry_wait"):
            attempt = store.start_attempt(store.next_pending(later)["id"], later)
            if state == "retry_wait":
                store.finish_attempt(attempt, now_utc=later, outcome="failed", error_code="incomplete")
    assert provider.preview(US, dashboard.root, later)["items"][0]["state"] == "blocked"
    assert provider.execute(US, dashboard.root, later, plan["binding"])["state"] != "succeeded"
    assert provider.preview(dict(US, dates=["2026-11-30"]), dashboard.root, later)["items"][0]["state"] == "ready"
    assert not weekly_rows(dashboard)
