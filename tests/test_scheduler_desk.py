"""The workspace joins the real monitor projection to local, read-only evidence."""

import json
from pathlib import Path
import sqlite3
from datetime import datetime, timedelta

import pytest

import portal
from scheduler import inventory as windows_inventory
from scheduler.overview import Overview, PROJECT
from test_scheduler import inventory  # noqa: F401
from test_scheduler_evidence import digest, night, save
from test_scheduler_inventory import projects, windows  # noqa: F401


SECRET = "PRIVATE_TOKEN"
SP = "amazon_official_sp"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf8")
    return path


@pytest.fixture
def workspace(projects, tmp_path, monkeypatch):
    roots = {p: tmp_path / p for p in (PROJECT, SP, "ads", "selection", "tiktok", "products")}
    for path in roots.values():
        (path / "logs").mkdir(parents=True)
    projects.roots = roots
    projects.home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: projects.home))
    projects.codex = projects.home / ".codex"
    projects.tasks.append(windows("AmazonReportWeekly-UK", "ads", path="\\AdsDashboard\\"))
    return projects


def local_definitions(ws):
    write(ws.roots["products"] / "core/scheduler.py",
          'def start_scheduler():\n    scheduler.add_job(_refresh_job, "interval", hours=1, id="listing_refresh")\n')
    write(ws.roots["products"] / "start.py", "async def lifespan(app):\n    start_scheduler()\n")
    for directory, name, root, hour in (
        ("automation", "Amazon US 每日库存与最低价格", ws.roots["ads"].parent / "amz mcp", 16),
        ("amazon-uk", "Amazon UK 每日库存与最低价格", ws.roots["ads"].parent / "amz mcp", 8),
        ("slip-lead-leash-mcp-daily-monitor", "Slip Lead Leash MCP Daily Monitor", ws.roots["ads"], 16),
        ("outside", SECRET, ws.home, 9),
    ):
        path = ws.codex / "automations" / directory
        write(path / "automation.toml", f'version = 1\nid = "{directory}"\nkind = "cron"\nname = "{name}"\n'
              f'prompt = "do not read {SECRET}"\nstatus = "PAUSED"\n'
              f'rrule = "FREQ=DAILY;BYHOUR={hour};BYMINUTE=0"\ncwds = {json.dumps([str(root)])}\n')
        write(path / "memory.md", SECRET)


def read(ws, *, available=True, history=None):
    from scheduler.desk import desk

    snapshot = portal.schedule_monitor.snapshot() if available else {"available": False, "groups": [], "error": SECRET}
    view = Overview(ws.roots[PROJECT], snapshot)
    summary = view.summary(view.default_plan())
    summary["inventory"] = windows_inventory(snapshot, summary)
    if history:
        history(summary["inventory"])
    result = desk(snapshot, summary, ws.roots, ws.now, codex_home=ws.codex)
    assert not any(value in json.dumps(result, ensure_ascii=False)
                   for value in (SECRET, "PRIVATE_", "private.invalid", "411773750468707", "1933207301971003"))
    assert len(result["tasks"]) == len({task["key"] for task in result["tasks"]})
    return {task["key"]: task for task in result["tasks"]}, result["sources"]


