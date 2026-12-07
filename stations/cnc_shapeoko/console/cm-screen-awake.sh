#!/bin/bash
# cm-screen-awake: let the CNC station's monitor sleep when the machine is idle,
# and keep it on while Carbide Motion reports anything other than Idle.
#
# GNOME blanks the screen after org.gnome.desktop.session idle-delay seconds
# without keyboard or mouse input. A long cut has no input, so without this
# the screen would go dark in the middle of a job and the on-screen Pause and
# Stop would sit behind a blank monitor. While the controller's status lines
# say Run, Hold, Jog, Home, Door or Check, this holds a GNOME idle inhibitor.
# In Idle, Alarm or with the app closed it holds nothing and the screen sleeps.
#
# Carbide Motion logs a status line about once a second to the journal.
# Runs as the desktop user: systemd --user unit cm-screen-awake.service.

BUSY='<(Run|Hold|Jog|Home|Door|Check)'

while true; do
  pid=$(pgrep -x CarbideMotion | head -1)
  if [ -n "$pid" ] && journalctl _PID="$pid" --since "-20s" --no-pager -o cat 2>/dev/null | grep -qE "$BUSY"; then
    # Holds the inhibitor for 30 s, then the loop checks again.
    gnome-session-inhibit --inhibit idle --app-id cm-screen-awake \
      --reason "The CNC is running a job" sleep 30
  else
    sleep 15
  fi
done
