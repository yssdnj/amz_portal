"""Paired nightly results and separate morning audits, without live tasks."""

from datetime import date, datetime, timedelta
import json

import pytest

from scheduler.evidence import read_cycle


PLAN = date(2026, 12, 12)
US, UK = "411773750468707", "1933207301971003"
DATES = {"D-1": "2026-12-11", "D-8": "2026-12-04"}
NAMES = {
    "SP": "campaigns campaign_placements ad_groups advertised_products targeting search_terms",
    "SB": "campaigns ad_groups ads targeting search_terms purchased_products",
}
SENSITIVE = "https://private.invalid/?token=FAKE_SECRET"


@pytest.fixture
def logs(tmp_path):
    (tmp_path / "logs").mkdir()
    return tmp_path / "logs"


def save(path, doc):
    path.write_text(json.dumps(doc), encoding="utf-8-sig")


def night(logs, product="SB", *, start="20261212_220002", country="US", end=True):
    profile = US if country == "US" else UK
    prefix = f"sb_daily_sync_{country}_{profile}" if product == "SB" else (
        "daily_sync" if country == "US" else "daily_sync_uk")
    base = logs / f"{prefix}_{start}"
    tag = "Windows SB scheduled task" if product == "SB" else "Windows scheduled task"
    stamp = datetime.strptime(start, "%Y%m%d_%H%M%S")
    lines = [f"{tag} started: {stamp} +08:00", f"Country code: {country}", f"Profile ID: {profile}",
             "Report date: 2026-12-11", "D-8 refresh date (Reports + History only): 2026-12-04",
             "Reports only: False", SENSITIVE]
    if end:
        lines.append(f"{tag} finished: {stamp + timedelta(minutes=3)} +08:00 exit=2")
    base.with_suffix(".log").write_text("\n".join(lines), encoding="utf-8-sig")
    runs = []
    for role, day in DATES.items():
        levels = {}
        for key in NAMES[product].split():
            levels[key] = (dict(complete=True, sourceRowCount=0, savedRowCount=0, durableRowCount=0)
                           if product == "SB" else dict(complete=True, actual=dict(sourceRows=1, savedRows=1)))
        stages = {k: dict(stage=k, status="COMPLETED", validation=dict(complete=True))
                  for k in ("portfolio", "reports", "settings", "history")}
        stages["reports"]["validation"]["levels"] = levels
        if product == "SB":
            stages["history"].update(status="FAILED", error=f"HTTP 429 {SENSITIVE}", validation={"complete": False})
        result = dict(profileId=profile, countryCode=country, syncDate=day, stages=stages,
                      requestedStages=list(stages) if role == "D-1" else ["reports", "history"])
        runs.append(dict(role=role, date=day, result=result))
    doc = dict(formatVersion=1, product=product, profileId=profile, countryCode=country, dryRun=False,
               anchor="2026-12-12", syncDate="2026-12-11", refreshDate="2026-12-04", runs=runs)
    path = base.with_suffix(".summary.json")
    save(path, doc)
    return path, doc


def digest(logs, product="SB"):
    days = {}
    for role, day in DATES.items():
        stages = {k: dict(complete=True, status="COMPLETED") for k in
                  (("portfolio", "reports", "settings", "history") if role == "D-1" else ("reports", "history"))}
        stages["reports"]["layers"] = {
            key: dict(complete=True, source=9, saved=9, durable=9, reportId=SENSITIVE)
            for key in NAMES[product].split()
        }
        days[role] = dict(date=day, stages=stages, complete=True)
    countries = dict(
        US=dict(country="US", profile=US, anchor="2026-12-12", state="READY", audit=dict(days=days, complete=True)),
        UK=dict(country="UK", profile=UK, anchor="2026-12-12", state="PAUSED"),
    )
    doc = dict(planned="2026-12-12", message=SENSITIVE, countries=countries,
               startedAt="2026-12-13T07:00:01+08:00", checkedAt="2026-12-13T07:05:00+08:00")
    if product == "SB":
        doc["product"] = "SB"
    return logs / f"{product.lower()}_morning_check_20261212.json", doc


