"""Exercise the native adapter with synthetic definitions and an in-memory task folder."""
import dataclasses
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from test_scheduler_bindings import ROOT, SHELL, daily, morning, task


SCRIPT = Path(__file__).resolve().parents[1] / "scheduler" / "native.ps1"
KEY = "ads-sb-morning"
TOKEN = "019a" * 8
HOURS = {"sp-us": 21, "sp-uk": 15, "sp-morning": 7, "sb-us": 22, "sb-uk": 16, "sb-morning": 7}


def inventory():
    items = []
    for suffix, hour in HOURS.items():
        product, region = suffix.split("-")
        check = region == "morning"
        title = product.title()
        if check:
            row = task(f"AmazonAdsApi{title}MorningCheckAndRecovery", morning(product), shell=SHELL)
        else:
            name = f"AmazonAdsApiDaily{title}Sync" + ("UK" if region == "uk" else "")
            row = task(name, daily(product, region.upper()))
        row.update(hour=hour, morning=check, disabled=region == "uk")
        items.append(row)
    return items


# All Windows access stops at this fake folder. No service is created or contacted.
FAKE = r"""
$ErrorActionPreference = 'Stop'
function New-Object { throw 'COM unavailable in test' }
function Get-ScheduledTask { $script:tasks }
function Start-ScheduledTask { throw 'not available' }
function Register-ScheduledTask { throw 'not available' }
function Set-ScheduledTask { throw 'not available' }
function Enable-ScheduledTask { throw 'not available' }
function Disable-ScheduledTask { throw 'not available' }
. $env:TEST_SCRIPT -AdsRoot $env:TEST_ADS -Runtime $env:TEST_RUNTIME -Writable
$script:tasks = [Console]::In.ReadToEnd() | ConvertFrom-Json
$script:entries = @{}
$script:writes = @()
$script:damage = $false
$script:sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
foreach ($t in $tasks) {
    $name = $t.TaskName
    $start = '2026-01-01T{0:D2}:00:00+08:00' -f [int]$t.hour
    $restart = if ($t.morning) { 'PT15M' } else { 'PT1H' }
    $limit = if ($t.morning) { '<ExecutionTimeLimit>PT6H</ExecutionTimeLimit>' } else { '' }
    $enabledNode = if ($t.disabled) { '<Enabled>false</Enabled>' } else { '' }
    $xml = [xml]@"
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
 <RegistrationInfo><URI>\$name</URI><Description>TEST_PRIVATE</Description></RegistrationInfo>
 <Triggers><CalendarTrigger><StartBoundary>$start</StartBoundary>
 <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
 <Principals><Principal id="Author"><UserId>$sid</UserId><LogonType>InteractiveToken</LogonType></Principal></Principals>
 <Settings>$limit$enabledNode<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
 <RestartOnFailure><Interval>$restart</Interval><Count>2</Count></RestartOnFailure>
 <StartWhenAvailable>true</StartWhenAvailable></Settings>
 <Actions Context="Author"><Exec><Command/><Arguments/><WorkingDirectory/></Exec></Actions>
</Task>
"@
    $xml.Task.Actions.Exec.Command = $t.Actions[0].Execute
    $xml.Task.Actions.Exec.Arguments = $t.Actions[0].Arguments
    $xml.Task.Actions.Exec.WorkingDirectory = $t.Actions[0].WorkingDirectory
    $obj = [pscustomobject]@{
        Name=$name; Path="\"+$name; Xml=$xml.OuterXml; State=if ($t.disabled) { 1 } else { 3 }
        LastTaskResult=if ($t.morning) { 267011 } else { -1073741510 }
        LastRunTime=if ($t.morning) { [datetime]'1999-11-30' } else { [datetime]'2026-12-13T22:00:01' }
        NextRunTime=[datetime]::Today.AddHours($t.hour)
        Sddl='O:SYG:SYD:(A;;FA;;;SY)'
    }
    if ($obj.NextRunTime -le [datetime]::Now) { $obj.NextRunTime = $obj.NextRunTime.AddDays(1) }
    Add-Member -InputObject $obj -MemberType ScriptProperty -Name Enabled -Value {
        ([xml]$this.Xml).Task.Settings.Enabled -ne 'false'
    } -SecondValue {
        param($value)
        $script:writes += $this.Name
        $this.Xml = if ($value) { $this.Xml.Replace('<Enabled>false</Enabled>', '') }
                    else { $this.Xml.Replace('<Settings>', '<Settings><Enabled>false</Enabled>') }
        $this.State = if ($value) { 3 } else { 1 }
    }
    Add-Member -InputObject $obj -MemberType ScriptMethod -Name GetSecurityDescriptor -Value {
        param($flags)
        if ($flags -ne 7) { throw 'missing security information' }
        return $this.Sddl
    }
    Add-Member -InputObject $obj -MemberType ScriptMethod -Name Run -Value {
        param($params)
        if ($null -ne $params) { throw 'unexpected dispatch parameters' }
        $script:writes += $this.Name
        $this.State = 4
        return [pscustomobject]@{InstanceGuid='running'}
    }
    $entries[$name] = $obj
}
$folder = [pscustomobject]@{}
Add-Member -InputObject $folder -MemberType ScriptMethod -Name GetTask -Value {
    param($name)
    return $script:entries[$name]
}
Add-Member -InputObject $folder -MemberType ScriptMethod -Name RegisterTask -Value {
    param($name, $text, $flags, $userId, $password, $logonType, $sddl)
    $obj = $script:entries[$name]
    if (!$obj -or $flags -ne 52 -or $userId -ne $script:sid -or $password -or $logonType -ne 3 -or $sddl -ne $obj.Sddl) {
        throw 'unsafe registration'
    }
    $script:writes += $name
    $obj.Xml = $text
    $xml = [xml]$text
    $obj.State = if ($obj.Enabled) { 3 } else { 1 }
    $obj.NextRunTime = if ($xml.Task.Triggers.CalendarTrigger.Enabled -ne 'false') {
        $when = [datetime]::Today.AddHours(([datetimeoffset]$xml.Task.Triggers.CalendarTrigger.StartBoundary).Hour)
        if ($when -gt [datetime]::Now) { $when } else { $when.AddDays(1) }
    } else { [datetime]::MinValue }
    if ($script:damage) { $script:entries['AmazonAdsApiDailySpSync'].Sddl += '(A;;FR;;;BA)' }
    return $obj
}
$key = 'ads-sb-morning'
$target = $entries['AmazonAdsApiSbMorningCheckAndRecovery']
function Read-Public { (Read-NativeInventory $folder).rows }
function Output-Json($data) { $data | ConvertTo-Json -Compress -Depth 6 }
function Request($verb, $counter, $k=$key) {
    return @{key=$k; operation=$verb; token=('{0:x32}' -f $counter); expected=(Read-Public)[$k]}
}
function Rejected($request) {
    try { Invoke-NativeOperation $folder $request; return $false } catch { return $true }
}
"""


