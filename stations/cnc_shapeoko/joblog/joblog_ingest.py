#!/usr/bin/python3
"""joblog_ingest: the Mini's half of the CNC job log. Spec: specs/2026-12-07-cnc-job-log.md.

Every run (launchd job com.jared.cnc-joblog, twice an hour):
  1. pull the station's records, traces and archived files (rsync over ssh, alias cnc-station-02);
  2. check each archived file's hash and send the station the list of those held here;
  3. for each job: read the file's own header, check the file against the machine's trace,
     draw the toolpath, gather the evidence for who ran it, join the timetable, compute flags;
  4. write db/jobs.json and db/img/<id>.svg, which the status board's /board/cnc page reads;
  5. on the first run after 05:30 on a school day, write one line for the 06:25 brief
     (~/.claude/state/brief-extras.md), or nothing if the machine sat idle.

It texts nobody. Its own health is state/last-run.json, which job-health.py reads; a station
that has been unreachable for a whole school day, or a capture service that has stopped,
becomes one brief line.

  joblog_ingest.py                 one full run
  joblog_ingest.py --no-pull       re-read what is already here (after a code change)
  joblog_ingest.py --brief-line    print the brief line as it would read now, write nothing
  joblog_ingest.py --date D        with --brief-line: as if today were D (YYYY-MM-DD)

Runs under /usr/bin/python3 (3.9). Standard library only.
"""
import argparse
import csv
import datetime
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gcode_view as gv  # noqa: E402

HOME = os.path.expanduser("~")
DATA = os.environ.get("CNC_JOBLOG_DATA") or os.path.join(HOME, "services/cnc-joblog/data")
STATION = os.path.join(DATA, "station")
DB = os.path.join(DATA, "db")
STATE = os.path.join(DATA, "state")
HOST = os.environ.get("CM_STATION") or "cnc-station-02"
REMOTE = "/var/lib/cm-joblog/"
FAB = os.environ.get("FABRICATION_REPO") or os.path.join(HOME, "projects/fabrication")
FEEDS = os.path.join(FAB, "stations/cnc_shapeoko/feeds/feeds_library.csv")
GCAL = os.path.join(HOME, "labnode-scripts/gcal.py")
BREW_PY = "/opt/homebrew/bin/python3"
EXTRAS = os.path.join(HOME, ".claude/state/brief-extras.md")
COURSES = {"4962": "AI Frontiers", "4951": "3D Studio 1", "5074": "3D Studio 2", "5067": "Art & Technology",
           "4936": "Computer Coding Studio"}
CODE_V = 18                      # bump to redo every job's enrichment
IN = 25.4
FAR = 1.5                       # a feed or depth this many times the library's is "far outside"
JOB_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-z]{1,8}$")      # the only shape of ID that may reach a file name
HOLD_FLAG_S = 300
HOLD_SPINDLE_S = 60             # a pause with the spindle on is flagged from this length; shorter ones stay in the pause table
GRACE_S = 600                   # a job this close to a class period counts as in it (passing time, setting up)
TOOL_AFTER_S = 2 * 3600         # a tool reading counts as "after the stop" only this soon after it
TOOL_DELTA = 0.3                # mm: a BitSetter reading that moves this much is a different length
CLASS_NAMES = {"Industrial Arts": "3D Studio 1", "Advanced Industrial Arts": "3D Studio 2",
               "Art and Technology": "Art & Technology"}     # the calendar's titles -> the names used everywhere else
CLUB = re.compile(r"\b(club|robotics|makers?|innovation commons|open (shop|lab|studio))\b", re.I)

OUTCOME = {"ran_to_end": "ran to the end", "stopped_on_screen": "stopped on screen",
           "hold_never_resumed": "paused, never resumed", "alarm": "alarm", "limit_or_door": "limit or door",
           "usb_drop": "USB dropped", "controller_reset": "controller reset", "power_lost": "power lost",
           "app_closed": "application closed", "ended_unmarked": "ended, no stop logged", "open": "running now"}
ENDED = {"program_end": "end of program", "stopped_on_screen": "stop on screen", "controller_reset": "controller reset or machine power cycle",
         "alarm": "alarm", "usb_drop": "USB drop", "serial_closed": "serial port closed", "power_lost": "computer restarted",
         "app_closed": "application closed", "unmarked": "nothing logged", "open": "still running"}


