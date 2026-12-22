#!/usr/bin/env bash
# Start a private Xvfb display, then run the Shorts Studio API + UI on top of it.
# Blender needs DISPLAY for EEVEE rendering on a headless server.
set -Eeuo pipefail

APP_DIR="${APP_DIR:-/opt/town-studio}"
BIND_HOST="${BIND_HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
BACKEND_DIR="$APP_DIR/Roblox/Backend"
UVICORN="$BACKEND_DIR/.venv/bin/uvicorn"
export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"
export PYTHONUNBUFFERED="${PYTHONUNBUFFERED:-1}"

if [ ! -x "$UVICORN" ]; then
  echo "uvicorn was not found at $UVICORN" >&2
  exit 1
fi
if ! command -v Xvfb >/dev/null 2>&1; then
  echo "Xvfb was not found. Install xorg-x11-server-Xvfb on the server." >&2
  exit 1
fi

DISPLAY_NUM="${DISPLAY_NUM:-99}"
while [ -e "/tmp/.X${DISPLAY_NUM}-lock" ] || [ -e "/tmp/.X11-unix/X${DISPLAY_NUM}" ]; do
  DISPLAY_NUM=$((DISPLAY_NUM + 1))
  if [ "$DISPLAY_NUM" -gt 140 ]; then
    echo "Could not find a free X display number between 99 and 140." >&2
    exit 1
  fi
done

export DISPLAY=":${DISPLAY_NUM}"
mkdir -p /tmp/.X11-unix 2>/dev/null || true
chmod 1777 /tmp/.X11-unix 2>/dev/null || true
Xvfb "$DISPLAY" -screen 0 1280x1024x24 -nolisten tcp -ac +extension GLX +render -noreset &
xvfb_pid=$!
uvicorn_pid=""

cleanup() {
  local code=$?
  trap - EXIT
  if [ -n "$uvicorn_pid" ] && kill -0 "$uvicorn_pid" 2>/dev/null; then
    kill -TERM "$uvicorn_pid" 2>/dev/null || true
    wait "$uvicorn_pid" 2>/dev/null || true
  fi
  if kill -0 "$xvfb_pid" 2>/dev/null; then
    kill -TERM "$xvfb_pid" 2>/dev/null || true
    wait "$xvfb_pid" 2>/dev/null || true
  fi
  exit "$code"
}
trap cleanup EXIT
trap 'exit 0' INT TERM

ready=0
for _ in $(seq 1 100); do
  if [ -S "/tmp/.X11-unix/X${DISPLAY_NUM}" ]; then
    ready=1
    break
  fi
  if ! kill -0 "$xvfb_pid" 2>/dev/null; then
    echo "Xvfb exited before the display was ready." >&2
    wait "$xvfb_pid" || true
    exit 1
  fi
  sleep 0.1
done
if [ "$ready" -ne 1 ]; then
  echo "Xvfb did not create display ${DISPLAY} in time." >&2
  exit 1
fi

cd "$BACKEND_DIR"
"$UVICORN" api.main:app --host "$BIND_HOST" --port "$PORT" &
uvicorn_pid=$!

set +e
wait "$uvicorn_pid"
status=$?
set -e
exit "$status"
