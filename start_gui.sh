#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
# shellcheck disable=SC1091
source .venv/bin/activate
# -d 防显示器睡眠，-i 防系统空闲睡眠；进程退出后自动解除
exec /usr/bin/caffeinate -di .venv/bin/python app.py
