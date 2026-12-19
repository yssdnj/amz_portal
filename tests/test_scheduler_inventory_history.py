"""Only observed Windows runs go into the independent, bounded history file."""
from datetime import timedelta
import json
from threading import Event

from fastapi.testclient import TestClient
import pytest

import portal
from scheduled_tasks import build_snapshot
from scheduler import inventory_history as history
from scheduler.inventory import inventory
from scheduler.overview import now_bj
from test_scheduler_inventory import windows


def snapshot(at, result=0, *, name="Trial", state="Ready", **extra):
    task = windows(name, "selection", state=state, last_run=at.isoformat(), last_result=result, **extra)
    return build_snapshot({"tasks": [task]}, {"selection": {"name": "选品开发"}}, at + timedelta(seconds=10))


def combined(tmp_path, data):
    records = inventory(data, dict(available=True, stale=False, groups=[]))
    history.attach(records, tmp_path)
    return records["tasks"][0]["history"]


def test_last_seven_starts_across_restarts_including_completion(tmp_path):
    end = now_bj().replace(microsecond=0) - timedelta(seconds=30)
    for n in reversed(range(11)):
        at = end - timedelta(days=n)
        data = snapshot(at, 0x41301, state="Running")
        history.record(tmp_path, data, at + timedelta(seconds=11))
        data = snapshot(at, 2 if n == 1 else 0)
        data["collected_at"] = (at + timedelta(seconds=70)).isoformat()
        history.record(tmp_path, data, at + timedelta(seconds=71))
    path = tmp_path / history.FILENAME
    raw = path.read_text(encoding="utf-8")
    assert not any(word in raw for word in ("Trial", "selection", "arguments", "project_ids", "notes"))
    runs = combined(tmp_path, data)
    assert len(runs) == 7
    assert [r["at"] for r in runs] == [(end - timedelta(days=n)).isoformat() for n in range(7)]
    assert runs[0]["result"] == "成功" and runs[1]["result"] == "失败" and runs[1]["code"] == "2"
    assert not any(r["result"] == "运行中" for r in runs)
    assert combined(tmp_path, snapshot(end, name="Different")) == [runs[0]]
    assert not list(tmp_path.glob("*.tmp"))


def test_sampling_failure_and_out_of_order_snapshots_keep_prior_evidence(tmp_path, monkeypatch):
    t = now_bj() - timedelta(minutes=2)
    sample = snapshot(t)
    history.record(tmp_path, sample, t + timedelta(seconds=11))
    path = tmp_path / history.FILENAME
    raw = path.read_bytes()
    history.record(tmp_path, {"available": False}, t)
    history.record(tmp_path, snapshot(t + timedelta(days=1)), t)
    history.record(tmp_path, snapshot(t - timedelta(days=1)), t)
    history.record(tmp_path, snapshot(t - timedelta(seconds=5)), t + timedelta(seconds=12))
    assert path.read_bytes() == raw
    current = snapshot(t + timedelta(seconds=45), 0xC000013A)
    def locked(*args):
        raise PermissionError("Temporary test lock")
    monkeypatch.setattr(history.os, "replace", locked)
    with pytest.raises(PermissionError):
        history.record(tmp_path, current, t + timedelta(seconds=56))
    assert path.read_bytes() == raw and not list(tmp_path.glob("*.tmp"))
    assert [r["result"] for r in combined(tmp_path, current)] == ["中断", "成功"]


def test_never_convert_a_missing_finish_to_success_or_another_running_task(tmp_path):
    t = now_bj() - timedelta(days=1)
    history.record(tmp_path, snapshot(t, 0x41301, state="Running"), t + timedelta(seconds=11))
    later = snapshot(t + timedelta(days=1))
    entries = combined(tmp_path, later)
    assert [r["result"] for r in entries] == ["成功", "待核实"]
    assert entries[1]["code"] is None
    assert not combined(tmp_path, snapshot(t + timedelta(days=1), 0x41303))
    history.record(tmp_path, snapshot(t + timedelta(days=1), 0x41303), t + timedelta(days=1, seconds=11))
    assert len(combined(tmp_path, later)) == 1


