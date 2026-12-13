#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${EDA_WEB_PORT:-8787}"
HOST="${EDA_WEB_HOST:-0.0.0.0}"
LOG="$ROOT/web/server.log"
PID_FILE="$ROOT/web/server.pid"
HEALTH_URL="http://127.0.0.1:$PORT/api/health"

if curl -fsS "$HEALTH_URL" >/dev/null 2>&1; then
  echo "Web service is already running on port $PORT."
else
  cd "$ROOT"
  setsid nohup python3 web/server.py \
    --host "$HOST" \
    --port "$PORT" \
    >> "$LOG" 2>&1 < /dev/null &
  echo $! > "$PID_FILE"
  sleep 1

  if ! curl -fsS "$HEALTH_URL" >/dev/null 2>&1; then
    echo "Web service failed to start. Log:" >&2
    tail -n 80 "$LOG" >&2 || true
    exit 1
  fi
  echo "Web service started (PID $(cat "$PID_FILE"))."
fi

WSL_IP="$(hostname -I | awk '{print $1}')"
echo "Browser URL: http://localhost:$PORT"
if [ -n "$WSL_IP" ]; then
  echo "WSL URL:     http://$WSL_IP:$PORT"
fi
echo "Log file:    $LOG"
