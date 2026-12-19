"""Exercise the actual PowerShell collector against an in-memory task inventory."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from scheduled_tasks import ads_run_stages


COLLECTOR = Path(__file__).resolve().parents[1] / "scheduled_tasks.ps1"
ROOT = r"D:\Sample Projects\Ads"
PYTHON = ROOT + r"\.venv\Scripts\python.exe"
SHELL = os.environ.get("SystemRoot", r"C:\Windows") + r"\System32\WindowsPowerShell\v1.0\powershell.exe"


def task(name, arguments, *, cwd=ROOT, shell="powershell.exe"):
    action = dict(Execute=shell, WorkingDirectory=cwd, Arguments=arguments)
    return dict(TaskName=name, TaskPath="\\", Actions=[action], State="Ready", Settings=dict(Enabled=True),
                Triggers=[dict(CimClass=dict(CimClassName="MSFT_TaskDailyTrigger"), Enabled=True, DaysInterval=1)])


def collect(tasks):
    ps = shutil.which("pwsh") or shutil.which("powershell")
    if not ps:
        pytest.skip("PowerShell unavailable")
    script = """
        if ((Get-ExecutionPolicy) -eq 'Restricted') { exit 77 }
        function Get-ScheduledTask {
            foreach ($item in ($env:SAMPLE_TASKS | ConvertFrom-Json)) { $item }
        }
        function Get-ScheduledTaskInfo { return $null }
        & $env:SAMPLE_COLLECTOR -ProjectRootsJson $env:SAMPLE_ROOTS
    """
    env = dict(os.environ, SAMPLE_COLLECTOR=str(COLLECTOR), SAMPLE_TASKS=json.dumps(tasks),
               SAMPLE_ROOTS=json.dumps({"amazon_official_ads": ROOT}))
    env.setdefault("SystemRoot", r"C:\Windows")
    result = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    if result.returncode == 77:
        pytest.skip("The PowerShell execution policy blocks local scripts")
    result.check_returncode()
    assert b"TEST_PRIVATE" not in result.stdout and b"411773750468707" not in result.stdout
    return {row["name"]: row.get("ads_key") for row in json.loads(result.stdout)["tasks"]}


def morning(product):
    command = (f"$ErrorActionPreference = 'Stop'; $env:ADS_SCHEDULED_TASK = '1'; & '{PYTHON}' -X utf8 -u "
               f"'{ROOT}\\scripts\\{product}_morning_check.py' --scheduled; exit $LASTEXITCODE")
    return f'-NoProfile -NonInteractive -WindowStyle Hidden -Command "{command}"'


def daily(product, country):
    profile = {"US": "411773750468707", "UK": "1933207301971003"}[country]
    runner = "sp_local" if product == "sp" else "sb"
    hidden = " -WindowStyle Hidden" if product == "sp" else ""
    confirm = " -IncludeNegativeKeywords -ConfirmText Confirm" if product == "sp" else ""
    return (f'-NoProfile{hidden} -ExecutionPolicy Bypass -File "{ROOT}\\scripts\\run_daily_{runner}_sync_windows.ps1" '
            f'-ProfileId "{profile}" -CountryCode "{country}"{confirm} -PythonBin "{PYTHON}" -ProjectDir "{ROOT}"')


def test_binding_checks_all_six_actions_and_keeps_bad_aliases_for_conflict_detection():
    tasks, expected = [], {}
    for product in ("sp", "sb"):
        for country in ("US", "UK"):
            name = f"AmazonAdsApiDaily{product.title()}Sync" + ("UK" if country == "UK" else "")
            tasks.append(task(name, daily(product, country)))
            expected[name] = f"ads-{product}-{country.lower()}"
        name = f"AmazonAdsApi{product.title()}MorningCheckAndRecovery"
        tasks.append(task(name, morning(product), shell=SHELL))
        expected[name] = f"ads-{product}-morning"
        legacy = f"US ／ UK {product.upper()} 定时拉取结果"
        tasks.append(task(legacy, "TEST_PRIVATE", cwd=r"D:\Unrelated"))
        expected[legacy] = None
    assert collect(tasks) == expected


def test_malformed_action_does_not_break_the_snapshot_or_get_a_verified_role():
    sp = daily("sp", "US")
    duplicate_trigger = task("duplicate-trigger", sp)
    duplicate_trigger["Triggers"] *= 2
    tasks = [
        duplicate_trigger,
        task("empty", None),
        task("wrong-project", sp.replace(f'-ProjectDir "{ROOT}"', '-ProjectDir "D:\\Unrelated"')),
        task("missing-confirm", sp.replace("-ConfirmText Confirm", "")),
        task("wrong-profile", sp.replace("411773750468707", "1933207301971003")),
        task("no-negatives", sp.replace(" -IncludeNegativeKeywords", "")),
        task("wrong-python", sp.replace(PYTHON, r"D:\Unrelated\python.exe")),
        task("extra-argument", sp + ' -CountryCode "UK"'),
        task("wrong-morning", morning("sb").replace(PYTHON, r"D:\Unrelated\python.exe"), shell=SHELL),
        task("AmazonAdsApiSpMorningCheckAndRecovery", "TEST_PRIVATE", cwd=r"D:\Unrelated"),
    ]
    assert collect(tasks) == {item["TaskName"]: None for item in tasks}


@pytest.mark.parametrize("kind", ["directory", "file"])
def test_legacy_stages_never_open_linked_evidence(tmp_path, monkeypatch, kind):
    logs = tmp_path / "logs"
    logs.mkdir()
    summary = logs / "daily_sync_20261212_210001.summary.json"
    summary.write_text("{}", encoding="utf-8")
    # Simulate a junction or file symlink even without the Windows symlink privilege.
    resolve, is_link = Path.resolve, Path.is_symlink
    link = logs if kind == "directory" else summary
    monkeypatch.setattr(Path, "resolve", lambda p, *a, **kw: tmp_path / "outside" if p == link else resolve(p, *a, **kw))
    monkeypatch.setattr(Path, "is_symlink", lambda p: (p == summary and kind == "file") or is_link(p))
    monkeypatch.setattr(Path, "open", lambda *a, **kw: pytest.fail("followed a log link"))
    assert ads_run_stages(tmp_path, "2026-12-12T21:00:00+08:00", "SP", "US") == []
