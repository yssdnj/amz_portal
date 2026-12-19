"""Launch the real isolated protocol against a synthetic project. Never load live settings."""
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from scheduler.repairs import runner
from scheduler.repairs.catalog import Problem


WEEK = dict(key="weekly-uk", country="UK", dates=["2024-01-01"], contents=["weekly"], budget=0)
RUN = "a"*32
STUB = """
def preview(selection, root, now):
    print("project output must stay private")
    if (root / "error").exists():
        raise OSError("private project error")
    return dict(items=[dict(state="ready", date=selection["dates"][0], content="weekly", note="演练")],
                binding=dict(private=(root / "source").read_text()), disclosure=["仅写入隔离目录"])

def execute(selection, root, now, binding):
    assert binding == {"private": "local-only"}
    (root / "target").write_text("one")
    return dict(state="succeeded", note="模拟核验通过")
"""


@pytest.fixture
def native(tmp_path, monkeypatch):
    folder = tmp_path / "scheduler" / "repairs"
    folder.mkdir(parents=True)
    for name in ["__init__.py", "catalog.py", "native.py"]:
        shutil.copyfile(runner.NATIVE.with_name(name), folder / name)
    (folder / "extras.py").write_text(STUB, encoding="utf-8")
    monkeypatch.setattr(runner, "NATIVE", folder / "native.py")
    root = tmp_path / "project with spaces"
    root.mkdir()
    (root / "source").write_text("local-only")
    def trusted(project):
        assert project == "ads"
        return root
    return runner.NativeRunner(trusted, lambda: {}), root


def test_real_subprocess_preview_commit_and_isolation(native):
    api, root = native
    plan = api.invoke("preview", WEEK)
    assert "private" not in str(plan) and "local-only" not in str(plan)
    assert not (root / "target").exists()
    token = plan["items"][0]["digest"]
    (root / "source").write_text("changed")
    check = api.invoke("execute", WEEK, expected=token, run_id=RUN)
    assert check["state"] == "needs_review" and not (root / "target").exists()
    (root / "source").write_text("local-only")
    outcome = api.invoke("execute", WEEK, expected=token, run_id=RUN)
    assert outcome["state"] == "succeeded" and (root / "target").read_text() == "one"


def test_untrusted_protocol_and_partial_errors_fail_closed(native):
    api, root = native
    for verb, kwargs in [("exec", {}), ("execute", {}), ("execute", dict(run_id="../test"))]:
        with pytest.raises(Problem):
            api.invoke(verb, WEEK, **kwargs)
    with pytest.raises(Problem):
        api.invoke("execute", dict(WEEK, command="other"), expected="a"*64, run_id=RUN)
    (root / "error").touch()
    with pytest.raises(Problem) as failure:
        api.invoke("preview", WEEK)
    assert "private" not in str(failure.value) and not (root / "target").exists()


def test_fixed_argv_and_no_shell_or_dynamic_file_input(native, monkeypatch):
    api, root = native
    def fake(argv, **kwargs):
        assert kwargs["cwd"] == root and kwargs["shell"] is False and kwargs["timeout"] == 90
        assert argv[1:] == ["-I", "-B", "-X", "utf8", str(runner.NATIVE)]
        assert json.loads(kwargs["input"]) == dict(verb="preview", selection=WEEK)
        return SimpleNamespace(stdout=b"x"*300000)
    monkeypatch.setattr(runner.subprocess,"run",fake)
    with pytest.raises(Problem):
        api.invoke("preview", WEEK)


@pytest.mark.parametrize("name,project,expected",[
    ("scheduled_ads_sync.py", "amazon_official_ads", True),
    ("sb_morning_check.py", "amazon_official_ads", True),
    ("sync_influencers.py", "amazon_official_sp", True),
    ("sync_promotions.py", "amazon_official_sp", True),
    ("scripts.run_amazon_report_refresh", "ads", True),
    ("market.collect", "tiktok", True), ("selection.cli", "selection", True),
    ("web.py", "amazon_official_ads", False), ("portal.py", "amazon_official_ads", False),
])
def test_real_business_children_exclude_web_process(tmp_path, monkeypatch, name, project, expected):
    proc = SimpleNamespace(info={"name":"python.exe"}, cmdline=lambda:["python", "-m", name], cwd=lambda:str(tmp_path))
    monkeypatch.setattr(runner.psutil, "process_iter", lambda attrs:[proc])
    assert runner.project_busy(project, tmp_path) is expected
    assert runner.project_busy(project, tmp_path / "different") is False
