#!/bin/bash
# Rebuild Disk Doctor and replace the copy in /Applications. The one command after any change in src/ or src-tauri/.
# (The guard in guard/ needs none of this: it runs straight from this folder.)
#
#   bash install-app.sh                      build now, then replace the installed app and open it
#   bash install-app.sh --when-queue-empty   first wait until the render queue has nothing running or waiting
#   bash install-app.sh --build-only         build and test, leave /Applications alone
#
# Asks the machine guard before the heavy part, runs the Rust tests, builds the release .app with 4 compile jobs,
# quits the running Disk Doctor, moves the old copy to the Trash (never deleted) and opens the new one.
set -euo pipefail
cd "$(dirname "$0")"
PY=/usr/local/bin/python3
STATE="${DISK_GUARD_STATE:-$HOME/.local/state/disk-guard}/status.json"
MODE="${1:-}"
WAIT_S=120                                      # the guard rewrites its state file every 2 minutes
say() { printf '%s  %s\n' "$(date '+%H:%M:%S')" "$*"; }

queue_busy() {   # reads the guard's state file; touches nothing
  "$PY" -c 'import json,sys; q=json.load(open(sys.argv[1]))["queue"]; sys.exit(0 if (q["running"] or q["waiting"]) else 1)' "$STATE"
}

if [ "$MODE" = "--when-queue-empty" ]; then
  calm=0
  while [ $calm -lt 2 ]; do                     # two calm readings in a row
    if queue_busy; then calm=0; say "render queue is busy, waiting"; else calm=$((calm + 1)); fi
    [ $calm -lt 2 ] && sleep "$WAIT_S"
  done
  say "render queue is empty"
fi

"$PY" -B guard/guard.py can-start heavy || { say "The machine guard refuses heavy jobs right now. Nothing was built."; exit 75; }
[ -d node_modules ] || pnpm install --frozen-lockfile

say "Rust tests"
(cd src-tauri && cargo test -j 4 --lib)
say "release build (several minutes)"
pnpm tauri build --bundles app -- -j 4
NEW="src-tauri/target/release/bundle/macos/Disk Doctor.app"
[ -x "$NEW/Contents/MacOS/disk-doctor" ] || { say "No app bundle at $NEW. Nothing was installed."; exit 1; }
say "built $NEW"
[ "$MODE" = "--build-only" ] && exit 0

OLD="/Applications/Disk Doctor.app"
if pgrep -x disk-doctor >/dev/null; then
  say "quitting the running Disk Doctor"
  osascript -e 'tell application id "com.midcurved.diskdoctor" to quit' >/dev/null 2>&1 || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do pgrep -x disk-doctor >/dev/null || break; sleep 0.5; done
  if pgrep -x disk-doctor >/dev/null; then pkill -x disk-doctor; sleep 1; fi
fi
if [ -d "$OLD" ]; then
  KEEP="$HOME/.Trash/Disk Doctor (replaced $(date '+%Y-%m-%d %H.%M.%S')).app"
  mv "$OLD" "$KEEP"
  say "old app moved to the Trash: $KEEP"
fi
ditto "$NEW" "$OLD"
open "$OLD"
say "installed and opened $OLD"
