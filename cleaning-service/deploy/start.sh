#!/usr/bin/env sh
# 启动清洗层 HTTP 服务（Linux/macOS）
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${HZ_PYTHON:-python3}"
: "${HZ_HOST:=127.0.0.1}"
: "${HZ_PORT:=8765}"
: "${HZ_DATA:=$ROOT/data}"
export HZ_HOST HZ_PORT HZ_DATA
echo "hz-clean starting on http://$HZ_HOST:$HZ_PORT  data=$HZ_DATA"
exec "$PY" "$ROOT/service/server.py"