def test_sb_incomplete_wrapper_retains_both_days_and_rate_limits(logs):
    night(logs, end=False)
    cycle = read_cycle(logs.parent, "ads-sb-us", PLAN)
    assert cycle["execution"] == "待核实" and cycle["data"] == "有缺口"
    assert cycle["attempts"] == [dict(started="2026-12-12T22:00:02+08:00", finished=None, code=None)]
    assert [day["date"] for day in cycle["days"]] == ["2026-12-11", "2026-12-04"]
    for day in cycle["days"]:
        stages = {s["label"]: s for s in day["stages"]}
        reports = stages["日报"]
        assert reports["passed"] == reports["total"] == len(reports["layers"]) == 6
        assert reports["layers"][0]["durable"] == 0
        assert "429" in stages["变更历史"]["reason"]
    assert set(stages) == {"日报", "变更历史"}
    assert all(value not in json.dumps(cycle) for value in (US, "FAKE_SECRET", "private.invalid"))


def test_sp_midnight_retry_not_next_plan_and_no_verification_from_summary(logs):
    night(logs, "SP", start="20261213_000300")
    night(logs, "SP", start="20261212_210000")
    night(logs, "SP", start="20261213_210000")
    cycle = read_cycle(logs.parent, "ads-sp-us", PLAN)
    assert cycle["execution"] == "已结束" and cycle["data"] == "待核验"
    assert [a["started"] for a in cycle["attempts"]] == ["2026-12-12T21:00:00+08:00", "2026-12-13T00:03:00+08:00"]
    assert cycle["attempts"][1]["code"] == 2 and cycle["delivery"] == "—"
    reports = next(s for s in cycle["days"][0]["stages"] if s["label"] == "日报")
    assert reports["layers"][0]["source"] == 1 and reports["layers"][0]["durable"] is None


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_uk_only_uses_scoped_attempts(logs, product):
    night(logs, product, country="UK", start="20261212_160002")
    days = read_cycle(logs.parent, f"ads-{product.lower()}-uk", PLAN)["days"]
    assert [d["country"] for d in days] == ["UK", "UK"]
    assert read_cycle(logs.parent, f"ads-{product.lower()}-us", PLAN)["attempts"] == []


@pytest.mark.parametrize("field", ["anchor", "countryCode", "profileId", "product", "syncDate", "refreshDate",
                                    "dryRun", "result", "role", "date", "unpaired", "log", "time", "malformed"])
def test_bad_scope_never_promotes_summary(logs, field):
    path, doc = night(logs)
    run = doc["runs"][1]
    log = path.with_suffix("").with_suffix(".log")
    if field == "result":
        run["result"]["profileId"] = UK
    elif field == "unpaired":
        doc["runs"].pop()
    elif field in {"role", "date"}:
        run[field] = doc["runs"][0][field]
    elif field in {"log", "time"}:
        a, b = (US, UK) if field == "log" else ("22:00:02", "22:10:02")
        log.write_text(log.read_text(encoding="utf-8-sig").replace(a, b), encoding="utf-8")
    elif field == "malformed":
        run["result"]["stages"]["reports"]["validation"] = []
    else:
        doc[field] = SENSITIVE
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-us", PLAN)
    assert cycle["data"] == "证据不足" and cycle["issues"] and not cycle["days"]
    assert "FAKE_SECRET" not in json.dumps(cycle)


def test_newer_torn_result_does_not_inherit_older_success(logs):
    night(logs)
    path, _ = night(logs, start="20261213_001000")
    path.write_bytes(b"{")
    cycle = read_cycle(logs.parent, "ads-sb-us", PLAN)
    assert len(cycle["attempts"]) == 2 and cycle["data"] == "证据不足" and not cycle["days"]


@pytest.mark.parametrize(("stamp", "started"), [("221200", "22:09:00"), ("220900", "22:12:00")])
def test_future_filename_or_header_cannot_replace_current_attempt(logs, stamp, started):
    night(logs)
    path, _ = night(logs, start="20261212_" + stamp, end=False)
    log = path.with_suffix("").with_suffix(".log")
    lines = log.read_text(encoding="utf-8-sig").splitlines()
    lines[0] = "Windows SB scheduled task started: 2026-12-12 " + started + " +08:00"
    log.write_text("\n".join(lines), encoding="utf-8")
    cycle = read_cycle(logs.parent, "ads-sb-us", PLAN, now=datetime.fromisoformat("2026-12-12T22:10:00+08:00"))
    assert [a["started"] for a in cycle["attempts"]] == ["2026-12-12T22:00:02+08:00"]
    assert cycle["execution"] == "已结束" and cycle["data"] == "有缺口" and not cycle["issues"]


