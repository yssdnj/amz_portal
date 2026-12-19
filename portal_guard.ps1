param(
    [string]$PythonExe = "$env:LOCALAPPDATA\Python\bin\python.exe",
    [ValidateRange(1, 65535)][int]$Port = 5000
)

$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.portal-runtime'
$maintenance = Join-Path $runtime 'portal.maintenance'
$logPath = Join-Path $runtime 'portal.guard.log'
New-Item -ItemType Directory -Force -Path $runtime | Out-Null

function Write-GuardLog([string]$Message) {
    Add-Content -LiteralPath $logPath -Encoding UTF8 -ErrorAction Continue `
        -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] guard=$PID $Message"
}

function Test-Listener {
    $network = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties()
    return $network.GetActiveTcpListeners().Port -contains $Port
}

# One guard per checkout, including when the login shortcut is invoked twice.
# The OS releases the exclusive handle if the guard is terminated.
try {
    $guard = [IO.File]::Open((Join-Path $runtime 'portal.guard.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch [IO.IOException] {
    if (($_.Exception.HResult -band 0xffff) -eq 32) { exit 0 }
    throw
}

try {
    $env:PORTAL_RELOAD = '0'
    $delays = @(3, 10, 30, 60, 300)
    $failures = 0
    Write-GuardLog "Watching port $Port."
    while (-not (Test-Path -LiteralPath $maintenance)) {
        # Never stop another listener or launch a second portal over it.
        if (Test-Listener) {
            Start-Sleep -Seconds 5
            continue
        }

        $timer = [Diagnostics.Stopwatch]::StartNew()
        $process = $null
        try {
            if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.env'))) {
                throw 'Portal .env is missing.'
            }
            foreach ($stream in 'out', 'err') {
                $file = Join-Path $runtime "portal.guard.$stream.log"
                if (Test-Path -LiteralPath $file) {
                    Move-Item -LiteralPath $file -Destination "$file.previous" -Force
                }
            }
            $process = Start-Process -FilePath $PythonExe -WindowStyle Hidden -PassThru `
                -WorkingDirectory $PSScriptRoot `
                -ArgumentList '-u','-X','faulthandler','portal.py','--port',"$Port" `
                -RedirectStandardOutput (Join-Path $runtime 'portal.guard.out.log') `
                -RedirectStandardError (Join-Path $runtime 'portal.guard.err.log')
            $null = $process.Handle
            Write-GuardLog "Started portal pid=$($process.Id) port=$Port."
            $process.WaitForExit()
            Write-GuardLog "Portal pid=$($process.Id) exited code=$($process.ExitCode) after $([int]$timer.Elapsed.TotalSeconds)s."
        } catch {
            Write-GuardLog "Launch or wait failed: $($_.Exception.GetType().Name)."
        } finally {
            if ($null -ne $process) { $process.Dispose() }
        }

        if (Test-Path -LiteralPath $maintenance) { break }
        if ($timer.Elapsed.TotalMinutes -ge 5) { $failures = 0 }
        $delay = $delays[[Math]::Min($failures, $delays.Length - 1)]
        $failures++
        Write-GuardLog "Restart in $delay seconds."
        Start-Sleep -Seconds $delay
    }
    Write-GuardLog 'Maintenance flag present. Guard stopped.'
} finally {
    $guard.Dispose()
}
