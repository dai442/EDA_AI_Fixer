#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load local runtime secrets (both files are ignored by Git).
for env_file in "$ROOT/.env" "$ROOT/.env.local"; do
  if [ -f "$env_file" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$env_file"
    set +a
  fi
done
PORT="${EDA_WEB_PORT:-8787}"
HOST="${EDA_WEB_HOST:-127.0.0.1}"
TOKEN="${EDA_WEB_TOKEN:-}"
LOG="$ROOT/web/server.log"
PID_FILE="$ROOT/web/server.pid"

case "$HOST" in
  127.*|localhost|::1)
    IS_LOOPBACK=1
    HEALTH_HOST="127.0.0.1"
    ;;
  0.0.0.0|::)
    IS_LOOPBACK=0
    HEALTH_HOST="127.0.0.1"
    ;;
  *)
    IS_LOOPBACK=0
    HEALTH_HOST="$HOST"
    ;;
esac

if [ "$IS_LOOPBACK" -eq 0 ] && [ -z "$TOKEN" ]; then
  echo "Non-loopback EDA_WEB_HOST requires EDA_WEB_TOKEN." >&2
  exit 1
fi

HEALTH_URL="http://$HEALTH_HOST:$PORT/api/health"
SERVER_ARGS=(--host "$HOST" --port "$PORT")
if [ -n "$TOKEN" ]; then
  SERVER_ARGS+=(--token "$TOKEN")
fi

if curl -fsS "$HEALTH_URL" >/dev/null 2>&1; then
  echo "Web service is already running on port $PORT."
else
  cd "$ROOT"
  setsid nohup python3 web/server.py "${SERVER_ARGS[@]}" \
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
if [ "$IS_LOOPBACK" -eq 1 ]; then
  echo "Browser URL: http://localhost:$PORT"
  if [ -n "$TOKEN" ]; then
    echo "Open http://localhost:$PORT/?token=<EDA_WEB_TOKEN> once to establish the session cookie."
  fi
elif [ -n "$WSL_IP" ]; then
  echo "Browser URL: http://$WSL_IP:$PORT/?token=<EDA_WEB_TOKEN>"
  echo "Use the EDA_WEB_TOKEN value in the URL once to establish the session cookie."
else
  echo "Browser URL: http://$HOST:$PORT/?token=<EDA_WEB_TOKEN>"
  echo "Use the EDA_WEB_TOKEN value in the URL once to establish the session cookie."
fi
echo "Log file:    $LOG"