def test_scope_includes_only_registered_jobs_and_limited_codex_metadata(workspace, monkeypatch):
    local_definitions(workspace)
    original = Path.open

    def guarded(path, *args, **kwargs):
        assert path.name != "memory.md" and "outside" not in path.parts
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    tasks, sources = read(workspace)
    assert set(tasks) == {
        "ads-sp-us", "ads-sp-uk", "ads-sb-us", "ads-sb-uk", "ads-sp-morning", "ads-sb-morning",
        "weekly-us", "weekly-uk", "sp-api-promotions", "sp-api-influencer-amazon", "tiktok-market",
        "selection-weekly", "ads-web", "product-refresh", "codex-price-us", "codex-price-uk", "codex-slip-lead",
    }
    assert sum(t["source"] == "Windows" and t["kind"] == "scheduled" for t in tasks.values()) == 12
    assert tasks["ads-web"]["kind"] == "on_demand" and tasks["ads-web"]["data_state"] == "不适用"
    assert tasks["ads-web"]["last_result"] == "中断" and not tasks["ads-web"]["next_run"]
    assert tasks["product-refresh"]["source"] == "项目内" and "小时" in tasks["product-refresh"]["schedule"]
    assert tasks["product-refresh"]["enabled"] is None and tasks["product-refresh"]["execution"] == "待核实"
    assert tasks["ads-sp-morning"]["countries"] == ["US", "UK"]
    assert tasks["codex-price-uk"]["countries"] == ["UK"] and "08:00" in tasks["codex-price-uk"]["schedule"]
    for row in tasks.values():
        assert set(row) == {
            "key", "category", "title", "project", "project_name", "name", "source", "kind", "countries", "enabled",
            "schedule", "content", "execution", "last_result", "last_run", "next_run", "data_state", "data_date",
            "data_note", "retry_policy", "retry_note", "logs",
        } | ({"site_data"} if row["key"].endswith("-morning") else set())
        if row["source"] == "Codex":
            assert row["execution"] == "已暂停" and row["enabled"] is False
            assert row["last_run"] is row["next_run"] is None and row["data_state"] == "待核实"
        for line in row["logs"]:
            assert set(line) == {"at", "source", "result", "note"}
            assert line["at"] is None or datetime.fromisoformat(line["at"]).tzinfo
    assert all(set(source) == {"name", "note", "available"} for source in sources)


def test_new_aliases_duplicates_and_changed_locations_never_get_repair_identity(workspace):
    workspace.tasks[2]["name"] = "US ／ UK SP 定时拉取结果"
    workspace.tasks[7]["path"] = "\\Other\\"
    workspace.tasks.extend([
        windows("AmazonPromotionDailySync", "tiktok", path="\\Folder\\"),
        windows("New job", "tiktok", path="\\A\\"),
        windows("NEW JOB", "tiktok", path="\\a\\"),
        windows("New job", "tiktok", path="\\B\\"),
        windows("unrelated", "unregistered"),
        windows("selectionplatformweeklyinspiration", "selection"),
    ])
    rows, sources = read(workspace)
    assert rows["ads-sp-morning"]["name"] == "US ／ UK SP 定时拉取结果"
    assert "weekly-us" not in rows and "selection-weekly" not in rows
    assert sum(r["name"].lower() == "new job" for r in rows.values()) == 2
    assert all(r["name"] != "unrelated" for r in rows.values())
    assert all(r["key"].startswith("windows-") for r in rows.values()
               if r["name"].lower() == "new job" or r["project"] == "tiktok" and r["name"].startswith("Amazon"))
    assert any("重复" in s["note"] for s in sources)
    workspace.tasks.append(windows("AmazonAdsApiSpMorningCheckAndRecovery", PROJECT))
    rows, _ = read(workspace)
    assert "ads-sp-morning" not in rows


def test_missing_and_stale_sources_do_not_cancel_other_sources_or_claim_success(workspace):
    local_definitions(workspace)
    write(workspace.codex / "automations/automation/automation.toml", f'name = "{SECRET}"')
    tasks, sources = read(workspace, available=False)
    assert set(tasks) == {"product-refresh", "codex-price-uk", "codex-slip-lead"}
    assert {"Windows", "Codex"} <= {s["name"] for s in sources if not s["available"]}
    workspace.stamp -= timedelta(minutes=8)
    tasks, sources = read(workspace)
    assert all(t["execution"] == "待核实" and t["enabled"] is None and not t["next_run"]
               for t in tasks.values() if t["source"] == "Windows")
    assert tasks["tiktok-market"]["data_state"] == "待核实"
    assert any(not s["available"] and s["name"] == "Windows" for s in sources)


