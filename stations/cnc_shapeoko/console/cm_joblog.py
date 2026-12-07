#!/usr/bin/env python3
"""cm-joblog: the CNC station's job log. One record per job Carbide Motion runs, a copy of
every file it loads, and a position trace. Spec: specs/2026-12-07-cnc-job-log.md.

It reads the systemd journal and three files (Carbide Motion's two settings files and the
desktop's recent-files list). It never opens the serial port, never signals, attaches to or
talks to Carbide Motion, and writes only under its own state directory.

  cm_joblog.py --follow                         the service (cm-joblog.service, systemd --user)
  cm_joblog.py --backfill --out DIR             every job the journal still holds, into DIR
  cm_joblog.py --replay SEG.tsv.gz --out DIR    a saved segment through the same code
               [--xbel FILE] [--global-json FILE] [--profile FILE] [--live-loads]
  cm_joblog.py --export "SINCE" "UNTIL"         a journal window as a segment, on stdout

Python 3 standard library only.
"""
import argparse
import datetime
import gzip
import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cm_segment  # noqa: E402

VERSION = 1
HOME = os.path.expanduser("~")
STATE_DIR = os.environ.get("CM_JOBLOG_DIR") or "/var/lib/cm-joblog"
CM_CONFIG = os.path.join(HOME, ".var/app/com.carbide3d.CarbideMotion/config/Carbide 3D/CarbideMotion6")
GLOBAL_JSON = os.path.join(CM_CONFIG, "global.json")
PROFILE = os.path.join(CM_CONFIG, "shapeoko5pro.json")
XBEL = os.path.join(HOME, ".local/share/recently-used.xbel")
CM_APP = "com.carbide3d.CarbideMotion"

MAX_FILE = 200 * 1024 * 1024      # a file larger than this is hashed but not copied
ARCHIVE_CAP = 5 * 1024 ** 3       # the service says so in its heartbeat when the archive passes this
KEEP_DAYS = 60                    # an archived file older than this is removed once the Mini has it
CONFIRM_S = 12.0                  # a selection and the journal's load line this close are one load
CHECKPOINT_S = 15.0
HEARTBEAT_S = 30.0
LOST_S = 900.0                    # a jump this long between the saved journal position and the next line means the place was lost
MATCHES = ["_COMM=CarbideMotion", "+", "_TRANSPORT=kernel", "+", "SYSLOG_IDENTIFIER=systemd-logind",
           "+", "_COMM=udisksd", "+", "SYSLOG_IDENTIFIER=systemd-shutdown"]
FIELDS = "--output-fields=MESSAGE,_COMM,_TRANSPORT,SYSLOG_IDENTIFIER,_PID,_BOOT_ID"


def log(msg):
    sys.stderr.write("%s cm-joblog: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    sys.stderr.flush()


# ---- the journal -------------------------------------------------------------------------
def decode(raw):
    """One journalctl -o json line -> (t, boot, src, msg, cursor), or None for a line we skip."""
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    msg = d.get("MESSAGE")
    if not isinstance(msg, str):
        return None
    if d.get("_COMM") == "CarbideMotion":
        src = "cm:%s" % d.get("_PID", "")
    elif d.get("_TRANSPORT") == "kernel":
        low = msg.lower()
        if "usb" not in low and "ttyacm" not in low and "cdc_acm" not in low:
            return None
        src = "k"
    elif d.get("_COMM") == "udisksd":
        src = "udisks"
    elif d.get("SYSLOG_IDENTIFIER") == "systemd-shutdown":
        src = "shutdown"
    else:
        src = "logind"
    try:
        t = int(d["__REALTIME_TIMESTAMP"]) / 1e6
    except (KeyError, ValueError):
        return None
    return t, (d.get("_BOOT_ID") or "")[:8], src, msg.replace("\t", " ").replace("\n", " "), d.get("__CURSOR")


def journal_cmd(extra):
    return ["journalctl", "-o", "json", "--no-pager", FIELDS] + extra + MATCHES


# ---- files -------------------------------------------------------------------------------
def read_json(path):
    try:
        with open(path, "r", errors="replace") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def append_line(path, rec):
    with open(path, "a") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def parse_iso(s):
    try:
        return datetime.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc).timestamp() + (float("0." + s[20:26].rstrip("Z")) if len(s) > 20 and s[19] == "." else 0.0)
    except (ValueError, TypeError):
        return None


