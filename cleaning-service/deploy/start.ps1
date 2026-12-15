# Start the hz-clean HTTP service (Windows)
param(
    [string]$Python = "",
    [string]$Bind = "127.0.0.1",
    [int]$Port = 8765,
    [string]$ApiKey = "",
    [string]$Data = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

if (-not $Python) {
    $bundled = Join-Path $env:USERPROFILE ".dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    if (Test-Path $bundled) { $Python = $bundled } else { $Python = "python" }
}
if (-not (Test-Path $Python)) { throw "Python not found: $Python" }
if (-not $Data) { $Data = Join-Path $root "data" }

$env:HZ_HOST = $Bind
$env:HZ_PORT = "$Port"
$env:HZ_DATA = $Data
if ($ApiKey) { $env:HZ_API_KEY = $ApiKey }

Write-Host "hz-clean starting on http://${Bind}:${Port}  data=$Data"
& $Python (Join-Path $root "service\server.py")
