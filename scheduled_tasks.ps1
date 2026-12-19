param([Parameter(Mandatory = $true)][string]$ProjectRootsJson, [switch]$BindingsOnly)

$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$roots = $ProjectRootsJson | ConvertFrom-Json
$aliases = @{
    'AmazonAdsApi-Web' = 'amazon_official_ads'
    'AmazonAdsApiDailySpSync' = 'amazon_official_ads'
    'AmazonAdsApiDailySpSyncUK' = 'amazon_official_ads'
    'AmazonAdsApiDailySbSync' = 'amazon_official_ads'
    'AmazonAdsApiDailySbSyncUK' = 'amazon_official_ads'
    'AmazonAdsApiSpMorningCheckAndRecovery' = 'amazon_official_ads'
    'AmazonAdsApiSbMorningCheckAndRecovery' = 'amazon_official_ads'
    'US ／ UK SP 定时拉取结果' = 'amazon_official_ads'
    'US ／ UK SB 定时拉取结果' = 'amazon_official_ads'
    'AmazonInfluencerOrderDailySync' = 'amazon_official_sp'
    'AmazonPromotionDailySync' = 'amazon_official_sp'
    'AmazonReportWeekly-US' = 'ads'
}

function Format-TaskDate($value) {
    if ($null -ne $value -and $value.Year -ge 2000) { return $value.ToString('o') }
    return $null
}

# Compare locally with the installed action templates. Only the role leaves this check.
function Get-AdsTaskKey($action, $root) {
    if (-not $root -or $action.WorkingDirectory -ne $root -or -not $action.Arguments) { return }
    $python = "$root\.venv\Scripts\python.exe"
    if ($action.Execute -eq "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe") {
        foreach ($product in 'sp','sb') {
            $runner = "$root\scripts\$($product)_morning_check.py"
            $command = '$ErrorActionPreference = ''Stop''; $env:ADS_SCHEDULED_TASK = ''1''; & ''{0}'' -X utf8 -u ''{1}'' --scheduled; exit $LASTEXITCODE' -f
                $python.Replace("'", "''"), $runner.Replace("'", "''")
            $expected = '-NoProfile -NonInteractive -WindowStyle Hidden -Command "{0}"' -f $command
            if ($action.Arguments -ceq $expected) { return "ads-$product-morning" }
        }
    }
    if ($action.Execute -ne 'powershell.exe') { return }
    $profiles = @{ US = '411773750468707'; UK = '1933207301971003' }
    foreach ($site in $profiles.Keys) {
        $scope = '-ProfileId "{0}" -CountryCode "{1}"' -f $profiles[$site], $site
        $paths = '-PythonBin "{0}" -ProjectDir "{1}"' -f $python, $root
        $sp = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}\scripts\run_daily_sp_local_sync_windows.ps1" {1} -IncludeNegativeKeywords -ConfirmText Confirm {2}' -f $root, $scope, $paths
        $sb = '-NoProfile -ExecutionPolicy Bypass -File "{0}\scripts\run_daily_sb_sync_windows.ps1" {1} {2}' -f $root, $scope, $paths
        if ($action.Arguments -ceq $sp) { return "ads-sp-$($site.ToLowerInvariant())" }
        if ($action.Arguments -ceq $sb) { return "ads-sb-$($site.ToLowerInvariant())" }
    }
}

# A task name or a folder alias alone must not unlock a repair. Never return action text.
function Get-PortalRepairKey($action, $project, $root) {
    if (-not $root -or $action.WorkingDirectory -ne $root -or -not $action.Arguments) { return }
    $exe = [IO.Path]::GetFileName($action.Execute)
    $arg = $action.Arguments
    if ($project -eq 'ads' -and $exe -in 'python.exe','pythonw.exe') {
        $us = '-m scripts.run_amazon_report_refresh run-due --state-dir "{0}\.runtime\report-refresh"' -f $root
        $uk = '-B -m scripts.run_amazon_report_refresh run-due --country UK --state-dir "{0}\.runtime\report-refresh-uk"' -f $root
        if ($arg -ceq $us) { return 'weekly-us' }
        if ($arg -ceq $uk) { return 'weekly-uk' }
    }
    if ($project -eq 'amazon_official_sp' -and $exe -eq 'powershell.exe') {
        $paths = '-PythonBin "{0}\.venv\Scripts\python.exe" -ProjectDir "{0}"' -f $root
        $promotion = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}\scripts\run_daily_sync_windows.ps1" {1}' -f $root, $paths
        $orders = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}\scripts\run_influencer_order_sync_windows.ps1" {1}' -f $root, $paths
        if ($arg -ceq $promotion) { return 'sp-api-promotions' }
        if ($arg -ceq $orders) { return 'sp-api-influencer-amazon' }
    }
    if ($project -eq 'selection' -and $exe -eq 'python.exe' -and $arg -ceq '-m selection.cli weekly-run') {
        return 'selection-weekly'
    }
    if ($project -eq 'tiktok' -and $exe -eq 'cmd.exe' -and
        $arg -ceq '/c set PYTHONIOENCODING=utf-8&& python -u -m market.collect >> "%USERPROFILE%\.tiktok-shop\collect.log" 2>&1') {
        return 'tiktok-market'
    }
}