def test_ads_night_and_morning_use_latest_due_cycle_per_job_not_global_plan(workspace):
    logs = workspace.roots[PROJECT] / "logs"
    night(logs, start="20261212_220002")
    night(logs, start="20261213_000002")
    path, doc = digest(logs)
    doc["deliveredAt"] = "2026-12-13T07:07:00+08:00"
    save(path, doc)
    workspace.now = workspace.stamp = datetime.fromisoformat("2026-12-13T16:15:00+08:00")
    workspace.tasks[3].update(last_run="2026-12-13T00:00:00+08:00", last_result=2)
    workspace.tasks[5].update(last_run="2026-12-13T07:00:00+08:00", last_result=0)
    tasks, _ = read(workspace)
    us = tasks["ads-sb-us"]
    assert us["last_result"] == "失败" and us["data_date"] == "2026-12-11"
    assert us["data_state"] == "完整" and "2026-12-04" in us["data_note"]
    assert "2 次" in us["retry_note"] and any("429" in x["note"] for x in us["logs"])
    assert any("已送达" in x["note"] for x in tasks["ads-sb-morning"]["logs"])
    assert tasks["ads-sb-uk"]["data_state"] == "待核实"
    doc["countries"]["US"]["anchor"] = "2026-12-11"
    save(path, doc)
    tasks, _ = read(workspace)
    assert tasks["ads-sb-us"]["data_state"] == "有缺口"
    assert tasks["ads-sb-morning"]["data_state"] == "待核实"


def test_morning_site_views_keep_common_delivery_and_never_mix_site_results(workspace):
    logs = workspace.roots[PROJECT] / "logs"
    path, doc = digest(logs)
    doc["deliveredAt"] = "2026-12-13T07:07:00+08:00"
    uk = doc["countries"]["UK"]
    uk.update(state="READY", audit=json.loads(json.dumps(doc["countries"]["US"]["audit"])))
    uk["audit"]["complete"] = False
    uk["audit"]["days"]["D-1"]["complete"] = False
    uk["audit"]["days"]["D-1"]["stages"]["history"].update(complete=False, status="FAILED")
    save(path, doc)
    workspace.now = workspace.stamp = datetime.fromisoformat("2026-12-13T16:15:00+08:00")
    tasks, _ = read(workspace)
    morning = tasks["ads-sb-morning"]
    assert morning["data_state"] == "有缺口"
    views = morning["site_data"]
    assert views["US"]["data_state"] == "完整"
    assert views["UK"]["data_state"] == "有缺口"
    for site, other in (("US", "UK"), ("UK", "US")):
        view = views[site]
        assert set(view) == {"data_state", "data_date", "data_note", "logs"}
        assert view["data_date"] == "2026-12-11" and site in view["data_note"] and other not in view["data_note"]
        assert any("已送达" in line["note"] for line in view["logs"])
        assert any(site + " D-1" in line["note"] for line in view["logs"])
        assert all(other not in line["note"] for line in view["logs"])


def test_ads_unknown_execution_and_torn_pair_do_not_borrow_previous_result(workspace):
    logs = workspace.roots[PROJECT] / "logs"
    night(logs, start="20261212_220002")
    path, _ = night(logs, start="20261213_000002")
    path.write_bytes(b"{")
    workspace.now = workspace.stamp = datetime.fromisoformat("2026-12-13T01:00:00+08:00")
    workspace.tasks[3].update(last_run="2026-12-13T00:00:00+08:00", last_result=0xC000013A)
    workspace.active.add(("ads-sb-us", workspace.now.date() - timedelta(days=1)))
    rows, _ = read(workspace)
    assert rows["ads-sb-us"]["execution"] == "外层中断，业务仍在运行"
    assert rows["ads-sb-us"]["last_result"] == "中断"
    assert rows["ads-sb-us"]["data_state"] == "待核实"