def read_xbel(path):
    """{file path: {"added": t, "modified": t, "count": n}} for files Carbide Motion's chooser picked."""
    out = {}
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    for b in root.findall("bookmark"):
        href = b.get("href") or ""
        if not href.startswith("file://"):
            continue
        for a in b.iter("{http://www.freedesktop.org/standards/desktop-bookmarks}application"):
            if a.get("name") == CM_APP:
                try:
                    n = int(a.get("count") or 0)
                except ValueError:
                    n = 0
                out[urllib.parse.unquote(href[7:])] = {
                    "added": parse_iso(b.get("added")), "modified": parse_iso(a.get("modified") or b.get("modified")),
                    "count": n}
    return out


def device_of(path):
    """Label, UUID and serial of the stick a file sits on. None for the internal disk."""
    if not path.startswith(("/media/", "/run/media/", "/mnt/")):
        return None
    try:
        src = subprocess.run(["findmnt", "-n", "-o", "SOURCE,TARGET,FSTYPE", "-T", path], capture_output=True,
                             text=True, timeout=5).stdout.split()
        if not src:
            return None
        dev = src[0]
        info = {"dev": dev, "mount": src[1] if len(src) > 1 else None, "fstype": src[2] if len(src) > 2 else None}
        part = json.loads(subprocess.run(["lsblk", "-J", "-o", "NAME,LABEL,UUID,SIZE", dev], capture_output=True,
                                         text=True, timeout=5).stdout or "{}").get("blockdevices") or [{}]
        info.update({"label": part[0].get("label"), "uuid": part[0].get("uuid"), "size": part[0].get("size")})
        disk = subprocess.run(["lsblk", "-n", "-d", "-o", "PKNAME", dev], capture_output=True, text=True,
                              timeout=5).stdout.strip()
        if disk:
            d = json.loads(subprocess.run(["lsblk", "-J", "-d", "-o", "SERIAL,VENDOR,MODEL,TRAN", "/dev/" + disk],
                                          capture_output=True, text=True, timeout=5).stdout or "{}").get("blockdevices") or [{}]
            info.update({"serial": d[0].get("serial"), "vendor": (d[0].get("vendor") or "").strip(),
                         "model": (d[0].get("model") or "").strip(), "tran": d[0].get("tran")})
        return info
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Archive:
    """archive/<sha256>/data + meta.json. The original name lives inside meta.json only."""

    def __init__(self, root):
        self.root = os.path.join(root, "archive")
        os.makedirs(self.root, exist_ok=True)

    def add(self, path, companions=True):
        """Copy one file. Returns its meta, or {"missing": True, ...} when it cannot be read."""
        meta = {"name": os.path.basename(path), "path": path, "archived_at": time.time()}
        try:
            st = os.stat(path)
            if not os.path.isfile(path):
                raise OSError("not a regular file")
            meta.update({"size": st.st_size, "mtime": st.st_mtime})
            h = hashlib.sha256()
            lines, binary = 0, False
            tmp = os.path.join(self.root, ".incoming-%d" % os.getpid())
            keep = st.st_size <= MAX_FILE
            with open(path, "rb") as src, open(tmp if keep else os.devnull, "wb") as dst:
                while True:
                    buf = src.read(1 << 20)
                    if not buf:
                        break
                    h.update(buf)
                    lines += buf.count(b"\n")
                    if b"\0" in buf:
                        binary = True
                    dst.write(buf)
            sha = h.hexdigest()
            meta.update({"sha256": sha, "lines": None if binary else lines, "binary": binary, "copied": keep})
            d = os.path.join(self.root, sha)
            os.makedirs(d, exist_ok=True)
            if keep:
                if os.path.exists(os.path.join(d, "data")):
                    os.unlink(tmp)
                else:
                    os.replace(tmp, os.path.join(d, "data"))
            meta["device"] = device_of(path)
            if companions:
                stem, ext = os.path.splitext(path)
                comp = []
                for other in (".c2d", ".nc", ".gcode", ".ngc"):
                    if other != ext.lower() and (ext.lower() == ".c2d") != (other == ".c2d") and os.path.isfile(stem + other):
                        c = self.add(stem + other, companions=False)
                        if c.get("sha256"):
                            comp.append({"sha256": c["sha256"], "name": c["name"]})
                meta["companions"] = comp
            mp = os.path.join(d, "meta.json")
            known = read_json(mp) or {"sha256": sha, "seen": []}
            known.update({k: meta[k] for k in ("size", "lines", "binary", "copied")})
            known.setdefault("first_archived", meta["archived_at"])
            known["seen"] = (known.get("seen") or [])[-19:] + [{k: meta.get(k) for k in ("name", "path", "mtime", "archived_at", "device")}]
            write_atomic(mp, json.dumps(known, indent=1, sort_keys=True))
            return meta
        except OSError as exc:
            try:
                os.unlink(os.path.join(self.root, ".incoming-%d" % os.getpid()))     # a copy cut short (the stick left)
            except OSError:
                pass
            meta.update({"missing": True, "error": "%s" % exc.__class__.__name__})
            return meta

    def size(self):
        total = 0
        for d, _, files in os.walk(self.root):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(d, f))
                except OSError:
                    pass
        return total

    def prune(self, acks_path):
        """Remove copies older than KEEP_DAYS, but only those the Mini has acknowledged."""
        try:
            with open(acks_path) as f:
                acked = set(f.read().split())
        except OSError:
            return 0
        n, now = 0, time.time()
        for sha in os.listdir(self.root):
            d = os.path.join(self.root, sha)
            meta = read_json(os.path.join(d, "meta.json")) if os.path.isdir(d) else None
            if not meta or sha not in acked:
                continue
            last = max([s.get("archived_at") or 0 for s in meta.get("seen") or []] + [meta.get("first_archived") or 0])
            if now - last > KEEP_DAYS * 86400 and os.path.exists(os.path.join(d, "data")):
                os.unlink(os.path.join(d, "data"))
                meta["pruned_at"] = now
                write_atomic(os.path.join(d, "meta.json"), json.dumps(meta, indent=1, sort_keys=True))
                n += 1
        return n


