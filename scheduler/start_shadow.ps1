# Start the independent comparison process only on an explicitly enabled installation.
$ErrorActionPreference = 'Stop'
$portal = Split-Path -Parent $PSScriptRoot
$flag = Join-Path $portal '.portal-runtime\scheduler.shadow.enabled'
if (-not (Test-Path -LiteralPath $flag -PathType Leaf)) { return }
$python = Join-Path $env:LOCALAPPDATA 'Python\bin\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Portal Python is unavailable' }
# The process owns an OS file lock. Concurrent starts exit before opening the ledger.
Start-Process -FilePath $python -ArgumentList '-B','-X','utf8','-m','scheduler.worker','--shadow' -WorkingDirectory $portal -WindowStyle Hidden
