param([int]$Port = 4990)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root
# 本机 VLM 配置（vlm.env.ps1 已被 .gitignore 忽略）
if (Test-Path "$root\vlm.env.ps1") { . "$root\vlm.env.ps1" }
Write-Host "== 闽南花砖识别系统 启动器 ==" -ForegroundColor Cyan

# 1) 选运行时：包内 runtime > 项目 .venv > 系统 python
$py = $null
if (Test-Path "$root\runtime\python.exe") {
    $py = "$root\runtime\python.exe"
    Write-Host "使用内置运行时 runtime\python.exe"
}
elseif (Test-Path "$root\.venv\Scripts\python.exe") {
    $py = "$root\.venv\Scripts\python.exe"
    Write-Host "使用项目虚拟环境 .venv"
}
else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) {
        Write-Host "未找到 Python：请安装 Python 3.11+，或让提供方补 runtime\ 目录" -ForegroundColor Red
        exit 1
    }
    Write-Host "使用系统 Python：$($cmd.Source)"
    if (-not (Test-Path "$root\.venv")) {
        & python -m venv .venv
    }
    $py = "$root\.venv\Scripts\python.exe"
}

# 2) 装依赖（有离线 wheels 就离线装）
$wheels = Join-Path -Path $root -ChildPath "wheels"
$marker = Join-Path -Path $root -ChildPath ".venv\.deps-ok"
if (-not (Test-Path -LiteralPath $marker)) {
    if (Test-Path -LiteralPath $wheels) {
        Write-Host "从离线 wheels 安装依赖…"
        & $py -m pip install --no-index --find-links $wheels -r backend\requirements.txt
    }
    else {
        Write-Host "从 PyPI（清华镜像）安装依赖…"
        & $py -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r backend\requirements.txt
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "依赖安装失败" -ForegroundColor Red
        exit 1
    }
    New-Item -ItemType File -Path $marker -Force | Out-Null
}

# 3) 环境变量（交付库 + 数据集 + 通道B）
$env:PYTHONPATH = "backend"
$env:APP_ENV = "production"
$env:APP_DATABASE_URL = "sqlite:///./var/db/standard.db"
$env:APP_STORAGE_ROOT = "./var-standard"
$env:APP_CHANNEL_B_ENABLED = "true"
if (-not $env:APP_PORT) { $env:APP_PORT = "$Port" }

# 3b) 花砖库：正式库使用「花砖库_20261123_2118」登记表包；首次启动花砖库为空时自动导入
$libDir = "D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\15_纹样库设计\dist"
if (-not $env:APP_LIBRARY_PACKAGE) {
    $env:APP_LIBRARY_PACKAGE = Join-Path $libDir "花砖库_20261123_2118"
}
if (-not $env:APP_IMPORT_ALLOWLIST) {
    $allow = @{ library = $libDir }
    $regDir = "D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\15_纹样库设计\_回滚_工具v1_SQLite版_20261118"
    if (Test-Path -LiteralPath $regDir) { $allow["registration"] = $regDir }
    $env:APP_IMPORT_ALLOWLIST = ($allow | ConvertTo-Json -Compress)
    Write-Host "花砖库登记表包：$($env:APP_LIBRARY_PACKAGE)"
}

# 3c) 端口已被占用：已在运行新版就直接开网页；若是旧版/别的副本占着端口，停掉它再启动新版
$inUse = $false
try { $inUse = [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) } catch { $inUse = $false }
if ($inUse) {
    $url = "http://127.0.0.1:$Port/"
    $isNewPortal = $false
    try {
        $resp = Microsoft.PowerShell.Utility\Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
        $isNewPortal = ($resp.Content -like "*portal/static/entry.js*")
    } catch { $isNewPortal = $false }
    if ($isNewPortal) {
        $fresh = "$url" + "?r=" + [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        Write-Host "新版入口端已在运行，直接打开 $fresh" -ForegroundColor Yellow
        Start-Process $fresh
        exit 0
    }
    Write-Host "端口 $Port 被一个旧版服务占用（可能是旧演示包或之前开的旧窗口），正在停掉它…" -ForegroundColor Yellow
    $killed = $false
    try {
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        foreach ($c in $conns) {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)"
            if ($proc -and $proc.Name -match '^python' -and $proc.CommandLine -match 'uvicorn' -and $proc.CommandLine -match 'app\.main:app') {
                Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
                $killed = $true
            }
        }
    } catch { $killed = $false }
    if (-not $killed) {
        Write-Host "端口 $Port 被其它程序占用，请先关闭它再重试：$url" -ForegroundColor Red
        exit 1
    }
    Start-Sleep -Milliseconds 1500
}

# 4) 迁移（幂等）
& $py -m alembic -c backend\alembic.ini upgrade head 2>$null

# 5) 起服务 + 开浏览器
$url = "http://127.0.0.1:$Port/"
# 给地址加时间戳：避免浏览器只是切回很久以前打开的同一地址旧标签页而不刷新
$fresh = "$url" + "?r=" + [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
Write-Host "启动：$url" -ForegroundColor Green
Start-Process $fresh
& $py -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port $Port --workers 1
