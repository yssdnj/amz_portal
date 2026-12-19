param(
    [Parameter(Mandatory = $true)][string]$AdsRoot,
    [string]$Runtime,
    [string]$InvocationKey,
    [int]$InvocationPid,
    [switch]$Writable
)

# Dot-source only the existing, exact action templates, never the P1 inventory.
. "$PSScriptRoot/../scheduled_tasks.ps1" -ProjectRootsJson '{}' -BindingsOnly
$catalog = [ordered]@{
    'ads-sp-us'      = @('AmazonAdsApiDailySpSync', 21)
    'ads-sp-uk'      = @('AmazonAdsApiDailySpSyncUK', 15)
    'ads-sp-morning' = @('AmazonAdsApiSpMorningCheckAndRecovery', 7, 'US ／ UK SP 定时拉取结果')
    'ads-sb-us'      = @('AmazonAdsApiDailySbSync', 22)
    'ads-sb-uk'      = @('AmazonAdsApiDailySbSyncUK', 16)
    'ads-sb-morning' = @('AmazonAdsApiSbMorningCheckAndRecovery', 7, 'US ／ UK SB 定时拉取结果')
}

function Get-NativeDigest([string]$text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash($utf8.GetBytes($text))
        return [BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
}

function Get-NativeFingerprint($document, $path, $sddl) {
    $copy = $document.CloneNode($true)
    # Normalize the transport declaration to the native export format, preserving
    # existing fingerprints when a serializer omits or changes the encoding.
    if ($copy.FirstChild.NodeType -eq 'XmlDeclaration') { $null = $copy.RemoveChild($copy.FirstChild) }
    $null = $copy.PrependChild($copy.CreateXmlDeclaration('1.0', 'UTF-16', $null))
    # Windows omits default-true switches. Only these two elements may vary.
    foreach ($node in $copy.Task.Settings, $copy.Task.Triggers.CalendarTrigger) {
        $bit = $node.SelectSingleNode("./*[local-name()='Enabled']")
        if ($bit) { $null = $node.RemoveChild($bit) }
    }
    return Get-NativeDigest "$path`n$sddl`n$($copy.OuterXml)"
}

function Read-NativeTask($item, $key) {
    $name, $hour = $catalog[$key][0..1]
    $morning = $key.EndsWith('-morning')
    $text = $item.Xml
    $doc = [xml]$text
    $task = $doc.Task
    $settings = $task.Settings
    $trigger = $task.Triggers.CalendarTrigger
    $principal = $task.Principals.Principal
    $exec = $task.Actions.Exec
    $action = @{Execute=$exec.Command; Arguments=$exec.Arguments; WorkingDirectory=$exec.WorkingDirectory}
    $sddl = $item.GetSecurityDescriptor(7)  # Owner, primary group and DACL.
    if (!$sddl -or !$sddl.Contains('O:') -or !$sddl.Contains('G:') -or !$sddl.Contains('D:')) {
        throw 'security'
    }
    if ($item.Path -cne "\$name" -or $task.RegistrationInfo.URI -cne $item.Path -or
        $task.NamespaceURI -cne 'http://schemas.microsoft.com/windows/2004/02/mit/task' -or
        $task.Actions.ChildNodes.Count -ne 1 -or (Get-AdsTaskKey $action $AdsRoot) -cne $key -or
        $task.Principals.ChildNodes.Count -ne 1 -or $principal.UserId -cne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value -or
        $principal.LogonType -cne 'InteractiveToken' -or $principal.RunLevel -notin @($null,'LeastPrivilege') -or
        !$principal.id -or $task.Actions.Context -cne $principal.id) { throw 'identity' }

    $retry = if ($morning) { 'PT15M' } else { 'PT1H' }
    $limit = if ($morning) { 'PT6H' } else { 'PT72H' }
    if ($settings.RestartOnFailure.Interval -cne $retry -or $settings.RestartOnFailure.Count -ne '2' -or
        ($settings.ExecutionTimeLimit -ne $limit -and ($morning -or $null -ne $settings.ExecutionTimeLimit)) -or
        $settings.MultipleInstancesPolicy -cne 'IgnoreNew' -or $settings.StartWhenAvailable -cne 'true' -or
        $settings.AllowStartOnDemand -notin @($null,'true')) { throw 'settings' }
    if ([TimeZoneInfo]::Local.Id -ne 'China Standard Time' -or $task.Triggers.ChildNodes.Count -ne 1 -or
        !$trigger -or $trigger.ScheduleByDay.DaysInterval -ne '1' -or
        @($trigger.ChildNodes | Where-Object LocalName -NotIn 'Enabled','StartBoundary','ScheduleByDay').Count) {
        throw 'calendar'
    }
    $start = [DateTimeOffset]::Parse($trigger.StartBoundary, [Globalization.CultureInfo]::InvariantCulture)
    if ($start.Offset -ne [TimeSpan]::FromHours(8) -or $start.TimeOfDay -ne [TimeSpan]::FromHours($hour) -or
        $start -gt [DateTimeOffset]::Now.AddDays(1)) { throw 'calendar' }
    $enabled = $settings.Enabled -ne 'false'
    $calendar = $trigger.Enabled -ne 'false'
    $state = @{1='Disabled'; 2='Queued'; 3='Ready'; 4='Running'}[[int]$item.State]
    if ($settings.Enabled -notin @($null,'false','true') -or $trigger.Enabled -notin @($null,'false','true') -or
        $item.Enabled -isnot [bool] -or $enabled -ne $item.Enabled -or !$state -or
        $enabled -eq ($state -eq 'Disabled') -or $null -eq $item.LastTaskResult) { throw 'state' }
    $result = [long]$item.LastTaskResult -band 4294967295L
    $last = $item.LastRunTime
    $next = $item.NextRunTime
    if (($result -ne 0x41303 -and (!$last -or $last.Year -lt 2000)) -or
        ($enabled -and $calendar -and (!$next -or $next.Year -lt 2000))) { throw 'time' }
    $row = [ordered]@{
        key=$key; fingerprint=(Get-NativeFingerprint $doc $item.Path $sddl)
        enabled=$enabled; calendar=$calendar; state=$state
        last=if ($result -ne 0x41303) { ([datetimeoffset]$last).ToString('o') }
        # A managed task may still have a pending Windows retry with its calendar off.
        next=if ($enabled -and $next -and $next.Year -ge 2000) { ([datetimeoffset]$next).ToString('o') }
        result=$result; valid=$true; reason=''
    }
    return @{row=$row; xml=$text; sddl=$sddl; item=$item}
}

function Find-NativeCandidate($action) {
    $role = Get-AdsTaskKey $action $AdsRoot
    if ($role) { return $role }
    # A renamed entry with extra arguments is still a competing trigger. This
    # looser check can reject an ambiguous binding, never authorize an action.
    $command = "$($action.Execute) $($action.Arguments)".Replace('/', '\')
    if ($action.WorkingDirectory -ne $AdsRoot -and
        $command.IndexOf("$AdsRoot\scripts\", [StringComparison]::OrdinalIgnoreCase) -lt 0) { return }
    foreach ($product in 'sp','sb') {
        if ($command -match "(?<!\w)$($product)_morning_check\.py\b") { "ads-$product-morning" }
        $runner = if ($product -eq 'sp') { 'sp_local' } else { 'sb' }
        if ($command -match "(?<!\w)run_daily_$($runner)_sync_windows\.ps1\b") {
            "ads-$product-us"
            "ads-$product-uk"
        }
    }
}

function Get-InvalidCandidates($folder, $key, $found) {
    # An invalid row has no public fingerprint. Keep a private comparison for
    # the duration of the write so another group's existing conflict cannot
    # conceal newly added, removed or edited candidates.
    $digests = foreach ($candidate in $found) {
        $fields = @(
            $candidate.TaskPath; $candidate.TaskName; $candidate.Settings.Enabled
            foreach ($action in $candidate.Actions) {
                $action.Execute; $action.WorkingDirectory; $action.Arguments
            }
            foreach ($trigger in $candidate.Triggers) {
                $trigger.CimClass.CimClassName; $trigger.Enabled; $trigger.StartBoundary; $trigger.DaysInterval
            }
            if ($candidate.TaskPath -ceq '\' -and $candidate.TaskName -cin $catalog[$key][0,2]) {
                try {
                    $registered = $folder.GetTask($candidate.TaskName)
                    $registered.Xml
                    $registered.GetSecurityDescriptor(7)
                } catch { 'unavailable' }
            }
        )
        Get-NativeDigest ($fields -join [char]0)
    }
    return (($digests | Sort-Object) -join ',')
}

function Read-NativeInventory($folder) {
    $candidates = @{}
    foreach ($key in $catalog.Keys) { $candidates[$key] = @() }
    foreach ($task in Get-ScheduledTask -ErrorAction Stop) {
        $roles = @(foreach ($action in $task.Actions) { Find-NativeCandidate $action })
        foreach ($key in $catalog.Keys) {
            $definition = $catalog[$key]
            if ($task.TaskName -eq $definition[0] -or $task.TaskName -eq $definition[2] -or $key -in $roles) {
                $candidates[$key] += $task
            }
        }
    }
    $rows = [ordered]@{}
    $evidence = @{}
    $invalid = @{}
    foreach ($key in $catalog.Keys) {
        $found = $candidates[$key]
        $task = $found[0]
        $name = $catalog[$key][0]
        $reason = if (!$found.Count) { 'missing' }
        elseif ($found.Count -ne 1) { 'conflict' }
        elseif ($task.TaskName -cne $name -or $task.TaskPath -ne '\' -or $task.Actions.Count -ne 1 -or
                (Get-AdsTaskKey $task.Actions[0] $AdsRoot) -cne $key) { 'identity' }
        else {
            try {
                $evidence[$key] = Read-NativeTask ($folder.GetTask($name)) $key
                $rows[$key] = $evidence[$key].row
                continue
            } catch {
                if ($_.Exception.Message -in 'security','identity','settings','calendar','state','time') {
                    $_.Exception.Message
                } else { 'unavailable' }
            }
        }
        if ($Writable) { $invalid[$key] = Get-InvalidCandidates $folder $key $found }
        $rows[$key] = [ordered]@{
            key=$key; fingerprint=''; enabled=$false; calendar=$false; state='Unknown'
            last=$null; next=$null; result=$null; valid=$false; reason=$reason
        }
    }
    return @{rows=$rows; evidence=$evidence; invalid=$invalid}
}

function Get-InvocationProcess([int]$processId) {
    if ($processId -le 0) { throw 'process' }
    $found = @(Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$processId" -ErrorAction Stop -Property Name,ProcessId,ParentProcessId,CreationDate)
    if ($found.Count -ne 1 -or $found[0].ProcessId -ne $processId -or !$found[0].CreationDate) { throw 'process' }
    return $found[0]
}

function Test-NativeInvocation($service, $evidence, $caller) {
    $row = $evidence.row
    if (!$row.valid -or !$row.enabled -or $row.calendar -or $row.state -ne 'Running' -or
        $row.result -ne 0x41301 -or !$row.last) { return $false }
    $instances = @($evidence.item.GetInstances(0))
    $active = $instances[0]
    if ($instances.Count -ne 1 -or $active.State -ne 4 -or $active.EnginePID -le 0 -or
        $active.Path -cne $evidence.item.Path -or [guid]$active.InstanceGuid -eq [guid]::Empty) { return $false }
    $engineId = $active.EnginePID
    $same = @($service.GetRunningTasks(1) | Where-Object { $_.EnginePID -eq $engineId -or $_.Path -eq $active.Path })
    if ($same.Count -ne 1 -or $same[0].InstanceGuid -ne $active.InstanceGuid -or
        $same[0].Path -cne $active.Path -or $same[0].EnginePID -ne $engineId -or $same[0].State -ne 4) {
        return $false
    }
    # Do not accept a caller-supplied PID for another live instance. A venv
    # launcher can add one extra python.exe between the guard and PowerShell.
    $child = Get-InvocationProcess $PID
    if ($child.ParentProcessId -ne $caller) { return $false }
    for ($depth = 0; $depth -lt 2; $depth++) {
        $python = Get-InvocationProcess $child.ParentProcessId
        if ($python.Name -ne 'python.exe' -or $python.CreationDate -gt $child.CreationDate) { return $false }
        $child = $python
        if ($child.ParentProcessId -eq $engineId) { break }
    }
    if ($child.ParentProcessId -ne $engineId) { return $false }
    $engine = Get-InvocationProcess $engineId
    $skew = ([datetimeoffset]$engine.CreationDate - [datetimeoffset]$row.last).TotalSeconds
    return ($engine.Name -eq 'powershell.exe' -and $engine.CreationDate -le $child.CreationDate -and
            $skew -ge -1 -and $skew -le 5)
}

function Test-SyncIdle($key) {
    $product = $key.Split('-')[1]
    $filter = "(Name='python.exe' OR Name='pythonw.exe') AND (CommandLine LIKE '%scheduled_ads_sync.py%' OR CommandLine IS NULL OR CommandLine='')"
    foreach ($process in Get-CimInstance -ClassName Win32_Process -Filter $filter -Property CommandLine -ErrorAction Stop) {
        $command = $process.CommandLine
        if (!$command) { return $false }
        if ($command -notmatch '(?i)(?:^|[\\/\s"])scheduled_ads_sync\.py(?:[\s"]|$)') { continue }
        $roles = [regex]::Matches($command, '(?i)(?:^|[\s"])--product[\s"=]+(sp|sb)(?=[\s"]|$)')
        if ($roles.Count -ne 1 -or $roles[0].Groups[1].Value -eq $product) { return $false }
    }
    return $true
}

function Read-NativePublic($service, $folder, $targetKey, $caller) {
    $snapshot = Read-NativeInventory $folder
    foreach ($row in $snapshot.rows.Values) {
        $row.invocation = $false
        $row.sync_idle = $false
    }
    if ($caller -gt 0 -and $targetKey -cin 'ads-sp-us','ads-sb-us','ads-sp-morning','ads-sb-morning') {
        $row = $snapshot.rows[$targetKey]
        try {
            if (Test-NativeInvocation $service $snapshot.evidence[$targetKey] $caller) {
                $row.invocation = $true
                $row.sync_idle = Test-SyncIdle $targetKey
            }
        } catch { $row.sync_idle = $false }
    }
    return $snapshot.rows
}

function Get-BackupDirectory {
    if ($Runtime -notmatch '^[A-Za-z]:[\\/]') { throw 'runtime' }
    $dir = [IO.DirectoryInfo]::new((Join-Path $Runtime 'scheduler-backups'))
    if (!$dir.Parent.Exists -or [IO.DriveInfo]::new($dir.Root.FullName).DriveType -ne 'Fixed') { throw 'runtime' }
    for ($parent = $dir.Parent; $parent; $parent = $parent.Parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'runtime' }
    }
    if (!$dir.Exists) {
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetSecurityDescriptorSddlForm("D:P(A;OICI;FA;;;$sid)")
        [IO.FileSystemAclExtensions]::Create($dir, $acl)
        $dir.Refresh()
    }
    if (!$dir.Exists -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'runtime' }
    return $dir.FullName
}

function Save-ProtectedRecord($path, $record) {
    $bytes = $utf8.GetBytes(($record | ConvertTo-Json -Compress -Depth 4))
    $sealed = [Security.Cryptography.ProtectedData]::Protect($bytes, $null, 'CurrentUser')
    # CreateNew is also the last defence against reusing an operation ID after a crash.
    $file = [IO.File]::Open($path, 'CreateNew', 'Write', 'None')
    try {
        $file.Write($sealed, 0, $sealed.Length)
        $file.Flush($true)
    } finally { $file.Dispose() }
}

function Read-ProtectedRecord($path) {
    $file = [IO.FileInfo]::new($path)
    if (!$file.Exists -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $file.Length -gt 2097152) { throw 'backup' }
    $bytes = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($path), $null, 'CurrentUser')
    return $utf8.GetString($bytes) | ConvertFrom-Json
}

function Assert-Expected($actual, $expected) {
    if (!$actual.valid -or $expected.valid -isnot [bool] -or !$expected.valid -or
        $expected.key -cne $actual.key -or $expected.fingerprint -cne $actual.fingerprint -or
        $expected.enabled -isnot [bool] -or $expected.enabled -ne $actual.enabled -or
        $expected.calendar -isnot [bool] -or $expected.calendar -ne $actual.calendar -or
        $expected.state -cne $actual.state -or $null -eq $expected.result -or
        $actual.result -ne $expected.result) { throw 'stale' }
    foreach ($field in 'last','next') {
        if (($null -eq $expected.$field) -ne ($null -eq $actual.$field) -or
            ($null -ne $actual.$field -and [DateTimeOffset]$expected.$field -ne [DateTimeOffset]$actual.$field)) {
            throw 'stale'
        }
    }
}

function Assert-Inventory($old, $new, $target, $operation) {
    $product = $target.Split('-')[1]
    foreach ($key in $catalog.Keys) {
        $before = $old.rows[$key]
        $after = $new.rows[$key]
        if (!$before -or !$after -or (!$before.valid -and $key.Split('-')[1] -eq $product) -or
            $before.valid -ne $after.valid -or $before.reason -cne $after.reason -or
            $old.invalid[$key] -cne $new.invalid[$key] -or $before.fingerprint -cne $after.fingerprint -or
            ($key -eq "ads-$product-uk" -and $after.enabled)) { throw 'definition' }
        $enabled = $before.enabled
        $calendar = $before.calendar
        if ($key -eq $target) {
            if ($operation -in 'pause','resume') { $enabled = !$enabled }
            if ($operation -in 'takeover','rollback') { $calendar = !$calendar }
            if ($operation -ne 'dispatch') {
                if ($after.last -ne $before.last -or $after.result -ne $before.result -or
                    $after.state -in 'Running','Queued') { throw 'unexpected run' }
                if ($enabled -and $calendar) {
                    $next = [datetimeoffset]$after.next
                    if ($next -le [datetimeoffset]::Now -or $next -gt [datetimeoffset]::Now.AddDays(1) -or
                        $next.TimeOfDay -ne [timespan]::FromHours($catalog[$key][1])) { throw 'next' }
                } elseif ($after.next) { throw 'retry' }
            }
        }
        if ($enabled -ne $after.enabled -or $calendar -ne $after.calendar) { throw 'switch' }
    }
}

function Invoke-NativeOperation($folder, $request) {
    $key = $request.key
    $operation = $request.operation
    $token = $request.token
    if (!$Writable -or $key -isnot [string] -or
        $key -cnotin 'ads-sp-us','ads-sb-us','ads-sp-morning','ads-sb-morning' -or
        $operation -isnot [string] -or $operation -cnotin 'pause','resume','takeover','rollback','dispatch' -or
        $token -isnot [string] -or $token -cnotmatch '\A[a-f0-9]{32}\z') { throw 'denied' }
    $before = Read-NativeInventory $folder
    $row = $before.rows[$key]
    Assert-Expected $row $request.expected
    Assert-Inventory $before $before $key ''
    if ($row.enabled -ne ($operation -ne 'resume') -or
        $row.calendar -ne ($operation -in 'pause','resume','takeover') -or
        $row.state -notin 'Ready','Disabled' -or $row.result -eq 0x41301 -or
        ($row.last -and [datetimeoffset]$row.last -gt [datetimeoffset]::Now.AddSeconds(10))) {
        throw 'transition'
    }

    $dir = Get-BackupDirectory
    $name = $catalog[$key][0]
    $evidence = $before.evidence[$key]
    $source = if ($operation -in 'pause','resume') { 'pause' } else { 'takeover' }
    $marker = Join-Path $dir "$key.$source"
    $opening = $operation -in 'pause','takeover'
    if ($opening) {
        if ([IO.File]::Exists("$dir\$key.pause") -or [IO.File]::Exists("$dir\$key.takeover")) { throw 'pending' }
    } else {
        # A disabled switch alone does not prove this application owns it.
        $ref = Read-ProtectedRecord $marker
        if ($ref.key -cne $key -or $ref.token -cnotmatch '\A[a-f0-9]{32}\z') { throw 'marker' }
        $original = Read-ProtectedRecord (Join-Path $dir "$($ref.token).bin")
        if ($original.token -cne $ref.token -or $original.operation -cne $source -or
            $original.row.key -cne $key -or !$original.row.enabled -or !$original.row.calendar -or
            $original.row.fingerprint -cne $row.fingerprint -or $original.sddl -cne $evidence.sddl -or
            (Get-NativeFingerprint ([xml]$original.xml) "\$name" $original.sddl) -cne $row.fingerprint) {
            throw 'backup drift'
        }
    }
    Save-ProtectedRecord (Join-Path $dir "$token.bin") @{
        operation=$operation; token=$token; row=$row; xml=$evidence.xml; sddl=$evidence.sddl
    }
    if ($opening) { Save-ProtectedRecord $marker @{key=$key; token=$token} }

    # No writes after a failed compare. Leave uncertain operations frozen for reconciliation.
    $fresh = Read-NativeInventory $folder
    Assert-Inventory $before $fresh $key ''
    $target = Read-NativeTask ($folder.GetTask($name)) $key
    Assert-Expected $target.row $request.expected
    if ($operation -in 'pause','resume') {
        $target.item.Enabled = ($operation -eq 'resume')
    } elseif ($operation -eq 'dispatch') {
        $running = $target.item.Run($null)
        if (!$running.InstanceGuid) { throw 'dispatch' }
    } else {
        if ($operation -eq 'takeover') {
            $doc = [xml]$target.xml
            $trigger = $doc.Task.Triggers.CalendarTrigger
            $bit = $trigger.SelectSingleNode("./*[local-name()='Enabled']")
            if (!$bit) {
                $bit = $doc.CreateElement('Enabled', $doc.Task.NamespaceURI)
                $null = $trigger.InsertBefore($bit, $trigger.ScheduleByDay)
            }
            $bit.InnerText = 'false'
            $xmlText = $doc.OuterXml
        } else { $xmlText = $original.xml }
        # TASK_UPDATE only, preserve principal ACEs and ignore registration triggers.
        $flags = 0x04 -bor 0x10 -bor 0x20
        $userId = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $null = $folder.RegisterTask($name, $xmlText, $flags, $userId, $null, 3, $target.sddl)
    }
    Assert-Inventory $before (Read-NativeInventory $folder) $key $operation
    if ($operation -in 'resume','rollback') { [IO.File]::Delete($marker) }
}

if ($MyInvocation.InvocationName -eq '.') { return }
try {
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $folder = $service.GetFolder('\')
    if ($Writable) {
        if ($InvocationKey -or $InvocationPid) { throw 'mixed operation' }
        $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
        Invoke-NativeOperation $folder $request
        [Console]::WriteLine('{"applied":true}')
    } else {
        Read-NativePublic $service $folder $InvocationKey $InvocationPid | ConvertTo-Json -Depth 4 -Compress
    }
} catch {
    [Console]::Error.WriteLine('Task Scheduler operation failed')
    exit 1
}