def ledger(ws, country, *, wrong=False, busy=False):
    folder = "report-refresh-uk" if country == "UK" else "report-refresh"
    path = ws.roots["ads"] / ".runtime" / folder / "state.sqlite3"
    path.parent.mkdir(parents=True)
    conn = sqlite3.connect(path)
    due = int(datetime.fromisoformat("2026-12-11T03:00:00+08:00").timestamp())
    sid = "amazon-reports-" + country.lower() + "-weekly-v1"
    try:
        conn.executescript("""
            CREATE TABLE schedule(schedule_id,version,enabled,activated_at_utc,target_identity);
            CREATE TABLE occurrences(id,schedule_id,country,scheduled_at_utc,week_key,status,attempts_used,
                                     next_attempt_at_utc,last_error_code);
            CREATE TABLE attempts(id,occurrence_id,number,started_at_utc,finished_at_utc,outcome,error_code);
        """)
        conn.execute("INSERT INTO schedule VALUES (?,?,?,?,?)", (sid, 1, 1, due - 1, SECRET))
        conn.execute("INSERT INTO occurrences VALUES (1,?,?,?,?,?,?,?,?)",
                     (sid, "US" if wrong else country, due, "26W49", "retry_wait" if busy else "succeeded",
                      1 if busy else 2, due + 370 if busy else None, "report_refresh_busy" if busy else None))
        conn.execute("INSERT INTO attempts VALUES (1,1,1,?,?,?,?)", (due, due + 5, "failed", "source_unavailable"))
        conn.execute("INSERT INTO attempts VALUES (2,1,2,?,?,?,?)",
                     (due + 305, due + 310, "busy" if busy else "saved", "report_refresh_busy" if busy else None))
        conn.commit()
    finally:
        conn.close()
    return path


def test_weekly_uses_dated_business_attempts_not_windows_poll_or_other_site(workspace):
    path = ledger(workspace, "US")
    ledger(workspace, "UK", wrong=True)
    before = path.read_bytes()
    rows, sources = read(workspace)
    us = rows["weekly-us"]
    assert us["data_date"] == "26W49" and us["data_state"] == "已更新"
    assert "2 次" in us["retry_note"] and "1 次重试" in us["retry_note"]
    assert any(x["result"] == "失败" and "26W49" in x["note"] for x in us["logs"])
    assert us["last_result"] == "成功" and "唤醒" in us["content"]
    assert rows["weekly-uk"]["data_state"] == "待核实"
    assert any(not s["available"] and "英国站广告周报" in s["note"] for s in sources)
    assert path.read_bytes() == before and list(path.parent.iterdir()) == [path]


def test_busy_attempts_do_not_consume_weekly_retry_and_sidecars_never_ignored(workspace):
    path = ledger(workspace, "US", busy=True)
    task = read(workspace)[0]["weekly-us"]
    assert task["data_state"] not in ("已更新", "完整")
    assert "1 次" in task["retry_note"] and "0 次重试" in task["retry_note"]
    assert "03:06:10" in task["retry_note"] and any("占用" in line["note"] for line in task["logs"])
    write(path.with_suffix(".sqlite3-wal"), SECRET)
    task = read(workspace)[0]["weekly-us"]
    assert task["data_state"] == "待核实" and not task["data_date"]


def timed_log(ws, prefix, stamp, text):
    return write(ws.roots[SP] / "logs" / f"{prefix}_{stamp}_123_{'a' * 32}.log", text)


def promotion(day="2026-12-13"):
    return json.dumps(dict(snapshot_date=day, status="COMPLETED", run_id=SECRET, errors=[], report_statuses={
        "GET_COUPON_PERFORMANCE_REPORT": "COMPLETED", "GET_PROMOTION_PERFORMANCE_REPORT": "COMPLETED"}))


def test_promotions_require_both_reports_and_match_real_invocation_date(workspace):
    workspace.tasks[9].update(last_run="2026-12-13T16:30:00+08:00")
    path = timed_log(workspace, "promotion_sync", "20261213_163002", promotion() + "\n\n" + SECRET)
    row = read(workspace)[0]["sp-api-promotions"]
    assert row["data_state"] == "已更新" and row["data_date"] == "2026-12-13"
    assert "Coupon" in row["data_note"] and "Promotion" in row["data_note"]
    doc = json.loads(promotion())
    doc["status"] = "PARTIAL"
    doc["report_statuses"]["GET_PROMOTION_PERFORMANCE_REPORT"] = "FAILED"
    write(path, json.dumps(doc))
    assert read(workspace)[0]["sp-api-promotions"]["data_state"] == "有缺口"
    write(path, promotion("2026-12-12"))
    assert read(workspace)[0]["sp-api-promotions"]["data_state"] == "待核实"
    write(path, promotion())
    workspace.tasks[9].update(last_run="2026-12-13T17:30:00+08:00")
    row = read(workspace)[0]["sp-api-promotions"]
    assert row["data_state"] == "待核实" and any("Coupon" in x["note"] for x in row["logs"])


