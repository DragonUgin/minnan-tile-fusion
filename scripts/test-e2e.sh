#!/usr/bin/env bash
# 前端 E2E（Linux/macOS 入口；Windows 等价入口为 scripts/test-e2e.ps1）
# 已在 Windows git-bash（GNU bash 5.3）实际执行，退出码 0。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${PORT:-8011}"
BASE_URL="http://127.0.0.1:${PORT}"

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

if ! command -v node >/dev/null 2>&1; then
  echo "未找到 node" >&2
  exit 2
fi

TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/minnan-e2e-XXXXXX")"
mkdir -p "${TEMP_ROOT}/db"

# Git Bash/MSYS 下环境变量不会被自动转换成 Windows 路径，
# 这里显式转换，确保 uvicorn 与 e2e_bootstrap 连接同一个数据库。
if command -v cygpath >/dev/null 2>&1; then
  TEMP_ROOT_NATIVE="$(cygpath -m "${TEMP_ROOT}")"
  PROJECT_ROOT_NATIVE="$(cygpath -m "${PROJECT_ROOT}")"
else
  TEMP_ROOT_NATIVE="${TEMP_ROOT}"
  PROJECT_ROOT_NATIVE="${PROJECT_ROOT}"
fi

export APP_ENV=testing
export APP_DATABASE_URL="sqlite:///${TEMP_ROOT_NATIVE}/db/e2e.db"
export APP_STORAGE_ROOT="${TEMP_ROOT_NATIVE}/var"
export APP_FRONTEND_DIST="${PROJECT_ROOT_NATIVE}/frontend/dist"
export APP_PBKDF2_ITERATIONS=10000
export APP_MODEL_BUILD_ENABLED=true
export APP_RECOGNITION_QUEUE_SIZE=32
export APP_COOKIE_SECURE=false

SERVER_PID=""
cleanup() {
  if [[ -n "${SERVER_PID}" ]] && kill -0 "${SERVER_PID}" 2>/dev/null; then
    kill "${SERVER_PID}" 2>/dev/null || true
    wait "${SERVER_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

echo "E2E 临时根目录：${TEMP_ROOT}"
"${PYTHON}" "${PROJECT_ROOT}/scripts/e2e_bootstrap.py" --root "${TEMP_ROOT}"

echo "== 启动后端 ${BASE_URL} =="
(
  cd "${PROJECT_ROOT}/backend"
  exec "${PYTHON}" -m uvicorn app.main:app --host 127.0.0.1 --port "${PORT}"
) >"${TEMP_ROOT}/server.log" 2>&1 &
SERVER_PID=$!

ready=false
for _ in $(seq 1 60); do
  sleep 0.5
  if curl -fsS -m 2 "${BASE_URL}/api/v1/docs" >/dev/null 2>&1; then
    ready=true
    break
  fi
done
if [[ "${ready}" != "true" ]]; then
  echo "后端未就绪" >&2
  tail -n 40 "${TEMP_ROOT}/server.log" >&2 || true
  exit 1
fi

echo "== 基础 E2E =="
node "${PROJECT_ROOT}/frontend/e2e/review-smoke.mjs" "${TEMP_ROOT}" "${BASE_URL}"

echo "== 高级 E2E =="
node "${PROJECT_ROOT}/frontend/e2e/advanced-review.mjs" "${TEMP_ROOT}" "${BASE_URL}"

echo "== 导出内容校验 =="
"${PYTHON}" "${PROJECT_ROOT}/scripts/verify_exports.py" --dir "${TEMP_ROOT}/exports"

echo "E2E 全部通过"