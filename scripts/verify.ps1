# 后端测试与覆盖率验证（PowerShell，可从任意目录重复运行）
# 用法：pwsh -File scripts/verify.ps1 [-WithCoverage]
param(
    [switch]$WithCoverage
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Backend = Join-Path $ProjectRoot "backend"

if (-not (Test-Path $Python)) {
    Write-Error "未找到项目虚拟环境：$Python"
    exit 2
}

Push-Location $Backend
try {
    Write-Host "== ruff =="
    & $Python -m ruff check app
    $lintExit = $LASTEXITCODE

    if ($lintExit -ne 0) {
        Write-Host "ruff 退出码：$lintExit"
        exit $lintExit
    }

    Write-Host "== pytest =="
    & $Python -m pytest ..\tests -q --tb=short
    $testExit = $LASTEXITCODE

    if ($testExit -ne 0) {
        Write-Host "pytest 退出码：$testExit"
        exit $testExit
    }

    if ($WithCoverage) {
        Write-Host "== coverage =="
        & $Python -m coverage run --source=app -m pytest ..\tests -q --tb=short
        $covRunExit = $LASTEXITCODE
        & $Python -m coverage report -m
        $covReportExit = $LASTEXITCODE
        if ($covRunExit -ne 0) { exit $covRunExit }
        if ($covReportExit -ne 0) { exit $covReportExit }
    }

    Write-Host "verify.ps1 完成，pytest 退出码：$testExit"
    exit 0
}
finally {
    Pop-Location
}