def test_midnight_retry_cannot_cross_local_date_or_change_log_zone(logs):
    path, _ = night(logs, "SP", start="20261213_160000")  # Already midnight in Los Angeles.
    assert not read_cycle(logs.parent, "ads-sp-us", PLAN)["days"]
    path, _ = night(logs, "SB")
    with path.with_suffix("").with_suffix(".log").open("a", encoding="utf-8") as f:
        f.write("\nReport timezone: GMT Standard Time\n")
    assert not read_cycle(logs.parent, "ads-sb-us", PLAN)["days"]


@pytest.mark.parametrize("mutation", ["country", "account", "date", "profile"])
def test_reject_mixed_account_or_date_within_six_reports(logs, mutation):
    path, doc = night(logs)
    stages = doc["runs"][0]["result"]["stages"]
    stages["portfolio"]["accountId"] = "acct"
    row = dict(reportKey="campaigns", accountId="acct", profileId=US, countryCode="US", reportDate=DATES["D-1"])
    row[{"account": "accountId", "profile": "profileId", "country": "countryCode", "date": "reportDate"}[mutation]] = "other"
    stages["reports"]["reports"] = [row]
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-us", PLAN)
    assert cycle["data"] == "证据不足" and not cycle["days"]


def test_negative_keywords_and_target_export_counts_are_separate_from_reports(logs):
    for product in ("SP", "SB"):
        path, doc = night(logs, product)
        validation = doc["runs"][0]["result"]["stages"]["settings"]["validation"]
        if product == "SP":
            validation.update(actual=dict(campaignNegativeKeywords=dict(fetched=4, saved=4)))
        else:
            validation.update(entities={}, targeting=dict(fetched=4, saved=4, durable=4))
        save(path, doc)
        cycle = read_cycle(logs.parent, f"ads-{product.lower()}-us", PLAN)
        settings = next(s for s in cycle["days"][0]["stages"] if s["label"] == "设置")
        assert settings["passed"] == settings["total"] == 1
        assert settings["layers"][0]["source"] == settings["layers"][0]["saved"] == 4
        assert settings["layers"][0]["durable"] == (4 if product == "SB" else None)


def test_absent_and_oversized_evidence_remain_unconfirmed(logs):
    empty = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert (empty["execution"], empty["data"], empty["delivery"]) == ("未触发", "证据不足", "未生成")
    path, doc = digest(logs)
    save(path, doc)
    with path.open("ab") as stream:
        stream.write(b" " * (9 * 1024 * 1024))
    invalid = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert invalid["issues"] and invalid["data"] == "证据不足"
    with pytest.raises(ValueError):
        read_cycle(logs.parent, "../outside", PLAN)


def test_delivery_independent_of_failed_final_audit(logs):
    path, doc = digest(logs)
    audit = doc["countries"]["US"]["audit"]
    audit["complete"] = audit["days"]["D-8"]["complete"] = False
    audit["days"]["D-8"]["stages"]["history"].update(complete=False, reason="HTTP 429 " + SENSITIVE)
    doc.update(deliveredAt="2026-12-12T23:05:30Z", receiptHash="a" * 64)
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert cycle["delivery"] == "已送达" and cycle["delivered_at"] == "2026-12-13T07:05:30+08:00"
    assert cycle["data"] == "有缺口" and cycle["countries"] == {"US": "有缺口", "UK": "已跳过"}
    assert cycle["attempts"][0]["code"] is None
    assert all(v not in json.dumps(cycle) for v in ("FAKE_SECRET", US, UK, "a" * 64))


@pytest.mark.parametrize("error_state", ["UNVERIFIED", "UNAVAILABLE"])
def test_sb_country_exception_keeps_other_country_and_receipt(logs, error_state):
    path, doc = digest(logs)
    doc["countries"]["UK"] = dict(state=error_state, error="无法核对本轮日志", errorType="PrivateError")
    doc.update(deliveredAt="2026-12-13T07:10:00+08:00", receiptHash="a" * 64)
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert cycle["countries"] == {"US": "完整", "UK": "待核实"} and cycle["data"] == "证据不足"
    assert [day["country"] for day in cycle["days"]] == ["US", "US"]
    assert cycle["delivery"] == "已送达" and cycle["delivered_at"] == "2026-12-13T07:10:00+08:00"
    assert not any(v in str(cycle) for v in ("PrivateError", "无法核对本轮日志", "FAKE_SECRET"))


