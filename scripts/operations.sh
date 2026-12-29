#!/usr/bin/env bash
set -euo pipefail
PORT="${PDD_OPS_PORT:-18765}"
case "${1:-status}" in
 start) launchctl kickstart -k "gui/$(id -u)/com.pdd.operations.server" ;;
 stop) launchctl kill SIGTERM "gui/$(id -u)/com.pdd.operations.server" ;;
 restart) launchctl kickstart -k "gui/$(id -u)/com.pdd.operations.server" ;;
 status) curl -fsS "http://127.0.0.1:$PORT/api/health" && echo ;;
 open-web) open "http://127.0.0.1:$PORT" ;;
 *) echo "usage: $0 {start|stop|restart|status|open-web}"; exit 2 ;;
esac