def test_influencer_providers_are_independent_and_dry_runs_do_not_attest_to_data(workspace):
    amazon = dict(provider="amazon_us", dry_run=False, updated_records=3, updated_time=3, updated_logistics=0,
                  failed_orders=0, cache_errors=0, invalid_records=0, skipped_records=0)
    tiktok = dict(provider="tiktok", dry_run=False, updated_records=0, imported_records=0,
                  failed_records=2, failed_imports=0, unmapped_records=0, invalid_records=0, skipped_records=0)
    lines = [dict(record_id=SECRET, provider="tiktok"), amazon, tiktok,
             dict(finished_at="2026-12-13T08:02:01+08:00", exit_code=1)]
    path = timed_log(workspace, "influencer_order_sync", "20261213_080002", "\n".join(map(json.dumps, lines)))
    row = read(workspace)[0]["sp-api-influencer-amazon"]
    assert row["data_state"] == "有缺口" and row["last_result"] == "成功"
    assert "Amazon" in row["data_note"] and "TikTok" in row["data_note"] and "失败 2" in row["data_note"]
    lines[-1]["exit_code"], tiktok["failed_records"], amazon["dry_run"] = 0, 0, True
    write(path, "\n".join(map(json.dumps, lines)))
    assert read(workspace)[0]["sp-api-influencer-amazon"]["data_state"] == "待核实"
    amazon["dry_run"] = False
    write(path, "\n".join(map(json.dumps, lines)))
    assert read(workspace)[0]["sp-api-influencer-amazon"]["data_state"] == "已更新"


def test_selection_separates_fetch_publication_and_sourcing_without_treating_manual_reruns_as_retries(workspace):
    root = workspace.roots["selection"] / "logs"
    write(root / "weekly_TEST_20261207_060001_000001.log",
          "weekly:2026-W50 batch 1: stopped_budget, done=4, failed=1, skipped=1\n2026-W50 本周未发布。"+SECRET)
    write(root / "weekly_TEST_20261207_103431_000001.log",
          "weekly:2026-W50 batch 2: done, done=5, failed=0, skipped=4\n2026-W50 已发布（只用规则）\n"
          "找货源中断（"+SECRET+"），稍后可运行")
    workspace.tasks[11].update(last_run="2026-12-07T06:00:00+08:00")
    row = read(workspace)[0]["selection-weekly"]
    assert row["last_result"] == "失败" and row["data_date"] == "2026-W50"
    assert "已发布" in row["data_note"] and "找货源中断" in row["data_note"] and row["data_state"] == "有缺口"
    assert "1 次重试" not in row["retry_note"] and any("预算" in x["note"] for x in row["logs"])


def test_tiktok_log_tail_keeps_board_dates_gaps_and_failed_views_separate(workspace):
    path = write(workspace.home / ".tiktok-shop/collect.log",
                 "store: " + SECRET + "\ncategories: 102 in 5 levels, 29 level-1\n"
                 "products: latest 2026-12-11, filled 2 missing day(s)\n"
                 "  videos 2026-12-10 7D error (kept the earlier snapshot)\nvideos: latest 2026-12-10\n"
                 "lives: lives: " + SECRET + "\ncreators: latest 2026-12-11\nopportunities PRODUCT: error 3\n"
                 "120 API call(s) in 45s\n")
    row = read(workspace)[0]["tiktok-market"]
    assert row["data_state"] == "有缺口"
    assert "商品" in row["data_note"] and "直播" in row["data_note"] and "2026-12-10" in row["data_note"]
    assert "回补 2" in row["data_note"] and any("线索" in x["note"] for x in row["logs"])
    with path.open("a", encoding="utf8") as f:
        f.write("store: " + SECRET + "\ncategories: 10 in 2 levels, 1 level-1\nproducts: latest 2026-12-12\n")
    row = read(workspace)[0]["tiktok-market"]
    assert row["data_state"] == "待核实" and "2026-12-10" not in row["data_note"]
    assert any("2026-12-10" in x["note"] for x in row["logs"])