@pytest.mark.parametrize("snapshot", ["2026-12-12T22:10:00+08:00", "2026-12-13T07:00:00+08:00"])
def test_not_yet_started_morning_does_not_change_delivery_or_execution(logs, snapshot):
    path, doc = digest(logs)
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN, now=datetime.fromisoformat(snapshot))
    assert cycle["execution"] == "未触发" and cycle["delivery"] == "未生成"
    assert not cycle["issues"] and not cycle["days"] and not cycle["attempts"]


@pytest.mark.parametrize("extra", [{"profile": US}, {"audit": {}}, {"errorType": []}, {"state": "READY"}])
def test_sb_country_exception_cannot_supply_wrong_account_or_unverified_fields(logs, extra):
    path, doc = digest(logs)
    doc["countries"]["UK"] = {"state": "UNVERIFIED", "error": SENSITIVE, "errorType": "KeyError", **extra}
    doc.update(deliveredAt="2026-12-13T07:10:00+08:00", receiptHash="a" * 64)
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert cycle["delivery"] == "未知" and not cycle["days"] and "FAKE_SECRET" not in str(cycle)


@pytest.mark.parametrize(("extra", "status"), [({}, "待发送"), ({"deliveryError": SENSITIVE}, "发送失败"),
                                                 ({"deliveredAt": "2026-12-13T07:10:00+08:00"}, "已送达"),
                                                 ({"deliveredAt": "2026-12-11T07:10:00+08:00"}, "未知")])
def test_sp_legacy_outbox_requires_real_delivery_time(logs, extra, status):
    path, doc = digest(logs, "SP")
    save(path, {**doc, **extra})
    cycle = read_cycle(logs.parent, "ads-sp-morning", PLAN)
    assert cycle["data"] == "完整" and cycle["delivery"] == status
    assert "FAKE_SECRET" not in json.dumps(cycle)


@pytest.mark.parametrize("invalid", ["product", "planned", "anchor", "profile", "date", "state", "layers"])
def test_morning_rejects_foreign_missing_or_untriggered_audit(logs, invalid):
    path, doc = digest(logs)
    us = doc["countries"]["US"]
    day = us["audit"]["days"]["D-8"]
    if invalid in {"product", "planned"}:
        doc[invalid] = "SP"
    elif invalid == "date":
        day["date"] = "2026-12-11"
    elif invalid == "layers":
        del day["stages"]["reports"]["layers"]["campaigns"]
    else:
        us[invalid] = "NO_RUN" if invalid == "state" else UK
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert cycle["data"] != "完整" and cycle["issues"]


def test_before_and_after_recovery_preserve_original_evidence(logs):
    path, doc = digest(logs)
    _, original = digest(logs)
    us = doc["countries"]["US"]
    us["initialAudit"] = original["countries"]["US"]["audit"]
    before = us["initialAudit"]["days"]["D-1"]
    us["initialAudit"]["complete"] = before["complete"] = False
    before["stages"]["history"].update(complete=False, reason="HTTP 429")
    us.update(attempted=["D-1/history", SENSITIVE], recoveryErrors=[SENSITIVE])
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert cycle["data"] == "已补齐" and cycle["before_label"] == "补拉前核验"
    assert cycle["before"][0]["status"] == "有缺口"
    assert "D-1" in str(cycle["recovery"]) and "变更历史" in str(cycle["recovery"])
    assert "FAKE_SECRET" not in json.dumps(cycle)


def test_misfiled_morning_digest_is_not_a_receipt_for_this_account(logs):
    path, doc = digest(logs)
    doc["countries"]["US"]["profile"] = UK
    doc.update(deliveredAt="2026-12-13T07:10:00+08:00", receiptHash="a" * 64)
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert cycle["delivery"] == "未知" and cycle["delivered_at"] is None


def test_independent_sp_recovery_observed_without_replacing_night(logs):
    _, repair = night(logs, "SP")
    repair.update(amazonReportCreationAllowed=False, runs=repair["runs"][1:])
    result = repair["runs"][0]["result"]
    result.update(requestedStages=["history"], stages={"history": result["stages"]["history"]})
    save(logs / f"sp_morning_recovery_US_{US}_20261212.summary.json", repair)
    cycle = read_cycle(logs.parent, "ads-sp-morning", PLAN)
    assert "D-8" in str(cycle["recovery"]) and cycle["data"] == "证据不足"
    path, doc = digest(logs, "SP")
    save(path, doc)
    cycle = read_cycle(logs.parent, "ads-sp-morning", PLAN)
    assert cycle["before_label"] == "夜间原始结果" and len(cycle["before"]) == 2
    assert read_cycle(logs.parent, "ads-sp-us", PLAN)["data"] == "待核验"


