#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

usage() {
  cat >&2 <<'EOF'
用法：bash scripts/run-local.sh [--skip-bootstrap]
  默认先运行 scripts/bootstrap_demo.py（其中包含 Alembic 迁移）。
  --skip-bootstrap 跳过初始化，仅由本脚本执行 Alembic 迁移后启动服务。
EOF
}

SKIP_BOOTSTRAP=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-bootstrap)
      SKIP_BOOTSTRAP=1
      shift
      ;;
    *)
      usage
      exit 2
      ;;
  esac
done

if [[ -x ".venv/Scripts/python.exe" ]]; then
  PYTHON=".venv/Scripts/python.exe"
elif [[ -x ".venv/bin/python" ]]; then
  PYTHON=".venv/bin/python"
else
  cat >&2 <<'EOF'
错误：未找到项目内虚拟环境 .venv，脚本已停止，不会安装全局依赖。
请在项目根目录创建虚拟环境并安装依赖：
  python -m venv .venv

激活虚拟环境（按当前终端选择其一）：
  Windows PowerShell:  . .venv\Scripts\Activate.ps1
  Windows Git Bash:    source .venv/Scripts/activate
  Linux/macOS:         source .venv/bin/activate

激活后在项目根目录执行：
  python -m pip install --requirement backend/requirements.txt

完成后重新运行：bash scripts/run-local.sh
EOF
  exit 1
fi

if [[ ! -f "frontend/dist/index.html" ]]; then
  cat >&2 <<'EOF'
错误：缺少 frontend/dist/index.html，前端尚未构建。
请先在项目根目录执行以下命令，再重新启动：
  cd frontend
  npm ci && npm run build
EOF
  exit 1
fi

case "${OSTYPE:-}" in
  msys*|cygwin*|win32*)
    export PYTHONPATH="backend${PYTHONPATH:+;${PYTHONPATH}}"
    ;;
  *)
    export PYTHONPATH="backend${PYTHONPATH:+:${PYTHONPATH}}"
    ;;
esac

if [[ "${SKIP_BOOTSTRAP}" == "1" ]]; then
  "${PYTHON}" -m alembic -c backend/alembic.ini upgrade head
else
  "${PYTHON}" scripts/bootstrap_demo.py
fi

exec "${PYTHON}" -m uvicorn app.main:app --app-dir backend \
  --host 127.0.0.1 --port 8000 --workers 1