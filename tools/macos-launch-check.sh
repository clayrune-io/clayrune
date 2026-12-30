#!/bin/bash
# Start the built Mac app once, away from the user's own Clayrune: a throwaway
# HOME and data folder, a spare port, loopback only. Passes when it serves the
# dashboard. Stops only the process it started.
# Usage: tools/macos-launch-check.sh [path/to/Clayrune.app]
APP="${1:-$(cd "$(dirname "$0")/.." && pwd)/dist/Clayrune.app}"
PORT="${LAUNCH_CHECK_PORT:-5299}"
T="$(mktemp -d /tmp/clayrune-launch-XXXXXX)"
if nc -z 127.0.0.1 "$PORT" 2>/dev/null; then echo "FAIL: port $PORT is in use"; exit 2; fi
mkdir "$T/home" "$T/data"
printf '{"port": %s}' "$PORT" > "$T/data/config.json"   # the app reads its port from here
HOME="$T/home" MC_DATA_DIR="$T/data" MC_BIND_LOOPBACK=1 \
  "$APP/Contents/MacOS/Clayrune" > "$T/out.log" 2>&1 < /dev/null &
APP_PID=$!
bad=0
for i in $(seq 1 40); do
  curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/" && break
  grep -q '^Traceback' "$T/out.log" && break
  sleep 1
done
for path in / /api/config /api/projects /static/js/rail-threads.js; do
  code="$(curl -s -m 10 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT$path")"
  echo "$code $path"; [ "$code" = 200 ] || bad=1
done
if grep -n 'Traceback\|ModuleNotFoundError' "$T/out.log"; then bad=1; fi
kill "$APP_PID" 2>/dev/null; wait "$APP_PID" 2>/dev/null
if [ $bad -eq 0 ]; then echo "PASS: up after ${i}s"; else echo "FAIL: see $T/out.log"; fi
exit $bad
