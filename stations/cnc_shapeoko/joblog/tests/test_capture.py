"""Capture tests: which file a job ran, the archive, and a restart in the middle of a job.
Everything happens in a temporary directory; nothing here touches the station."""
import datetime
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "console"))
import cm_joblog  # noqa: E402
import cm_segment  # noqa: E402
from test_segment import Clock, fixture  # noqa: E402

ODD = "we\"ird <b>name's; $(touch pwned) `id` é\n2.nc"     # a file name a student could make


def put(path, text, mode="w"):
    with open(path, mode) as f:
        f.write(text)


def lines_of(path):
    with open(path) as f:
        return [json.loads(x) for x in f]


def text_of(path):
    with open(path) as f:
        return f.read()


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def write_xbel(path, entries):
    """entries: {file path: (added, modified, count)}"""
    rows = []
    for p, (added, mod, n) in entries.items():
        rows.append('<bookmark href="file://%s" added="%s" modified="%s" visited="%s"><info><metadata owner="x">'
                    '<bookmark:applications><bookmark:application name="com.carbide3d.CarbideMotion" exec="x" '
                    'modified="%s" count="%d"/></bookmark:applications></metadata></info></bookmark>'
                    % (urllib.parse.quote(p), iso(added), iso(mod), iso(added), iso(mod), n))
    with open(path, "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?><xbel version="1.0" '
                'xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks">%s</xbel>' % "".join(rows))


class Box:
    """A scratch station: a gcode folder, the two settings files and the recent-files list."""

    def __init__(self):
        self.d = tempfile.mkdtemp(prefix="cmjl-")
        self.out = os.path.join(self.d, "state")
        self.gcode = os.path.join(self.d, "gcode")
        os.makedirs(self.gcode)
        self.gj, self.xb = os.path.join(self.d, "global.json"), os.path.join(self.d, "recent.xbel")
        self.entries = {}
        put(self.gj, json.dumps({"lastDirectory": ""}))
        write_xbel(self.xb, {})
        self.cap = cm_joblog.Capture(self.out, cm_joblog.LiveLoads, profile=None, global_json=self.gj, xbel=self.xb)
        self.cap.loads.start(1000.0)

    def file(self, name, text):
        p = os.path.join(self.gcode, name)
        put(p, text)
        return p

    def choose(self, path, t):
        """What happens on disk when a file is picked in Carbide Motion's chooser."""
        old = self.entries.get(path)
        self.entries[path] = (old[0] if old else t, t, (old[2] if old else 0) + 1)
        write_xbel(self.xb, self.entries)
        put(self.gj, json.dumps({"lastDirectory": path}))
        self.cap.tick(t)
        self.cap.tick(t + 1.1)

    def feed(self, clock):
        for row in clock.rows:
            self.cap.feed(*row)
            self.cap.tick(row[0])
        clock.rows[:] = []

    def jobs(self):
        p = os.path.join(self.out, "jobs.jsonl")
        return lines_of(p) if os.path.exists(p) else []

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


LOAD = "[ D ] [thread 2] QT DEBUG GLWindow::GLWindow()"


