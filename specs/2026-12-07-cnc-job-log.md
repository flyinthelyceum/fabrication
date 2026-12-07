# CNC job log: what was cut on the Shapeoko, and how it ran

Spec, 2026-12-07. Station: `cnc-station-02`, the console computer of the Shapeoko 5 Pro.
The control application is Carbide Motion (flatpak `com.carbide3d.CarbideMotion`).

## Why

Nobody signs in at the machine and the application keeps no record of which file it ran.
When a cutter breaks or a job is left half done, the only evidence is the systemd journal,
read by hand. This turns that journal into one record per job, keeps a copy of every file
that was loaded, and shows the result on a page.

No sign-in, lock or approval is added anywhere. Nothing here can stop, slow or change a cut.

## What the journal gives (read on the station, 2026-12-07)

Carbide Motion logs to the user journal, about five status lines a second while moving:

    <Run|MPos:-289.763,-575.863,-146.750|Bf:0,128|Ln:16650|FS:508,24000>

- State: `Idle Run Hold:n Jog Home Alarm Door:n Check`. `MPos` is machine position in mm.
  `FS:` is feed in mm/min and commanded spindle speed. `Ov:` is the three overrides.
- **`Ln:` appears only while a program is running.** Jogging also reports `Run`, without `Ln:`.
  So a job is a stretch of status lines that carry `Ln:`, not a stretch of `Run`. `Ln:` counts
  from 0: `Ln:n` is line n + 1 of a G-code file.
- One line per finished command: `finishCommand() -> gc_motion`, `gc_comment`, `gc_spindle`,
  `gc_tool` (a tool change), `gc_bitsetter`, `gc_apply_reference_tool`, `gc_program_end`.
- Probing prints `[PRB:x,y,z:1]`. The last one before `gc_bitsetter` is the measured tool
  length (the machine Z at which the BitSetter tripped).
- Stops: `Grbl::grbl_feedhold()` (pause), `Grbl::grbl_reset()` (sent by the application: the
  on-screen stop), `MachineController::onGrblRestart()` with no application reset before it
  (the controller was reset or power-cycled), `ALARM:n`, `SERIAL TO CLOSE` beside a kernel
  `USB disconnect` (the cable dropped).
- A successful file load prints `GLWindow::GLWindow()`; a Carbide Create file also prints
  `Tool 102: ...`. **No file name is ever printed.**

## Which file ran

Two records are written at the moment a file is chosen, neither by us:

1. Carbide Motion's own setting `lastDirectory` in
   `~/.var/app/com.carbide3d.CarbideMotion/config/Carbide 3D/CarbideMotion6/global.json`.
   Despite its name it holds the full path of the last file loaded.
2. The desktop's recent-files list `~/.local/share/recently-used.xbel`. The flatpak has
   whole-filesystem access, so its file chooser (the xdg desktop portal) hands back the real
   path, and GTK notes it with a timestamp and a count under the application's name.

The capture service watches both files (a `stat` each second), and treats a change as a load:
it hashes and copies the file at once, so a stick pulled a minute later costs nothing. A load
is confirmed when the journal prints `GLWindow::GLWindow()` within a few seconds. A job's file
is the last confirmed load before the job's first program line.

Rejected: the xdg document portal (`/run/user/1000/doc/` is empty, because of the
whole-filesystem access); open file descriptors (the application reads the file and closes
it); watching the stick and `~/gcode` for opens (needs root for the process ID, fires on every
thumbnailer, and adds nothing to two records written by the load itself).

Checks, done on the Mini, never taken on trust:

- a G-code file: its line count against the highest `Ln:`, and the logged machine positions
  against the file's own moves at the same line numbers. A fit within 0.5 mm on most samples
  is "verified", and it also gives the work zero in machine coordinates;
- a Carbide Create `.c2d` file: its G-code is stored encrypted, so only the tool number the
  journal printed at load can be compared with the tools the file names. That is "named at
  load, not verifiable from content".

How sure, in the record's own words: `verified` (the content fits the machine's own trace),
`named` (both records agree and the journal logged the load; content cannot be checked),
`one record` (one of the two, which is all a backfilled job can have: the recent-files list
keeps each file's first and last load time), `candidate` (backfill: files whose first and last
load times bracket the job), `unidentified`. A file chosen with no load line after it is never
a job's file. A load line that neither record names makes the job unidentified, never the
previous file.

## What is recorded

Per job (`jobs.jsonl`, one line each): start, end, duration; outcome (`ran_to_end`,
`stopped_on_screen`, `hold_never_resumed`, `alarm` with its code, `limit_or_door`,
`usb_drop`, `controller_reset`, `power_lost`, `app_closed`, `ended_unmarked`) and what ended it; highest line reached and the
file's line count; every hold with its length, line, position and spindle speed; spindle
speeds commanded; steady feeds and the fastest; overrides other than 100; tool changes with
the measured length, the wait, and whether each completed; every BitSetter measurement; the
zeroing and probing before the job; deepest Z and the box travelled; the stored work zero at
the start; and the gap before the job: application start, homing, seconds of jogging,
seconds idle with the spindle on, alarms, sticks plugged in.