@pytest.mark.parametrize("country,profile", [("UK", UK), ("US", US)])
def test_failed_recovery_layer_without_request_does_not_hide_sibling_stages(logs, country, profile):
    _, repair = night(logs, country=country)
    repair.update(recovery=True, amazonReportCreationAllowed=False, runs=repair["runs"][:1])
    layer = repair["runs"][0]["result"]["stages"]["reports"]["validation"]["levels"]["search_terms"]
    layer.update(complete=False, requestBody=None)
    path = logs / f"sb_morning_recovery_{country}_{profile}_20261212.summary.json"
    save(path, repair)
    cycle = read_cycle(logs.parent, "ads-sb-morning", PLAN)
    assert f"{country} D-1 日报 补拉记录 · 未通过" in cycle["recovery"]
    assert f"{country} D-1 变更历史 补拉记录 · 未通过" in cycle["recovery"]
    assert not cycle["issues"]
    for complete, body in [(True, None), (False, {"startDate": "2025-01-01"})]:
        layer.update(complete=complete, requestBody=body)
        save(path, repair)
        rejected = read_cycle(logs.parent, "ads-sb-morning", PLAN)
        assert not rejected["recovery"] and rejected["issues"]


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_morning_recovery_isolated_by_site(logs, product):
    path, doc = digest(logs, product)
    uk = doc["countries"]["UK"]
    uk.update(state="READY", audit=digest(logs, product)[1]["countries"]["US"]["audit"],
              attempted=["D-1/history", "D-8/portfolio"], recoveryErrors=["timeout " + SENSITIVE])
    for site in doc["countries"].values():
        initial = digest(logs, product)[1]["countries"]["US"]["audit"]
        initial["complete"] = initial["days"]["D-1"]["complete"] = False
        site["initialAudit"] = initial
    save(path, doc)
    cycle = read_cycle(logs.parent, f"ads-{product.lower()}-morning", PLAN)
    assert cycle["countries"] == {"US": "完整", "UK": "已补齐"}
    assert [day["country"] for day in cycle["before"]] == ["US", "US", "UK", "UK"]
    assert cycle["recovery"] == ["UK D-1 变更历史 · 尝试补拉"]
    assert cycle["issues"] == ["UK 补拉异常，请求超时"]
    assert "FAKE_SECRET" not in json.dumps(cycle)


@pytest.mark.parametrize("product", ["SP", "SB"])
def test_uk_recovery_looks_up_uk_nightly_only_and_rejects_wrong_account(logs, product):
    prefix = product.lower()
    _, repair = night(logs, product, country="UK", start="20261212_160002")
    night(logs, product)
    repair.update(amazonReportCreationAllowed=False, recovery=True, runs=repair["runs"][1:])
    result = repair["runs"][0]["result"]
    result.update(requestedStages=["history"], stages={"history": result["stages"]["history"]})
    evidence = logs / f"{prefix}_morning_recovery_UK_{UK}_20261212.summary.json"
    save(evidence, repair)
    path, doc = digest(logs, product)
    doc["countries"]["UK"].update(state="READY", audit=doc["countries"]["US"]["audit"])
    save(path, doc)
    cycle = read_cycle(logs.parent, f"ads-{prefix}-morning", PLAN)
    assert cycle["recovery"][0].startswith("UK D-8")
    assert [d["country"] for d in cycle["before"]] == ["UK", "UK"]
    assert cycle["before_labels"] == {"UK": "夜间原始结果"}
    doc["countries"]["US"]["initialAudit"] = doc["countries"]["US"]["audit"]
    save(path, doc)
    mixed = read_cycle(logs.parent, f"ads-{prefix}-morning", PLAN)
    assert mixed["before_labels"] == {"UK": "夜间原始结果", "US": "补拉前核验"}
    assert mixed["before_label"] == "补拉前核验与原始结果"
    del doc["countries"]["US"]["initialAudit"]
    save(path, doc)
    result.update(profileId=US)
    save(evidence, repair)
    cycle = read_cycle(logs.parent, f"ads-{prefix}-morning", PLAN)
    assert not cycle["recovery"] and not cycle["before"]
    assert "UK 补拉记录损坏或范围不符" in cycle["issues"]