def simulate(tmp_path, body, *, request=None, runner=subprocess.run):
    ps = shutil.which("pwsh.exe")
    if os.name != "nt" or not ps:
        pytest.skip("Windows PowerShell 7 unavailable")
    assert SCRIPT.is_file(), "native PowerShell adapter is missing"
    env = dict(os.environ, TEST_SCRIPT=str(SCRIPT), TEST_ADS=ROOT, TEST_RUNTIME=str(tmp_path))
    if request is not None:
        env["TEST_WIRE"] = request
    result = runner([ps, "-NoProfile", "-NonInteractive", "-Command", FAKE + body],
                    env=env, input=json.dumps(inventory()).encode(), capture_output=True, timeout=25)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    for secret in (b"TEST_PRIVATE", b"411773750468707", b"<Task", b"O:SY", b"UserId"):
        assert secret not in result.stdout
    return json.loads(result.stdout)


def test_reads_six_records_with_effective_time_and_unsigned_code(tmp_path, monkeypatch):
    data = simulate(tmp_path, "Output-Json (Read-Public)")
    from scheduler.native import Windows
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=json.dumps(data), returncode=0))
    rows = Windows(Path(ROOT), tmp_path).snapshot()
    assert set(rows) == {"ads-" + key for key in HOURS}
    assert all(row.valid and row.calendar and re.fullmatch("[0-9a-f]{64}", row.fingerprint) for row in rows.values())
    assert {row.key for row in rows.values() if not row.enabled} == {"ads-sp-uk", "ads-sb-uk"}
    assert rows[KEY].last is None and rows[KEY].next.hour == 7
    assert rows["ads-sp-uk"].next is None
    assert rows["ads-sb-us"].result == 0xC000013A
    assert rows["ads-sb-us"].last == datetime(2026, 12, 13, 22, 0, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert rows["ads-sb-us"].next.tzinfo == ZoneInfo("Asia/Shanghai")
    assert not list(tmp_path.iterdir())


RUNNING = r"""
$now = [datetime]::Now
$target.State = 4
$target.LastTaskResult = 0x41301
$target.LastRunTime = $now.AddSeconds(-5)
$target.Xml = $target.Xml.Replace('<CalendarTrigger>','<CalendarTrigger><Enabled>false</Enabled>')
$target.NextRunTime = [datetime]::MinValue
$instance = [pscustomobject]@{
    State=4; Path=$target.Path; EnginePID=654321; InstanceGuid=[guid]::NewGuid().ToString()
}
$script:registered = @($instance)
$script:active = @($instance)
$service = [pscustomobject]@{}
Add-Member -InputObject $target -MemberType ScriptMethod -Name GetInstances -Value {
    param($flags)
    if ($flags -ne 0) { throw 'invalid instance flags' }
    $script:registered
}
Add-Member -InputObject $service -MemberType ScriptMethod -Name GetRunningTasks -Value {
    param($flags)
    if ($flags -ne 1) { throw 'must include hidden tasks' }
    $script:active
}
$script:tree = @{
    $PID = @{Name='pwsh.exe'; ProcessId=$PID; ParentProcessId=654324; CreationDate=$now}
    654324 = @{Name='python.exe'; ProcessId=654324; ParentProcessId=654323; CreationDate=$now.AddSeconds(-1)}
    654323 = @{Name='python.exe'; ProcessId=654323; ParentProcessId=654321; CreationDate=$now.AddSeconds(-2)}
    654321 = @{Name='powershell.exe'; ProcessId=654321; ParentProcessId=123; CreationDate=$now.AddSeconds(-4)}
}
$script:sync = @()
function Get-CimInstance($ClassName, $Filter, $Property) {
    if ($ClassName -ne 'Win32_Process') { throw 'unexpected query' }
    if ($Filter -match '^ProcessId=(\d+)$') { return $script:tree[[int]$Matches[1]] }
    if ($Filter -notmatch 'scheduled_ads_sync') { throw 'unscoped query' }
    $script:sync
}
function Current { (Read-NativePublic $service $folder $key 654324)[$key] }
"""


def test_invocation_attests_only_the_actual_call_chain_of_one_running_task(tmp_path):
    data = simulate(tmp_path, RUNNING + r"""
    $default = (Read-NativePublic $service $folder '' 0)[$key]
    $venv = Read-NativePublic $service $folder $key 654324
    $forged = (Read-NativePublic $service $folder $key 654323)[$key]
    $tree[654324].ParentProcessId = 654321
    $direct = Current
    $instance.EnginePID = 0
    $unknown = Current
    $instance.EnginePID = 654321
    $tree[654321].Name = 'svchost.exe'
    $serviceHost = Current
    $tree[654321].Name = 'powershell.exe'
    $script:active += $instance
    $shared = Current
    $script:active = @($instance)
    $tree[654321].CreationDate = $now.AddMinutes(-2)
    $old = Current
    $tree[654321].CreationDate = $now.AddSeconds(-4)
    $tree[654324].CreationDate = $now.AddMinutes(-1)
    $reusedPid = Current
    $tree[654324].CreationDate = $now.AddSeconds(-1)
    $script:registered += $instance
    $multiple = Current
    Output-Json @{all=$venv; direct=$direct; rejected=@($default,$forged,$unknown,$serviceHost,$shared,$old,$reusedPid,$multiple)}
    """)
    assert [key for key, row in data["all"].items() if row["invocation"]] == [KEY]
    assert data["direct"]["invocation"] and data["direct"]["sync_idle"]
    assert all(not row["invocation"] and not row["sync_idle"] for row in data["rejected"])
    assert not any(private in json.dumps(data) for private in ("654321", "654324", "EnginePID", "InstanceGuid"))


def test_sync_idle_requires_absence_of_same_product_or_unidentifiable_sync_process(tmp_path):
    data = simulate(tmp_path, RUNNING + r"""
    $states = @(foreach ($command in @(
        'python.exe scripts\scheduled_ads_sync.py --product SP --other TEST_PRIVATE',
        'python.exe scripts\scheduled_ads_sync.py --product SB --other TEST_PRIVATE',
        'python.exe "scripts\scheduled_ads_sync.py" --product="sb"',
        'python.exe scripts\scheduled_ads_sync.py --product unknown',
        'python.exe scripts\scheduled_ads_sync.py --product SP --product SB',
        $null
    )) {
        $script:sync = @([pscustomobject]@{CommandLine=$command})
        (Current).sync_idle
    })
    Output-Json $states
    """)
    assert data == [True, False, False, False, False, False]


def test_alias_wrong_folder_second_action_and_unknown_duplicate_block_control(tmp_path):
    data = simulate(tmp_path, r"""
    $original = $tasks[-1]
    $copy = $original | ConvertTo-Json -Depth 8 | ConvertFrom-Json
    $tasks += $copy
    $copy.TaskPath = '\Elsewhere\'
    $a = (Read-Public)[$key]
    $copy.TaskPath = '\'
    $copy.TaskName = 'Alias'
    $b = (Read-Public)[$key]
    $copy.Actions[0].Arguments += ' --extra'
    $extra = (Read-Public)[$key]
    $copy.TaskName = 'US ／ UK SB 定时拉取结果'
    $copy.Actions[0].Arguments = 'INVALID'
    $c = (Read-Public)[$key]
    $tasks = $tasks[0..5]
    $original.TaskPath = '\Elsewhere\'
    $d = (Read-Public)[$key]
    $original.TaskPath = '\'
    $original.Actions += $original.Actions
    $e = (Read-Public)[$key]
    $tasks = $tasks[0..4]
    $f = (Read-Public)[$key]
    Output-Json @($a,$b,$c,$d,$e,$f,$extra)
    """)
    assert len(data) == 7 and all(not row["valid"] and row["reason"] for row in data)


def test_fingerprint_includes_permissions_and_every_non_switch_field(tmp_path):
    data = simulate(tmp_path, r"""
    $saved = $target.Xml
    $sddl = $target.Sddl
    $base = (Read-Public)[$key]
    $target.Sddl += '(A;;FR;;;BA)'
    $acl = (Read-Public)[$key]
    $target.Sddl = ''
    $noAcl = (Read-Public)[$key]
    $target.Sddl = $sddl
    $target.Xml = $saved.Replace('TEST_PRIVATE','changed')
    $metadata = (Read-Public)[$key]
    $target.Xml = $saved.Replace('<CalendarTrigger>','<CalendarTrigger><Enabled>false</Enabled>')
    $target.NextRunTime = [datetime]::MinValue
    $managed = (Read-Public)[$key]
    $target.Xml = $saved
    $target.Enabled = $false
    $paused = (Read-Public)[$key]
    Output-Json @($base,$acl,$noAcl,$metadata,$managed,$paused)
    """)
    base, acl, missing, changed, managed, paused = data
    assert base["valid"] and acl["fingerprint"] != base["fingerprint"] != changed["fingerprint"]
    assert not missing["valid"]
    assert managed["valid"] and managed["enabled"] and not managed["calendar"]
    assert paused["valid"] and not paused["enabled"] and paused["calendar"]
    assert base["fingerprint"] == managed["fingerprint"] == paused["fingerprint"]


def test_managed_calendar_still_reports_a_pending_windows_retry(tmp_path):
    row = simulate(tmp_path, r"""
    $target.Xml = $target.Xml.Replace('<CalendarTrigger>','<CalendarTrigger><Enabled>false</Enabled>')
    $target.LastRunTime = [datetime]::Now.AddMinutes(-1)
    $target.LastTaskResult = 1
    $target.NextRunTime = $target.LastRunTime.AddMinutes(15)
    Output-Json (Read-Public)[$key]
    """)
    assert row["valid"] and not row["calendar"] and row["next"]
    assert (datetime.fromisoformat(row["next"]) - datetime.fromisoformat(row["last"])).total_seconds() == 900


def test_xml_transport_declaration_does_not_change_the_registered_definition(tmp_path):
    data = simulate(tmp_path, r"""
    $original = $target.Xml
    $bare = (Read-Public)[$key]
    $target.Xml = '<?xml version="1.0" encoding="UTF-16"?>' + $original
    $exported = (Read-Public)[$key]
    $target.Xml = '<?xml version="1.0" encoding="utf-8"?>' + $original
    $restored = (Read-Public)[$key]
    Output-Json @($bare,$exported,$restored)
    """)
    assert all(row["valid"] for row in data)
    assert len({row["fingerprint"] for row in data}) == 1


def test_validates_executable_account_schedule_retry_and_runtime(tmp_path):
    rows = simulate(tmp_path, r"""
    $saved = $target.Xml
    $mutations = @(
        $saved.Replace('powershell.exe','other.exe'),
        $saved.Replace('--scheduled','--scheduled --extra'),
        $saved.Replace('07:00:00','07:00:01'),
        $saved.Replace('07:00:00+08:00','07:00:00+09:00'),
        $saved.Replace('PT15M','PT1H'),
        $saved.Replace('PT6H','PT1H'),
        $saved.Replace('IgnoreNew','Parallel'),
        $saved.Replace('InteractiveToken','Password'),
        $saved.Replace($sid,'S-1-5-18'),
        $saved.Replace('<CalendarTrigger>', '<CalendarTrigger><Repetition><Interval>PT1H</Interval></Repetition>'),
        $saved.Replace('<DaysInterval>1','<DaysInterval>2'),
        $saved.Replace('</Triggers>', '<LogonTrigger/></Triggers>'),
        $saved.Replace('</Actions>', '<Exec><Command>other.exe</Command></Exec></Actions>'),
        $saved.Replace('StartWhenAvailable>true','StartWhenAvailable>false')
    )
    $bad = @(foreach ($value in $mutations) { $target.Xml = $value; (Read-Public)[$key] })
    Output-Json $bad
    """)
    assert len(rows) == 14 and all(not row["valid"] for row in rows)


def test_fails_closed_on_partial_corrupt_or_failed_powershell_response(tmp_path, monkeypatch):
    from scheduler.native import Windows
    data = {
        "ads-" + key: dict(key="ads-" + key, valid=True, reason="", enabled=True, calendar=True,
                          last=None, next="2026-12-14T07:00:00+08:00", state="Ready", result=0,
                          fingerprint="a" * 64) for key in HOURS
    }
    reader = Windows(Path(ROOT), tmp_path)
    for bad in ({"valid": "true"}, {"state": "TEST_PRIVATE"}, {"fingerprint": "a" * 63}, {"next": "bad"},
                {"key": "ads-sp-us"}, {"next": "2026-12-14T07:00:00"}, {"result": True}):
        payload = data | {KEY: data[KEY] | bad}
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=json.dumps(payload), returncode=0))
        with pytest.raises(RuntimeError, match="^(?!.*TEST_PRIVATE)"):
            reader.snapshot()
    for response in ("{}", "TEST_PRIVATE", "null", "[]"):
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=response, returncode=0))
        with pytest.raises(RuntimeError, match="^(?!.*TEST_PRIVATE)"):
            reader.snapshot()
    def timeout(*a, **kw):
        raise subprocess.TimeoutExpired(["TEST_PRIVATE"], 1)
    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="^(?!.*TEST_PRIVATE)"):
        reader.snapshot()


