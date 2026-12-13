param([Parameter(Mandatory = $true)][string]$ProjectRootsJson)

$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$roots = $ProjectRootsJson | ConvertFrom-Json
$aliases = @{
    'AmazonAdsApi-Web' = 'amazon_official_ads'
    'AmazonAdsApiDailySpSync' = 'amazon_official_ads'
    'AmazonAdsApiDailyUkSpReports' = 'amazon_official_ads'
    'AmazonAdsApiDailySbSync' = 'amazon_official_ads'
    'AmazonAdsApiDailySbSyncUK' = 'amazon_official_ads'
    'AmazonInfluencerOrderDailySync' = 'amazon_official_sp'
    'AmazonPromotionDailySync' = 'amazon_official_sp'
    'AmazonReportWeekly-US' = 'ads'
}

function Format-TaskDate($value) {
    if ($null -ne $value -and $value.Year -ge 2000) { return $value.ToString('o') }
    return $null
}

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
