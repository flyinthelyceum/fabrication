"""Segmenter tests: three saved journal segments from cnc-station-02, and synthetic lines
for the endings no saved segment holds.

    python3 -m unittest discover -s stations/cnc_shapeoko/joblog/tests
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "console"))
import cm_segment  # noqa: E402

FIX = os.path.join(HERE, "fixtures")


def run(lines, split_at=None):
    """Feed lines; with split_at, save the state to JSON at that line and carry on in a new Segmenter."""
    out, tr = [], []
    seg = cm_segment.Segmenter(lambda k, r: out.append((k, r)), lambda j, row: tr.append(row))
    for i, row in enumerate(lines):
        if split_at is not None and i == split_at:
            saved = json.loads(json.dumps(seg.s))
            seg = cm_segment.Segmenter(lambda k, r: out.append((k, r)), lambda j, row: tr.append(row))
            seg.s = saved
        seg.feed(*row)
    seg.finish()
    return [r for k, r in out if k == "job"], [(k, r) for k, r in out if k not in ("job", "job_open")], tr


def fixture(name):
    return list(cm_segment.read_tsv(os.path.join(FIX, name)))


class Clock:
    """Builds synthetic journal lines one second apart."""

    def __init__(self, boot="aaaaaaaa", pid="100"):
        self.t, self.boot, self.pid, self.rows = 1000.0, boot, pid, []

    def cm(self, msg, dt=1.0):
        self.t += dt
        self.rows.append((self.t, self.boot, "cm:" + self.pid, msg))
        return self

    def other(self, src, msg, dt=1.0):
        self.t += dt
        self.rows.append((self.t, self.boot, src, msg))
        return self

    def st(self, state, ln=None, x=-100.0, y=-100.0, z=-50.0, feed=0, rpm=0, n=1, dt=1.0):
        for i in range(n):
            self.cm("<%s|MPos:%.3f,%.3f,%.3f|Bf:14,128|%sFS:%d,%d>" % (
                state, x + i, y, z, "Ln:%d|" % (ln + i) if ln is not None else "", feed, rpm), dt)
        return self

    def cmd(self, name, dt=0.1):
        return self.cm("[12:00:00] [ T ] [thread 2] MachineController::finishCommand() -> " + name, dt)

    def running(self, n=20, start=10):
        return self.st("Idle", n=3).st("Run", ln=start, feed=1000, rpm=18000, n=n)


class SavedSegments(unittest.TestCase):
    def test_etch_runs_to_the_end_with_the_spindle_off(self):
        jobs, other, tr = run(fixture("etch-2026-12-07.tsv.gz"))
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j["id"][:15], "20261207-121024")
        self.assertEqual((j["outcome"], j["ended_by"]), ("ran_to_end", "program_end"))
        self.assertEqual(j["max_ln"], 41150)
        self.assertEqual(j["spindle"], {})                       # never commanded on
        self.assertEqual(j["feeds_steady"][0][0], 1143)          # 45 in/min
        self.assertEqual(j["holds"], [])
        self.assertAlmostEqual(j["z_min"], -129.388, places=2)
        self.assertEqual([m["z"] for m in j["before"]["measurements"]], [-94.438, -94.431])
        self.assertTrue(820 < j["duration_s"] < 860)
        self.assertEqual([k for k, r in other if k == "load_marker"], ["load_marker"])
        self.assertGreater(len(tr), 3000)

    def test_hold_never_resumed_ended_by_reset(self):
        jobs, other, _ = run(fixture("hold-2026-12-03.tsv.gz"))
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual((j["outcome"], j["ended_by"]), ("hold_never_resumed", "controller_reset"))
        self.assertEqual(len(j["holds"]), 2)
        first, second = j["holds"]
        self.assertEqual(first["ended"], "resumed")
        self.assertTrue(7 < first["s"] < 9)
        self.assertTrue(75 * 60 < second["s"] < 76 * 60)          # 75 min 42 s
        self.assertTrue(second["spindle_on"])
        self.assertEqual(second["rpm"], 24000)
        self.assertEqual(second["ln"], 18981)
        self.assertEqual(j["max_ln"], 18981)
        self.assertIn("140,100,100", j["overrides"])              # the feed override was turned up
        self.assertEqual(j["tool_changes"][0]["measured_z"], -98.788)
        self.assertFalse(j["tool_change_open"])
        kinds = [r["kind"] for k, r in other if k == "event"]
        self.assertIn("stick_in", kinds)
        self.assertIn("power_key", kinds)
        boot = [r for k, r in other if k == "event" and r["kind"] == "boot"][0]
        self.assertTrue(boot["previous_clean"])

    def test_pause_then_stop_on_screen_with_the_stick_pulled(self):
        jobs, other, _ = run(fixture("stop-2026-12-05.tsv.gz"))
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual((j["outcome"], j["ended_by"]), ("stopped_on_screen", "stopped_on_screen"))
        self.assertEqual(j["max_ln"], 40758)
        self.assertEqual(len(j["holds"]), 1)
        self.assertTrue(29 < j["holds"][0]["s"] < 32)
        self.assertTrue(j["holds"][0]["spindle_on"])
        self.assertEqual(len(j["sticks_out"]), 1)
        self.assertEqual(j["measurements"][0]["z"], -97.6)

    def test_saving_and_restoring_mid_job_changes_nothing(self):
        rows = fixture("stop-2026-12-05.tsv.gz")
        whole = run(rows)[0]
        for at in (len(rows) // 3, len(rows) - 400):
            self.assertEqual(json.dumps(run(rows, split_at=at)[0], sort_keys=True), json.dumps(whole, sort_keys=True))


class Synthetic(unittest.TestCase):
    def one(self, clock):
        jobs, other, _ = run(clock.rows)
        self.assertEqual(len(jobs), 1, jobs)
        return jobs[0], other

    def test_jogging_is_not_a_job(self):
        c = Clock().st("Idle", n=3).st("Run", feed=3000, n=30).st("Jog", n=5).st("Idle", n=3)
        jobs, _, _ = run(c.rows)
        self.assertEqual(jobs, [])

    def test_alarm_codes(self):
        j, _ = self.one(Clock().running().cm("ALARM:3").st("Alarm", n=2))
        self.assertEqual((j["outcome"], j["alarm_code"]), ("alarm", 3))
        j, _ = self.one(Clock().running().cm("ALARM:1").st("Alarm", n=2))
        self.assertEqual((j["outcome"], j["alarm_code"]), ("limit_or_door", 1))

    def test_door(self):
        c = Clock().running().st("Door", ln=30, rpm=18000, n=5).cm("[ I ] [thread 2] Grbl::grbl_reset()")
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "limit_or_door")

    def test_power_lost_with_the_job_open(self):
        c = Clock().running()
        c.boot = "bbbbbbbb"
        c.pid = "200"
        c.cm("[ I ] [thread 2] Carbide Motion Start", dt=90).st("Idle", n=3)
        j, other = self.one(c)
        self.assertEqual(j["outcome"], "power_lost")
        self.assertIn("power was cut", j["detail"])
        self.assertLess(j["end"], 1030)                           # closed at the last line of the old boot

    def test_clean_shutdown_with_the_job_open(self):
        c = Clock().running().other("logind", "Power key pressed short.").other("logind", "System is powering down.")
        c.boot = "bbbbbbbb"
        c.st("Idle", n=2)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "power_lost")
        self.assertIn("shut down", j["detail"])

    def test_application_restarts_mid_job(self):
        c = Clock().running()
        c.pid = "200"
        c.cm("[ I ] [thread 2] Carbide Motion Start").st("Idle", n=3)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "app_closed")

    def test_usb_drop_needs_the_kernel_line(self):
        c = Clock().running().other("k", "usb 1-4.2: USB disconnect, device number 9", dt=0.2)
        c.cm("[ T ] [thread 2] SERIAL TO CLOSE", dt=0.2)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "usb_drop")
        c = Clock().running().cm("[ T ] [thread 2] SERIAL TO CLOSE")
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "ended_unmarked")

    def test_usb_drop_when_the_kernel_line_arrives_second(self):
        c = Clock().running().cm("[ T ] [thread 2] SERIAL TO CLOSE").other("k", "usb 1-4.2: USB disconnect, device number 9", dt=0.5)
        jobs, other, _ = run(c.rows)
        self.assertEqual([r["outcome"] for k, r in other if k == "job_amend"], ["usb_drop"])

    def test_on_screen_stop_is_not_a_controller_reset(self):
        c = Clock().running().cm("[ I ] [thread 2] Grbl::grbl_reset()").cm("Grbl 1.1h ['$' for help]", dt=0.3)
        c.cm("[ I ] [thread 2] MachineController::onGrblRestart()", dt=0.1).st("Idle", n=3)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "stopped_on_screen")

    def test_controller_reset(self):
        c = Clock().running().cm("Grbl 1.1h ['$' for help]").cm("[ I ] [thread 2] MachineController::onGrblRestart()", dt=0.1)
        j, _ = self.one(c.st("Idle", n=3))
        self.assertEqual(j["outcome"], "controller_reset")

    def test_tool_change_left_open(self):
        c = Clock().running().cmd("gc_tool").st("Idle", n=30).cm("[ I ] [thread 2] Grbl::grbl_reset()")
        j, _ = self.one(c)
        self.assertTrue(j["tool_change_open"])
        self.assertEqual(j["tool_changes"][0]["completed"], False)

    def test_tool_change_measured(self):
        c = Clock().running().cmd("gc_tool").st("Run", ln=30, n=3).cm("[PRB:-1.000,-1217.000,-90.500:1]")
        c.cmd("gc_bitsetter").cmd("gc_apply_reference_tool").st("Run", ln=31, feed=800, rpm=18000, n=5)
        c.cmd("gc_program_end").st("Idle", n=2)
        j, _ = self.one(c)
        self.assertEqual(j["tool_changes"][0]["measured_z"], -90.5)
        self.assertTrue(j["tool_changes"][0]["completed"])
        self.assertEqual(j["outcome"], "ran_to_end")

    def test_a_second_run_of_the_file_is_a_second_job(self):
        c = Clock().st("Idle", n=3).st("Run", ln=5, feed=900, rpm=10000, n=100).st("Idle", n=3)
        c.st("Run", ln=5, feed=900, rpm=10000, n=20).cmd("gc_program_end").st("Idle", n=2)
        jobs, _, _ = run(c.rows)
        self.assertEqual([j["outcome"] for j in jobs], ["ended_unmarked", "ran_to_end"])

    def test_no_end_marker_then_jogging(self):
        c = Clock().running().st("Idle", n=5).cmd("Continuous Jogging Cycle 2").st("Jog", n=3).st("Idle", n=2)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "ended_unmarked")
        self.assertIn("jogging", j["detail"])

    def test_app_gone_ends_the_job_at_its_last_line_not_hours_later(self):
        c = Clock().running()
        t_last = c.t
        for _ in range(20):
            c.other("logind", "New session 12 of user jared.", dt=1800)   # the Mini's own pulls keep logging
        c.pid = "200"
        c.cm("[ I ] [thread 2] Carbide Motion Start").st("Idle", n=2)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "app_closed")
        self.assertAlmostEqual(j["end"], t_last, delta=1.0)

    def test_no_end_marker_ends_when_the_program_last_moved(self):
        c = Clock().running()
        t_last = c.t
        c.st("Idle", n=5).st("Idle", n=1, dt=7200).cmd("Continuous Jogging Cycle 2").st("Jog", n=2).st("Idle", n=2)
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "ended_unmarked")
        self.assertAlmostEqual(j["end"], t_last, delta=1.0)
        self.assertLess(j["duration_s"], 60)

    def test_stopped_while_waiting_at_a_prompt(self):
        c = Clock().running().st("Idle", n=90).cm("[ I ] [thread 2] Grbl::grbl_reset()")
        j, _ = self.one(c)
        self.assertEqual(j["outcome"], "stopped_on_screen")
        self.assertTrue(85 <= j["waiting_at_end_s"] <= 95)
        j, _ = self.one(Clock().running().cm("[ I ] [thread 2] Grbl::grbl_reset()"))
        self.assertEqual(j["waiting_at_end_s"], 0)

    def test_spindle_left_on_while_idle_between_jobs(self):
        c = Clock().st("Idle", rpm=18000, n=60).running().cmd("gc_program_end").st("Idle", n=2)
        j, _ = self.one(c)
        self.assertTrue(55 <= j["before"]["idle_spindle_s"] <= 62)

    def test_garbage_lines_do_not_raise(self):
        c = Clock()
        for junk in ("<", "<>", "<Run|MPos:a,b|Ln:x|FS:>", "<Run|MPos:1,2,3|Ln:5|FS:9,9", "[PRB:1,2:1]", "ALARM:",
                     "<Idle|MPos:1,2,3|FS:0,0|Ov:1,2>", "\x00\xff", "finishCommand() -> ", "] Tool x: y"):
            c.cm(junk)
        run(c.rows)


if __name__ == "__main__":
    unittest.main()
