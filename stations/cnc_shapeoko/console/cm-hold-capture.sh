#!/bin/bash
# cm-hold-capture: when Carbide Motion has sat in a feed hold for 5 minutes, record what the app and
# the desktop are doing. Once per hold. Runs on cnc-station-02 as root, every minute, from
# cm-hold-capture.timer.
#
# Why (2026-12-03): a job paused at 16:23:42 and the screen took no input for 76 minutes, with the
# spindle on and the bit in the cut, until the PC was power-cycled. The journal showed the computer
# idle and healthy and the app's machine thread still polling, but nothing recorded what the app's
# window was doing, so the cause could not be told apart: the app's screen thread stuck, or clicks
# not reaching it. This writes down the evidence the next time.
#
# It reads only. It sends nothing to the machine and touches no window. gdb stops the app for a few
# seconds, which is why it runs only when the machine has already been stopped in a hold for
# MIN minutes: never while it is cutting or jogging.
#
#   cm-hold-capture.sh            one pass (what the timer runs)
#   CM_FORCE=1 cm-hold-capture.sh capture now whatever the machine state (testing; add CM_NOGDB=1
#                                 if someone may be jogging)
set -u
OUT=/var/log/cm-hold
MIN=${CM_HOLD_MIN:-5}
mkdir -p "$OUT"
date +%s > "$OUT/heartbeat"
PID=$(pgrep -x CarbideMotion | head -1)
[ -n "$PID" ] || exit 0

LINES=$(journalctl _PID="$PID" --since "-${MIN}min" -o cat --no-pager 2>/dev/null | grep '^<')
LAST=$(printf '%s\n' "$LINES" | tail -1)
if [ -z "${CM_FORCE:-}" ]; then
  N=$(printf '%s\n' "$LINES" | grep -c '^<')
  HOLD=$(printf '%s\n' "$LINES" | grep -c '^<Hold')
  # a hold reports about 100 status lines a minute; all of the last MIN minutes must be Hold
  [ "$N" -ge $((MIN * 40)) ] && [ "$N" -eq "$HOLD" ] || exit 0
  KEY=$(printf '%s' "$LAST" | grep -o 'MPos:[^|]*' ; printf '%s' "$LAST" | grep -o 'Ln:[0-9]*')
  [ "$(cat "$OUT/.last" 2>/dev/null)" = "$KEY" ] && exit 0
  printf '%s' "$KEY" > "$OUT/.last"
fi

D="$OUT/$(date +%Y-%m-%d_%H%M%S)"
mkdir -p "$D"
{
  echo "captured $(date '+%Y-%m-%d %H:%M:%S %Z')  pid $PID  forced=${CM_FORCE:-no}"
  echo "last status: $LAST"
  echo "first Hold line in the journal for this pid, last 6 h:"
  journalctl _PID="$PID" --since "-6h" -o short-iso --no-pager | grep 'grbl_feedhold' | tail -1
  uptime
} > "$D/status.txt" 2>&1

# every thread: what it is called, its state, and the system call it is waiting in
# (7 or 271 = poll: an idle event loop, waiting for input; 202 = futex: waiting for a lock or a signal)
{
  for t in /proc/"$PID"/task/*; do
    tid=${t##*/}
    printf '%s\t%s\t%s\tsyscall %s\n' "$tid" "$(cat "$t/comm" 2>/dev/null)" \
      "$(sed 's/.*) //' "$t/stat" 2>/dev/null | cut -d' ' -f1)" "$(cut -d' ' -f1 "$t/syscall" 2>/dev/null)"
  done
  echo; echo "main thread kernel stack:"; cat /proc/"$PID"/task/"$PID"/stack 2>&1
  echo; top -b -H -n 1 -p "$PID" 2>/dev/null | head -20
} > "$D/threads.txt" 2>&1

# the desktop: a picture of the screen, the window stack, which window has focus, and whether any
# mouse or key input is reaching it
GS=$(pgrep -u jared -x gnome-shell | head -1)
if [ -n "$GS" ]; then
  export $(tr '\0' '\n' < /proc/"$GS"/environ | grep -E '^(DISPLAY|XAUTHORITY)=' | xargs)
  timeout 20 xwd -root -silent -out "$D/screen.xwd" 2> "$D/xwd.err"
  # the display: is the link up, is the screen powered, and is the graphics chip still drawing frames
  # (its interrupt count should climb between the two readings while anything on screen changes)
  {
    timeout 10 xrandr --prop | grep -E ' connected|link-status|\*'
    timeout 5 xset q | grep -A3 'DPMS'
    for c in /sys/class/drm/card*-*; do [ "$(cat "$c/status")" = connected ] && echo "$(basename "$c") dpms=$(cat "$c/dpms")"; done
    echo "i915 interrupts: $(awk '/i915/ {s=0; for (i=2;i<=NF;i++) if ($i ~ /^[0-9]+$/) s+=$i; print s}' /proc/interrupts)"; sleep 3
    echo "i915 interrupts 3 s later: $(awk '/i915/ {s=0; for (i=2;i<=NF;i++) if ($i ~ /^[0-9]+$/) s+=$i; print s}' /proc/interrupts)"
    dmesg | tail -15
  } > "$D/display.txt" 2>&1
  {
    echo "== active window"; timeout 10 xprop -root _NET_ACTIVE_WINDOW
    echo "== stacking, bottom to top"; timeout 10 xprop -root _NET_CLIENT_LIST_STACKING
    echo "== window tree"; timeout 10 xwininfo -root -tree
  } > "$D/windows.txt" 2>&1
  {
    timeout 10 xinput list
    # 20 seconds of listening: any mouse or key event that reaches the desktop is counted. A count
    # above zero while the app ignores clicks means input is arriving and the app is the fault.
    # The same 20 seconds, read twice: what the mouse sends the kernel, and what reaches the desktop.
    # Kernel bytes with no desktop events = the X server is not taking input. Neither, while someone
    # moves the mouse = the mouse or its USB port. (12-03: Jared found the pointer would not move.)
    M=$(ls /dev/input/by-id/*-event-mouse 2>/dev/null | head -1)
    [ -n "$M" ] && { timeout 20 cat "$M" 2>/dev/null | wc -c > "$D/.mousebytes" & }
    echo "== input events reaching the desktop in 20 s: $(timeout 20 xinput test-xi2 --root 2>/dev/null | grep -c '^EVENT')"
    wait
    echo "== bytes the mouse sent the kernel in the same 20 s: $(cat "$D/.mousebytes" 2>/dev/null) (device ${M:-not found})"
    rm -f "$D/.mousebytes"
  } > "$D/input.txt" 2>&1
fi

# what the app's own code is doing in every thread. Last, because it stops the app while it reads
# (0.7 s when measured). The program file is named outright: the app runs in a flatpak, so the path
# the kernel reports for it does not exist outside the sandbox.
if [ -z "${CM_NOGDB:-}" ]; then
  timeout -s KILL 60 gdb /proc/"$PID"/exe -p "$PID" -batch -nx -iex "set sysroot /proc/$PID/root" \
    -iex "set debuginfod enabled off" -ex "set pagination off" -ex "thread apply all bt 30" \
    > "$D/gdb.txt" 2>&1 < /dev/null
  echo "gdb exit $?" >> "$D/status.txt"
fi
chmod -R a+rX "$D"
echo "$D"
