"""A heartbeat describes one known nightly attempt and never grants scheduler authority."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from scheduler import overview
from scheduler.evidence import read_cycle
from test_scheduler_evidence import PLAN, US, UK, night, save


NOW = datetime.fromisoformat("2026-12-12T22:10:00+08:00")
STAMP = "20261212_220002"


@pytest.fixture
def run(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    processes = []
    monkeypatch.setattr(overview, "now_bj", lambda: NOW)
    monkeypatch.setattr(overview.psutil, "process_iter", lambda *args: processes)

    def create(product="SB", country="UK", *, stamp=STAMP, paired=False, live=False):
        task = overview.BY_KEY[f"ads-{product.lower()}-{country.lower()}"]
        summary, doc = night(logs, product, start=stamp, country=country, end=False)
        profile = US if country == "US" else UK
        failed = product == "SB"
        doc.update(status="FAILED" if failed else "COMPLETED", complete=not failed,
                   requestedComplete=not failed)
        for result in doc["runs"]:
            result.update(exitCode=2 if failed else 0)
            result["result"].update(requestedComplete=not failed)
        if paired:
            save(summary, doc)
        else:
            summary.unlink()
        argv = ["python.exe", r"scripts\scheduled_ads_sync.py", "--product", product, "--country-code", country,
                "--profile-id", profile, "--anchor", "2026-12-12", "--summary-file", str(summary),
                "--daily-mode", "date"]
        created = datetime.fromisoformat("2026-12-12T22:00:03+08:00")
        proc = SimpleNamespace(pid=12034, info={"name": "python.exe"}, cmdline=lambda: argv,
                               create_time=lambda: created.timestamp(), cwd=lambda: str(tmp_path))
        if live:
            processes.append(proc)
        path = summary.with_suffix("").with_suffix(".progress.json")
        beat = dict(version=1, product=product, country=country, profile=profile, anchor="2026-12-12",
                    stamp=stamp, pid=proc.pid, startedAt="2026-12-12T22:00:04+08:00",
                    updatedAt="2026-12-12T22:09:30+08:00", role="D-8", state="running", exitCode=None)

        def view():
            page = overview.Overview(tmp_path, {"available": True, "collected_at": NOW.isoformat()})
            page.bindings[task.key] = ("正常", {"enabled": True, "last_outcome": "interrupted",
                                                "last_run": "2026-12-12T22:00:00+08:00", "info_available": True,
                                                "next_run": None, "last_code": "0xC000013A",
                                                "retry_count": 2, "retry_interval": "1 小时"})
            return page

        return SimpleNamespace(path=path, beat=beat, processes=processes, proc=proc, argv=argv,
                               summary=summary, doc=doc, task=task, view=view,
                               cycle=lambda: view().task(task, PLAN)["cycle"])
    return create


@pytest.mark.parametrize("age,expected,stale", [(30, "运行中", False), (180, "运行中", False), (181, "待核实", True)])
def test_wrapper_interrupt_and_heartbeat_do_not_change_execution_or_data(run, age, expected, stale):
    item = run(live=True)
    baseline = item.cycle()
    updated = (NOW - timedelta(seconds=age)).isoformat()
    save(item.path, dict(item.beat, updatedAt=updated))
    # A venv launcher and its child can have the same command line.
    item.processes.append(SimpleNamespace(**{**vars(item.proc), "pid": 98472}))
    row = item.view().task(item.task, PLAN)
    assert row["last_code"] == "0xC000013A"
    cycle = row["cycle"]
    assert cycle.pop("progress") == dict(state=expected, role="D-8", updated_at=updated, stale=stale, code=None)
    assert cycle == baseline and cycle["execution"] == "外层中断，业务仍在运行"
    assert cycle["attempts"][0]["finished"] is None and cycle["data"] == "待核验"


@pytest.mark.parametrize("product,country,result,code,state", [
    ("SP", "US", "completed", 0, "已结束"), ("SB", "UK", "failed", 2, "失败"),
])
def test_late_business_result_requires_paired_summary_and_keeps_outer_unknown(
        run, product, country, result, code, state):
    item = run(product, country, paired=True)
    save(item.path, dict(item.beat, state=result, exitCode=code))
    cycle = item.cycle()
    assert cycle.pop("progress") == dict(state=state, code=code, role="D-8", stale=False,
                                         updated_at=item.beat["updatedAt"])
    raw = read_cycle(item.path.parents[1], item.task.key, PLAN, now=NOW)
    assert cycle == raw
    assert "外层结束时间未知" in cycle["issues"] and cycle["execution"] == "待核实"
    assert cycle["data"] == ("有缺口" if code else "待核验")


@pytest.mark.parametrize("at,expected", [
    ("22:03:02.991", "失败"), ("22:03:03", "已生成汇总"), ("22:09:30", "已生成汇总"),
])
def test_terminal_update_cannot_postdate_a_normally_finished_wrapper(run, at, expected):
    item = run(paired=True)
    log = item.path.with_suffix("").with_suffix(".log")
    with log.open("a", encoding="utf-8") as stream:
        stream.write("\nWindows SB scheduled task finished: 2026-12-12 22:03:02 +08:00 exit=2\n")
    save(item.path, dict(item.beat, state="failed", exitCode=2, updatedAt=f"2026-12-12T{at}+08:00"))
    cycle = item.cycle()
    assert cycle["attempts"][-1]["finished"] == "2026-12-12T22:03:02+08:00"
    assert cycle["progress"]["state"] == expected


def test_old_summary_without_marker_reports_only_summary(run):
    item = run(paired=True)
    assert item.cycle()["progress"] == dict(state="已生成汇总", code=None, role=None, stale=False, updated_at=None)


@pytest.mark.parametrize("field,value", [
    ("version", True), ("product", "SP"), ("country", "US"), ("profile", US),
    ("pid", True), ("pid", 222), ("anchor", "2026-12-11"), ("stamp", "20261212_220004"),
    ("role", "PRIVATE"), ("state", "done"), ("exitCode", 0), ("updatedAt", "2026-12-12T22:09:30"),
    ("updatedAt", "2026-12-12T22:10:01+08:00"), ("updatedAt", "2026-12-12T22:00:03+08:00"),
    ("startedAt", "2026-12-12T21:00:00+08:00"), ("extra", "PRIVATE"),
])
def test_untrusted_markers_never_describe_a_live_process(run, field, value):
    item = run(live=True)
    save(item.path, dict(item.beat, **{field: value}))
    assert not item.cycle().get("progress")


@pytest.mark.parametrize("scenario", ["different_attempt", "pid_reused", "oversized", "torn", "no_log",
                                     "newer_log", "newer_windows", "wrong_log", "symlink", "hardlink",
                                     "duplicate_key"])
def test_only_current_wrapper_and_exact_process_can_claim_a_live_phase(run, scenario, monkeypatch):
    item = run(live=True)
    save(item.path, item.beat)
    log = item.path.with_suffix("").with_suffix(".log")
    if scenario == "different_attempt":
        item.argv[item.argv.index("--summary-file") + 1] = str(item.summary).replace(STAMP, "20261212_220003")
    elif scenario == "pid_reused":
        item.proc.create_time = lambda: (NOW - timedelta(minutes=8)).timestamp()
    elif scenario == "oversized":
        item.path.write_bytes(item.path.read_bytes() + b" " * 65536)
    elif scenario == "torn":
        item.path.write_bytes(b"{")
    elif scenario == "no_log":
        log.unlink()
    elif scenario == "newer_log":
        run(stamp="20261212_220605")
    elif scenario == "wrong_log":
        log.write_text(log.read_text(encoding="utf-8-sig").replace(UK, US), encoding="utf-8")
    elif scenario == "duplicate_key":
        data = item.path.read_text(encoding="utf-8-sig")
        item.path.write_text('{"pid":1,' + data[1:], encoding="utf-8")
    elif scenario == "hardlink":
        (item.path.parent.parent / "other.json").hardlink_to(item.path)
    elif scenario == "symlink":
        target = item.path.rename(item.path.parent.parent / "other.json")
        try:
            item.path.symlink_to(target)
        except OSError:
            # Windows may deny symlink creation to non-admin users.
            target.rename(item.path)
            path_type = type(item.path)
            original = path_type.is_symlink
            monkeypatch.setattr(path_type, "is_symlink", lambda path: path == item.path or original(path))
    view = item.view()
    if scenario == "newer_windows":
        view.bindings[item.task.key][1]["last_run"] = "2026-12-12T22:08:00+08:00"
    assert not view.cycle(item.task, PLAN).get("progress")


@pytest.mark.parametrize("scenario", ["missing", "wrong_date", "unpaired", "conflict", "code", "live", "interrupted"])
def test_a_marker_alone_never_proves_completion(run, scenario):
    item = run(paired=True, live=scenario == "live")
    marker = dict(item.beat, state="completed", exitCode=0)
    if scenario == "missing":
        item.summary.unlink()
    elif scenario == "wrong_date":
        item.doc["runs"][1]["date"] = "2026-12-11"
        save(item.summary, item.doc)
    elif scenario == "unpaired":
        item.doc["runs"].pop()
        save(item.summary, item.doc)
    elif scenario == "code":
        item.doc.update(complete=True, requestedComplete=True, status="COMPLETED")
        save(item.summary, item.doc)
    elif scenario == "interrupted":
        marker.update(state="failed", exitCode=None)
        item.summary.unlink()
    save(item.path, marker)
    progress = item.cycle().get("progress") or {}
    assert progress.get("state") not in {"已结束", "失败"} and progress.get("code") is None
    assert "PRIVATE" not in json.dumps(progress)