# ---- which file is loaded ---------------------------------------------------------------------
class LiveLoads:
    """Watches Carbide Motion's own setting and the desktop's recent-files list. A change in
    either is a file being chosen; the journal's load line confirms it."""

    def __init__(self, archive, global_json=GLOBAL_JSON, xbel=XBEL, record=None):
        self.archive, self.gpath, self.xpath = archive, global_json, xbel
        self.record = record or (lambda rec: None)
        self.loads = []            # newest last; each a dict, see _select
        self.markers = []          # journal load lines not yet paired: [t, tools]
        self.g_mtime = self.x_mtime = None
        self.g_last = None
        self.x_last = {}
        self.due = None
        self.seq = 0

    def start(self, now):
        """First look: whatever was loaded before this service started."""
        g = read_json(self.gpath) or {}
        x = read_xbel(self.xpath) or {}
        self.g_last, self.x_last = g.get("lastDirectory"), x
        self.g_mtime, self.x_mtime = self._mt(self.gpath), self._mt(self.xpath)
        path = self.g_last
        if path and os.path.splitext(path)[1]:
            ent = x.get(path) or {}
            src = ["carbide_motion_setting"] + (["recent_files_list"] if ent else [])
            self._select(ent.get("modified") or self.g_mtime or now, path, src, initial=True)

    @staticmethod
    def _mt(p):
        try:
            return os.stat(p).st_mtime_ns
        except OSError:
            return None

    def poll(self, now, jt=None):
        """now: wall clock, for the two files. jt: the time of the newest journal line, which is
        what a load line's age is measured against (after a restart the journal is replayed late)."""
        g, x = self._mt(self.gpath), self._mt(self.xpath)
        if g != self.g_mtime or x != self.x_mtime:
            self.g_mtime, self.x_mtime = g, x
            if self.due is None:
                self.due = now + 1.0          # let the second file land before reading both
        if self.due is not None and now >= self.due:
            self.due = None
            self._resolve(now)
        self._expire(jt if jt is not None else now)

    def _resolve(self, now):
        gj = read_json(self.gpath)
        x = read_xbel(self.xpath)
        picked = []
        if x is not None:
            for path, ent in x.items():
                old = self.x_last.get(path)
                if old is None or old.get("count") != ent.get("count") or old.get("modified") != ent.get("modified"):
                    picked.append((ent.get("modified") or now, path))
            self.x_last = x
        picked.sort()
        g_path = (gj or {}).get("lastDirectory")
        g_changed = gj is not None and g_path != self.g_last
        if gj is not None:
            self.g_last = g_path
        for (t, path) in picked:
            src = ["recent_files_list"] + (["carbide_motion_setting"] if path == g_path else [])
            self._select(t, path, src)
        if g_path and os.path.splitext(g_path)[1] and not any(p == g_path for _, p in picked):
            if g_changed:
                self._select(now, g_path, ["carbide_motion_setting"])
            elif self.loads and self.loads[-1].get("path") == g_path and now - self.loads[-1]["t"] > CONFIRM_S:
                pass                               # the setting file was rewritten with the same path; nothing new

    def _select(self, t, path, sources, initial=False):
        self.seq += 1
        rec = {"n": self.seq, "t": t, "path": path, "name": os.path.basename(path), "sources": sources,
               "confirmed": None if initial else False, "initial": initial, "tools": [], "used_by": []}
        rec["file"] = self.archive.add(path)
        for m in list(self.markers):
            if abs(m[0] - t) <= CONFIRM_S:
                rec["confirmed"], rec["tools"], rec["marker_t"] = True, m[1], m[0]
                self.markers.remove(m)
                break
        self.loads.append(rec)
        del self.loads[:-30]
        self.record(dict(rec, kind="initial" if initial else "selected"))
        return rec

    def marker(self, t, tools):
        for rec in reversed(self.loads):
            if rec["confirmed"] is False and abs(rec["t"] - t) <= CONFIRM_S:
                rec["confirmed"], rec["tools"], rec["marker_t"] = True, tools, t
                self.record({"kind": "confirmed", "n": rec["n"], "t": t, "tools": tools})
                return
        self.markers.append([t, tools])

    def _expire(self, now):
        for m in list(self.markers):
            if now - m[0] > CONFIRM_S + 3:
                self.markers.remove(m)
                self.seq += 1
                rec = {"n": self.seq, "t": m[0], "path": None, "name": None, "sources": [], "confirmed": True,
                       "initial": False, "tools": m[1], "used_by": [], "file": None, "marker_t": m[0]}
                self.loads.append(rec)
                self.record(dict(rec, kind="unidentified"))

    def for_job(self, t, job_id):
        """The load a job that started at t ran: the newest load that took, at or before t.
        Called when the job closes, so a selection with no load line by now never loaded. If the
        journal logged a load after the newest known file and nothing named it, the answer is
        "unidentified", never the older file."""
        cands = [r for r in self.loads if r["t"] <= t + 1.0 and r["confirmed"] is not False]
        orphan = [m for m in self.markers if m[0] <= t + 1.0]
        best = max(cands, key=lambda r: r["t"]) if cands else None
        if orphan and (best is None or max(m[0] for m in orphan) > best["t"] + CONFIRM_S):
            return {"n": None, "t": max(m[0] for m in orphan), "path": None, "name": None, "sources": [], "confirmed": True,
                    "initial": False, "tools": [], "file": None, "reused": 0}
        for rec in ([best] if best else []):
            rec["used_by"].append(job_id)
            out = {k: rec.get(k) for k in ("n", "t", "path", "name", "sources", "confirmed", "initial", "tools", "file",
                                           "backfill", "xbel", "candidates")}
            out["reused"] = len(rec["used_by"]) - 1
            return out
        return None

    def state(self):
        return {"loads": self.loads, "markers": self.markers, "g_last": self.g_last, "x_last": self.x_last,
                "seq": self.seq}

    def restore(self, st):
        self.loads, self.markers = st.get("loads") or [], st.get("markers") or []
        self.g_last, self.x_last, self.seq = st.get("g_last"), st.get("x_last") or {}, st.get("seq") or 0
        self.g_mtime, self.x_mtime = self._mt(self.gpath), self._mt(self.xpath)
        self.due = None
        self._resolve(time.time())                   # a load made while the service was down, before any journal line is replayed