def test_single_task_pause_resume_takeover_dispatch_and_exact_rollback(tmp_path):
    data = simulate(tmp_path, r"""
    $before = Read-Public
    $originalXml = $target.Xml
    $originalSddl = $target.Sddl
    Invoke-NativeOperation $folder (Request 'pause' 1)
    $paused = (Read-Public)[$key]
    Invoke-NativeOperation $folder (Request 'resume' 2)
    $resumed = (Read-Public)[$key]
    Invoke-NativeOperation $folder (Request 'takeover' 3)
    $managed = (Read-Public)[$key]
    Invoke-NativeOperation $folder (Request 'dispatch' 4)
    $started = (Read-Public)[$key]
    $target.State = 3
    $duplicate = Rejected (Request 'dispatch' 4)
    Invoke-NativeOperation $folder (Request 'rollback' 5)
    $after = Read-Public
    Output-Json @{before=$before; after=$after; paused=$paused; resumed=$resumed; managed=$managed
        running=$started.state; duplicate=$duplicate; writes=$writes
        exact=($target.Xml -ceq $originalXml -and $target.Sddl -ceq $originalSddl)}
    """)
    assert data["paused"]["state"] == "Disabled" and data["paused"]["calendar"]
    assert data["resumed"] == data["before"][KEY]
    assert data["managed"]["enabled"] and not data["managed"]["calendar"] and data["managed"]["next"] is None
    assert data["running"] == "Running" and data["duplicate"]
    assert data["exact"] and data["before"] == data["after"]
    assert data["writes"] == ["AmazonAdsApiSbMorningCheckAndRecovery"] * 5
    backups = tmp_path / "scheduler-backups"
    assert {p.name for p in backups.iterdir()} == {f"{i:032x}.bin" for i in range(1, 6)}
    for path in backups.iterdir():
        raw = path.read_bytes()
        assert b"TEST_PRIVATE" not in raw and b"<Task" not in raw and b"O:SY" not in raw


