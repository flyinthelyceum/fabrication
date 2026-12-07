#!/bin/bash
# cm-joblog-install: put the CNC job log on cnc-station-02 and start it. Run on the Mini,
# from this directory. Safe to run again: it copies the two Python files and the unit,
# makes the state directory once, and restarts only its own service (cm-joblog.service).
# It does not touch Carbide Motion.
#
#   ./cm-joblog-install.sh              install or update, then show the service state
#   ./cm-joblog-install.sh --backfill   also replay the whole journal into /var/lib/cm-joblog/backfill
#                                       (a transient unit, lowest priority; takes minutes)
set -euo pipefail
HOST=${CM_STATION:-cnc-station-02}
HERE=$(cd "$(dirname "$0")" && pwd)

ssh "$HOST" 'mkdir -p ~/.local/lib/cm-joblog ~/.config/systemd/user && sudo install -d -o "$USER" -g "$USER" -m 750 /var/lib/cm-joblog'
scp -q "$HERE/cm_joblog.py" "$HERE/cm_segment.py" "$HOST:.local/lib/cm-joblog/"
scp -q "$HERE/cm-joblog.service" "$HOST:.config/systemd/user/cm-joblog.service"
ssh "$HOST" 'python3 -m py_compile ~/.local/lib/cm-joblog/cm_joblog.py ~/.local/lib/cm-joblog/cm_segment.py \
  && systemctl --user daemon-reload && systemctl --user enable cm-joblog.service >/dev/null 2>&1 \
  && systemctl --user restart cm-joblog.service && sleep 3 && systemctl --user --no-pager status cm-joblog.service | head -12'
if [ "${1:-}" = "--backfill" ]; then
  ssh "$HOST" 'systemd-run --user --unit=cm-joblog-backfill --collect --nice=19 -p IOSchedulingClass=idle -p CPUQuota=70% \
    /usr/bin/python3 -u ~/.local/lib/cm-joblog/cm_joblog.py --backfill --out /var/lib/cm-joblog/backfill'
fi
