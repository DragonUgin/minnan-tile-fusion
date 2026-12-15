$ErrorActionPreference = "Stop"

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$temp = Join-Path $env:TEMP "minnan-auth-8013"
$dbDir = Join-Path $temp "var\db"
$outLog = Join-Path $temp "server.out.log"
$errLog = Join-Path $temp "server.err.log"
$exitCode = 0
$process = $null

Remove-Item -Recurse -Force $temp -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $dbDir | Out-Null
Copy-Item (Join-Path $root "var\db\demo.db") (Join-Path $dbDir "demo.db")

$dbPath = ((Join-Path $dbDir "demo.db") -replace "\\", "/")
$env:PYTHONPATH = "backend"
$env:APP_ENV = "development"
$env:APP_DATABASE_URL = "sqlite:///$dbPath"
$env:APP_STORAGE_ROOT = (Join-Path $temp "var")
$env:BASE_URL = "http://127.0.0.1:8013"
$env:AUTH_UI_REGISTER = "1"

try {
    $process = Start-Process -FilePath (Join-Path $root ".venv\Scripts\python.exe") `
        -ArgumentList @("-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "8013", "--workers", "1") `
        -WorkingDirectory $root -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog

    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8013/api/v1/monitoring/live" -TimeoutSec 2
            if ($response.StatusCode -eq 200) { $ready = $true; break }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $ready) {
        Get-Content $outLog, $errLog -ErrorAction SilentlyContinue
        throw "隔离验证服务未在 8013 端口就绪"
    }

    Push-Location (Join-Path $root "frontend")
    try {
        node e2e/auth-ui.mjs
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
} finally {
    if ($process -and -not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -Recurse -Force $temp -ErrorAction SilentlyContinue
}

exit $exitCode