MANAGED_SB = r"""
# Keep even the prior takeover marker and operation reservation in memory.
$script:prior = (Read-NativeInventory $folder).evidence[$key]
$script:saved = 0
function Get-BackupDirectory { $env:TEST_RUNTIME }
function Read-ProtectedRecord($path) {
    if ($path.EndsWith('.takeover')) { return @{key='ads-sb-morning'; token=('a'*32)} }
    return @{operation='takeover'; token=('a'*32); row=$script:prior.row; xml=$script:prior.xml; sddl=$script:prior.sddl}
}
function Save-ProtectedRecord($path,$record) { $script:saved++ }
$target.Xml = $target.Xml.Replace('<CalendarTrigger>','<CalendarTrigger><Enabled>false</Enabled>')
$target.NextRunTime = [datetime]::MinValue
"""

CONFLICTING_SP = r"""
$legacy = $tasks[2] | ConvertTo-Json -Depth 8 | ConvertFrom-Json
$legacy.TaskName = 'US ／ UK SP 定时拉取结果'
$script:tasks += $legacy
"""


def test_existing_sp_alias_conflict_does_not_stop_sb_first_dispatch_or_touch_sp(tmp_path):
    data = simulate(tmp_path, MANAGED_SB + CONFLICTING_SP + r"""
    $before = Read-Public
    $sp = $entries['AmazonAdsApiSpMorningCheckAndRecovery']
    $original = $sp.Xml
    $denied = Rejected (Request 'dispatch' 1)
    $after = Read-Public
    Output-Json @{denied=$denied; before=$before; after=$after; writes=$writes; saved=$saved
                  untouched=($original -ceq $sp.Xml -and $tasks.Count -eq 7)}
    """)
    assert data["before"]["ads-sp-morning"]["reason"] == "conflict"
    assert not data["denied"] and data["saved"] == 1
    assert data["after"][KEY]["state"] == "Running"
    assert data["untouched"] and data["writes"] == ["AmazonAdsApiSbMorningCheckAndRecovery"]
    assert all(row == data["after"][key] for key, row in data["before"].items() if key != KEY)
    assert all(not data["after"][f"ads-{p}-uk"]["enabled"] for p in ("sp", "sb"))
    assert not list(tmp_path.iterdir())


