#!/usr/bin/env python3
"""cm_segment: turn Carbide Motion's journal lines into one record per job.

Pure: no files, no clock, no subprocess. The capture service (cm_joblog.py) feeds it live
lines; the tests and the backfill feed it saved ones. Every line is (t, boot, src, msg):
  t     seconds since the epoch, from the journal's own timestamp
  boot  the boot ID (any string that changes when the computer restarts)
  src   "cm:<pid>" for Carbide Motion, "k" for the kernel, "udisks", "logind", "shutdown"
  msg   the message text

A job is a stretch of status lines that carry "Ln:" (the program line). Jogging also reports
<Run|...> but never carries Ln:, so the state name alone is not enough. See the spec:
specs/2026-12-07-cnc-job-log.md.

All state is plain JSON types (Segmenter.s), so the service can save it every few seconds and
pick up after a restart on the same journal line.
"""
import datetime
import gzip
import re

STATUS = re.compile(r"^<([A-Za-z]+)(?::(\d+))?\|(.*)>\s*$")
CMD = re.compile(r"finishCommand\(\) -> (.+?)\s*$")
PRB = re.compile(r"^\[PRB:(-?[\d.]+),(-?[\d.]+),(-?[\d.]+):(\d)\]")
ALARM = re.compile(r"^ALARM:(\d+)")
TOOL = re.compile(r"\] Tool (\d+): (.*?)\s*$")
MOUNT = re.compile(r"Mounted (\S+) at (.+?) on behalf of uid")
UNMOUNT = re.compile(r"Cleaning up mount point (.+?) \(device")
USB_SERIAL = re.compile(r"usb ([\d.-]+): SerialNumber: (\S+)")
USB_STORAGE = re.compile(r"usb-storage ([\d.-]+):")
USB_DISC = re.compile(r"usb ([\d.-]+): USB disconnect")

JOG_CMDS = ("Continuous Jogging Cycle", "Nudge", "Homing Cycle")
ZERO_CMDS = {"gc_probe_location_as_zero": "probe_zero", "gc_set_location_as_zero": "set_zero",
             "gc_probe_z": "probe_z", "gc_bore_probe": "probe_xy"}
ALARM_TEXT = {1: "hard limit", 2: "soft limit", 3: "reset while moving", 4: "probe fail, already tripped",
              5: "probe fail, no contact", 6: "homing fail, reset", 7: "homing fail, door",
              8: "homing fail, could not clear switch", 9: "homing fail, no switch found"}

DT_CAP = 2.0          # a status line accounts for at most this many seconds
TRACE_STEP = 0.25     # mm: a trace point when the tool has moved this far
LONG_HOLD = 300.0     # s: a hold this long that never resumed is the outcome, whatever ended it
NEAR = 3.0            # s: two log lines this close belong to the same event


def parse_status(msg):
    m = STATUS.match(msg)
    if not m:
        return None
    st = {"state": m.group(1), "sub": m.group(2), "ln": None, "feed": None, "rpm": None,
          "pos": None, "ov": None, "acc": ""}
    for part in m.group(3).split("|"):
        k, _, v = part.partition(":")
        try:
            if k == "MPos":
                x, y, z = v.split(",")
                st["pos"] = [float(x), float(y), float(z)]
            elif k == "Ln":
                st["ln"] = int(v)
            elif k == "FS":
                f, sp = v.split(",")
                st["feed"], st["rpm"] = int(float(f)), int(float(sp))
            elif k == "Ov":
                st["ov"] = [int(a) for a in v.split(",")]
            elif k == "A":
                st["acc"] = v
        except ValueError:
            continue
    return st


def new_gap(t):
    return {"since": t, "app_start": None, "homing": [], "jog_s": 0.0, "idle_spindle_s": 0.0,
            "alarms": [], "zeroing": [], "measurements": [], "loads": [], "sticks": [], "resets": []}


def stamp(t):
    return datetime.datetime.fromtimestamp(t).strftime("%Y%m%d-%H%M%S")


