#!/bin/bash
# cnc-joblog run: the launchd entry point for com.jared.cnc-joblog (minutes 10 and 40 of every hour).
# Pulls the CNC station's job records and files, then rebuilds the data the /board/cnc page reads.
# Depends on: /usr/bin/python3, /usr/bin/rsync, /usr/bin/ssh (alias cnc-station-02 in ~/.ssh/config),
# /opt/homebrew/bin/python3 for ~/labnode-scripts/gcal.py.
# It texts nobody. If it dies, job-health.py sees state/last-run.json go stale and the 06:25 brief says so.
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
APP="$HOME/services/cnc-joblog/app"
DATA="$HOME/services/cnc-joblog/data"
mkdir -p "$DATA/state"
LOG="$DATA/state/run.log"
LOCK="$DATA/state/run.lock"
if ! /bin/mkdir "$LOCK" 2>/dev/null; then
  # a run is ended by its own 20-minute alarm, so a lock older than 25 minutes is a dead one: clear it and carry on
  if [ -n "$(/usr/bin/find "$LOCK" -maxdepth 0 -mmin +25 2>/dev/null)" ]; then /bin/rmdir "$LOCK"; /bin/mkdir "$LOCK"; else exit 0; fi
fi
trap '/bin/rmdir "$LOCK" 2>/dev/null' EXIT
/usr/bin/python3 "$APP/joblog_ingest.py" "$@" >> "$LOG" 2>&1
rc=$?
[ $rc -eq 0 ] || echo "$(date '+%Y-%m-%d %H:%M:%S') cnc-joblog: run exited $rc" >> "$LOG"
# keep the log to its last 2000 lines
if [ "$(/usr/bin/wc -l < "$LOG")" -gt 4000 ]; then /usr/bin/tail -n 2000 "$LOG" > "$LOG.tmp" && /bin/mv "$LOG.tmp" "$LOG"; fi
exit $rc