def test_sb_invocation_is_independent_of_existing_sp_alias_conflict(tmp_path):
    data = simulate(tmp_path, RUNNING + CONFLICTING_SP + r"""
    $Writable = $false
    Output-Json (Read-NativePublic $service $folder $key 654324)
    """)
    assert data[KEY]["invocation"] and data[KEY]["sync_idle"]
    assert not data["ads-sp-morning"]["invocation"] and data["ads-sp-morning"]["reason"] == "conflict"


def test_dispatch_still_denies_same_group_conflict_and_uk_enablement(tmp_path):
    data = simulate(tmp_path, MANAGED_SB + r"""
    $script:tasks += $tasks[3]
    $groupConflict = Rejected (Request 'dispatch' 1)
    $script:tasks = $tasks[0..5]
    $uk = $entries['AmazonAdsApiDailySbSyncUK']
    $uk.Xml = $uk.Xml.Replace('<Enabled>false</Enabled>', '')
    $uk.State = 3
    $ukEnabled = Rejected (Request 'dispatch' 2)
    Output-Json @{blocked=@($groupConflict,$ukEnabled); writes=$writes; saved=$saved}
    """)
    assert data == {"blocked": [True, True], "writes": [], "saved": 0}


def test_dispatch_does_not_touch_or_react_to_preexisting_unrelated_uk_change(tmp_path):
    data = simulate(tmp_path, MANAGED_SB + r"""
    $uk = $entries['AmazonAdsApiDailySpSyncUK']
    $uk.Xml = $uk.Xml.Replace('<Enabled>false</Enabled>', '')
    $uk.State = 3
    $before = Read-Public
    $refused = Rejected (Request 'dispatch' 1)
    $after = Read-Public
    Output-Json @{refused=$refused; before=$before; after=$after; writes=$writes}
    """)
    assert data["before"]["ads-sp-uk"]["enabled"]
    assert not data["refused"] and data["writes"] == ["AmazonAdsApiSbMorningCheckAndRecovery"]
    assert all(row == data["after"][key] for key, row in data["before"].items() if key != KEY)