class BackfillLoads:
    """For the past: the recent-files list keeps each file's first and last load time and a
    count, so a journal load line that falls on one of those is named; one that falls between
    them gets candidates; the rest are unidentified."""

    def __init__(self, archive, xbel=XBEL, record=None):
        self.archive = archive
        self.record = record or (lambda rec: None)
        self.x = read_xbel(xbel) or {}
        self.loads = []
        self.markers = []          # always empty here: every load line becomes a record at once
        self.seq = 0

    def start(self, now):
        pass

    def poll(self, now, jt=None):
        pass

    def marker(self, t, tools):
        self.seq += 1
        hit = None
        for path, ent in self.x.items():
            for which in ("modified", "added"):
                tt = ent.get(which)
                if tt is not None and -3.0 <= t - tt <= CONFIRM_S and (hit is None or abs(t - tt) < abs(t - hit[2])):
                    hit = (path, which, tt, ent.get("count"))
        rec = {"n": self.seq, "t": t, "path": None, "name": None, "sources": [], "confirmed": True, "initial": False,
               "tools": tools, "used_by": [], "file": None, "marker_t": t, "backfill": True}
        if hit:
            rec.update({"path": hit[0], "name": os.path.basename(hit[0]),
                        "sources": ["recent_files_list"], "xbel": {"which": hit[1], "count": hit[3]}})
            f = self.archive.add(hit[0])
            if not f.get("missing") and f.get("mtime") and f["mtime"] > t + 60:
                f["changed_since_load"] = True
            rec["file"] = f
        else:
            rec["candidates"] = sorted(os.path.basename(p) for p, e in self.x.items()
                                       if e.get("added") and e.get("modified") and (e.get("count") or 0) >= 3
                                       and e["added"] < t < e["modified"])[:8]
        self.loads.append(rec)
        del self.loads[:-30]
        self.record(dict(rec, kind="backfill"))

    for_job = LiveLoads.for_job

    def state(self):
        return {}

    def restore(self, st):
        pass


