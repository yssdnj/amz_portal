from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from scheduler.evidence import BJ
from scheduler.weekly_catalog import ReportCatalog, query_latest


NOW = datetime(2026, 12, 15, 17, 50, tzinfo=BJ)


def weekly(now=NOW):
    return dict(sources=[], tasks=[
        dict(key="weekly-us", data_state="已更新", data_note="定时记录已生成。", data_date="26W49",
             logs=[], last_result="成功", retry_note="已尝试 1 次。"),
        dict(key="weekly-uk", data_state="待生成", data_note="周报计划启用后尚未到首个周五 03:00。",
             data_date="", logs=[], last_result="未运行", retry_note="未到期。"),
    ])


def test_read_latest_amazon_report_without_conflating_manual_generation_and_wakeup():
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.execute(text("CREATE TABLE reports(country, data_source, week_key, week_start, week_end, data)"))
        db.execute(text("""INSERT INTO reports VALUES
          ('US','amazon_ads_api','26W50','2026-12-07','2026-12-13','PRIVATE'),
          ('US','amazon_ads_api','26W49','2026-11-30','2026-12-06','PRIVATE'),
          ('UK','amazon_ads_api','26W50','2026-12-07','2026-12-13','PRIVATE'),
          ('UK','lingxing','26W51','2026-12-14','2026-12-20','PRIVATE')"""))
    with engine.connect() as db:
        data = query_latest(db)
    assert "PRIVATE" not in str(data)
    calls = []
    def load(root):
        calls.append(root)
        return data
    catalog = ReportCatalog(load)
    table = weekly()
    catalog.attach(table, Path("."), NOW)
    us, uk = table["tasks"]
    assert uk["last_result"] == "未运行" and uk["retry_note"] == "未到期。"
    assert "尚未到" in uk["data_note"] and uk["data_state"] == "已更新"
    assert uk["data_date"] == us["data_date"] == "26W50"
    assert "2026-12-07" in uk["data_note"] and "2026-12-13" in uk["data_note"]
    assert "26W49" in us["data_note"] and us["last_result"] == "成功"
    catalog.attach(weekly(), Path("."), NOW)
    assert len(calls) == 1
    catalog.invalidate()
    catalog.attach(weekly(), Path("."), NOW)
    assert len(calls) == 2


@pytest.mark.parametrize("site", [None, ["26W51", "2026-12-14", "2026-12-20"],
                                  ["26W50", "2026-12-06", "2026-12-12"], ["SECRET", "2026-12-07", "2026-12-13"]])
def test_unreliable_rows_cannot_override_source(site):
    catalog = ReportCatalog(lambda root: {"UK": site, "US": ["26W49", "2026-11-30", "2026-12-06"]})
    table = weekly()
    catalog.attach(table, Path("."), NOW)
    assert table["tasks"][0]["data_date"] == "26W49"
    assert not table["tasks"][1]["data_date"] and "SECRET" not in str(table)
    assert not table["sources"][-1]["available"]


def test_access_outage_is_local_to_the_report_catalog():
    def unavailable(root):
        raise OSError("secret")
    table = weekly()
    ReportCatalog(unavailable).attach(table, Path("."), NOW)
    assert table["tasks"][0]["data_date"] == "26W49"
    assert not table["sources"][-1]["available"] and "secret" not in str(table)


@pytest.mark.parametrize("scheduled,latest,expected", [
    ("待生成", ["26W48", "2026-11-23", "2026-11-29"], "待生成"),
    ("有缺口", ["26W49", "2026-11-30", "2026-12-06"], "已更新"),
    ("有缺口", [], "有缺口"),
    ("有缺口", ["26W50", "2026-12-07", "2026-12-13"], "有缺口"),
])
def test_catalog_and_target_must_match_before_resolving_gap(scheduled, latest, expected):
    table = weekly()
    row = table["tasks"][0]
    row.update(data_state=scheduled, last_result="失败")
    ReportCatalog(lambda root: {"UK": [], "US": latest}).attach(table, Path("."), NOW)
    assert row["data_state"] == expected and "26W49" in row["data_note"] and row["last_result"] == "失败"
