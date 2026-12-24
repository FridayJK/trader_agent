#!/usr/bin/env bash
# MERIDIAN · local launcher
# Usage:
#   ./run.sh                 -> start web server (http://127.0.0.1:8777)
#   ./run.sh sync            -> fetch latest raw data into SQLite
#   ./run.sh build           -> re-run backtest, weights, predictions, skill cards
#   ./run.sh rebuild         -> sync + build
#   ./run.sh test            -> full pytest (unit/API + Playwright UI regression)
#   ./run.sh test-unit       -> fast unit/API tests only
#   PORT=8780 ./run.sh       -> custom port
set -euo pipefail
cd "$(dirname "$0")"

if [ -n "${PYTHON:-}" ]; then
  PY="$PYTHON"
elif [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
elif [ -x "../.venv-equity/bin/python" ]; then
  PY="../.venv-equity/bin/python"
else
  PY="python3"
fi

case "${1:-run}" in
  sync)   exec "$PY" scripts/sync_data.py ;;
  build)  exec "$PY" scripts/build_model.py ;;
  rebuild)
    "$PY" scripts/sync_data.py
    exec "$PY" scripts/build_model.py
    ;;
  test)   exec "$PY" -m pytest -q ;;
  test-unit) exec "$PY" -m pytest -q -m 'not browser' ;;
  run)
    if [ ! -f data/equity.db ]; then
      echo "未找到 data/equity.db。请先运行 ./run.sh rebuild（或把现有数据库放回 data/）。" >&2
      exit 1
    fi
    exec "$PY" -m uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8777}"
    ;;
  *) echo "用法: $0 [run|sync|build|rebuild|test|test-unit]" >&2; exit 2 ;;
esac