def test_linked_oversized_and_corrupt_logs_degrade_independently(workspace):
    workspace.tasks[9].update(last_run="2026-12-13T16:30:00+08:00")
    path = timed_log(workspace, "promotion_sync", "20261213_163002", promotion())
    (workspace.home.parent / "untrusted.log").hardlink_to(path)
    timed_log(workspace, "influencer_order_sync", "20261213_080002", "{" * 1024 * 1024)
    write(workspace.roots["selection"] / "logs/weekly_TEST_20261207_060001_000001.log",
          "2026-W50 已发布（只用规则）\n找货源完成：搜 30 条，积分 320 → 20")
    rows, sources = read(workspace)
    assert rows["sp-api-promotions"]["data_state"] == rows["sp-api-influencer-amazon"]["data_state"] == "待核实"
    assert rows["selection-weekly"]["data_state"] == "已更新"
    assert any("促销" in s["note"] and not s["available"] for s in sources)


def test_promotion_windows_seconds_can_trail_a_unique_wrapper_in_the_same_minute(workspace):
    workspace.tasks[9].update(last_run="2026-12-13T16:30:30+08:00")
    timed_log(workspace, "promotion_sync", "20261213_163002", promotion())
    row = read(workspace)[0]["sp-api-promotions"]
    assert row["data_state"] == "已更新"
    assert row["last_run"] == "2026-12-13T16:30:30+08:00"
    assert any(x["at"] == "2026-12-13T16:30:02+08:00" for x in row["logs"])
    timed_log(workspace, "promotion_sync", "20261213_163005", promotion())
    assert read(workspace)[0]["sp-api-promotions"]["data_state"] == "待核实"


def test_earlier_morning_records_are_retained_without_claiming_today_is_complete(workspace):
    path, doc = digest(workspace.roots[PROJECT] / "logs")
    save(path, doc)
    rows, _ = read(workspace)
    assert rows["ads-sb-us"]["data_state"] == "待核实"
    assert any("2026-12-11" in x["note"] and x["result"] == "完整" for x in rows["ads-sb-us"]["logs"])
    assert not any("2026-12-11" in x["note"] and x["result"] == "完整" for x in rows["ads-sb-uk"]["logs"])


def test_hardlinked_ads_pair_is_not_used_even_when_overview_read_it(workspace):
    path, _ = night(workspace.roots[PROJECT] / "logs", start="20261212_220002")
    (workspace.home.parent / "untrusted.json").hardlink_to(path)
    workspace.now = workspace.stamp = datetime.fromisoformat("2026-12-13T01:00:00+08:00")
    workspace.tasks[3].update(last_run="2026-12-12T22:00:00+08:00", last_result=2)
    task = read(workspace)[0]["ads-sb-us"]
    assert task["data_state"] == "待核实" and not task["data_date"]
    assert all(line["source"] != "配对汇总" for line in task["logs"])


def test_market_partial_category_failures_and_attempts_do_not_expose_details(workspace):
    write(workspace.home / ".tiktok-shop/collect.log",
          "store: private\ncategories: 32 in 4 levels, 12 level-1\n"
          + "".join(f"{board}: latest 2026-12-11\n" for board in ("products", "videos", "lives", "creators"))
          + "opportunities PRODUCT: asking 3 failed categories again\n"
          + "opportunities PRODUCT: ok 38 from 12 categories (2 of 12 failed: " + SECRET + ")\n"
          + "opportunities KEYWORD: ok 8\nopportunities CATEGORY: empty 0\n108 API call(s) in 130s\n")
    task = read(workspace)[0]["tiktok-market"]
    assert task["data_state"] == "有缺口" and "2/12" in task["data_note"]
    assert "3 个分类" in task["retry_note"]