def test_outdated_windows_start_does_not_replace_newer_evidence_or_completed_exit(tmp_path):
    t = now_bj().replace(microsecond=0) - timedelta(minutes=4)
    history.record(tmp_path, snapshot(t), t + timedelta(seconds=10))
    older = snapshot(t - timedelta(hours=3), 2)
    older["collected_at"] = (t + timedelta(seconds=20)).isoformat()
    history.record(tmp_path, older, t + timedelta(seconds=20))
    assert [r["result"] for r in combined(tmp_path, older)] == ["成功", "失败"]
    running = snapshot(t, 0x41301, state="Running")
    assert combined(tmp_path, running)[0] == dict(at=t.isoformat(), result="成功", code="0")
    weaker = snapshot(t, None)
    weaker["collected_at"] = (t + timedelta(seconds=40)).isoformat()
    history.record(tmp_path, weaker, t + timedelta(seconds=40))
    assert combined(tmp_path, weaker)[0]["result"] == "成功"


def test_future_start_and_missing_entry_in_partial_snapshot_do_not_pollute_observations(tmp_path):
    t = now_bj().replace(microsecond=0) - timedelta(minutes=2)
    original = snapshot(t, 3)
    history.record(tmp_path, original, t + timedelta(seconds=10))
    later = t + timedelta(minutes=1)
    future = snapshot(later + timedelta(days=1))
    future["collected_at"] = later.isoformat()
    history.record(tmp_path, future, later)
    missing = snapshot(later, name="unrelated", info_available=False)
    assert missing["partial"]
    history.record(tmp_path, missing, later + timedelta(seconds=11))
    assert [entry["result"] for entry in combined(tmp_path, snapshot(later))] == ["成功", "失败"]


def test_completed_code_keeps_priority_even_when_observation_waits_for_reader(tmp_path):
    t = now_bj().replace(microsecond=0) - timedelta(seconds=50)
    earlier = snapshot(t, 0x41301, state="Running")
    completed = snapshot(t, 3)
    completed["collected_at"] = (t + timedelta(seconds=40)).isoformat()
    history.record(tmp_path, completed, t + timedelta(seconds=40))
    assert combined(tmp_path, earlier) == [dict(at=t.isoformat(), result="失败", code="3")]


@pytest.mark.parametrize("content", ["unexpected raw sensitive text", "null", "{", '{"items": "bad"}', "[" * 1300])
def test_malformed_history_never_breaks_admin_list_or_leaks_raw_data(tmp_path, content):
    (tmp_path / history.FILENAME).write_text(content, encoding="utf-8")
    data = inventory(snapshot(now_bj()), dict(available=True, stale=False, groups=[]))
    history.attach(data, tmp_path)
    assert not data["history_available"] and len(data["tasks"][0]["history"]) == 1
    assert "sensitive" not in json.dumps(data)


def test_history_rejects_unsanitized_values_and_links(tmp_path, monkeypatch):
    t = now_bj() - timedelta(seconds=35)
    sample = snapshot(t, 2)
    history.record(tmp_path, sample, t + timedelta(seconds=11))
    path = tmp_path / history.FILENAME
    raw = path.read_text(encoding="utf-8").replace("失败", "private-command")
    path.write_text(raw, encoding="utf-8")
    newer = snapshot(t + timedelta(seconds=10))
    assert "private-command" not in str(combined(tmp_path, newer))
    # Windows blocks non-admin symlink creation. Exercise the guard with its actual path.
    monkeypatch.setattr(type(path), "is_symlink", lambda p: p == path)
    with pytest.raises((ValueError, OSError)):
        history.record(tmp_path, newer, t + timedelta(seconds=30))
    assert path.read_text(encoding="utf-8") == raw


def test_lifespan_without_observation_flag_is_inert(monkeypatch):
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: pytest.fail("Unexpected poll"))
    root = portal.app.state.scheduler_actions.store.root
    with TestClient(portal.app) as client:
        assert client.get("/api/scheduler/overview").status_code == 401
    assert not (root / history.FILENAME).exists()


def test_lifespan_observes_while_browser_closed_and_only_if_enabled(monkeypatch):
    root = portal.app.state.scheduler_actions.store.root
    root.mkdir(exist_ok=True)
    flag = root / "scheduler.shadow.enabled"
    flag.write_text("shadow", encoding="utf-8")
    data = snapshot(now_bj().replace(microsecond=0) - timedelta(seconds=15))
    seen = Event()
    monkeypatch.setattr(portal.schedule_monitor, "system", lambda: "Windows")
    monkeypatch.setattr(portal.schedule_monitor, "snapshot", lambda: (seen.set(), data)[1])
    with TestClient(portal.app):
        assert seen.wait(4)
    assert (root / history.FILENAME).exists()
    assert not (root / "scheduler.sqlite3").exists()
    assert flag.read_text(encoding="utf-8") == "shadow"
