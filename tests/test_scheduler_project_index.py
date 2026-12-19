"""The two project metadata readers share a bounded, isolated cache."""
from concurrent.futures import ThreadPoolExecutor
import subprocess

from scheduler import project_index


def test_refresh_and_project_switch_do_not_reuse_old_data(monkeypatch, tmp_path):
    tick = [0]
    monkeypatch.setattr(project_index, "monotonic", lambda: tick[0])
    calls = []
    def read(root):
        calls.append(root)
        if len(calls) == 2:
            raise subprocess.TimeoutExpired("not-disclosed", 1)
        return {"count": len(calls)}
    cache = project_index.ProjectIndex(read)
    assert cache.get(tmp_path) == {"count": 1}
    tick[0] = 59
    assert cache.get(tmp_path) == {"count": 1}
    tick[0] = 60
    assert cache.get(tmp_path) is None
    tick[0] = 74
    assert cache.get(tmp_path) is None
    tick[0] = 75
    assert cache.get(tmp_path) == {"count": 3}
    other = tmp_path / "second"
    assert cache.get(other) == {"count": 4}
    cache.invalidate()
    assert cache.get(other) == {"count": 5}
    assert calls == [tmp_path, tmp_path, tmp_path, other, other]


def test_concurrent_readers_share_one_snapshot(tmp_path):
    calls = []
    def fetch(root):
        calls.append(root)
        return {"count": 0}
    cache = project_index.ProjectIndex(fetch)
    with ThreadPoolExecutor(max_workers=4) as pool:
        data = list(pool.map(cache.get, [tmp_path] * 12))
    assert data == [{"count": 0}] * 12
    assert calls == [tmp_path]
