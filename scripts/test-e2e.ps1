# 前端 E2E（系统 Edge + playwright-core，headless）
# 用法：pwsh -File scripts/test-e2e.ps1 [-Port 8011] [-KeepTemp]
param(
    [int]$Port = 8011,
    [switch]$KeepTemp
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Backend = Join-Path $ProjectRoot "backend"
$SmokeScript = Join-Path $ProjectRoot "frontend\e2e\review-smoke.mjs"
$AdvancedScript = Join-Path $ProjectRoot "frontend\e2e\advanced-review.mjs"
$ExportChecker = Join-Path $PSScriptRoot "verify_exports.py"

foreach ($required in @($Python, $SmokeScript, $AdvancedScript, $ExportChecker)) {
    if (-not (Test-Path $required)) { Write-Error "缺少必需文件：$required"; exit 2 }
}

$TempRoot = Join-Path $env:TEMP ("minnan-e2e-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $TempRoot | Out-Null
$DbPath = (Join-Path $TempRoot "db\e2e.db") -replace "\\", "/"

$env:APP_ENV = "testing"
$env:APP_DATABASE_URL = "sqlite:///$DbPath"
$env:APP_STORAGE_ROOT = Join-Path $TempRoot "var"
$env:APP_FRONTEND_DIST = Join-Path $ProjectRoot "frontend\dist"
$env:APP_PBKDF2_ITERATIONS = "10000"
$env:APP_MODEL_BUILD_ENABLED = "true"
$env:APP_RECOGNITION_QUEUE_SIZE = "32"
$env:APP_COOKIE_SECURE = "false"

Write-Host "E2E 临时根目录：$TempRoot"
Push-Location $ProjectRoot
$failed = $false
try {
    Write-Host "== 准备临时数据库、账号与合成模型 =="
    & $Python (Join-Path $PSScriptRoot "e2e_bootstrap.py") --root $TempRoot
    if ($LASTEXITCODE -ne 0) { Write-Error "E2E 环境准备失败"; exit 1 }

    $baseUrl = "http://127.0.0.1:$Port"
    Write-Host "== 启动后端 $baseUrl =="
    $server = Start-Process -PassThru -FilePath $Python `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$Port" `
        -WorkingDirectory $Backend `
        -RedirectStandardOutput (Join-Path $TempRoot "server.out.log") `
        -RedirectStandardError (Join-Path $TempRoot "server.err.log")

    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        Start-Sleep -Milliseconds 500
        if ($server.HasExited) { break }
        try {
            $response = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "$baseUrl/api/v1/docs"
            if ($response.StatusCode -eq 200) { $ready = $true; break }
        }
        catch {
            # 服务尚未就绪，继续等待
        }
    }
    if (-not $ready) {
        Get-Content (Join-Path $TempRoot "server.err.log") -ErrorAction SilentlyContinue | Select-Object -Last 40
        Write-Error "后端未在限定时间内就绪"
        exit 1
    }

    Write-Host "== 基础 E2E：登录/上传/任务详情/分派/队列/工作台 =="
    & node $SmokeScript $TempRoot $baseUrl
    if ($LASTEXITCODE -ne 0) { Write-Host "基础 E2E 失败"; $failed = $true }

    if (-not $failed) {
        Write-Host "== 高级 E2E：编辑预览/版本/重识别/确认/回流/导出/权限 =="
        & node $AdvancedScript $TempRoot $baseUrl
        if ($LASTEXITCODE -ne 0) { Write-Host "高级 E2E 失败"; $failed = $true }
    }

    if (-not $failed) {
        Write-Host "== 导出内容校验（JSON/CSV/ZIP 与公式注入） =="
        & $Python $ExportChecker --dir (Join-Path $TempRoot "exports")
        if ($LASTEXITCODE -ne 0) { Write-Host "导出内容校验失败"; $failed = $true }
    }

    if ($failed) {
        Write-Host "E2E 未全部通过，日志保留于：$TempRoot"
        exit 1
    }
    Write-Host "E2E 全部通过（基础 6 项 + 高级 8 项 + 导出内容校验）"
    exit 0
}
finally {
    if ($server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
    Pop-Location
    if (-not $KeepTemp -and -not $failed) {
        Remove-Item -Recurse -Force -Path $TempRoot -ErrorAction SilentlyContinue
    }
}