# ---- the capture ------------------------------------------------------------------------------
class Capture:
    def __init__(self, out, loads_cls=LiveLoads, profile=PROFILE, source="live", **loads_kw):
        self.out = out
        self.source = source
        self.profile = profile
        os.makedirs(os.path.join(out, "trace"), exist_ok=True)
        self.archive = Archive(out)
        self.loads = loads_cls(self.archive, record=lambda rec: append_line(os.path.join(out, "loads.jsonl"), rec), **loads_kw)
        self.seg = cm_segment.Segmenter(self._emit, self._trace)
        self.zero = {}             # job id -> the stored work zero read when the job opened
        self.tr_file = None
        self.tr_id = None
        self.tr_done = None        # a job whose finished trace is on disk and must not be rewritten
        self.cursor = None
        self.n_jobs = 0

    # -- segmenter callbacks
    def _trace(self, job_id, row):
        if job_id == self.tr_done:
            return                               # this job's trace was already written out before a restart
        if self.tr_id != job_id:
            self._trace_close(None)
            self.tr_id = job_id
            self.tr_file = open(os.path.join(self.out, "trace", job_id + ".csv"), "a")
        self.tr_file.write("%s,%.3f,%.3f,%.3f,%s,%d,%d,%s\n" % row)

    def _trace_close(self, job_id):
        if self.tr_file is None:
            return
        self.tr_file.close()
        raw = os.path.join(self.out, "trace", self.tr_id + ".csv")
        if job_id is not None:
            tmp = raw + ".gz.tmp"
            with open(raw, "rb") as src, open(tmp, "wb") as out:
                with gzip.GzipFile(fileobj=out, mode="wb") as dst:
                    shutil.copyfileobj(src, dst)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, raw + ".gz")             # a reader never sees half a trace
            os.unlink(raw)
        self.tr_file = self.tr_id = None

    def _emit(self, kind, rec):
        if kind == "load_marker":
            self.loads.marker(rec["t"], rec["tools"])
            append_line(os.path.join(self.out, "events.jsonl"), {"t": rec["t"], "kind": "load", "tools": rec["tools"]})
        elif kind == "event":
            append_line(os.path.join(self.out, "events.jsonl"), rec)
        elif kind == "job_open":
            p = read_json(self.profile) if self.profile else None
            z = None
            if p:
                z = {"offset": [p.get("workOffsetX"), p.get("workOffsetY"), p.get("workOffsetZ")],
                     "bitsetter": bool(p.get("bitSetterEnabled")), "read_at": time.time(),
                     "source": "profile at job start"}
            self.zero[rec["id"]] = z
            write_atomic(os.path.join(self.out, "open.json"), json.dumps({"id": rec["id"], "start": rec["t"]}))
        elif kind == "job":
            self._job(rec)
        elif kind == "job_amend":
            append_line(os.path.join(self.out, "jobs.jsonl"), dict(rec, amend=True))

    def _job(self, rec):
        rec["zero"] = self.zero.pop(rec["id"], None)
        rec["file_load"] = self.loads.for_job(rec["start"], rec["id"])
        rec["source"] = self.source
        rec["v"] = VERSION
        if self.tr_id == rec["id"]:
            self._trace_close(rec["id"])
        append_line(os.path.join(self.out, "jobs.jsonl"), rec)
        try:
            os.unlink(os.path.join(self.out, "open.json"))
        except OSError:
            pass
        self.n_jobs += 1

    # -- input
    def feed(self, t, boot, src, msg):
        self.seg.feed(t, boot, src, msg)

    def tick(self, now, jt=None):
        self.loads.poll(now, jt)

    # -- persistence
    def checkpoint(self):
        off = None
        if self.tr_file is not None:
            self.tr_file.flush()
            off = self.tr_file.tell()
        write_atomic(os.path.join(self.out, "state.json"), json.dumps({
            "v": VERSION, "cursor": self.cursor, "seg": self.seg.s, "loads": self.loads.state(), "zero": self.zero,
            "trace_id": self.tr_id, "trace_off": off, "saved": time.time()}))

    def restore(self):
        st = read_json(os.path.join(self.out, "state.json"))
        if not st or st.get("v") != VERSION:
            return None
        self.seg.s = st["seg"]
        self.loads.restore(st.get("loads") or {})
        self.zero = st.get("zero") or {}
        if st.get("trace_id"):
            raw = os.path.join(self.out, "trace", st["trace_id"] + ".csv")
            off = st.get("trace_off") or 0
            try:
                if os.path.exists(raw + ".gz"):
                    # the job finished and its trace was packed after this state was saved: the
                    # journal will replay its ending, and the finished trace must stay as it is
                    self.tr_done = st["trace_id"]
                    if os.path.exists(raw):
                        os.unlink(raw)
                else:
                    if os.path.exists(raw) and os.path.getsize(raw) >= off:
                        with open(raw, "r+") as f:
                            f.truncate(off)              # drop the points written after the save; they come again
                    self.tr_id, self.tr_file = st["trace_id"], open(raw, "a")
            except OSError:
                pass
        self.cursor = st.get("cursor")
        return st


