#!/usr/bin/env bash
set -eo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN=""
if [ -x "$ROOT_DIR/backend/.venv/bin/python" ]; then
  PYTHON_BIN="$ROOT_DIR/backend/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi
NODE_BIN="$NODE_BIN"
if [ -z "$NODE_BIN" ]; then
  NODE_BIN="$(command -v node)"
fi

echo "[1/5] backend compileall"
(cd "$ROOT_DIR/backend" && "$PYTHON_BIN" -m compileall -q src)
echo "[2/5] backend pytest"
(cd "$ROOT_DIR/backend" && "$PYTHON_BIN" -m pytest -q)
echo "[3/5] node syntax checks"
"$NODE_BIN" --check "$ROOT_DIR/web/server.js"
"$NODE_BIN" --check "$ROOT_DIR/web/public/app.js"
echo "[4/5] node tests"
(cd "$ROOT_DIR/web" && "$NODE_BIN" --test tests/*.test.js)
echo "[5/5] shell syntax checks"
bash -n "$ROOT_DIR/deploy/install.sh" "$ROOT_DIR/deploy/uninstall.sh" "$ROOT_DIR/scripts/test_all.sh"
if [ -x "$ROOT_DIR/backend/.venv/bin/python" ]; then
  "$PYTHON_BIN" -m py_compile "$ROOT_DIR/scripts/e2e_check.py" "$ROOT_DIR/scripts/smoke_test.py"
fi
echo "ALL LOCAL TESTS PASSED"
