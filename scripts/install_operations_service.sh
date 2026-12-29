#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.pdd.operations.server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PORT="${PDD_OPS_PORT:-18765}"
mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/temp/logs"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array>
<string>$ROOT/.venv/bin/python</string><string>-m</string><string>uvicorn</string><string>server.app:app</string>
<string>--host</string><string>127.0.0.1</string><string>--port</string><string>$PORT</string>
</array>
<key>WorkingDirectory</key><string>$ROOT</string>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>ProcessType</key><string>Background</string>
<key>StandardOutPath</key><string>$ROOT/temp/logs/api-server.log</string>
<key>StandardErrorPath</key><string>$ROOT/temp/logs/api-server-error.log</string>
</dict></plist>
PLIST
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl kickstart -k "gui/$(id -u)/$LABEL"
for _ in {1..30}; do curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep .2; done
curl -fsS "http://127.0.0.1:$PORT/api/health"
echo
printf 'Web: http://127.0.0.1:%s\n' "$PORT"