# ---- modes ------------------------------------------------------------------------------------
def follow():
    os.makedirs(STATE_DIR, exist_ok=True)
    cap = Capture(STATE_DIR)
    st = cap.restore()
    if st and cap.cursor:
        extra = ["-f", "--after-cursor", cap.cursor]
        log("resuming after the saved journal position (state saved %s)" % time.strftime("%m-%d %H:%M:%S", time.localtime(st["saved"])))
    else:
        extra = ["-f", "--lines=0"]
        cap.loads.start(time.time())
        log("first start: following from now")
    errlog = open(os.path.join(STATE_DIR, "journalctl.err"), "w")     # a file, not a pipe nobody drains
    proc = subprocess.Popen(journal_cmd(extra), stdout=subprocess.PIPE, stderr=errlog)
    time.sleep(1.0)
    if proc.poll() is not None and st:
        # a malformed saved position: resume by time and say so
        log("journal refused the saved position; resuming by time")
        since = "@%d" % int(cap.seg.s.get("last_t") or time.time())
        if cap.seg.s.get("job"):
            cap.seg.s["job"]["partial"] = True
        proc = subprocess.Popen(journal_cmd(["-f", "--since", since]), stdout=subprocess.PIPE, stderr=errlog)
    saved_t = cap.seg.s.get("last_t") if st else None
    fd = proc.stdout.fileno()
    os.set_blocking(fd, False)
    buf = b""
    last_ck = last_hb = last_prune = 0.0
    last_line_t = None
    jobs_at_ck = cap.n_jobs
    while True:
        now = time.time()
        r, _, _ = select.select([fd], [], [], 1.0)
        if r:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                log("journalctl ended (exit %s); exiting so systemd restarts the service" % proc.poll())
                cap.checkpoint()
                return 1
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                d = decode(raw)
                if d is None:
                    continue
                if saved_t is not None:
                    # journalctl does not refuse a position the journal has since dropped: it starts at
                    # the oldest line it still has. If the first line is far from where we stopped, the
                    # place was lost; an open job cannot be carried across that.
                    if d[0] - saved_t > LOST_S and cap.seg.s.get("job"):
                        log("the journal no longer holds the saved position (%.0f s jump); closing the open job" % (d[0] - saved_t))
                        cap.seg.s["job"]["partial"] = True
                        cap.seg._close(saved_t, "unmarked", "the log service lost its place in the journal")
                    saved_t = None
                cap.feed(d[0], d[1], d[2], d[3])
                cap.cursor = d[4] or cap.cursor
                last_line_t = d[0]
        now = time.time()
        cap.tick(now, last_line_t)
        if now - last_ck >= CHECKPOINT_S or cap.n_jobs != jobs_at_ck:
            cap.checkpoint()
            last_ck, jobs_at_ck = now, cap.n_jobs
        if now - last_hb >= HEARTBEAT_S:
            job = cap.seg.s.get("job")
            write_atomic(os.path.join(STATE_DIR, "heartbeat"), json.dumps({
                "t": now, "pid": os.getpid(), "v": VERSION, "last_line_t": last_line_t,
                "open_job": job["id"] if job else None, "jobs_written": cap.n_jobs,
                "archive_bytes": getattr(cap, "_asize", None)}))
            last_hb = now
        if now - last_prune >= 86400:
            try:
                n = cap.archive.prune(os.path.join(STATE_DIR, "acks.txt"))
                cap._asize = cap.archive.size()
                if n:
                    log("pruned %d acknowledged copies older than %d days" % (n, KEEP_DAYS))
                if cap._asize > ARCHIVE_CAP:
                    log("archive is %.1f GB, over the %d GB mark" % (cap._asize / 1024.0 ** 3, ARCHIVE_CAP // 1024 ** 3))
            except OSError as exc:
                log("prune failed: %s" % exc)
            last_prune = now


def replay(lines, out, live_loads=False, xbel=XBEL, global_json=GLOBAL_JSON, profile=None, source="replay",
           on_time=None):
    """Feed saved lines through the same Capture the service uses."""
    os.makedirs(out, exist_ok=True)
    if live_loads:
        cap = Capture(out, LiveLoads, profile=profile, source=source, global_json=global_json, xbel=xbel)
    else:
        cap = Capture(out, BackfillLoads, profile=profile, source=source, xbel=xbel)
    first = True
    t = None
    for (t, boot, src, msg) in lines:
        if first:
            cap.loads.start(t)
            first = False
        if on_time:
            on_time(cap, t)
        cap.feed(t, boot, src, msg)
        cap.tick(t, t)
    if t is not None:
        cap.tick(t + CONFIRM_S + 5, t + CONFIRM_S + 5)
    cap.seg.finish()
    cap._trace_close(None)
    return cap


def journal_lines(extra):
    proc = subprocess.Popen(journal_cmd(extra), stdout=subprocess.PIPE)
    for raw in proc.stdout:
        d = decode(raw)
        if d is not None:
            yield d[0], d[1], d[2], d[3]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--follow", action="store_true")
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--replay", nargs="+")
    ap.add_argument("--export", nargs=2, metavar=("SINCE", "UNTIL"))
    ap.add_argument("--out")
    ap.add_argument("--until")
    ap.add_argument("--xbel", default=XBEL)
    ap.add_argument("--global-json", default=GLOBAL_JSON)
    ap.add_argument("--profile", help="replay only: a saved copy of the machine profile, for the work zero")
    ap.add_argument("--live-loads", action="store_true")
    a = ap.parse_args()
    if a.follow:
        return follow()
    if a.export:
        for (t, boot, src, msg) in journal_lines(["--since", a.export[0], "--until", a.export[1]]):
            sys.stdout.write("%d\t%s\t%s\t%s\n" % (round(t * 1e6), boot, src, msg))
        return 0
    if not a.out:
        ap.error("--out is required")
    if a.backfill:
        extra = ["--until", a.until] if a.until else []
        cap = replay(journal_lines(extra), a.out, xbel=a.xbel, source="backfill")
        # the stored work zero as it stands now: it speaks for the newest job only, and the Mini says so
        p = read_json(PROFILE)
        if p:
            keys = ("workOffsetX", "workOffsetY", "workOffsetZ", "bitSetterEnabled", "bitSetterX", "bitSetterY")
            write_atomic(os.path.join(os.path.dirname(os.path.abspath(a.out)), "profile-at-backfill.json"),
                         json.dumps({"t": time.time(), "mtime": os.path.getmtime(PROFILE), "profile": {k: p.get(k) for k in keys}}))
    elif a.replay:
        def lines():
            for p in a.replay:
                for row in cm_segment.read_tsv(p):
                    yield row
        cap = replay(lines(), a.out, live_loads=a.live_loads, xbel=a.xbel, global_json=a.global_json,
                     profile=a.profile)
    else:
        ap.error("pick a mode")
    log("%d jobs written to %s" % (cap.n_jobs, a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
