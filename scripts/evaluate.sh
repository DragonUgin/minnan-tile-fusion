#!/usr/bin/env bash
# SYNTHETIC_ONLY：合成评估，不代表真实闽南花砖识别效果。
# 仅运行合成评估；Git Bash / Linux 可用；失败退出码非零。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# 优先使用项目 .venv（Windows Git Bash: .venv/Scripts；Linux: .venv/bin），否则系统 python
if [[ -x "${PROJECT_ROOT}/.venv/Scripts/python.exe" ]]; then
  PYTHON="${PROJECT_ROOT}/.venv/Scripts/python.exe"
elif [[ -x "${PROJECT_ROOT}/.venv/bin/python" ]]; then
  PYTHON="${PROJECT_ROOT}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PYTHON="$(command -v python)"
else
  echo "未找到可用 Python（需要项目 .venv 或系统 python3/python）" >&2
  exit 1
fi

echo "========================================================================"
echo "SYNTHETIC_ONLY：合成评估，不代表真实闽南花砖识别效果"
echo "========================================================================"
exec "${PYTHON}" "${PROJECT_ROOT}/scripts/evaluate.py" "$@"