@pytest.mark.parametrize("change", ["new_conflict", "changed_alias", "changed_acl", "conflicted_acl", "post_dispatch"])
def test_unrelated_group_new_drift_is_rejected_before_or_after_dispatch(tmp_path, change):
    data = simulate(tmp_path, MANAGED_SB + CONFLICTING_SP + r"""
    function Get-ScheduledTask {
        if ($script:saved -and !$script:mutated) {
            switch ($env:TEST_WIRE) {
                'new_conflict' { $script:tasks += $script:tasks[0] }
                'changed_alias' { $script:legacy.Actions[0].Arguments += ' --changed' }
                'changed_acl' { $script:entries['AmazonAdsApiDailySpSync'].Sddl += '(A;;FR;;;BA)' }
                'conflicted_acl' { $script:entries['AmazonAdsApiSpMorningCheckAndRecovery'].Sddl += '(A;;FR;;;BA)' }
                'post_dispatch' {
                    if (!$script:writes.Count) { return $script:tasks }
                    $script:tasks = $script:tasks[0..5]
                }
            }
            $script:mutated = $true
        }
        $script:tasks
    }
    $denied = Rejected (Request 'dispatch' 1)
    Output-Json @{denied=$denied; writes=$writes; saved=$saved; mutated=$mutated}
    """, request=change)
    assert data["mutated"] and data["denied"] and data["saved"] == 1
    assert data["writes"] == (["AmazonAdsApiSbMorningCheckAndRecovery"] if change == "post_dispatch" else [])