def log(msg):
    sys.stderr.write("%s cnc-joblog: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def read_lines(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def local(t):
    return datetime.datetime.fromtimestamp(t)


def hm(t):
    return local(t).strftime("%H:%M")


def dur(s):
    s = int(round(s))
    if s < 90:
        return "%d s" % s
    if s < 5400:
        return "%d min" % round(s / 60.0)
    return "%d h %02d min" % (s // 3600, (s % 3600) // 60)


# ---- 1 and 2: pull, verify, acknowledge -------------------------------------------------------
def pull():
    """Returns (reachable, error text or None). An unreachable station is a fact, not a failure."""
    os.makedirs(STATION, exist_ok=True)
    # -rt, not -a: regular files and their times only. The station's state directory belongs to the
    # console's desktop user, so a symlink planted there must never be copied, let alone followed.
    cmd = ["/usr/bin/rsync", "-rt", "--timeout=30", "--exclude", "state.json*", "--exclude", "*.tmp", "--exclude", "journalctl.err",
           "--exclude", ".incoming-*", "--exclude", "acks.txt", "-e", "/usr/bin/ssh", HOST + ":" + REMOTE, STATION + "/"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return False, "rsync ran past ten minutes"
    if r.returncode != 0:
        return False, (r.stderr.strip().splitlines() or ["rsync exit %d" % r.returncode])[-1][:200]
    return True, None


def archive_dirs():
    return [os.path.join(STATION, "archive"), os.path.join(STATION, "backfill", "archive")]


def archived(sha):
    """Path of the copy held here, or None."""
    if not sha or not re.match(r"^[0-9a-f]{64}$", sha):
        return None
    for d in archive_dirs():
        p = os.path.join(d, sha, "data")
        if os.path.isfile(p) and not os.path.islink(p) and not os.path.islink(os.path.dirname(p)):
            return p
    return None


def acknowledge(push=True):
    """Hash every copy held here; tell the station which ones it may prune when they are old."""
    seen = read_json(os.path.join(STATE, "verified.json"), {})
    good = []
    for d in archive_dirs():
        if not os.path.isdir(d):
            continue
        for sha in sorted(os.listdir(d)):
            p = os.path.join(d, sha, "data")
            if not re.match(r"^[0-9a-f]{64}$", sha) or not os.path.isfile(p) or os.path.islink(p):
                continue
            st = os.stat(p)
            key = "%d:%d" % (st.st_size, int(st.st_mtime))
            if seen.get(sha) != key:
                h = hashlib.sha256()
                with open(p, "rb") as f:
                    for buf in iter(lambda: f.read(1 << 20), b""):
                        h.update(buf)
                if h.hexdigest() != sha:
                    log("copy of %s does not match its hash; not acknowledged" % sha[:12])
                    continue
                seen[sha] = key
            good.append(sha)
    write_json(os.path.join(STATE, "verified.json"), seen)
    acks = os.path.join(STATE, "acks.txt")
    with open(acks, "w") as f:
        f.write("\n".join(sorted(set(good))) + "\n")
    if push:
        try:
            subprocess.run(["/usr/bin/rsync", "--timeout=30", "-e", "/usr/bin/ssh", acks, HOST + ":" + REMOTE + "acks.txt"],
                           capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            pass
    return len(set(good))


# ---- the timetable --------------------------------------------------------------------------
def timetable(day):
    """[{start, end, title, cal, kind}] for one date, from gcal.py (all four availability calendars)."""
    cache = os.path.join(STATE, "timetable", day + ".json")
    c = read_json(cache)
    today = datetime.date.today().isoformat()
    if c is not None and (day < today or time.time() - c.get("read_at", 0) < 6 * 3600):
        return c["events"]
    try:
        out = subprocess.run([BREW_PY, GCAL, "agenda", "--date", day, "--days", "1", "--availability"],
                             capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise OSError(out.stderr.strip()[-200:])
    except (OSError, subprocess.SubprocessError) as exc:
        log("timetable for %s unreadable: %s" % (day, exc))
        return c["events"] if c else None
    ev = []
    for line in out.stdout.splitlines():
        m = re.match(r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d)-(\d\d:\d\d) (.+?)\s{2,}(.+?)\s+\[[^\]]*\]\s*$", line)
        if not m or m.group(1) != day:
            continue
        cal, title = m.group(4).strip(), m.group(5).strip()
        kind = "class" if cal == "All Classes" else ("club" if CLUB.search(title) else "other")
        ev.append({"start": m.group(2), "end": m.group(3), "title": title, "cal": cal, "kind": kind})
    write_json(cache, {"read_at": time.time(), "events": ev})
    return ev


def when_of(t, t_end=None):
    """Which class period or club time a job fell in: any overlap counts, with GRACE_S either side."""
    day = local(t).strftime("%Y-%m-%d")
    ev = timetable(day)
    if ev is None:
        return {"kind": "unknown", "text": "timetable not readable", "in_session": None}
    clock = hm(t)
    lo, hi = hm(t - GRACE_S), hm((t_end or t) + GRACE_S)
    if local(t - GRACE_S).date() != local(t).date():
        lo = "00:00"
    if local((t_end or t) + GRACE_S).date() != local(t).date():
        hi = "23:59"
    for kind in ("class", "club"):
        inside = [e for e in ev if e["kind"] == kind and e["start"] < hi and lo < e["end"]]
        if inside:
            names = sorted(set(CLASS_NAMES.get(e["title"], e["title"]) for e in inside))
            titles = "3D Studio 1 + 2" if names == ["3D Studio 1", "3D Studio 2"] else " + ".join(names)
            return {"kind": kind, "text": "%s, %s to %s" % (titles, inside[0]["start"], inside[0]["end"]),
                    "titles": titles, "in_session": True}
    classes = [e for e in ev if e["kind"] == "class"]
    if not classes:
        return {"kind": "outside", "text": "no classes that day (%s)" % local(t).strftime("%A"), "in_session": False,
                "school_day": False}
    before = [e for e in classes if e["end"] <= clock]
    after = [e for e in classes if e["start"] > clock]

    def mins(a, b):
        return (int(b[:2]) * 60 + int(b[3:])) - (int(a[:2]) * 60 + int(a[3:]))
    last = max(before, key=lambda e: e["end"]) if before else None
    first = min(after, key=lambda e: e["start"]) if after else None
    if last and (not first or mins(last["end"], clock) <= mins(clock, first["start"])):
        txt = "%s after %s ended" % (dur(mins(last["end"], clock) * 60), CLASS_NAMES.get(last["title"], last["title"]))
    else:
        txt = "%s before %s" % (dur(mins(clock, first["start"]) * 60), CLASS_NAMES.get(first["title"], first["title"]))
    return {"kind": "outside", "text": "outside class time: " + txt, "in_session": False, "school_day": True}


def school_day(day):
    ev = timetable(day)
    return bool(ev) and any(e["kind"] == "class" for e in ev)


# ---- the roster (evidence only) ----------------------------------------------------------------
def roster():
    """[{name, first, last, course, section}] from Canvas, cached a week. Empty if Canvas is unreachable."""
    cache = os.path.join(STATE, "roster.json")
    c = read_json(cache)
    if c and time.time() - c.get("read_at", 0) < 7 * 86400:
        return c["students"]
    env = {}
    try:
        with open(os.path.join(HOME, ".env")) as f:
            for line in f:
                m = re.match(r"^\s*(?:export\s+)?(CANVAS_API_TOKEN|CANVAS_BASE_URL)\s*=\s*['\"]?([^'\"\n]+)", line)
                if m:
                    env[m.group(1)] = m.group(2).strip()
    except OSError:
        pass
    if "CANVAS_API_TOKEN" not in env:
        return c["students"] if c else []
    base = env.get("CANVAS_BASE_URL", "https://brophyprep.instructure.com").rstrip("/")
    students = []
    try:
        for cid, cname in COURSES.items():
            secs = {}
            url = "%s/api/v1/courses/%s/sections?per_page=100" % (base, cid)
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + env["CANVAS_API_TOKEN"]})
            for s in json.load(urllib.request.urlopen(req, timeout=30)):
                secs[s["id"]] = s.get("name") or ""
            page = 1
            while page < 10:
                url = ("%s/api/v1/courses/%s/users?enrollment_type[]=student&include[]=enrollments&per_page=100&page=%d"
                       % (base, cid, page))
                req = urllib.request.Request(url, headers={"Authorization": "Bearer " + env["CANVAS_API_TOKEN"]})
                rows = json.load(urllib.request.urlopen(req, timeout=30))
                for u in rows:
                    sn = u.get("sortable_name") or u.get("name") or ""
                    last, _, first = sn.partition(",")
                    sec = ""
                    for e in u.get("enrollments") or []:
                        if str(e.get("course_id")) == cid and e.get("course_section_id") in secs:
                            sec = secs[e["course_section_id"]]
                    students.append({"name": u.get("name") or sn, "first": first.strip().split(" ")[0], "last": last.strip(),
                                     "course": cname, "section": sec})
                if len(rows) < 100:
                    break
                page += 1
    except Exception as exc:            # Canvas down is not this job's failure
        log("roster not refreshed: %s" % exc.__class__.__name__)
        return c["students"] if c else []
    write_json(cache, {"read_at": time.time(), "students": students})
    return students


GENERIC = set("home jared gcode media downloads documents desktop macbook etch final new thing part drawing check outline "
              "air lid cut test copy untitled design file project fins fiber fiberglass blank recut circle block small big "
              "other number drill alignment trace finish depth through pockets outlines spots resume mark marks coupon "
              "flattening flatten strat yoyo engrave drag patch region left right pre mcfly prototype workbench".split())


def words(text):
    """The words of a file or folder name: split on anything that is not a letter and on case
    changes (BigCircleBlock -> big, circle, block), lower case."""
    out = set()
    for chunk in re.split(r"[^A-Za-z]+", text or ""):
        for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", chunk):
            out.add(w.lower())
    return out


def who_evidence(fl, facts, when, students, before=None, start=None):
    """A list of {what, strength}. Strength: strong lead, lead, weak. Never a statement of who."""
    ev = []
    path = (fl or {}).get("path") or ""
    name = (fl or {}).get("name") or ""
    if path:
        folder = os.path.basename(os.path.dirname(path))
        tok_file, tok_folder = words(os.path.splitext(name)[0]), words(folder)
        hits = {}
        for s in students:
            for part, kind in ((s["last"], "last"), (s["first"], "first")):
                p = re.sub(r"[^a-z]", "", part.lower())
                if len(p) >= 4 and p not in GENERIC:
                    for where, toks in (("file", tok_file), ("folder", tok_folder)):
                        if p in toks:                  # a whole word, never a piece of one ("book" is not in "macbook")
                            hits.setdefault((p, kind, where), set()).add((s["name"], s["course"], s["section"]))
                            break
        for (p, kind, where), who in sorted(hits.items(), key=lambda kv: (kv[0][1] != "last", len(kv[1]))):
            people = sorted(who)
            names = sorted(set(w[0] for w in people))
            if len(names) == 1:
                courses = ", ".join(sorted(set((w[1] + (" " + w[2].split(" ")[0] if w[2] else "")).strip() for w in people)))
                ev.append({"what": "the %s name contains \u201c%s\u201d, the %s name of one student on the rosters: %s (%s). It says whose part it is, not who pressed start"
                                   % (where, p, kind, names[0], courses),
                           "strength": "strong lead" if kind == "last" else "lead", "name": names[0], "where": where})
            else:
                ev.append({"what": "the %s name contains \u201c%s\u201d, a %s name shared by %d students on the rosters (%s)"
                                   % (where, p, kind, len(names), ", ".join(names[:4]) + (" and others" if len(names) > 4 else "")),
                           "strength": "weak"})
        if path.startswith("/home/jared/gcode/") or path.startswith("/home/jared/Downloads/"):
            ev.append({"what": "the file was on the station's own disk, in %s" % (
                "~/gcode, where programs sent from the Mini are put" if "/gcode/" in path else "~/Downloads, where files fetched at the console land"),
                "strength": "weak"})
    dev = ((fl or {}).get("file") or {}).get("device")
    if dev:
        ev.append({"what": "loaded from USB stick %s (label %s, serial %s)" % (dev.get("uuid") or "?", dev.get("label") or "none", dev.get("serial") or "?"),
                   "strength": "weak"})
    elif path.startswith("/media/"):
        parts = path.split("/")
        ev.append({"what": "loaded from USB stick %s" % (parts[3] if len(parts) > 3 else "?"), "strength": "weak"})
    elif not path and before and start:
        for st in (before.get("sticks") or [])[-1:]:
            ev.append({"what": "USB stick %s went in %s before the start" % (os.path.basename(st.get("mount") or "") or "?", dur(start - st["t"])),
                       "strength": "weak"})
    if facts:
        if facts.get("author"):
            ev.append({"what": "the file's own author field: %s" % facts["author"][:80], "strength": "lead"})
        if facts.get("made_on"):
            ev.append({"what": "drawn in Carbide Create on %s" % ("a Mac" if "Mac" in facts["made_on"] else ("Windows" if "Win" in facts["made_on"] else facts["made_on"][:40])),
                       "strength": "weak"})
    if when and when.get("kind") in ("class", "club"):
        ev.append({"what": "ran during %s" % when["text"], "strength": "weak"})
    elif when and when.get("kind") == "outside":
        ev.append({"what": when["text"], "strength": "weak"})
    return ev


# ---- the feeds library -------------------------------------------------------------------------
def mat_class(s):
    s = (s or "").lower()
    for key, words in (("mdf", ("mdf",)), ("aluminum", ("alumin",)), ("plywood", ("ply", "birch")),
                       ("hardwood", ("hardwood", "hard wood", "oak", "maple", "ash", "walnut", "cherry")),
                       ("softwood", ("softwood", "soft wood", "pine", "cedar", "fir")),
                       ("plastic", ("plastic", "acrylic", "hdpe", "delrin", "polycarb")), ("foam", ("foam",))):
        if any(w in s for w in words):
            return key
    return None


def feeds_library():
    rows = []
    try:
        with open(FEEDS, newline="") as f:
            for r in csv.DictReader(f):
                try:
                    dia = float(r["tool_diameter_mm"])
                    feed = float(r["feed_mm_min"])
                except (ValueError, KeyError):
                    continue

                def num(v):
                    try:
                        return float(v)
                    except (ValueError, TypeError):
                        return None
                rows.append({"id": r["row_id"], "status": r["status"], "dia": dia, "mat": mat_class(r["material"]),
                             "material": r["material"], "op": r["operation"], "feed": feed,
                             "plunge": num(r.get("plunge_feed_mm_min")), "doc": num(r.get("doc_mm")),
                             "tool": r["tool_description"][:60]})
    except OSError:
        return None
    return rows


def feed_check(facts, lib):
    """Compare what the file asks for with the feeds library. Returns {"state", "rows", "over"}.
    state: "checked", or the plain reason nothing could be checked. A missing material is unknown."""
    if not facts:
        return {"state": "no file to read", "rows": [], "over": []}
    if lib is None:
        return {"state": "feeds library not readable", "rows": [], "over": []}
    mat = mat_class(facts.get("material"))
    asks = []
    if facts["kind"] == "c2d":
        for tp in facts["toolpaths"]:
            if tp["enabled"] and tp["diameter_mm"]:
                asks.append({"what": tp["name"], "dia": tp["diameter_mm"], "feed": tp["feed"], "plunge": tp["plunge"],
                             "doc": tp["stepdown"], "tool": "#%s" % tp["tool_number"]})
    else:
        dias = [t["diameter_mm"] for t in facts["tools"] if t.get("diameter_mm")]
        if dias and facts["feeds_cut"]:
            asks.append({"what": "program", "dia": dias[0], "feed": float(facts["feeds_cut"][0][0]),
                         "plunge": float(facts["feeds_plunge"][0][0]) if facts["feeds_plunge"] else None,
                         "doc": max(facts["depth_steps"]) if facts["depth_steps"] else None, "tool": facts["tools"][0].get("text")})
    if not asks:
        return {"state": "the file names no tool diameter", "rows": [], "over": []}
    if not facts.get("material"):
        return {"state": "the file names no material", "rows": [], "over": []}
    if mat is None:
        return {"state": "material \u201c%s\u201d is not one the library knows" % facts["material"][:40], "rows": [], "over": []}
    out, over, any_row = [], [], False
    for a in asks:
        rows = [r for r in lib if abs(r["dia"] - a["dia"]) < 0.06 and r["mat"] == mat and r["status"] in ("active", "candidate")]
        if not rows:
            out.append(dict(a, limit=None, note="no library row for a %.3g mm cutter in %s" % (a["dia"], mat)))
            continue
        any_row = True
        lim = {"feed": max(r["feed"] for r in rows), "plunge": max([r["plunge"] for r in rows if r["plunge"]] or [0]) or None,
               "doc": max([r["doc"] for r in rows if r["doc"]] or [0]) or None, "ids": [r["id"] for r in rows][:4]}
        out.append(dict(a, limit=lim))
        for key, label in (("feed", "feed"), ("plunge", "plunge"), ("doc", "depth per pass")):
            if a.get(key) and lim.get(key) and a[key] > FAR * lim[key]:
                over.append("%s %s %.0f against the library's %.0f (%s, %.3g mm cutter, %s)"
                            % (a["what"], label, a[key], lim[key], "mm/min" if key != "doc" else "mm", a["dia"], mat)
                            if key != "doc" else
                            "%s depth per pass %.1f mm against the library's %.1f mm (%.3g mm cutter, %s)"
                            % (a["what"], a[key], lim[key], a["dia"], mat))
    return {"state": "checked" if any_row else "no library row for this tool and material", "rows": out, "over": over,
            "material_class": mat}


# ---- 3: one job --------------------------------------------------------------------------------
def fold_zeroing(zs):
    """Probing a corner logs several lines a minute: one entry per kind per minute, with a count."""
    out = []
    for z in zs:
        at = hm(z["t"])
        if out and out[-1]["at"] == at and out[-1]["kind"] == z["kind"]:
            out[-1]["n"] += 1
        else:
            out.append({"at": at, "kind": z["kind"], "n": 1})
    return out


def src_dir(job):
    return os.path.join(STATION, "backfill") if job.get("source") == "backfill" else STATION


def file_facts(path, name):
    ext = os.path.splitext(name or "")[1].lower()
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        if head.startswith(b"SQLite format 3"):
            return gv.read_c2d(path), None
        if ext in (".dxf", ".svg", ".stl", ".png", ".jpg", ".pdf"):
            return None, None
        with open(path, "r", errors="replace") as f:
            text = f.read(60 * 1024 * 1024)
        g = gv.parse_gcode(text)
        if not g["moves"]:
            return None, None
        return gv.gcode_facts(g), g
    except Exception as exc:                 # a student's file can be anything; say so and carry on
        log("could not read %s: %s" % (path, exc.__class__.__name__))
        return None, None


def enrich(job, students, lib, profile_now, totals, with_trace=True):
    fl = job.get("file_load") or {}
    f = fl.get("file") or {}
    sha = f.get("sha256")
    path = archived(sha)
    name = fl.get("name")
    e = {"id": job["id"], "start": job["start"], "end": job["end"], "day": local(job["start"]).strftime("%Y-%m-%d"),
         "start_hm": hm(job["start"]), "end_hm": hm(job["end"]), "duration_s": job["duration_s"], "duration": dur(job["duration_s"]),
         "outcome": job["outcome"], "outcome_text": OUTCOME.get(job["outcome"], job["outcome"]),
         "ended_by": job["ended_by"], "ended_by_text": ENDED.get(job["ended_by"], job["ended_by"]), "detail": job.get("detail") or "",
         "alarm_code": job.get("alarm_code"), "max_ln": job.get("max_ln"), "source": job.get("source"),
         "partial": job.get("partial"), "run_s": job.get("run_s"), "hold_s": job.get("hold_s"), "wait_s": job.get("wait_s"),
         "overrides": job.get("overrides") or [], "feed_max": job.get("feed_max"),
         "feeds_steady": job.get("feeds_steady") or [], "spindle": sorted(int(k) for k in (job.get("spindle") or {})),
         "spindle_s": job.get("spindle") or {}, "idle_spindle_s": job.get("idle_spindle_s") or 0,
         "tool_changes": job.get("tool_changes") or [], "tool_change_open": bool(job.get("tool_change_open")),
         "measurements": job.get("measurements") or [], "sticks_out": job.get("sticks_out") or [],
         "n_motion": job.get("n_motion"), "trace_n": job.get("trace_n"), "waiting_at_end_s": job.get("waiting_at_end_s") or 0}
    e["holds"] = [{"at": hm(h["t"]), "t": h["t"], "s": h["s"], "length": dur(h["s"]), "ln": h.get("ln"), "rpm": h.get("rpm") or 0,
                   "spindle_on": bool(h.get("spindle_on")), "ended": ENDED.get(h.get("ended"), h.get("ended")),
                   "kind": h.get("kind"), "pos": h.get("pos")} for h in job.get("holds") or []]
    b = job.get("before") or {}
    e["before"] = {"gap_s": (job["start"] - b["since"]) if b.get("since") else None, "app_start": b.get("app_start"),
                   "homing": len(b.get("homing") or []), "jog_s": round(b.get("jog_s") or 0), "idle_spindle_s": round(b.get("idle_spindle_s") or 0),
                   "alarms": b.get("alarms") or [], "zeroing": fold_zeroing(b.get("zeroing") or []),
                   "measurements": [{"at": hm(m["t"]), "t": m["t"], "z": m["z"]} for m in b.get("measurements") or []],
                   "loads": [hm(t) for t in b.get("loads") or []],
                   "sticks": [{"at": hm(s["t"]) if local(s["t"]).date() == local(job["start"]).date() else local(s["t"]).strftime("%a %-d %b %H:%M"),
                               "mount": s.get("mount"), "usb_serial": s.get("usb_serial")} for s in (b.get("sticks") or [])[-1:]]}

    # the file, and how sure
    facts, g = (file_facts(path, name) if path else (None, None))
    file = {"name": name, "path": fl.get("path"), "sha256": sha, "held": bool(path), "size": f.get("size"), "lines": f.get("lines"),
            "mtime": f.get("mtime"), "device": f.get("device"), "loaded_at": fl.get("t"), "reused": fl.get("reused") or 0,
            "sources": fl.get("sources") or [], "companions": f.get("companions") or [], "candidates": fl.get("candidates") or [],
            "changed_since_load": bool(f.get("changed_since_load")), "kind": (facts or {}).get("kind")}
    notes = []
    if not fl or not name:
        strength = "candidate" if file["candidates"] else "unidentified"
        notes.append("no record of which file was loaded" + (
            "; files whose first and last load times bracket this one: " + ", ".join(file["candidates"]) if file["candidates"] else ""))
    else:
        both = len(file["sources"]) >= 2
        if fl.get("backfill"):
            x = fl.get("xbel") or {}
            notes.append("named by one record: the desktop's recent-files list gives this file's %s load as the same seconds the journal logged a load"
                         % ("last" if x.get("which") == "modified" else "first"))
            strength = "one record"
        elif fl.get("initial"):
            notes.append("loaded before the log service started; taken from Carbide Motion's own setting" + (" and the recent-files list" if both else ""))
            strength = "named" if both else "one record"
        elif fl.get("confirmed") and both:
            notes.append("Carbide Motion's own setting and the recent-files list both named it, and the journal logged the load")
            strength = "named"
        else:
            notes.append("name taken from %s alone" % " and ".join(s.replace("_", " ") for s in file["sources"]) + ("" if fl.get("confirmed") else "; the journal logged no load line"))
            strength = "one record"
        if f.get("missing"):
            notes.append({"FileNotFoundError": "the file was no longer there when a copy was attempted (a stick that has left looks like this); the name is all there is",
                          "PermissionError": "the file could not be opened for a copy (permission refused); the name is all there is"}.get(
                              f.get("error"), "the file could not be copied (%s); the name is all there is" % (f.get("error") or "read error")))
        elif not path:
            notes.append("no copy held on the Mini yet")
        if file["changed_since_load"]:
            notes.append("the copy was taken after the run and the file had been saved again since: it may not be what ran")

    # the trace, the fit, the work zero
    tr_path = os.path.join(src_dir(job), "trace", job["id"] + ".csv.gz")
    trace = gv.read_trace(tr_path) if with_trace and os.path.isfile(tr_path) and not os.path.islink(tr_path) else []
    zero = None
    zs = job.get("zero")
    meas = [m["z"] for m in (b.get("measurements") or []) + (job.get("measurements") or [])]
    if zs and zs.get("offset") and None not in zs["offset"]:
        zero = {"xy": [-zs["offset"][0], -zs["offset"][1]], "source": "the stored work zero, read when the job started"}
        if zs.get("bitsetter") and meas:
            zero["z"] = meas[-1] - zs["offset"][2]
    elif profile_now and profile_now.get("use_for") == job["id"]:
        p = profile_now["profile"]
        zero = {"xy": [-p["workOffsetX"], -p["workOffsetY"]], "source": "the stored work zero, read after the fact; nothing was zeroed in between"}
        if p.get("bitSetterEnabled") and meas:
            zero["z"] = meas[-1] - p["workOffsetZ"]
    fitres = None
    if g and trace:
        fitres = gv.fit(trace, g, skip_lns=set(tc.get("ln") for tc in job.get("tool_changes") or []))
        if fitres:
            agree_z = zero is None or zero.get("z") is None or fitres["zero"][2] is None or abs(fitres["zero"][2] - zero["z"]) <= 0.3
            agree_xy = zero is None or (abs(fitres["zero"][0] - zero["xy"][0]) <= 1.0 and abs(fitres["zero"][1] - zero["xy"][1]) <= 1.0)
            if fitres["share"] >= 0.85 and agree_z and agree_xy and strength in ("named", "one record"):
                strength = "verified"
                notes.append("the logged positions follow this file's moves at the logged line numbers (%d%% of %d samples within 0.4 mm)%s"
                             % (round(fitres["share"] * 100), fitres["n"],
                                ", and the work zero that implies matches the stored one" if zero else ""))
            elif fitres["share"] >= 0.85 and not (agree_z and agree_xy):
                notes.append("the moves fit in plan, but only with a work zero %.1f mm from the stored one in Z: a file of the same shape at another depth"
                             % (abs(fitres["zero"][2] - zero["z"]) if zero and zero.get("z") is not None and fitres["zero"][2] is not None else 0))
                strength = "conflict"
            elif fitres["share"] < 0.3 and fitres["n"] >= 300:
                notes.append("the logged positions do not follow this copy (%d%% of %d samples fit): the file was changed after it was loaded, or the check cannot read this program"
                             % (round(fitres["share"] * 100), fitres["n"]))
                strength = "conflict"
            else:
                notes.append("the content check was inconclusive (%d%% of %d samples fit)" % (round(fitres["share"] * 100), fitres["n"]))
            if fitres["share"] >= 0.85 and zero is None and fitres["zero"][2] is not None:
                zero = {"xy": fitres["zero"][:2], "z": fitres["zero"][2], "source": "fitted from this file's moves"}
    elif facts and facts["kind"] == "c2d" and name:
        logged = sorted(set(t[0] for t in fl.get("tools") or []))
        named_tools = sorted(set(t["number"] for t in facts["tools"] if t.get("number") is not None))
        if logged and named_tools:
            if set(logged) <= set(named_tools):
                notes.append("a Carbide Create file: its G-code is stored encrypted, so only the tool can be compared. The journal printed tool %s at load and the file names %s"
                             % (", ".join("#%d" % n for n in logged), ", ".join("#%s" % n for n in named_tools)))
            else:
                notes.append("the journal printed tool %s at load but this file names %s: the copy is not what was loaded"
                             % (", ".join("#%d" % n for n in logged), ", ".join("#%s" % n for n in named_tools)))
                strength = "conflict"
    file["strength"] = strength
    file["strength_text"] = {"verified": "verified against the machine's own trace", "named": "named at load by two records; content not checked",
                             "one record": "named by one record; content not checked", "candidate": "not named; candidates only", "unidentified": "unidentified",
                             "conflict": "name and content disagree"}[strength]
    file["strength_short"] = {"verified": None, "named": None, "one record": "name unverified", "candidate": None, "unidentified": None,
                              "conflict": "name and content disagree"}[strength]
    file["notes"] = notes
    e["file"] = file
    e["facts"] = None
    if facts:
        e["facts"] = {k: v for k, v in facts.items() if k not in ("bbox",)}

    # progress
    total = None
    if g:
        total = g["lines"]
    elif sha and totals.get(sha):
        total = totals[sha]
    e["total_ln"] = total
    e["total_ln_source"] = "the file's line count" if g else ("an earlier complete run of the same file" if total else None)
    # Ln counts from 0 in a G-code file; a Carbide Create total is itself a highest Ln, so no +1 there
    reached = (job["max_ln"] + (1 if g else 0)) if job.get("max_ln") is not None else None
    e["progress"] = round(min(1.0, reached / float(total)), 3) if total and reached is not None else None
    e["reached_line"] = reached
    for h in e["holds"]:
        h["line"] = (h["ln"] + (1 if g else 0)) if h.get("ln") is not None else None
    done = job["outcome"] == "ran_to_end" or (job["outcome"] == "ended_unmarked" and total and (job.get("max_ln") or 0) >= total - 3)
    if done and job["outcome"] != "ran_to_end":
        e["outcome_text"] = "reached the last line"
    if job["outcome"] == "power_lost" and "shut down" in (job.get("detail") or ""):
        e["outcome_text"] = "computer shut down mid-job"
    e["finished"] = bool(done)

    # depth, size, drawing
    tp = gv.travel_plane(trace) if trace else None
    cut_below = None
    if zero and zero.get("z") is not None:
        cut_below = zero["z"] + 0.02
        e["z_zero_source"] = zero["source"]
        if job.get("z_min") is not None:
            e["deepest_mm"] = round(job["z_min"] - zero["z"], 2)
    elif facts and facts["kind"] == "c2d" and facts.get("retract_mm") and tp is not None \
            and job.get("z_min") is not None and job["z_min"] < tp - facts["retract_mm"] - 0.05:
        z0 = tp - facts["retract_mm"]
        cut_below = z0 + 0.02
        e["z_zero_source"] = "the travel height in the trace less the file's retract height"
        if job.get("z_min") is not None:
            e["deepest_mm"] = round(job["z_min"] - z0, 2)
    elif tp is not None:
        cut_below = tp - 0.5
        e["z_zero_source"] = None
        if job.get("z_min") is not None:
            e["below_travel_mm"] = round(tp - job["z_min"], 2)
    stopped = not done and job["outcome"] != "open"
    os.makedirs(os.path.join(DB, "img"), exist_ok=True)
    box = None
    if g and (fitres is None or fitres["share"] >= 0.3 or not trace):
        stop_xy = None
        if stopped and job.get("max_ln"):
            last = [m for m in g["moves"] if m[0] <= job["max_ln"]]
            if last:
                stop_xy = (last[-1][5], last[-1][6])
            if trace and fitres and fitres["share"] >= 0.85:
                pts = [r for r in trace if r[4] is not None]
                if pts:
                    stop_xy = (pts[-1][1] - fitres["zero"][0], pts[-1][2] - fitres["zero"][1])
        svg = gv.svg_from_gcode(g, stop_line=job.get("max_ln") if stopped else None, stop_xy=stop_xy, label="toolpath from the file")
        e["picture"] = "the file's toolpath"
        box = g["bbox"]
    elif trace:
        svg, box = gv.svg_from_trace(trace, cut_below, stop=stopped, label="path the machine logged")
        e["picture"] = "the path the machine logged"
    else:
        svg = gv._svg([], [], None, None)
        e["picture"] = "no trace kept"
    with open(os.path.join(DB, "img", job["id"] + ".svg"), "w") as fh:
        fh.write(svg)
    e["size_mm"] = [round(box[2] - box[0], 1), round(box[3] - box[1], 1)] if box else None

    # tool and material, in the file's own words
    tools, material, stock = [], None, None
    if facts:
        material = facts.get("material")
        if facts["kind"] == "c2d":
            tools = [("#%s (%.4g mm)" % (t["number"], t["diameter_mm"])) if t.get("diameter_mm") else "#%s" % t["number"] for t in facts["tools"]]
            if facts.get("stock"):
                s = facts["stock"]
                stock = "%.4g x %.4g x %.3g in" % (s["x_mm"] / IN, s["y_mm"] / IN, s["z_mm"] / IN)
        else:
            tools = [tool_words(t) for t in facts["tools"]][:3]
            stock = facts.get("stock")
    elif fl.get("tools"):
        tools = ["#%d" % t[0] for t in fl["tools"]]        # the number Carbide Motion printed at load
    e["tool_text"] = ", ".join(tools) if tools else None
    e["material"] = material
    e["stock"] = stock
    cut_feed = e["feeds_steady"][0][0] if e["feeds_steady"] else None
    e["feed_text"] = "%d mm/min (%.0f in/min)" % (cut_feed, cut_feed / IN) if cut_feed else None

    e["when"] = when_of(job["start"], job["end"])
    e["who"] = who_evidence(fl, facts, e["when"], students, b, job["start"])
    e["feed_check"] = feed_check(facts, lib)
    return e


def tool_words(t):
    """A tool comment in a few plain words: "(T1 D=6.35 CR=0 - ZMIN=-18.3 - flat end mill)" -> "6.35 mm flat end mill"."""
    txt = t.get("text") or ""
    tail = txt.split(" - ")[-1].strip() if " - " in txt else ""
    if t.get("diameter_mm") and tail and not re.search(r"[=:]", tail):
        return "%.4g mm %s" % (t["diameter_mm"], tail[:30])
    if t.get("diameter_mm"):
        return "%.4g mm cutter" % t["diameter_mm"]
    return txt if len(txt) <= 32 else txt[:31].rstrip() + "\u2026"


def flags_for(e):
    fl = []
    if not e["finished"] and e["outcome"] != "open":
        at = ""
        if e.get("max_ln"):
            at = " at line %d" % e["reached_line"] + (" of %d (%d%%)" % (e["total_ln"], round(100 * e["progress"])) if e.get("total_ln") and e.get("progress") is not None else "")
        if e["outcome"] in ("alarm", "limit_or_door") and e.get("alarm_code"):
            fl.append({"code": "alarm", "text": "alarm %d (%s)%s" % (e["alarm_code"], e["detail"] or "no text", at), "is_outcome": True})
        else:
            fl.append({"code": "stopped", "text": "%s%s" % (e["outcome_text"], at), "is_outcome": True})
    for h in e["holds"]:
        if h["s"] >= HOLD_FLAG_S:
            fl.append({"code": "hold", "text": "paused %s from %s%s" % (h["length"], h["at"], ", spindle on at {:,} rpm".format(h["rpm"]) if h["spindle_on"] else "")})
            h["flagged"] = True
        elif h["spindle_on"] and h["s"] >= HOLD_SPINDLE_S:
            fl.append({"code": "hold_spindle", "text": "paused %s at %s with the spindle on" % (h["length"], h["at"])})
            h["flagged"] = True
    if e["tool_change_open"]:
        fl.append({"code": "tool_open", "text": "a tool change was started and never finished"})
    elif not e["finished"] and (e.get("waiting_at_end_s") or 0) >= 30:
        fl.append({"code": "tool_open", "text": "ended after %s waiting at a prompt (a tool change left open looks like this)" % dur(e["waiting_at_end_s"])})
    for o in e["feed_check"]["over"]:
        fl.append({"code": "feeds", "text": o})
    for t in e.get("sticks_out") or []:
        fl.append({"code": "stick_out", "text": "USB stick pulled mid-job at %s" % hm(t)})
    if e["when"].get("in_session") is False:
        fl.append({"code": "outside", "text": e["when"]["text"]})
    return fl


CONTEXT = ("outside", "rerun", "stick_out", "unread")     # worth noting, not something that went wrong: never red


def tier(e):
    """Mark each flag hard or context, and the job flagged only if something went wrong."""
    for f in e["flags"]:
        f["tier"] = "context" if f["code"] in CONTEXT else "hard"
    e["flagged"] = any(f["tier"] == "hard" for f in e["flags"])
    e["noted"] = bool(e["flags"]) and not e["flagged"]


def cross_flags(jobs):
    """Flags that need the jobs around a job. jobs: oldest first, already enriched."""
    meas = []
    for e in jobs:
        for m in e["before"]["measurements"]:
            meas.append((m["t"], m["z"]))
        for m in e["measurements"]:
            meas.append((m["t"], m["z"]))
    meas.sort()
    seen = {}
    for i, e in enumerate(jobs):
        key = e["file"]["sha256"] or e["file"]["path"]
        if key:
            prev = seen.get(key)
            if prev is not None and not prev["finished"]:
                e["flags"].append({"code": "rerun", "text": "the same file had been stopped at %s%s" % (
                    prev["start_hm"], "" if prev["day"] == e["day"] else " on " + datetime.date.fromisoformat(prev["day"]).strftime("%a %-d %b"))})
            seen[key] = e
        if not e["finished"] and e["outcome"] != "open":
            before = [m for m in meas if m[0] <= e["end"]]
            nxt_start = jobs[i + 1]["start"] + 600 if i + 1 < len(jobs) else None
            after = [m for m in meas if e["end"] < m[0] <= e["end"] + TOOL_AFTER_S and (nxt_start is None or m[0] <= nxt_start)]
            if before and after:
                d = after[0][1] - before[-1][1]
                e["tool_after_stop"] = {"before": before[-1][1], "after": after[0][1], "delta": round(d, 2), "at": hm(after[0][0]),
                                        "day": local(after[0][0]).strftime("%Y-%m-%d")}
                if abs(d) >= TOOL_DELTA:
                    e["flags"].append({"code": "tool_length", "text": "tool read %.2f mm %s at %s, the first reading after the stop (%s)"
                                       % (abs(d), "shorter" if d < 0 else "longer", hm(after[0][0]),
                                          "broken, or a different cutter" if d < 0 else "a different cutter, or set further out")})
            elif before and not after:
                e["tool_after_stop"] = {"before": before[-1][1], "after": None}


# ---- 4: everything ------------------------------------------------------------------------------
def load_station_jobs():
    jobs, amends = {}, []
    for sub in ("backfill", ""):
        for r in read_lines(os.path.join(STATION, sub, "jobs.jsonl")):
            if r.get("amend"):
                amends.append(r)
            elif isinstance(r.get("id"), str) and JOB_ID.match(r["id"]) and isinstance(r.get("start"), (int, float)) \
                    and isinstance(r.get("end"), (int, float)) and isinstance(r.get("outcome"), str):
                jobs[r["id"]] = r                      # the live record, read second, replaces a backfilled one
    for a in amends:
        if a.get("id") in jobs:
            jobs[a["id"]].update({k: v for k, v in a.items() if k not in ("id", "amend")})
    out = sorted(jobs.values(), key=lambda j: j["start"])
    keep = []
    for j in out:                                       # the same run seen twice under two IDs (boot tag differs)
        if keep and abs(j["start"] - keep[-1]["start"]) < 3 and j.get("source") != keep[-1].get("source"):
            if j.get("source") == "live":
                keep[-1] = j
            continue
        keep.append(j)
    return keep


def ingest():
    raw = load_station_jobs()
    students = roster()
    lib = feeds_library()
    events = read_lines(os.path.join(STATION, "backfill", "events.jsonl")) + read_lines(os.path.join(STATION, "events.jsonl"))
    seen_ev, uniq = set(), []
    for ev in sorted(events, key=lambda r: r.get("t") or 0):
        key = (round(ev.get("t") or 0, 3), ev.get("kind"))
        if key not in seen_ev:                          # the last seconds before a restart are replayed and logged twice
            seen_ev.add(key)
            uniq.append(ev)
    events = uniq
    prof = read_json(os.path.join(STATION, "profile-at-backfill.json"))
    profile_now = None
    if prof and raw:
        # the stored work zero was read once, when the log was set up. It speaks for the last job
        # before that moment, and only if nothing was zeroed between that job and the read.
        last = [j for j in raw if j["end"] <= prof["t"] and not j.get("zero")]
        nxt = [j for j in raw if j["start"] > prof["t"]]
        rezeroed = bool(nxt) and any(z["t"] < prof["t"] for z in (nxt[0].get("before") or {}).get("zeroing") or [])
        if last and not rezeroed:
            profile_now = {"profile": prof["profile"], "use_for": last[-1]["id"]}
    totals = {}
    for j in raw:                                        # a Carbide Create file's length, from a complete run of it
        sha = ((j.get("file_load") or {}).get("file") or {}).get("sha256")
        if sha and j["outcome"] == "ran_to_end" and j.get("max_ln"):
            totals[sha] = max(totals.get(sha, 0), j["max_ln"])
    cache_dir = os.path.join(DB, "cache")
    os.makedirs(cache_dir, exist_ok=True)
    out = []
    for j in raw:
        sha = ((j.get("file_load") or {}).get("file") or {}).get("sha256")
        sig = hashlib.sha1(json.dumps([CODE_V, j, bool(archived(sha)), totals.get(sha), bool(students), bool(lib),
                                       profile_now if profile_now and profile_now["use_for"] == j["id"] else None,
                                       local(j["start"]).strftime("%Y-%m-%d") >= datetime.date.today().isoformat()],
                                      sort_keys=True).encode()).hexdigest()
        cp = os.path.join(cache_dir, j["id"] + ".json")
        c = read_json(cp)
        if c and c.get("sig") == sig and os.path.isfile(os.path.join(DB, "img", j["id"] + ".svg")):
            e = c["e"]
        else:
            try:
                e = enrich(j, students, lib, profile_now, totals)
                write_json(cp, {"sig": sig, "e": e})
            except Exception as exc:
                log("job %s could not be read in full: %s: %s" % (j["id"], exc.__class__.__name__, exc))
                try:
                    bare = dict(j, file_load=None, zero=None)
                    bare["id_trace_skip"] = True
                    e = enrich(bare, [], None, None, {}, with_trace=False)
                    e["read_error"] = exc.__class__.__name__
                except Exception as exc2:
                    log("job %s dropped: %s" % (j["id"], exc2.__class__.__name__))
                    continue
        e["flags"] = flags_for(e)
        if e.get("read_error"):
            e["flags"].append({"code": "unread", "text": "this record could not be read in full (%s); what is shown is the bare journal record" % e["read_error"]})
        out.append(e)
    cross_flags(out)
    for e in out:
        tier(e)
    days = {}
    for ev in events:
        if not ev.get("t"):
            continue
        d = days.setdefault(local(ev["t"]).strftime("%Y-%m-%d"), {"app_starts": 0, "homing": 0, "alarms": [], "sticks": [], "restarts": 0, "loads": 0})
        k = ev.get("kind")
        if k == "app_start":
            d["app_starts"] += 1
        elif k == "homing":
            d["homing"] += 1
        elif k == "alarm":
            d["alarms"].append({"at": hm(ev["t"]), "code": ev.get("code"), "text": ev.get("text")})
        elif k in ("stick_in", "stick_out"):
            d["sticks"].append({"at": hm(ev["t"]), "what": "in" if k == "stick_in" else "out", "mount": os.path.basename(ev.get("mount") or ""),
                                "during_job": ev.get("during_job")})
        elif k == "controller_restart":
            d["restarts"] += 1
        elif k == "load":
            d["loads"] += 1
    hb = read_json(os.path.join(STATION, "heartbeat"))
    if not isinstance(hb, dict) or not isinstance(hb.get("t"), (int, float)):
        hb = None
    opened = None
    oj = (hb or {}).get("open_job")
    if isinstance(oj, str) and JOB_ID.match(oj) and oj not in set(e["id"] for e in out):
        try:
            opened = {"id": oj, "start": datetime.datetime.strptime(oj[:15], "%Y%m%d-%H%M%S").timestamp()}
        except ValueError:
            opened = None
    db = {"generated_at": time.time(), "jobs": out[::-1], "days": days, "heartbeat": hb, "open": opened,
          "first_job": out[0]["start"] if out else None, "counts": {"jobs": len(out), "flagged": sum(1 for e in out if e["flagged"]), "noted": sum(1 for e in out if e["noted"])}}
    write_json(os.path.join(DB, "jobs.json"), db)
    return db


# ---- 5: the brief line and this job's own health -----------------------------------------------
def brief_line(db, today):
    """One line for the morning of `today` (a date): the jobs since the last school day began.
    None if nothing ran."""
    d = today - datetime.timedelta(days=1)
    span = [d]
    while not school_day(d.isoformat()) and (today - d).days < 10:
        d = d - datetime.timedelta(days=1)
        span.append(d)
    want = set(x.isoformat() for x in span)
    jobs = sorted([e for e in db["jobs"] if e["day"] in want], key=lambda e: e["start"])
    if not jobs:
        return None
    flagged = [e for e in jobs if e.get("flagged")]
    noted = [e for e in jobs if e.get("noted")]
    label = (span[0].strftime("%a %-d") if len(span) == 1 else "%s to %s" % (span[-1].strftime("%a %-d"), span[0].strftime("%a %-d")))
    head = "Shapeoko %s: %d job%s" % (label, len(jobs), "" if len(jobs) == 1 else "s")

    def plain(text, n):
        # a file name or a toolpath name is a student's text, and this line is later read by the brief's
        # language model: keep plain characters only, and keep it short
        return re.sub(r"[^A-Za-z0-9 .,:;_()%+-]", "_", text or "")[:n].strip()

    def nm(e):
        return plain(e["file"]["name"], 48) or "unidentified file"

    def at(e):
        return (local(e["start"]).strftime("%a ") if len(span) > 1 else "") + e["start_hm"]
    tail = ""
    if noted:
        tail = " Also noted: " + "; ".join("%s %s (%s)" % (at(e), nm(e), plain(", ".join(f["text"] for f in e["flags"][:2]), 120)) for e in noted[:3]) \
               + ("; +%d more" % (len(noted) - 3) if len(noted) > 3 else "") + "."
    if not flagged:
        return head + ", none flagged." + tail + (" https://labnode-mini.tail1b58cb.ts.net:8443/board/cnc" if noted else "")
    parts = ["%s %s: %s" % (at(e), nm(e), plain("; ".join(f["text"] for f in e["flags"] if f["tier"] == "hard"), 220)) for e in flagged[:4]]
    more = "" if len(flagged) <= 4 else " (+%d more)" % (len(flagged) - 4)
    return "%s, %d flagged. %s%s.%s https://labnode-mini.tail1b58cb.ts.net:8443/board/cnc" % (head, len(flagged), " | ".join(parts), more, tail)


def put_extras(tag, line):
    """Put this job's line (found by its tag) in brief-extras.md, or remove it when line is None.
    Other jobs append to the same file, so the common case is a plain append; the file is
    rewritten only when an older line of ours has to come out."""
    try:
        with open(EXTRAS) as f:
            rows = [r for r in f.read().splitlines() if r.strip()]
    except OSError:
        rows = []
    if not any(r.startswith(tag) for r in rows):
        if line:
            with open(EXTRAS, "a") as f:
                f.write(line.replace("\n", " ") + "\n")
        return
    rows = [r for r in rows if not r.startswith(tag)] + ([line.replace("\n", " ")] if line else [])
    tmp = EXTRAS + ".cnc.tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(rows) + ("\n" if rows else ""))
    os.replace(tmp, EXTRAS)


def health(reachable, err, db):
    """state/last-run.json for job-health and the board; brief lines for the two slow failures."""
    now = time.time()
    st = read_json(os.path.join(STATE, "last-run.json"), {})
    if reachable:
        st["last_pull_ok"] = now
    st.update({"t": now, "reachable": reachable, "error": err})
    hb = (db or {}).get("heartbeat") or {}
    st["heartbeat_t"] = hb.get("t")
    hb_age = (st["last_pull_ok"] - hb["t"]) if reachable and hb.get("t") else None
    st["capture_ok"] = (False if reachable else None) if hb_age is None else hb_age < 600
    today = datetime.date.today()
    stamp = today.isoformat()
    # the station off the tailnet: worth a line only once a whole school day has gone by without a pull
    last_ok = st.get("last_pull_ok") or 0
    days_missed = [d for d in (today - datetime.timedelta(days=i) for i in range(1, 8))
                   if datetime.datetime.combine(d, datetime.time(15, 0)).timestamp() > last_ok and school_day(d.isoformat())]
    line = None
    if not reachable and days_missed and time.localtime().tm_hour >= 5:
        line = "CNC job log: the station (cnc-station-02) has not answered since %s; %d school day%s with no record. Is it on?" % (
            local(last_ok).strftime("%a %-d %b %H:%M") if last_ok else "the log was set up", len(days_missed), "" if len(days_missed) == 1 else "s")
    elif reachable and st["capture_ok"] is False:
        line = "CNC job log: the station answers but its logger has written no heartbeat %s. Jobs are not being recorded as they run (the station's own log still has them)." % (
            "since " + local(hb["t"]).strftime("%a %-d %b %H:%M") if hb.get("t") else "at all")
    if line and st.get("health_line_day") != stamp:
        put_extras("CNC job log:", line)
        st["health_line_day"] = stamp
    st["health_line"] = line
    write_json(os.path.join(STATE, "last-run.json"), st)
    return st


def main():
    signal.alarm(20 * 60)            # a run that hangs (a file built to stall a reader) dies here; launchd starts the next one
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-pull", action="store_true")
    ap.add_argument("--brief-line", action="store_true")
    ap.add_argument("--date")
    a = ap.parse_args()
    for d in (STATION, DB, STATE):
        os.makedirs(d, exist_ok=True)
    if a.brief_line:
        db = read_json(os.path.join(DB, "jobs.json")) or ingest()
        day = datetime.date.fromisoformat(a.date) if a.date else datetime.date.today()
        print(brief_line(db, day) or "(nothing: the machine sat idle)")
        return 0
    reachable, err = (True, None) if a.no_pull else pull()
    if not reachable:
        log("station not reachable: %s" % err)
    else:
        n = acknowledge(push=not a.no_pull)
        log("%d archived files held and verified" % n)
    db = ingest()
    st = health(reachable, err, db) if not a.no_pull else None
    now = datetime.datetime.now()
    stamp = os.path.join(STATE, "brief-" + now.strftime("%Y-%m-%d"))
    if not a.no_pull and now.hour * 60 + now.minute >= 5 * 60 + 30 and now.hour < 12 and not os.path.exists(stamp) \
            and school_day(now.strftime("%Y-%m-%d")):
        line = brief_line(db, now.date())
        put_extras("Shapeoko ", line)
        with open(stamp, "w") as f:
            f.write((line or "idle") + "\n")
        log("brief line: %s" % (line or "none, machine idle"))
    log("%d jobs, %d flagged; station %s" % (db["counts"]["jobs"], db["counts"]["flagged"], "reachable" if reachable else "unreachable"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
