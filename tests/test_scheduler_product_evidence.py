from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scheduler.evidence import BJ


NOW = datetime(2026, 12, 15, 17, 50, tzinfo=BJ)


def table():
    return dict(sources=[], tasks=[
        dict(key="product-refresh", enabled=None, execution="待核实", last_result="待核实", last_run=None,
             data_state="待核实", data_date="", data_note="仅核对定义。", logs=[]),
        dict(key="ads-web"),
    ])


@pytest.fixture
def local():
    db = sqlite3.connect(":memory:")
    # Model a MySQL session using UTC, distinct from the local product application's wall clock.
    db.create_function("UNIX_TIMESTAMP", 1, lambda v: int(datetime.fromisoformat(v).replace(tzinfo=timezone.utc).timestamp()))
    db.executescript("""
        CREATE TABLE listing_fetch_config(enabled, dynamic_last_fetched, trend_last_fetched, review_last_fetched);
        CREATE TABLE listing_fetch_log(id INTEGER PRIMARY KEY, trigger_type, tool_name, status, called_at, error_msg);
    """)
    yield db
    db.close()


def test_no_enabled_products_is_not_an_outage_or_a_success(local):
    from scheduler.product_evidence import ProductEvidence, query_product
    local.execute("INSERT INTO listing_fetch_config VALUES(0, '2026-12-15 00:01:02', NULL, NULL)")
    local.execute("PRAGMA query_only = ON")
    calls = []

    def load(root):
        calls.append(root)
        return query_product(local.cursor())

    reader = ProductEvidence(load)
    unrelated = dict(sources=[], tasks=[dict(key="ads-web")])
    reader.attach(unrelated, Path("."), NOW)
    assert not calls and not unrelated["sources"]
    page = table()
    reader.attach(page, Path("."), NOW)
    reader.attach(table(), Path("."), NOW)
    row, other = page["tasks"]
    assert len(calls) == 1 and page["sources"][-1]["available"]
    assert row["data_state"] == "无启用商品" and not row["data_date"] and not row["logs"]
    assert row["enabled"] is None and row["execution"] == row["last_result"] == "待核实"
    assert other == dict(key="ads-web")


def test_latest_enabled_saves_are_independent_of_seven_scheduled_entries(local):
    from scheduler.product_evidence import ProductEvidence, query_product
    local.executemany("INSERT INTO listing_fetch_config VALUES(?,?,?,?)", [
        (1, "2026-12-14 16:10:00+00:00", None, "2026-12-11 06:42:00+08:00"),
        (1, "2026-12-10 01:10:10+08:00", "2026-12-12 06:00:00+08:00", None),
    ])
    local.executemany("INSERT INTO listing_fetch_log VALUES(NULL, ?, ?, ?, ?, 'PRIVATE')", [
        ("scheduler", "product_trend", "success", f"2026-12-14 0{n}:00:00") for n in range(6)
    ] + [
        ("scheduler", "product_detail_dynamic", "skip", "2026-12-14 14:00:00"),
        ("scheduler", "product_reviews", "fail", "2026-12-14 16:05:00"),
        ("scheduler", "product_detail_static", "fail", "2026-12-14 17:05:00"),
        ("manual", "product_reviews", "success", "2026-12-14 18:05:00"),
    ])
    local.execute("PRAGMA query_only = ON")
    evidence = query_product(local.cursor())
    assert "PRIVATE" not in str(evidence) and "static" not in str(evidence)
    page = table()
    ProductEvidence(lambda _: evidence).attach(page, Path("."), NOW)
    row = page["tasks"][0]
    assert row["data_date"] == "2026-12-15" and row["data_state"] == "有保存记录"
    assert all(s in row["data_note"] for s in ("2", "手动", "2026-12-12", "2026-12-11"))
    assert row["execution"] == row["last_result"] == "待核实" and row["last_run"] is None
    assert len(row["logs"]) == 7 and row["logs"][0]["at"] == "2026-12-15T00:05:00+08:00"
    assert [l["result"] for l in row["logs"][:3]] == ["失败", "已跳过", "成功"]
    assert all(kind in entry["note"] for kind, entry in zip(("评论", "动态", "趋势"), row["logs"]))


@pytest.mark.parametrize("damage", ["timeout", "future", "status"])
def test_untrusted_evidence_cannot_leak_or_change_the_definition(local, damage):
    from scheduler.product_evidence import ProductEvidence, query_product
    local.execute("INSERT INTO listing_fetch_config VALUES(1, NULL, NULL, NULL)")
    local.execute("INSERT INTO listing_fetch_log VALUES(NULL, 'scheduler', 'product_reviews', ?, ?, 'PRIVATE')",
                  ("PRIVATE" if damage == "status" else "success",
                   "2026-12-16 06:00:00" if damage == "future" else "2026-12-14 16:05:00"))

    def load(root):
        if damage == "timeout":
            raise subprocess.TimeoutExpired("PRIVATE", 3)
        return query_product(local.cursor())

    page = table()
    ProductEvidence(load).attach(page, Path("."), NOW)
    assert not page["sources"][-1]["available"] and page["tasks"] == table()["tasks"]
    assert "PRIVATE" not in str(page)


def test_configuration_without_any_saved_dates_is_not_a_gap(local):
    from scheduler.product_evidence import ProductEvidence, query_product
    local.execute("INSERT INTO listing_fetch_config VALUES(1, NULL, NULL, NULL)")
    page = table()
    ProductEvidence(lambda _: query_product(local.cursor())).attach(page, Path("."), NOW)
    row = page["tasks"][0]
    assert row["data_state"] == "暂无保存记录" and not row["data_date"] and not row["logs"]
    assert row["last_result"] == "待核实" and page["sources"][-1]["available"]


def test_isolated_reader_fails_closed_on_incomplete_configuration(tmp_path):
    from scheduler.product_evidence import ProductEvidence
    # Deliberately incomplete fixture. No credentials or database address are required.
    (tmp_path / "config.json").write_text('{"host":"invalid.example","password":"PRIVATE"}')
    page = table()
    ProductEvidence().attach(page, tmp_path, NOW)
    assert not page["sources"][-1]["available"] and page["tasks"] == table()["tasks"]
    assert "PRIVATE" not in str(page)


def test_only_local_read_only_session_can_reach_the_tables(tmp_path, monkeypatch, local):
    from scheduler.product_evidence import _main
    monkeypatch.chdir(tmp_path)
    cursor = local.cursor()

    def execute(sql):
        if sql == "START TRANSACTION READ ONLY":
            local.execute("PRAGMA query_only=ON")
        else:
            assert local.execute("PRAGMA query_only").fetchone() == (1,)
            cursor.execute(sql)

    guarded = SimpleNamespace(execute=execute, fetchone=cursor.fetchone, fetchall=cursor.fetchall)
    database = SimpleNamespace(cursor=lambda: nullcontext(guarded))
    monkeypatch.setitem(sys.modules, "pymysql", SimpleNamespace(connect=lambda **opts: nullcontext(database)))
    config = dict(host="invalid.example", user="fixture", password="PRIVATE", port=3306, database="fixture")
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError):
        _main()
    path.write_text(json.dumps(dict(config, host="localhost")))
    assert _main() == (0, [None, None, None], [])


def test_unknown_status_cannot_leave_the_isolated_reader(local):
    from scheduler.product_evidence import query_product
    local.execute("INSERT INTO listing_fetch_log VALUES(NULL, 'scheduler', 'product_trend', 'PRIVATE', "
                  "'2026-12-14 03:00:00', 'PRIVATE')")
    with pytest.raises(ValueError):
        query_product(local.cursor())