class Loads(unittest.TestCase):
    def setUp(self):
        self.b = Box()
        self.addCleanup(self.b.close)

    def run_job(self, c, n=20):
        c.st("Idle", n=3).st("Run", ln=5, feed=900, rpm=12000, n=n).cmd("gc_program_end").st("Idle", n=2)
        self.b.feed(c)

    def test_a_loaded_file_is_named_archived_and_confirmed(self):
        b, c = self.b, Clock()
        p = b.file(ODD, "G21\nG0 X1\nM30\n")
        put(os.path.join(b.gcode, os.path.splitext(ODD)[0] + ".c2d"), b"SQLite format 3\0design", "wb")
        c.st("Idle", n=3)
        b.feed(c)
        b.choose(p, c.t)
        c.cm(LOAD, dt=0.5)
        self.run_job(c)
        j = b.jobs()[0]
        fl = j["file_load"]
        self.assertEqual(fl["name"], ODD)
        self.assertTrue(fl["confirmed"])
        self.assertEqual(sorted(fl["sources"]), ["carbide_motion_setting", "recent_files_list"])
        sha = hashlib.sha256(b"G21\nG0 X1\nM30\n").hexdigest()
        self.assertEqual(fl["file"]["sha256"], sha)
        self.assertEqual(fl["file"]["lines"], 3)
        self.assertEqual(text_of(os.path.join(b.out, "archive", sha, "data")), "G21\nG0 X1\nM30\n")
        self.assertEqual(len(fl["file"]["companions"]), 1)          # the .c2d of the same name went with it
        # the odd name exists only inside JSON: every path in the archive is hex/data/meta.json
        for d, dirs, files in os.walk(os.path.join(b.out, "archive")):
            for n in dirs + files:
                self.assertRegex(n, r"^([0-9a-f]{64}|data|meta\.json)$")
        self.assertFalse(os.path.exists("pwned"))

    def test_two_files_loaded_one_run(self):
        b, c = self.b, Clock()
        p1, p2 = b.file("first.nc", "G0 X1\n"), b.file("second.nc", "G0 X2\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(p1, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=20)
        b.feed(c)
        b.choose(p2, c.t)
        c.cm(LOAD, dt=0.5)
        self.run_job(c)
        self.assertEqual(b.jobs()[0]["file_load"]["name"], "second.nc")
        kinds = lines_of(os.path.join(b.out, "loads.jsonl"))
        self.assertEqual([k["name"] for k in kinds if k["kind"] == "selected"], ["first.nc", "second.nc"])

    def test_a_file_chosen_but_never_loaded_does_not_replace_the_current_one(self):
        b, c = self.b, Clock()
        good, bad = b.file("good.nc", "G0 X1\n"), b.file("drawing.dxf", "0\nSECTION\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(good, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=20)
        b.feed(c)
        b.choose(bad, c.t)                                           # no load line follows
        c.st("Idle", n=30)
        self.run_job(c)
        self.assertEqual(b.jobs()[0]["file_load"]["name"], "good.nc")

    def test_a_failed_selection_seconds_before_start_is_still_not_the_job_s_file(self):
        b, c = self.b, Clock()
        good, bad = b.file("good.nc", "G0 X1\n"), b.file("drawing.dxf", "0\nSECTION\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(good, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=20)
        b.feed(c)
        b.choose(bad, c.t)                                           # no load line follows; Start is pressed 5 s later
        c.st("Idle", n=5)
        self.run_job(c)
        self.assertEqual(b.jobs()[0]["file_load"]["name"], "good.nc")

    def test_a_file_loaded_while_the_service_was_down(self):
        b, c = self.b, Clock()
        first, second = b.file("A_first.nc", "G0 X1\n"), b.file("B_second.nc", "G0 X2\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(first, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=5)
        b.feed(c)
        b.cap.checkpoint()                                            # the service stops here
        t_load = c.t + 60
        b.entries[second] = (t_load, t_load, 1)                       # ... and B is chosen and run while it is down
        write_xbel(b.xb, b.entries)
        put(b.gj, json.dumps({"lastDirectory": second}))
        c.st("Idle", n=60).cm(LOAD, dt=0.5)
        c.st("Idle", n=3).st("Run", ln=5, feed=900, rpm=12000, n=20).cmd("gc_program_end").st("Idle", n=2)
        new = cm_joblog.Capture(b.out, cm_joblog.LiveLoads, profile=None, global_json=b.gj, xbel=b.xb)
        self.assertIsNotNone(new.restore())
        b.cap = new
        for row in c.rows:                                            # the backlog arrives in one burst, hours of journal time in a second
            new.feed(*row)
            new.tick(c.t + 500, row[0])
        fl = b.jobs()[0]["file_load"]
        self.assertEqual(fl["name"], "B_second.nc")
        self.assertTrue(fl["confirmed"])

    def test_a_load_nobody_named_after_a_restart_is_unidentified_not_the_old_file(self):
        b, c = self.b, Clock()
        first = b.file("A_first.nc", "G0 X1\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(first, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=5)
        b.feed(c)
        b.cap.checkpoint()
        c.st("Idle", n=60).cm(LOAD, dt=0.5)                           # a load the two files do not show (xbel unreadable, say)
        c.st("Idle", n=3).st("Run", ln=5, feed=900, rpm=12000, n=20).cmd("gc_program_end").st("Idle", n=2)
        new = cm_joblog.Capture(b.out, cm_joblog.LiveLoads, profile=None, global_json=b.gj, xbel=b.xb)
        new.restore()
        b.cap = new
        for row in c.rows:
            new.feed(*row)
            new.tick(c.t + 500, row[0])
        self.assertIsNone(b.jobs()[0]["file_load"]["name"])

    def test_the_same_file_run_twice_is_marked_reused(self):
        b, c = self.b, Clock()
        p = b.file("again.nc", "G0 X1\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(p, c.t)
        c.cm(LOAD, dt=0.5)
        self.run_job(c)
        self.run_job(c)
        self.assertEqual([j["file_load"]["reused"] for j in b.jobs()], [0, 1])

    def test_a_load_with_no_record_is_unidentified_not_the_previous_file(self):
        b, c = self.b, Clock()
        p = b.file("old.nc", "G0 X1\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(p, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=30).cm(LOAD).st("Idle", n=30)   # a second load the two files never saw
        self.run_job(c)
        self.assertIsNone(b.jobs()[0]["file_load"]["name"])

    def test_stick_pulled_after_load_still_leaves_the_copy(self):
        b, c = self.b, Clock()
        p = b.file("onstick.nc", "G0 X9\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(p, c.t)
        os.unlink(p)                                                  # the stick leaves
        c.cm(LOAD, dt=0.5)
        self.run_job(c)
        sha = b.jobs()[0]["file_load"]["file"]["sha256"]
        self.assertEqual(text_of(os.path.join(b.out, "archive", sha, "data")), "G0 X9\n")

    def test_restart_in_the_middle_of_a_job(self):
        b, c = self.b, Clock()
        p = b.file("long.nc", "G0 X1\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(p, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=3).st("Run", ln=5, feed=900, rpm=12000, n=40)
        b.feed(c)
        b.cap.checkpoint()
        c.st("Run", ln=45, feed=900, rpm=12000, x=-60, n=10)          # lines the old process handled after its last save
        b.feed(c)
        b.cap.tr_file.close()
        new = cm_joblog.Capture(b.out, cm_joblog.LiveLoads, profile=None, global_json=b.gj, xbel=b.xb)
        self.assertIsNotNone(new.restore())
        b.cap = new
        c2 = Clock()
        c2.t = c.t - 10                                               # the journal replays from the saved position
        c2.st("Run", ln=45, feed=900, rpm=12000, x=-60, n=10).st("Run", ln=55, feed=900, rpm=12000, x=-50, n=10)
        c2.cmd("gc_program_end").st("Idle", n=2)
        b.feed(c2)
        j = b.jobs()
        self.assertEqual(len(j), 1)
        self.assertEqual(j[0]["max_ln"], 64)
        self.assertEqual(j[0]["file_load"]["name"], "long.nc")
        with gzip.open(os.path.join(b.out, "trace", j[0]["id"] + ".csv.gz"), "rt") as f:
            rows = f.read().splitlines()
        self.assertEqual(len(rows), j[0]["trace_n"])                   # no point written twice


    def test_killed_between_writing_a_job_and_saving_state(self):
        b, c = self.b, Clock()
        p = b.file("crash.nc", "G0 X1\n")
        c.st("Idle", n=2)
        b.feed(c)
        b.choose(p, c.t)
        c.cm(LOAD, dt=0.5).st("Idle", n=3).st("Run", ln=5, feed=900, rpm=12000, n=30)
        b.feed(c)
        b.cap.checkpoint()                                            # state says: job open
        t_saved = c.t
        c.st("Run", ln=35, feed=900, rpm=12000, x=-40, n=10).cmd("gc_program_end").st("Idle", n=2)
        b.feed(c)                                                     # job written, trace packed ... then killed
        first = b.jobs()
        self.assertEqual(len(first), 1)
        with gzip.open(os.path.join(b.out, "trace", first[0]["id"] + ".csv.gz"), "rt") as f:
            whole = f.read()
        new = cm_joblog.Capture(b.out, cm_joblog.LiveLoads, profile=None, global_json=b.gj, xbel=b.xb)
        self.assertIsNotNone(new.restore())
        b.cap = new
        c2 = Clock()
        c2.t = t_saved                                                # the journal replays from the saved position
        c2.st("Run", ln=35, feed=900, rpm=12000, x=-40, n=10).cmd("gc_program_end").st("Idle", n=2)
        b.feed(c2)
        again = b.jobs()
        self.assertEqual([j["id"] for j in again], [first[0]["id"]] * 2)   # written twice, same ID: the Mini keeps one
        self.assertEqual(again[1]["max_ln"], first[0]["max_ln"])
        with gzip.open(os.path.join(b.out, "trace", first[0]["id"] + ".csv.gz"), "rt") as f:
            self.assertEqual(f.read(), whole)                         # the finished trace was not rewritten
        self.assertFalse(os.path.exists(os.path.join(b.out, "trace", first[0]["id"] + ".csv")))


class Replay(unittest.TestCase):
    def test_the_etch_segment_through_the_capture_names_its_file(self):
        d = tempfile.mkdtemp(prefix="cmjl-")
        self.addCleanup(shutil.rmtree, d, True)
        nc = os.path.join(d, "02_cut.nc")
        put(nc, "G20\n" * 41151)
        xb = os.path.join(d, "recent.xbel")
        load_t = datetime.datetime(2026, 12, 7, 19, 10, 12, 900000, datetime.timezone.utc).timestamp()
        write_xbel(xb, {nc: (load_t, load_t, 1), os.path.join(d, "other.nc"): (load_t - 86400, load_t - 86000, 2)})
        cap = cm_joblog.replay(fixture("etch-2026-12-07.tsv.gz"), os.path.join(d, "out"), xbel=xb)
        jobs = lines_of(os.path.join(d, "out", "jobs.jsonl"))
        self.assertEqual(len(jobs), 1)
        fl = jobs[0]["file_load"]
        self.assertEqual(fl["name"], "02_cut.nc")
        self.assertEqual(fl["file"]["lines"], 41151)
        self.assertEqual(jobs[0]["outcome"], "ran_to_end")
        self.assertTrue(os.path.exists(os.path.join(d, "out", "trace", jobs[0]["id"] + ".csv.gz")))


if __name__ == "__main__":
    unittest.main()
