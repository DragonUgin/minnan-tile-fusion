param([int]$Port = 4990)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
Write-Host "== 闽南花砖识别系统 启动器 ==" -ForegroundColor Cyan

# 1) 选运行时：包内 runtime > 项目 .venv > 系统 python
$py = $null
if (Test-Path "$root\runtime\python.exe") { $py = "$root\runtime\python.exe"; Write-Host "使用内置运行时 runtime\python.exe" }
elseif (Test-Path "$root\.venv\Scripts\python.exe") { $py = "$root\.venv\Scripts\python.exe"; Write-Host "使用项目虚拟环境 .venv" }
else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { Write-Host "未找到 Python：请安装 Python 3.11+，或让提供方补 runtime\\ 目录" -ForegroundColor Red; exit 1 }
    Write-Host "使用系统 Python：$($cmd.Source)"
    if (-not (Test-Path "$root\.venv")) {
        & python -m venv .venv
    }
    $py = "$root\.venv\Scripts\python.exe"
}

# 2) 装依赖（有离线 wheels 就离线装）
$wheels = "$root\wheels"
$marker = "$root\.venv\.deps-ok"
if (-not (Test-Path $marker)) {
    if (Test-Path $wheels) {
        Write-Host "从离线 wheels 安装依赖…"
        & $py -m pip install --no-index --find-links $wheels -r backend\requirements.txt
    } else {
        Write-Host "从 PyPI（清华镜像）安装依赖…"
        & $py -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r backend\requirements.txt
    }
    if ($LASTEXITCODE -ne 0) { Write-Host "依赖安装失败" -ForegroundColor Red; exit 1 }
    New-Item -ItemType File -Path $marker -Force | Out-Null
}

# 3) 环境变量（交付库 + 数据集 + 通道B）
$env:PYTHONPATH = "backend"
$env:APP_ENV = "production"
$env:APP_DATABASE_URL = "sqlite:///./var/db/standard.db"
$env:APP_STORAGE_ROOT = "./var-standard"
$env:APP_FRONTEND_DIST = "./frontend/dist"
$env:APP_CHANNEL_B_ENABLED = "true"
if (-not $env:APP_PORT) { $env:APP_PORT = "$Port" }

# 4) 迁移（幂等）
& $py -m alembic -c backend\alembic.ini upgrade head 2>$null

# 5) 起服务 + 开浏览器
$url = "http://127.0.0.1:$Port/"
Write-Host "启动：$url" -ForegroundColor Green
Start-Process $url
& $py -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port $Port --workers 1
