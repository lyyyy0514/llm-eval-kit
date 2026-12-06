#!/usr/bin/env bash
# 启动本地核验台。等价于 python -m evalkit.cli serve
set -e
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1 && ! command -v python >/dev/null 2>&1; then
  echo "[ERROR] 未找到 python，请先安装 Python 3.9+" >&2
  exit 1
fi
PY=$(command -v python3 || command -v python)

echo "============================================"
echo "  llm-eval-kit · 本地核验台"
echo "============================================"
exec "$PY" -m evalkit.cli serve --port 8765 "$@"