class Segmenter:
    def __init__(self, emit, trace=None):
        """emit(kind, record): kind is "job", "event", "load_marker" or "job_amend".
        trace(job_id, row): called for each kept trace point of the open job."""
        self.emit = emit
        self.trace = trace or (lambda job_id, row: None)
        self.s = {"boot": None, "pid": None, "last_t": None, "st_t": None, "job": None, "gap": None,
                  "armed": True, "prb": None, "app_reset_t": None, "usb_disc_t": None,
                  "apply_ref_t": None, "shutdown_t": None, "recent_cmds": [], "recent_tools": [],
                  "usb_serial": None, "last_closed": None, "last_motion_ln_t": None}

    # ---- entry point -------------------------------------------------------------------
    def feed(self, t, boot, src, msg):
        s = self.s
        if s["gap"] is None:
            s["gap"] = new_gap(t)
        if s["boot"] is not None and boot and boot != s["boot"]:
            self._boot_changed(t)
        if boot:
            s["boot"] = boot
        if src.startswith("cm:"):
            pid = src[3:]
            if s["pid"] is not None and pid != s["pid"] and s["job"]:
                self._close(s.get("cm_t") or t, "app_closed", "the application's process ID changed")
            s["pid"] = pid
            s["cm_prev_t"] = s.get("cm_t")
            s["cm_t"] = t
            if msg.startswith("<"):
                st = parse_status(msg)
                if st:
                    self._status(t, st)
            else:
                self._cm(t, msg)
        elif src == "k":
            self._kernel(t, msg)
        elif src == "udisks":
            self._udisks(t, msg)
        else:
            if "Power key" in msg or "powering down" in msg.lower() or "System is rebooting" in msg \
                    or src == "shutdown":
                s["shutdown_t"] = t
                if "Power key" in msg:
                    self.emit("event", {"t": t, "kind": "power_key"})
        s["last_t"] = t

    # ---- status lines ------------------------------------------------------------------
    def _status(self, t, st):
        s = self.s
        dt = 0.0 if s["st_t"] is None else max(0.0, min(t - s["st_t"], DT_CAP))
        s["st_t"] = t
        job = s["job"]
        has_ln = st["ln"] is not None
        if job is None:
            if has_ln and s["armed"]:
                job = self._open(t, st)
            else:
                if not has_ln:
                    s["armed"] = True
                g = s["gap"]
                if st["state"] in ("Run", "Jog"):
                    g["jog_s"] += dt
                elif st["state"] == "Idle" and (st["rpm"] or 0) > 0:
                    g["idle_spindle_s"] += dt
                return
        # a job is open
        if has_ln and job["max_ln"] is not None and st["ln"] < job["max_ln"] - 5 and st["ln"] < 30 \
                and job["max_ln"] > 60:
            # the program counter fell back to the top: a new run of a file started
            self._close(job.get("active_t") or s["last_t"] or t, "unmarked", "a new program started")
            job = self._open(t, st)
        state = st["state"]
        job["n_status"] += 1
        if state == "Run":
            job["run_s"] += dt
        elif state in ("Hold", "Door"):
            job["hold_s"] += dt
        else:
            job["wait_s"] += dt
            if state == "Idle" and (st["rpm"] or 0) > 0:
                job["idle_spindle_s"] += dt
        if has_ln or state in ("Hold", "Door"):
            job["active_t"] = t
            job["idle_since"] = None
        elif job.get("idle_since") is None:
            job["idle_since"] = t
        if has_ln:
            s["last_motion_ln_t"] = t
            job["last_ln"] = st["ln"]
            if job["max_ln"] is None or st["ln"] > job["max_ln"]:
                job["max_ln"] = st["ln"]
        rpm = st["rpm"] or 0
        if rpm > 0:
            key = str(rpm)
            job["spindle"][key] = round(job["spindle"].get(key, 0.0) + dt, 2)
        if st["ov"] and st["ov"] != [100, 100, 100]:
            key = ",".join(str(a) for a in st["ov"])
            job["ov"][key] = job["ov"].get(key, 0) + 1
        if state == "Run" and has_ln and st["feed"]:
            key = str(st["feed"])
            job["feeds"][key] = job["feeds"].get(key, 0) + 1
            job["n_feed"] += 1
            if st["feed"] > job["feed_max"]:
                job["feed_max"] = st["feed"]
        pos = st["pos"]
        if pos:
            job["last_pos"] = pos
            if has_ln and state == "Run":
                b = job["bbox"]
                if b is None:
                    job["bbox"] = [pos[0], pos[1], pos[0], pos[1]]
                else:
                    b[0], b[1] = min(b[0], pos[0]), min(b[1], pos[1])
                    b[2], b[3] = max(b[2], pos[0]), max(b[3], pos[1])
                if job["z_min"] is None or pos[2] < job["z_min"]:
                    job["z_min"] = pos[2]
                if job["z_max"] is None or pos[2] > job["z_max"]:
                    job["z_max"] = pos[2]
            lt = job["tr"]
            if lt is None or lt[3] != state or abs(pos[0] - lt[0]) + abs(pos[1] - lt[1]) + abs(pos[2] - lt[2]) >= TRACE_STEP:
                job["tr"] = [pos[0], pos[1], pos[2], state]
                job["trace_n"] += 1
                self.trace(job["id"], (round(t - job["start"], 2), pos[0], pos[1], pos[2],
                                       st["ln"] if has_ln else "", st["feed"] or 0, rpm, state))
        # holds
        hold = job["hold"]
        if state in ("Hold", "Door"):
            if hold is None:
                job["hold"] = {"t": t, "ln": st["ln"], "pos": pos, "rpm": rpm, "kind": state.lower(),
                               "by_feedhold": bool(job.get("feedhold_t") and t - job["feedhold_t"] <= NEAR),
                               "acc": st["acc"]}
            else:
                hold["rpm"] = max(hold["rpm"], rpm)
                if st["acc"]:
                    hold["acc"] = st["acc"]
        elif hold is not None and state == "Run":
            self._end_hold(t, "resumed")
        if state == "Alarm" and not job.get("alarm_seen"):
            job["alarm_seen"] = True
        # a finished program: the first quiet line after the end-of-program word
        if job["program_end_t"] is not None and state == "Idle" and not has_ln:
            self._close(t, "program_end", "")

    # ---- Carbide Motion's other lines --------------------------------------------------
    def _cm(self, t, msg):
        s = self.s
        job = s["job"]
        m = CMD.search(msg)
        if m:
            cmd = m.group(1)
            if cmd == "gc_motion" or cmd == "gc_arc":
                if job:
                    job["cmds"][cmd] = job["cmds"].get(cmd, 0) + 1
                return
            rc = s["recent_cmds"]
            rc.append([t, cmd])
            if len(rc) > 40:
                del rc[:-40]
            if job:
                job["cmds"][cmd] = job["cmds"].get(cmd, 0) + 1
            if cmd.startswith(JOG_CMDS):
                if job and not self._ln_recent(t):
                    self._close(job.get("active_t") or s["last_t"] or t, "unmarked", "the operator was jogging again")
                    job = None
                if cmd == "Homing Cycle":
                    s["gap"]["homing"].append(t)
                    self.emit("event", {"t": t, "kind": "homing"})
                return
            if cmd == "gc_program_end" and job:
                job["program_end_t"] = t
            elif cmd == "gc_tool" and job:
                if job["tc"] is not None:
                    job["tc"]["completed"] = False
                    job["tool_changes"].append(job["tc"])
                job["tc"] = {"t": t, "ln": job["last_ln"], "measured_z": None, "completed": False}
            elif cmd == "gc_bitsetter":
                p = s["prb"]
                if p and t - p["t"] <= NEAR and p["ok"]:
                    meas = {"t": t, "z": p["z"], "in_job": bool(job), "ln": job["last_ln"] if job else None}
                    (job["measurements"] if job else s["gap"]["measurements"]).append(meas)
                    if job and job["tc"] is not None:
                        job["tc"]["measured_z"] = p["z"]
                    s["prb"] = None
            elif cmd == "gc_apply_reference_tool":
                s["apply_ref_t"] = t
                if job and job["tc"] is not None:
                    tc = job["tc"]
                    tc["completed"] = True
                    tc["wait_s"] = round(t - tc["t"], 1)
                    job["tool_changes"].append(tc)
                    job["tc"] = None
            elif cmd in ZERO_CMDS:
                kind = ZERO_CMDS[cmd]
                if kind == "set_zero" and s["apply_ref_t"] and t - s["apply_ref_t"] <= NEAR:
                    kind = "set_zero_after_tool_measure"
                z = (job["zeroing_in_job"] if job else s["gap"]["zeroing"])
                if len(z) < 60:
                    z.append({"t": t, "kind": kind})
            elif cmd == "gc_spindle" and job:
                job["spindle_cmds"] += 1
            return
        if msg.startswith("ok"):
            return
        p = PRB.match(msg)
        if p:
            s["prb"] = {"t": t, "x": float(p.group(1)), "y": float(p.group(2)), "z": float(p.group(3)),
                        "ok": p.group(4) == "1"}
            return
        if "Grbl::grbl_feedhold()" in msg:
            if job:
                job["feedhold_t"] = t
            return
        if "Grbl::grbl_reset()" in msg or "gc_reset - RESTART COMMAND" in msg:
            s["app_reset_t"] = t
            if job:
                self._close(t, "app_reset", "")
            return
        if "onGrblRestart()" in msg or msg.startswith("Grbl 1."):
            if s["app_reset_t"] and t - s["app_reset_t"] <= NEAR:
                return                                   # the banner that answers the application's own reset
            if job:
                self._close(t, "grbl_restart", "")
            else:
                s["gap"]["resets"].append(t)
                self.emit("event", {"t": t, "kind": "controller_restart"})
            s["app_reset_t"] = t                         # one restart prints two lines; count it once
            return
        a = ALARM.match(msg)
        if a:
            code = int(a.group(1))
            rec = {"t": t, "code": code, "text": ALARM_TEXT.get(code, "")}
            if job:
                job["alarms"].append(rec)
                self._close(t, "alarm", str(code))
            else:
                s["gap"]["alarms"].append(rec)
                self.emit("event", dict(rec, kind="alarm"))
            return
        if "SERIAL TO CLOSE" in msg or "Connect: false" in msg:
            if s["app_reset_t"] and t - s["app_reset_t"] <= NEAR:
                return
            if job:
                usb = s["usb_disc_t"] and abs(t - s["usb_disc_t"]) <= NEAR
                self._close(t, "usb" if usb else "serial_closed", "")
            return
        if "Carbide Motion Start" in msg:
            if job:
                self._close(s.get("cm_prev_t") or s["last_t"] or t, "app_closed", "the application started again")
            s["gap"]["app_start"] = t
            self.emit("event", {"t": t, "kind": "app_start"})
            return
        tm = TOOL.search(msg)
        if tm:
            s["recent_tools"].append([t, int(tm.group(1)), tm.group(2)])
            del s["recent_tools"][:-12]
            return
        if "GLWindow::GLWindow()" in msg:
            if job and not self._ln_recent(t):
                self._close(job.get("active_t") or s["last_t"] or t, "unmarked", "another file was loaded")
            tools = [[n, d] for (tt, n, d) in s["recent_tools"] if t - tt <= 5.0]
            s["gap"]["loads"].append(t)
            self.emit("load_marker", {"t": t, "tools": tools})
            return
        if msg.startswith("ERROR") or "] ERROR:" in msg:
            self.emit("event", {"t": t, "kind": "error", "text": msg.split("ERROR:", 1)[-1].strip()[:200]})

    def _kernel(self, t, msg):
        s = self.s
        m = USB_SERIAL.search(msg)
        if m:
            s["port_serial"] = [m.group(1), m.group(2)]
            return
        m = USB_STORAGE.search(msg)
        if m:                                           # the serial belongs to the stick only if it is on the same port
            ps = s.get("port_serial")
            s["usb_serial"] = ps[1] if ps and ps[0] == m.group(1) else None
            return
        if USB_DISC.search(msg):
            s["usb_disc_t"] = t
            lc = s["last_closed"]
            if lc and lc["cause"] == "serial_closed" and abs(t - lc["t"]) <= NEAR:
                self.emit("job_amend", {"id": lc["id"], "outcome": "usb_drop", "ended_by": "usb_drop",
                                        "detail": "the kernel logged a USB disconnect in the same seconds"})

    def _udisks(self, t, msg):
        s = self.s
        m = MOUNT.search(msg)
        if m:
            rec = {"t": t, "kind": "stick_in", "dev": m.group(1), "mount": m.group(2), "usb_serial": s["usb_serial"]}
            s["gap"]["sticks"].append(rec)
            self.emit("event", rec)
            return
        m = UNMOUNT.search(msg)
        if m:
            rec = {"t": t, "kind": "stick_out", "mount": m.group(1), "during_job": s["job"]["id"] if s["job"] else None}
            if s["job"]:
                s["job"]["sticks_out"].append(t)
            self.emit("event", rec)

    # ---- job open and close ------------------------------------------------------------
    def _ln_recent(self, t):
        lt = self.s["last_motion_ln_t"]
        return lt is not None and t - lt <= 2.0

    def _open(self, t, st):
        s = self.s
        hdr = {}
        for (ct, c) in s["recent_cmds"]:
            if t - ct <= 4.0:
                hdr[c] = hdr.get(c, 0) + 1
        gap = s["gap"]
        gap["until"] = t
        job = {"id": "%s-%s" % (stamp(t), (s["boot"] or "x")[:4]), "start": t, "boot": s["boot"], "pid": s["pid"],
               "first_ln": st["ln"], "max_ln": st["ln"], "last_ln": st["ln"], "n_status": 0,
               "run_s": 0.0, "hold_s": 0.0, "wait_s": 0.0, "idle_spindle_s": 0.0,
               "holds": [], "hold": None, "spindle": {}, "spindle_cmds": 0, "feeds": {}, "n_feed": 0,
               "feed_max": 0, "ov": {}, "tool_changes": [], "tc": None, "measurements": [],
               "zeroing_in_job": [], "cmds": {}, "header_cmds": hdr, "program_end_t": None,
               "z_min": None, "z_max": None, "bbox": None, "last_pos": st["pos"], "alarms": [],
               "sticks_out": [], "tr": None, "trace_n": 0, "before": gap, "partial": False,
               "active_t": t, "idle_since": None}
        s["job"] = job
        s["gap"] = new_gap(t)
        s["last_motion_ln_t"] = t
        self.emit("job_open", {"id": job["id"], "t": t, "first_ln": st["ln"]})
        return job

    def _end_hold(self, t, how):
        job = self.s["job"]
        h = job["hold"]
        if h is None:
            return
        h["s"] = round(t - h["t"], 1)
        h["ended"] = how
        h["spindle_on"] = h["rpm"] > 0 or "S" in h.get("acc", "") or "C" in h.get("acc", "")
        job["holds"].append(h)
        job["hold"] = None

    def _close(self, t, cause, detail):
        s = self.s
        job = s["job"]
        if job is None:
            return
        in_hold = job["hold"] is not None
        hold_len = (t - job["hold"]["t"]) if in_hold else 0.0
        ended_by = {"program_end": "program_end", "app_reset": "stopped_on_screen",
                    "grbl_restart": "controller_reset", "alarm": "alarm", "usb": "usb_drop",
                    "serial_closed": "serial_closed", "boot": "power_lost", "app_closed": "app_closed",
                    "unmarked": "unmarked", "open": "open"}[cause]
        outcome = {"program_end": "ran_to_end", "app_reset": "stopped_on_screen",
                   "grbl_restart": "controller_reset", "alarm": "alarm", "usb": "usb_drop",
                   "serial_closed": "ended_unmarked", "boot": "power_lost", "app_closed": "app_closed",
                   "unmarked": "ended_unmarked", "open": "open"}[cause]
        alarm_code = None
        if cause == "alarm":
            alarm_code = int(detail)
            if alarm_code in (1, 2):
                outcome = "limit_or_door"
            detail = ALARM_TEXT.get(alarm_code, "")
        if in_hold and job["hold"]["kind"] == "door" and cause != "program_end":
            outcome = "limit_or_door"
        if in_hold and hold_len >= LONG_HOLD and cause != "program_end":
            outcome = "hold_never_resumed"
        if in_hold:
            self._end_hold(t, ended_by)
        if job["tc"] is not None:
            job["tc"]["completed"] = False
            job["tool_changes"].append(job["tc"])
            job["tc"] = None
        n = job["n_feed"] or 1
        floor = max(8, int(0.01 * n))
        plate = sorted(((c, int(f)) for f, c in job["feeds"].items() if c >= floor), reverse=True)[:8]
        rec = {k: job[k] for k in ("id", "start", "boot", "pid", "first_ln", "max_ln", "last_ln", "holds",
                                   "spindle", "spindle_cmds", "feed_max", "tool_changes", "measurements",
                                   "zeroing_in_job", "header_cmds", "z_min", "z_max", "bbox", "last_pos",
                                   "alarms", "sticks_out", "trace_n", "before", "partial")}
        waiting = 0.0
        if job.get("idle_since") is not None and cause not in ("program_end", "unmarked", "open"):
            waiting = max(0.0, t - job["idle_since"])
        rec.update({
            "waiting_at_end_s": round(waiting, 1),
            "end": t, "duration_s": round(t - job["start"], 1), "outcome": outcome, "ended_by": ended_by,
            "detail": detail, "alarm_code": alarm_code,
            "run_s": round(job["run_s"], 1), "hold_s": round(job["hold_s"], 1),
            "wait_s": round(job["wait_s"], 1), "idle_spindle_s": round(job["idle_spindle_s"], 1),
            "program_end": job["program_end_t"] is not None,
            "feeds_steady": [[f, round(c / float(n), 3)] for c, f in plate],
            "overrides": sorted(job["ov"].keys()),
            "n_motion": job["cmds"].get("gc_motion", 0) + job["cmds"].get("gc_arc", 0),
            "cmds": {k: v for k, v in job["cmds"].items() if k not in ("gc_motion", "gc_arc")},
            "tool_change_open": any(not tc["completed"] for tc in job["tool_changes"]),
        })
        s["job"] = None
        s["armed"] = False
        s["gap"] = new_gap(t)
        s["last_closed"] = {"id": rec["id"], "t": t, "cause": cause}
        self.emit("job", rec)

    def _boot_changed(self, t):
        s = self.s
        clean = s["shutdown_t"] is not None and s["last_t"] is not None and s["last_t"] - s["shutdown_t"] <= 180
        if s["job"]:
            self._close(s.get("cm_t") or s["last_t"] or t, "boot",
                        "the computer was shut down with the job open" if clean
                        else "no shutdown lines before the next boot: power was cut")
        self.emit("event", {"t": t, "kind": "boot", "previous_ended": s["last_t"],
                            "previous_clean": bool(clean)})
        s["pid"] = None
        s["st_t"] = None
        s["armed"] = True
        s["prb"] = None
        s["gap"] = new_gap(t)

    def finish(self, t=None):
        """End of a replay: report a job that is still open, without closing the books on it."""
        s = self.s
        job = s["job"]
        if job is None:
            return
        self._close(t or s["last_t"], "open", "still open where the log ends")


def read_tsv(path):
    """A saved journal segment: epoch_us TAB boot TAB src TAB message (cm_joblog.py --export)."""
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t", 3)
            if len(parts) == 4:
                try:
                    yield int(parts[0]) / 1e6, parts[1], parts[2], parts[3]
                except ValueError:
                    continue
