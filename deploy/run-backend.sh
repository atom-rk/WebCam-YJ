#!/usr/bin/env bash
set -eo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$APP_ROOT/backend"
exec "$APP_ROOT/backend/.venv/bin/uvicorn" camera_stream.main:app --host "$STREAM_HOST" --port "$STREAM_PORT" --app-dir src
