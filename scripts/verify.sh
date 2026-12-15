#!/usr/bin/env bash
# 后端静态检查、测试与覆盖率（Linux/macOS 入口；Windows 等价入口为 scripts/verify.ps1）
# 已在 Windows git-bash（GNU bash 5.3）实际执行，退出码 0。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -x "${PROJECT_ROOT}/.venv/bin/python" ]]; then
  PYTHON="${PROJECT_ROOT}/.venv/bin/python"
elif [[ -x "${PROJECT_ROOT}/.venv/Scripts/python.exe" ]]; then
  PYTHON="${PROJECT_ROOT}/.venv/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
else
  echo "未找到可用 Python" >&2
  exit 2
fi

cd "${PROJECT_ROOT}/backend"

echo "== ruff =="
"${PYTHON}" -m ruff check app

echo "== pytest =="
"${PYTHON}" -m pytest ../tests -q --tb=short

echo "== coverage =="
"${PYTHON}" -m coverage run --source=app -m pytest ../tests -q --tb=short
"${PYTHON}" -m coverage report -m