if ($BindingsOnly) { return }

$records = @(foreach ($task in Get-ScheduledTask -ErrorAction Stop) {
    # Inspect action paths locally; never serialize command arguments or credentials.
    $actions = @($task.Actions | Where-Object { $null -ne $_ })
    $context = (@($actions | ForEach-Object { "$($_.Execute) $($_.Arguments) $($_.WorkingDirectory)" }) -join ' ').Replace('/', '\')
    $projects = @($roots.PSObject.Properties | Where-Object {
        $root = ([string]$_.Value).Replace('/', '\').TrimEnd('\')
        $context -match ('(?i)(?<![a-z0-9_.-])' + [regex]::Escape($root) + '(?=[\s\\"'']|$)')
    } | ForEach-Object Name)
    if ($projects.Count -eq 0 -and $aliases.ContainsKey($task.TaskName) -and $null -ne $roots.PSObject.Properties[$aliases[$task.TaskName]]) {
        $projects = @($aliases[$task.TaskName])
    }
    if ($projects.Count -eq 0) { continue }

    $info = $null
    try { $info = Get-ScheduledTaskInfo -InputObject $task -ErrorAction Stop } catch { }
    $country = [regex]::Match($context, '(?i)(?:--country-code|-CountryCode)(?:=|\s+)["'']?(US|UK)\b')
    $product = [regex]::Match($context, '(?i)--product(?:=|\s+)["'']?(SP|SB)\b')
    $scripts = @([regex]::Matches($context, '(?i)[a-z][a-z0-9_-]*\.(?:py|ps1|bat|cmd)') | ForEach-Object { $_.Value.ToLowerInvariant() } | Sort-Object -Unique)
    $triggers = @($task.Triggers | Where-Object { $null -ne $_ } | ForEach-Object {
        [ordered]@{
            type = $_.CimClass.CimClassName
            enabled = ($_.Enabled -ne $false)
            start = $_.StartBoundary
            interval = $_.Repetition.Interval
            duration = $_.Repetition.Duration
            days_interval = $_.DaysInterval
            days_of_week = $_.DaysOfWeek
            weeks_interval = $_.WeeksInterval
        }
    })
    [ordered]@{
        name = $task.TaskName
        path = $task.TaskPath
        project_ids = $projects
        enabled = ($task.Settings.Enabled -ne $false -and $task.State.ToString() -ne 'Disabled')
        state = $task.State.ToString()
        info_available = ($null -ne $info)
        last_run = Format-TaskDate $info.LastRunTime
        next_run = Format-TaskDate $info.NextRunTime
        last_result = if ($null -ne $info) { [long]$info.LastTaskResult } else { $null }
        country = if ($country.Success) { $country.Groups[1].Value.ToUpperInvariant() } else { $null }
        product = if ($product.Success) { $product.Groups[1].Value.ToUpperInvariant() } else { $null }
        scripts = $scripts
        ads_key = if ($actions.Count -eq 1 -and $triggers.Count -eq 1 -and $projects -contains 'amazon_official_ads') {
            Get-AdsTaskKey $actions[0] $roots.amazon_official_ads
        }
        repair_key = if ($actions.Count -eq 1 -and $projects.Count -eq 1) {
            Get-PortalRepairKey $actions[0] $projects[0] $roots.PSObject.Properties[$projects[0]].Value
        }
        triggers = $triggers
        restart_count = $task.Settings.RestartCount
        restart_interval = $task.Settings.RestartInterval
    }
})
[ordered]@{
    time_zone = [TimeZoneInfo]::Local.Id
    utc_offset_minutes = [int][TimeZoneInfo]::Local.GetUtcOffset([DateTime]::Now).TotalMinutes
    tasks = $records
} | ConvertTo-Json -Depth 6 -Compress
