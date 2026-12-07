#!/bin/bash
# install-mini: put the Mini's half of the CNC job log in place. Run on the Mini from this directory.
# Copies the three files to ~/services/cnc-joblog/app (so the scheduled job never runs from a git
# checkout that may be on any branch), installs the launchd job, and loads it. Safe to run again.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
APP="$HOME/services/cnc-joblog/app"
mkdir -p "$APP" "$HOME/services/cnc-joblog/data/state"
install -m 644 "$HERE/joblog_ingest.py" "$HERE/gcode_view.py" "$APP/"
install -m 755 "$HERE/run.sh" "$APP/run.sh.new" && mv "$APP/run.sh.new" "$APP/run.sh"   # never edit a script launchd may be running
PL="$HOME/Library/LaunchAgents/com.jared.cnc-joblog.plist"
install -m 644 "$HERE/com.jared.cnc-joblog.plist" "$PL"
launchctl bootout "gui/$(id -u)/com.jared.cnc-joblog" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PL"
launchctl print "gui/$(id -u)/com.jared.cnc-joblog" | grep -E "state =|last exit" || true