def test_failed_new_market_start_does_not_inherit_an_earlier_complete_log(workspace):
    write(workspace.home / ".tiktok-shop/collect.log", "store: " + SECRET + "\ncategories: 10 in 1 levels, 9 level-1\n"
          + "".join(f"{board}: latest 2026-12-12\n" for board in ("products", "videos", "lives", "creators"))
          + "".join(f"opportunities {kind}: ok 3\n" for kind in ("PRODUCT", "CATEGORY", "KEYWORD"))
          + "300 API call(s) in 10s\ncannot start: " + SECRET)
    task = read(workspace)[0]["tiktok-market"]
    assert task["data_state"] == "待核实" and not task["data_date"]
    assert any("2026-12-12" in x["note"] and x["result"] == "已更新" for x in task["logs"])


def test_untrusted_codex_cwds_and_unknown_windows_outcomes_do_not_attest_success(workspace):
    local_definitions(workspace)
    path = workspace.codex / "automations/amazon-uk/automation.toml"
    write(path, path.read_text(encoding="utf8").replace("amz mcp", SECRET))
    workspace.tasks[9].update(info_available=False, state="Unknown")
    workspace.tasks[10].update(last_run="2026-12-14T02:00:00+08:00", last_result=0)
    rows, sources = read(workspace)
    assert "codex-price-uk" not in rows and "codex-price-us" in rows
    for key in ("sp-api-promotions", "tiktok-market"):
        assert not rows[key]["last_run"] and rows[key]["last_result"] == "待核实"
    assert any(s["name"] == "Windows" and not s["available"] for s in sources)


def test_history_drops_future_entries_and_rejects_untrusted_messages(workspace):
    def history(inv):
        inv["history_available"] = True
        item = next(t for t in inv["tasks"] if t["name"] == "AmazonPromotionDailySync")
        item["history"] += [
            dict(at="2026-10-07T16:30:00Z", result="失败", code=SECRET, note=SECRET),
            dict(at="2026-10-06T16:30:00Z", result=SECRET, code="1"),
            dict(at="2026-12-15T16:30:00Z", result="成功", code="0"),
        ]

    rows, _ = read(workspace, history=history)
    logs = rows["sp-api-promotions"]["logs"]
    assert len(logs) == 2 and logs[-1]["result"] == "失败"
    assert logs[-1]["at"] == "2026-10-08T00:30:00+08:00"


def test_weekly_activation_and_missing_due_date_are_distinct(workspace):
    path = ledger(workspace, "UK")
    connection = sqlite3.connect(path)
    try:
        connection.execute("DELETE FROM attempts")
        connection.execute("DELETE FROM occurrences")
        connection.execute("UPDATE schedule SET activated_at_utc=?", (int(workspace.now.timestamp()) - 60,))
        connection.commit()
        task = read(workspace)[0]["weekly-uk"]
        assert task["data_state"] == "待生成" and not task["data_date"]
        connection.execute("UPDATE schedule SET activated_at_utc=?", (int(workspace.now.timestamp()) - 7 * 86400,))
        connection.commit()
        task = read(workspace)[0]["weekly-uk"]
        assert task["data_state"] == "待核实" and not task["data_date"]
    finally:
        connection.close()


def test_same_name_in_another_folder_blocks_both_business_identities(workspace):
    workspace.tasks.append(windows("AmazonPromotionDailySync", SP, path="\\Legacy\\"))
    workspace.tasks[7].update(name="amazonreportweekly-us")
    rows, _ = read(workspace)
    assert not {"sp-api-promotions", "weekly-us"} & rows.keys()
    assert sum(row["name"] == "AmazonPromotionDailySync" for row in rows.values()) == 2
    assert all(row["key"].startswith("windows-") for row in rows.values() if row["name"] == "AmazonPromotionDailySync")