def test_native_refuses_untrusted_request_or_drift_before_any_write(tmp_path):
    data = simulate(tmp_path, r"""
    $denied = @(
        Rejected (Request 'resume' 1 'ads-sp-uk')
        Rejected (Request 'resume' 2 'ads-sb-uk')
        Rejected (Request 'dispatch' 3)
        Rejected (Request 'rollback' 4)
        Rejected (Request 'resume' 5)
        Rejected (Request 'start' 6)
        Rejected (Request 'pause' 7 'not-a-key')
    )
    $request = Request 'pause' 8
    $request.token = '..\file'
    $denied += Rejected $request
    $request = Request 'pause' 9
    $request.expected.fingerprint = 'a' * 64
    $denied += Rejected $request
    $request = Request 'pause' 10
    $request.expected.calendar = $false
    $denied += Rejected $request
    $request = Request 'pause' 11
    $target.State = 4
    $denied += Rejected $request
    $target.State = 3
    $target.Sddl += '(A;;FR;;;BA)'
    $denied += Rejected $request
    $request = Request 'pause' 13
    $target.NextRunTime = $target.NextRunTime.AddMinutes(1)
    $denied += Rejected $request
    $target.NextRunTime = $target.NextRunTime.AddMinutes(-1)
    $target.LastRunTime = [datetime]::Now
    $target.LastTaskResult = 0x41301
    $denied += Rejected (Request 'pause' 14)
    $target.LastTaskResult = 0
    $target.LastRunTime = [datetime]::Now.AddHours(1)
    $denied += Rejected (Request 'pause' 15)
    $Writable = $false
    $denied += Rejected (Request 'takeover' 12)
    Output-Json @{denied=$denied; writes=$writes}
    """)
    assert data == {"denied": [True] * 16, "writes": []}
    assert not list(tmp_path.rglob("*.bin"))


def test_failed_backup_or_postcheck_stops_instead_of_retrying_or_undoing(tmp_path):
    data = simulate(tmp_path, r"""
    $script:damage = $true
    $failed = Rejected (Request 'takeover' 1)
    $file = Join-Path $Runtime ('scheduler-backups/' + ('{0:x32}' -f 1) + '.bin')
    [IO.File]::WriteAllBytes($file, [byte[]](1,2,3))
    $blocked = Rejected (Request 'rollback' 2)
    Output-Json @{failed=$failed; blocked=$blocked; writes=$writes; row=(Read-Public)[$key]}
    """)
    assert data["failed"] and data["blocked"]
    assert data["writes"] == ["AmazonAdsApiSbMorningCheckAndRecovery"] and not data["row"]["calendar"]


def test_drift_between_backup_and_write_never_reaches_native_update(tmp_path):
    data = simulate(tmp_path, r"""
    function Get-ScheduledTask {
        if ([IO.File]::Exists((Join-Path $Runtime 'scheduler-backups/ads-sb-morning.takeover'))) {
            $script:target.Sddl += '(A;;FR;;;BA)'
        }
        $script:tasks
    }
    $failed = Rejected (Request 'takeover' 1)
    Output-Json @{failed=$failed; writes=$writes}
    """)
    assert data == {"failed": True, "writes": []}
    assert (tmp_path / "scheduler-backups" / f"{1:032x}.bin").is_file()