Beside it: `events.jsonl` (application start, homing, alarms outside a job, sticks in and
out, loads), `loads.jsonl`, one position trace per job (`trace/<id>.csv.gz`, a point when the
tool has moved 0.25 mm), and the archive: `archive/<sha256>/data` with `meta.json` holding
the name, path, size, times, and the stick's label, UUID and serial. A G-code file takes the
`.c2d` of the same name with it, and the other way round. A student's file name is data in a
JSON field. It is never part of a path or a command.

"Who" is never recorded as a fact. The Mini lists evidence, each with its strength: a name
in the file or folder name, the author or machine fields inside the file, the stick, and the
class period or club time the job fell in.

## Where things run

Station, `cm-joblog.service`, a systemd user unit (the journal is readable by the desktop
user; no root). Python 3 standard library, niced, memory and CPU capped, restart on failure.
It reads the journal and three files. It opens no serial port, sends nothing to any window,
and attaches to no process. State lives in `/var/lib/cm-joblog/`. A heartbeat file is
rewritten every 30 s. Its position in the journal and its open job are saved every 15 s, so a
restart or a power cut resumes from the same line; a job left open by a power cut is closed
as `power_lost` at the next boot.

Mini, launchd job `com.jared.cnc-joblog`, twice an hour: pull records and files, check each
archived file's hash and acknowledge it (the station prunes by age only what is acknowledged),
read each file's own header, check the file against the journal, draw the toolpath, join the
timetable, compute the flags, write one page of data. The page is served by the status board
at `/board/cnc`, on Jared's devices only (the station itself is on the tailnet and is not one
of them).

Flags come in two kinds, so that red on the page means something went wrong.

- Went wrong (red): stopped before the end; alarm; a pause over five minutes, or of a minute
  or more with the spindle on (a pause in this build is a bare feed hold, so every pause in a
  spindle job has the spindle on; the short ones are listed on the job's page and not
  flagged); tool length changed within two hours after a stop; a tool change left open, or a
  job ended while waiting at a prompt; feed, plunge or depth per pass more than 1.5 times the
  feeds library for the tool and material the file names (no material named is "unknown", not
  a flag).
- Context (noted, never red): run outside any class or club time (any overlap with a period
  counts, ten minutes either side); the same file run again after a stop; a stick pulled
  mid-job.

The Mini treats the station's directory as untrusted: it copies regular files only, checks
every job ID against a fixed pattern before the ID reaches a file name, never follows a
symlink, bounds every reader, and ends its own run after twenty minutes.

## Failure modes

| What happens | What the record shows |
|---|---|
| Journal rotates | Nothing lost: the follower holds its cursor. journalctl does not refuse a cursor the journal has dropped (it starts at the oldest line left), so a jump of more than 15 minutes on resume closes any open job, marked partial. |
| Service restarts mid-job | Resumes from the saved cursor and state; the trace file is truncated to the saved length; a trace already packed is never rewritten. A file loaded while the service was down is read from the two records before any journal line is replayed. |
| Application restarts mid-job | Job closed `app_closed`. |
| Two files loaded, one run | The later confirmed load is the job's file; the earlier is in `loads.jsonl` as loaded, not run. |
| Same file run twice without reloading | Second job carries the same load, marked `reused`. |
| Stick pulled mid-job | The copy was taken at load. Logged as an event; the job is unaffected. |
| File chosen but not loadable | Selection logged, no confirmation, previous file stays current. |
| Station loses power | Open job closed `power_lost` on next boot, from the last saved state. |
| Station off or off the tailnet | The Mini's pull says so in its state file. It becomes a line in the morning brief only after a whole school day unreachable. |
| Capture service dead, station up | Heartbeat goes stale; the Mini's pull reports it to the brief. The pull job itself is watched by job-health. |
| File name with quotes, spaces, `<`, newlines | Stored as JSON, escaped on the page, never in a path or shell. |

## Done test

- `python3 -m unittest stations/cnc_shapeoko/joblog/tests/test_segment.py` passes on three
  saved journal segments.
- Replaying the 2026-12-07 segment through the capture service gives one job, 12:10 to 12:24,
  spindle off, steady feed 1143 mm/min (45 in/min), ran to the end.
- Replaying the 2026-12-03 segment gives one job with a hold of about 75 minutes, spindle
  commanded at 24,000, ended by a controller reset.
- A live job has been captured: **not provable until someone runs one.**