def test_python_request_roundtrips_with_unsigned_result_and_aware_dates(tmp_path, monkeypatch):
    from scheduler.native import Windows
    # The only process launched by this test is the in-memory PowerShell fixture.
    def isolated_bridge(command, **kwargs):
        assert command[command.index("-AdsRoot") + 1] == ROOT
        if "-Writable" not in command:
            report = simulate(tmp_path, "Output-Json (Read-Public)")
        else:
            report = simulate(tmp_path, r"""
                $request = $env:TEST_WIRE | ConvertFrom-Json
                Invoke-NativeOperation $folder $request
                Output-Json @{applied=(!$entries['AmazonAdsApiDailySbSync'].Enabled)}
            """, request=kwargs["input"])
        return SimpleNamespace(stdout=json.dumps(report), returncode=0)

    monkeypatch.setattr(subprocess, "run", isolated_bridge)
    windows = Windows(Path(ROOT), tmp_path, writable=True)
    expected = windows.snapshot()["ads-sb-us"]
    assert windows.apply("ads-sb-us", "pause", expected, TOKEN) is None
    assert (tmp_path / "scheduler-backups" / f"{TOKEN}.bin").is_file()


def test_python_denies_invalid_writes_and_requires_positive_acknowledgement(tmp_path, monkeypatch):
    from scheduler.native import Native, Windows
    expected = Native(KEY, "a" * 64, True, True, "Ready", None,
                      datetime(2026, 12, 14, 7, tzinfo=ZoneInfo("Asia/Shanghai")), 267011, True, "")
    readonly = Windows(Path(ROOT), tmp_path)
    writer = Windows(Path(ROOT), tmp_path, writable=True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected native call"))
    with pytest.raises(PermissionError):
        readonly.apply(KEY, "pause", expected, TOKEN)
    for key, operation, row, token in [
        ("ads-sp-uk", "pause", dataclasses.replace(expected, key="ads-sp-uk"), TOKEN),
        ("ads-sb-uk", "pause", dataclasses.replace(expected, key="ads-sb-uk"), TOKEN),
        ("ads-sp-us", "pause", expected, TOKEN), ("unknown", "pause", expected, TOKEN),
        (KEY, "start", expected, TOKEN), (KEY, "pause", expected, "A" * 32),
        (KEY, "pause", expected, "a" * 31), (KEY, "pause", dataclasses.replace(expected, valid=False), TOKEN),
        (KEY, "pause", dataclasses.replace(expected, state="Running"), TOKEN),
        (KEY, "pause", dataclasses.replace(expected, fingerprint="invalid"), TOKEN),
        (KEY, "dispatch", expected, TOKEN), (KEY, "rollback", expected, TOKEN),
    ]:
        with pytest.raises((PermissionError, ValueError)):
            writer.apply(key, operation, row, token)

    def bridge(command, **kwargs):
        payload = json.loads(kwargs["input"])
        assert payload["operation"] == "pause" and payload["token"] == TOKEN and payload["key"] == KEY
        assert payload["expected"]["fingerprint"] == "a" * 64
        assert "-Writable" in command and TOKEN not in command
        return SimpleNamespace(stdout=json.dumps(reply), returncode=0)

    monkeypatch.setattr(subprocess, "run", bridge)
    for reply in (None, {}, {"applied": "true"}, {"applied": False}):
        with pytest.raises(RuntimeError):
            writer.apply(KEY, "pause", expected, TOKEN)
    reply = {"applied": True}
    assert writer.apply(KEY, "pause", expected, TOKEN) is None


@pytest.mark.parametrize("writable,has_request,code,retries", [
    (False, False, 0xC0000005, 1), (False, False, -1073741819, 1),
    (True, False, 0xC0000005, 0), (True, True, 0xC0000005, 0),
    (False, False, 1, 0), (False, False, 0xC000013A, 0),
])
def test_retry_native_process_crash_only_for_pure_observation(tmp_path, monkeypatch, writable, has_request, code, retries):
    from scheduler.native import Windows

    calls = []
    def broken(command, **kwargs):
        calls.append(command)
        raise subprocess.CalledProcessError(code, command, stderr="private")

    monkeypatch.setattr(subprocess, "run", broken)
    adapter = Windows(Path(ROOT), tmp_path, writable=writable)
    with pytest.raises(RuntimeError):
        adapter._invoke({"test": True} if has_request else None)
    assert len(calls) == retries + 1
    if retries:
        assert adapter.read_retries == 1


def test_retry_uses_new_snapshot_after_read_only_crash(tmp_path, monkeypatch):
    from scheduler.native import Windows

    calls = []
    def read_only(command, **kwargs):
        assert "-Writable" not in command and "input" not in kwargs
        calls.append(command)
        if len(calls)==1:
            raise subprocess.CalledProcessError(0xC0000005, command)
        return SimpleNamespace(stdout='{"fresh":true}')
    monkeypatch.setattr(subprocess, "run", read_only)
    assert Windows(Path(ROOT), tmp_path)._invoke() == {"fresh":True}
    assert len(calls)==2
