#!/usr/bin/python3
"""gcode_view: read what a cut file says about itself, check it against what the machine
logged, and draw it. Runs on the Mini under /usr/bin/python3 (3.9), standard library only.

  parse_gcode(text)        moves, tools, feeds, depths and header comments of a G-code file
  read_c2d(path)           stock, material and toolpaths of a Carbide Create file (its G-code
                           is stored encrypted and is not read)
  read_trace(path)         the position trace the station kept for one job
  fit(trace, g)            does the trace follow this file? gives the work zero if it does
  svg_from_gcode / svg_from_trace
"""
import csv
import gzip
import json
import math
import re
import sqlite3
import zlib

IN = 25.4
WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
COMMENT = re.compile(r"\(([^)]*)\)|;(.*)$")


# ---- G-code --------------------------------------------------------------------------------
MAX_MOVES = 1500000        # a program past this is read no further; real ones here are under 100,000


def parse_gcode(text, max_lines=2000000):
    """Line numbers here are 1-based file lines. Carbide Motion's Ln counts from 0, so Ln:n is
    file line n + 1 (read on the station: the first motion line of a file whose line 5 is its
    first move reports Ln:4, and the last line of a 41,151-line file reports Ln:41150)."""
    unit = 1.0
    absolute = True
    pos = [0.0, 0.0, 0.0]
    known = [False, False, False]
    mode = 0
    plane = 17
    feed = None
    moves = []                     # [line, kind 0 rapid / 1 cut, x0, y0, z0, x1, y1, z1, feed mm/min, xy known]
    # "xy known": the file has stated both X and Y by the START of the move. Until then the tool is
    # wherever the last job or tool change left it, and the move says nothing about the part.
    comments, tools, speeds = [], [], []
    feeds_cut, feeds_plunge = {}, {}
    spindle_on_words = 0
    units_word = None
    n = 0
    for n, raw in enumerate(text.splitlines(), 1):
        if n > max_lines or len(moves) > MAX_MOVES:
            break
        line = raw.strip()
        if not line:
            continue
        for m in COMMENT.finditer(line):
            c = (m.group(1) if m.group(1) is not None else m.group(2) or "").strip()
            if c and len(comments) < 400:
                comments.append([n, c[:240]])
        code = COMMENT.sub("", line)
        if not code.strip() or code.lstrip().startswith("%"):
            continue
        words = [(w.upper(), float(v)) for w, v in WORD.findall(code)]
        words = [(w, v) for w, v in words if abs(v) < 1e6]          # a number no machine could mean (and inf) is dropped
        tgt = {}
        ijk = {}
        for w, v in words:
            if w == "G":
                g = int(round(v * 10))
                if g in (0, 10, 20, 30):
                    mode = g // 10
                elif g == 200:
                    unit, units_word = IN, "in"
                elif g == 210:
                    unit, units_word = 1.0, "mm"
                elif g in (170, 180, 190):
                    plane = g // 10
                elif g == 900:
                    absolute = True
                elif g == 910:
                    absolute = False
            elif w == "M":
                mi = int(v)
                if mi in (3, 4):
                    spindle_on_words += 1
                elif mi == 6:
                    pass
            elif w == "T":
                if int(v) not in tools:
                    tools.append(int(v))
            elif w == "S":
                if v not in speeds:
                    speeds.append(v)
            elif w == "F":
                feed = v * unit
            elif w in "XYZ":
                tgt[w] = v * unit
            elif w in "IJ":
                ijk[w] = v * unit
        if not tgt:
            continue
        if any(w == "G" and int(round(v * 10)) in (280, 300, 530) for w, v in words):
            continue                    # G28/G30/G53: a move in machine coordinates, not part of the part
        new = list(pos)
        was_known = known[0] and known[1]
        for i, ax in enumerate("XYZ"):
            if ax in tgt:
                new[i] = tgt[ax] if absolute else pos[i] + tgt[ax]
                known[i] = True
        kind = 0 if mode == 0 else 1
        if kind == 1 and feed:
            dxy = abs(new[0] - pos[0]) + abs(new[1] - pos[1])
            key = int(round(feed))
            if dxy < 1e-6 and new[2] < pos[2]:
                feeds_plunge[key] = feeds_plunge.get(key, 0) + 1
            elif dxy >= 1e-6:
                feeds_cut[key] = feeds_cut.get(key, 0) + 1
        if mode in (2, 3) and plane == 17 and ("I" in ijk or "J" in ijk):      # arcs in the other planes are short lead-ins: drawn as their chord
            cx, cy = pos[0] + ijk.get("I", 0.0), pos[1] + ijk.get("J", 0.0)
            r = math.hypot(pos[0] - cx, pos[1] - cy)
            a0 = math.atan2(pos[1] - cy, pos[0] - cx)
            a1 = math.atan2(new[1] - cy, new[0] - cx)
            if mode == 2 and a1 >= a0:
                a1 -= 2 * math.pi
            if mode == 3 and a1 <= a0:
                a1 += 2 * math.pi
            steps = max(2, min(48 if len(moves) < 200000 else 8, int(abs(a1 - a0) * r / 1.0) + 1))
            p = list(pos)
            for k in range(1, steps + 1):
                a = a0 + (a1 - a0) * k / steps
                q = [cx + r * math.cos(a), cy + r * math.sin(a), pos[2] + (new[2] - pos[2]) * k / steps]
                moves.append([n, 1, p[0], p[1], p[2], q[0], q[1], q[2], feed or 0, was_known])
                p = q
        else:
            moves.append([n, kind, pos[0], pos[1], pos[2], new[0], new[1], new[2], (feed or 0) if kind else 0, was_known])
        pos = new
    cut = [m for m in moves if m[1] == 1]
    zs = sorted(set(round(m[7], 3) for m in cut if abs(m[5] - m[2]) + abs(m[6] - m[3]) > 1e-6 and abs(m[7] - m[4]) < 1e-6))
    below = [z for z in zs if z < -1e-6]
    steps = sorted(set(round(a - b, 3) for a, b in zip([0.0] + below[::-1][:-1] if below else [], below[::-1])))
    g = {"lines": n, "units": units_word, "moves": moves, "comments": comments, "tools": tools, "speeds": speeds,
         "spindle_on_words": spindle_on_words,
         "feeds_cut": sorted(feeds_cut.items(), key=lambda kv: -kv[1])[:6],
         "feeds_plunge": sorted(feeds_plunge.items(), key=lambda kv: -kv[1])[:6],
         "z_levels": below[:40], "z_min": min([m[7] for m in moves] + [0.0]) if moves else None,
         "depth_steps": [s for s in steps if s > 0][:8]}
    xy = [m for m in cut if m[7] <= 1e-6] or cut or moves
    if xy:
        g["bbox"] = [min(min(m[2], m[5]) for m in xy), min(min(m[3], m[6]) for m in xy),
                     max(max(m[2], m[5]) for m in xy), max(max(m[3], m[6]) for m in xy)]
    else:
        g["bbox"] = None
    return g


HEADER_HINTS = (
    ("material", re.compile(r"\b(?:material|stock material)\s*[:=]\s*(.+)", re.I)),
    ("stock", re.compile(r"\b(?:stock|block|stockmin|stockmax)\b[ :=,/]*(.+)", re.I)),
    ("tool", re.compile(r"^(?:tool\b\s*[:=/,]|T\d+\b)\s*(.+)", re.I)),
    ("author", re.compile(r"\b(?:author|by|user|programmer|created by)\s*[:=]\s*(.+)", re.I)),
    ("machine", re.compile(r"\b(?:machine|post|generated by|posted by|carbide create|fusion)\b[ :=]*(.*)", re.I)),
)


def gcode_facts(g):
    """The header in plain fields. Nothing is guessed: a field is present only if a comment says it."""
    facts = {"kind": "gcode", "lines": g["lines"], "units": g["units"], "tools": [], "material": None,
             "stock": None, "author": None, "machine": None, "header": [c for _, c in g["comments"][:24]],
             "spindle_speeds": g["speeds"], "spindle_on_words": g["spindle_on_words"],
             "feeds_cut": g["feeds_cut"], "feeds_plunge": g["feeds_plunge"], "depth_steps": g["depth_steps"],
             "z_min": g["z_min"], "bbox": g["bbox"]}
    for _, c in g["comments"][:120]:
        for key, rx in HEADER_HINTS:
            m = rx.search(c)
            if not m:
                continue
            val = (m.group(1) or c).strip()[:160] or c[:160]
            if key == "tool":
                d = re.search(r"\bD\s*=\s*([\d.]+)|\bdia(?:meter)?\s*[:=]?\s*([\d.]+)|([\d.]+)\s*(?:mm|in)?\s*dia\b", c, re.I)
                facts["tools"].append({"text": c[:160], "diameter_mm": (float(next(x for x in d.groups() if x)) * (IN if g["units"] == "in" else 1.0)) if d else None})
            elif facts.get(key) is None:
                facts[key] = val
    for t in g["tools"]:
        if not any(("T%d" % t) in (x.get("text") or "") for x in facts["tools"]):
            facts["tools"].append({"text": "T%d" % t, "number": t, "diameter_mm": None})
    return facts


# ---- Carbide Create ------------------------------------------------------------------------
def read_c2d(path):
    """Stock, material and toolpaths. The file is an SQLite archive; items are zlib-compressed JSON."""
    out = {"kind": "c2d", "tools": [], "toolpaths": [], "material": None, "stock": None, "machine": None,
           "author": None, "notes": None}
    con = sqlite3.connect("file:%s?mode=ro&immutable=1" % path.replace("?", "%3f").replace("#", "%23"), uri=True)
    budget = [4000]

    def tick():                                   # a file built to make SQLite spin is cut off, not waited for
        budget[0] -= 1
        return 1 if budget[0] < 0 else 0
    con.set_progress_handler(tick, 10000)

    def inflate(data):
        d = zlib.decompressobj()
        out = d.decompress(data or b"", 8 << 20)
        if d.unconsumed_tail:
            raise ValueError("item larger than 8 MB")
        return out
    try:
        params = dict(con.execute("select key, value from params"))
        out["material"] = params.get("material") or None
        out["machine"] = params.get("machine") or None
        try:
            out["stock"] = {"x_mm": float(params["width"]), "y_mm": float(params["height"]),
                            "z_mm": float(params["thickness"])}
            out["retract_mm"] = float(params.get("retract") or 0) or None
            out["zero"] = [params.get("zero_x"), params.get("zero_y"), params.get("zero_z")]
        except (KeyError, ValueError):
            pass
        out["cc_build"] = params.get("build_num")
        for name, data in con.execute("select name, data from sqlar where name in ('notes.txt', 'debug.txt')"):
            txt = (data or b"")[:2000].decode("utf-8", "replace").strip()
            if name == "notes.txt" and txt:
                out["notes"] = txt[:600]
            if name == "debug.txt" and txt:
                out["made_on"] = " ".join(txt.split())[:120]
        for name, data in con.execute("select name, data from items where type = 'toolpath'"):
            try:
                d = json.loads(inflate(data))
            except (zlib.error, ValueError, TypeError):
                continue
            if not isinstance(d, dict):
                continue
            tool = d.get("tool") if isinstance(d.get("tool"), dict) else {}
            sp = d.get("speeds") if isinstance(d.get("speeds"), dict) else {}

            def num(v):
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None
            tp = {"name": str(d.get("name") or name or "")[:80], "type": str(d.get("type") or "")[:40],
                  "enabled": bool(d.get("enabled", True)), "tool_number": tool.get("number"),
                  "tool_name": str(tool.get("name") or tool.get("model") or "")[:60],
                  "diameter_mm": num(tool.get("diameter")), "flutes": tool.get("flutes"),
                  "feed": num(sp.get("feedrate")), "plunge": num(sp.get("plungerate")), "rpm": num(sp.get("rpm")),
                  "stepdown": num(d.get("stepdown")), "start_depth": num(d.get("start_depth")),
                  "end_depth": num(d.get("end_depth"))}
            out["toolpaths"].append(tp)
            if tp["enabled"] and tp["tool_number"] is not None and not any(t["number"] == tp["tool_number"] for t in out["tools"]):
                out["tools"].append({"number": tp["tool_number"], "diameter_mm": tp["diameter_mm"],
                                     "text": ("#%s %s" % (tp["tool_number"], tp["tool_name"])).strip()})
    finally:
        con.close()
    return out


# ---- the station's trace -------------------------------------------------------------------
def read_trace(path):
    """Rows: [seconds from job start, x, y, z, line or None, feed, rpm, state], machine mm."""
    rows = []
    op = gzip.open if path.endswith(".gz") else open
    try:
        with op(path, "rt", errors="replace") as f:
            for r in csv.reader(line.replace("\0", "") for line in f):
                if len(r) < 8:
                    continue
                try:
                    rows.append([float(r[0]), float(r[1]), float(r[2]), float(r[3]), int(r[4]) if r[4] else None,
                                 int(r[5]), int(r[6]), r[7][:8]])
                except ValueError:
                    continue
                if len(rows) > 2000000:
                    break
    except (EOFError, OSError, zlib.error, csv.Error):
        pass                                      # a trace cut short: the rows read so far are still true
    return rows


def _median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


LAG = 4      # the logged line runs up to this many lines ahead of or behind the logged position
TOP = -8.0   # machine Z above this is the top of travel: tool changes and parking, not the part


def fit(trace, g, tol=0.4, skip_lns=()):
    """Does the trace follow this G-code? Ln:n in the trace is file line n + 1, give or take LAG
    lines when the moves are tiny (measured on the station: a few lines either way on 0.1 mm
    moves, exact on long ones).

    The Z offset comes from samples whose neighbouring lines all sit at one depth. The XY
    offset starts from lines that pin an axis exactly (a plunge pins both, a move along X pins
    Y, a move along Y pins X) and is then refined: each sample is pulled to the nearest point on
    its own few lines, and the offset moves by the median pull, until it stops moving.
    Returns None when there is nothing to compare, else
    {"zero": [x, y, z] machine position of the work zero, "share": samples within tol, "n": samples}.
    """
    by_line = {}
    for m in g["moves"]:
        if m[9]:
            by_line.setdefault(m[0], []).append(m)
    pts, dz, dz_own, dx, dy = [], [], [], [], []
    for r in trace:
        ln = r[4]
        if ln is None or r[7] != "Run" or r[3] > TOP or ln in skip_lns:
            continue                    # skip_lns: the lines a tool change sat on, when the tool was at the BitSetter
        n = ln + 1
        win = []
        for k in range(n - LAG, n + LAG + 1):
            win.extend(by_line.get(k, ()))
        if not win:
            continue
        pts.append((r, win))
        zs = [m[7] for m in win] + [m[4] for m in win]
        if max(zs) - min(zs) < 1e-6:
            dz.append(r[3] - zs[0])
        own = by_line.get(n)
        if own and len(own) == 1:
            m = own[0]
            ex, ey = abs(m[5] - m[2]), abs(m[6] - m[3])
            if abs(m[7] - m[4]) < 1e-6 and ex + ey > 2.0:
                dz_own.append(r[3] - m[7])                # a long level move: the logged line is exact there
            if ex < 1e-6 and (ey < 1e-6 or ey > 2.0):
                dx.append(r[1] - m[5])
            if ey < 1e-6 and (ex < 1e-6 or ex > 2.0):
                dy.append(r[2] - m[6])
    if len(pts) < 20:
        return None
    if len(pts) > 6000:
        pts = pts[::len(pts) // 6000 + 1]
    zz = _median(dz) if len(dz) >= 5 else _median(dz_own or dz)
    zero = [_median(dx) if len(dx) >= 3 else _median([r[1] - w[len(w) // 2][5] for r, w in pts]),
            _median(dy) if len(dy) >= 3 else _median([r[2] - w[len(w) // 2][6] for r, w in pts])]

    def pull(r, win):
        px, py = r[1] - zero[0], r[2] - zero[1]
        best, bv = 1e18, (0.0, 0.0)
        for m in win:
            ax, ay, bx, by = m[2], m[3], m[5], m[6]
            vx, vy = bx - ax, by - ay
            L2 = vx * vx + vy * vy
            t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / L2))
            ex, ey = px - (ax + t * vx), py - (ay + t * vy)
            d = ex * ex + ey * ey
            if d < best:
                best, bv = d, (ex, ey)
        return math.sqrt(best), bv

    for _ in range(15):
        pulls = [pull(r, w)[1] for r, w in pts]
        sx, sy = _median([v[0] for v in pulls]), _median([v[1] for v in pulls])
        zero[0] += sx
        zero[1] += sy
        if abs(sx) + abs(sy) < 0.004:
            break
    ok = 0
    for r, w in pts:
        d = pull(r, w)[0]
        if zz is not None:
            zs = [m[7] for m in w] + [m[4] for m in w]
            if not (min(zs) - 1.0 <= r[3] - zz <= max(zs) + 1.0):
                d = 9.0
        if d <= tol:
            ok += 1
    return {"zero": [round(zero[0], 3), round(zero[1], 3), None if zz is None else round(zz, 3)],
            "share": round(ok / float(len(pts)), 3), "n": len(pts)}


def travel_plane(trace):
    """The height the tool travels at between cuts, in machine Z: the highest level it spends
    real time at while a program line is running, below the top of travel."""
    hist = {}
    for r in trace:
        if r[4] is not None and r[7] == "Run" and r[3] < -8.0:
            k = round(r[3], 1)
            hist[k] = hist.get(k, 0) + 1
    if not hist:
        return None
    floor = max(3, int(0.004 * sum(hist.values())))
    levels = [z for z, c in hist.items() if c >= floor]
    return max(levels) if levels else None


# ---- drawing -------------------------------------------------------------------------------
def _simplify(pts, tol):
    """Ramer-Douglas-Peucker, iterative."""
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        vx, vy = bx - ax, by - ay
        L = math.hypot(vx, vy)
        worst, wi = 0.0, None
        for i in range(a + 1, b):
            if L < 1e-9:                          # a closed shape: the chord has no length, so measure from its one end
                d = math.hypot(pts[i][0] - ax, pts[i][1] - ay)
            else:
                d = abs((pts[i][0] - ax) * vy - (pts[i][1] - ay) * vx) / L
            if d > worst:
                worst, wi = d, i
        if wi is not None and worst > tol:
            keep[wi] = True
            stack.append((a, wi))
            stack.append((wi, b))
    return [p for p, k in zip(pts, keep) if k]


def _svg(cut_lines, rapid_lines, box, stop, done_upto=None, size=240, label=""):
    """cut_lines / rapid_lines: lists of polylines [(x, y), ...] in mm, Y up. box: the part's
    bounding box. stop: (x, y) where the run ended early, or None."""
    xs = [p[0] for pl in cut_lines + rapid_lines for p in pl] + ([box[0], box[2]] if box else [])
    ys = [p[1] for pl in cut_lines + rapid_lines for p in pl] + ([box[1], box[3]] if box else [])
    if stop:
        xs.append(stop[0])
        ys.append(stop[1])
    if not xs:
        return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" role="img" aria-label="no toolpath">'
                '<rect x="0.5" y="0.5" width="%d" height="%d" fill="#fff" stroke="#000" stroke-width="1" stroke-dasharray="2 4"/></svg>'
                % (size, size, size - 1, size - 1))
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    w, h = max(x1 - x0, 1e-3), max(y1 - y0, 1e-3)
    pad = 12.0
    k = (size - 2 * pad) / max(w, h)
    ox, oy = pad + (size - 2 * pad - w * k) / 2.0, pad + (size - 2 * pad - h * k) / 2.0

    seen = set()

    def path(pl):
        # to tenths of a pixel first, and each stretch of line once: a contour repeated at every
        # depth, or a circle run 4,000 times, is drawn as one line
        q, last = [], None
        for x, y in pl:
            p = (round((ox + (x - x0) * k) * 10), round((size - oy - (y - y0) * k) * 10))
            if p != last:
                q.append(p)
                last = p
        runs, cur = [], []
        for a, b in zip(q, q[1:]):
            key = (a, b) if a <= b else (b, a)
            if key in seen:
                if len(cur) > 1:
                    runs.append(cur)
                cur = []
                continue
            seen.add(key)
            if not cur:
                cur = [a]
            cur.append(b)
        if len(cur) > 1:
            runs.append(cur)
        out = []
        for r in runs:
            if len(r) > 20000:
                r = r[::len(r) // 20000 + 1] + [r[-1]]
            r = _simplify(r, 3.5)
            out.append("M" + " L".join("%.1f %.1f" % (x / 10.0, y / 10.0) for x, y in r))
        return " ".join(out)

    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" role="img" aria-label="%s">' % (size, size, label),
           '<rect width="%d" height="%d" fill="#fff"/>' % (size, size)]
    if rapid_lines:
        out.append('<path d="%s" fill="none" stroke="#bdbdbd" stroke-width="0.5" vector-effect="non-scaling-stroke"/>' % " ".join(path(pl) for pl in rapid_lines if len(pl) > 1))
    if cut_lines:
        out.append('<path d="%s" fill="none" stroke="#000" stroke-width="0.7" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>' % " ".join(path(pl) for pl in cut_lines if len(pl) > 1))
    if box:
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="none" stroke="#000" stroke-width="0.6" stroke-dasharray="1 3"/>'
                   % (ox + (box[0] - x0) * k, size - oy - (box[3] - y0) * k, (box[2] - box[0]) * k, (box[3] - box[1]) * k))
    if stop:
        sx, sy = ox + (stop[0] - x0) * k, size - oy - (stop[1] - y0) * k
        out.append('<circle cx="%.1f" cy="%.1f" r="10" fill="none" stroke="#ff0033" stroke-width="2.5"/>'
                   '<path d="M%.1f %.1f h8 M%.1f %.1f v8" stroke="#ff0033" stroke-width="2"/>' % (sx, sy, sx - 4, sy, sx, sy - 4))
    out.append("</svg>")
    return "".join(out)


def _polylines(segs):
    """segs: [(x0, y0, x1, y1)] in order -> polylines, joined where one ends and the next starts."""
    out, cur = [], []
    for x0, y0, x1, y1 in segs:
        if cur and abs(cur[-1][0] - x0) < 1e-6 and abs(cur[-1][1] - y0) < 1e-6:
            cur.append((x1, y1))
        else:
            if len(cur) > 1:
                out.append(cur)
            cur = [(x0, y0), (x1, y1)]
    if len(cur) > 1:
        out.append(cur)
    return out


def svg_from_gcode(g, stop_line=None, stop_xy=None, label="toolpath"):
    """Top view of the file. Cut moves (at or below Z0) dark, everything else light. With
    stop_line, the part of the program after that line is drawn light too."""
    cut, rapid, undone = [], [], []
    for m in g["moves"]:
        seg = (m[2], m[3], m[5], m[6])
        if abs(seg[0] - seg[2]) + abs(seg[1] - seg[3]) < 1e-9 or not m[9]:
            continue
        is_cut = m[1] == 1 and max(m[4], m[7]) <= 1e-6
        if not is_cut:
            rapid.append(seg)
        elif stop_line is not None and m[0] > stop_line:
            undone.append(seg)
        else:
            cut.append(seg)
    # moves to and from the origin corner swamp a small part: keep rapids inside the part's box
    b = g["bbox"]
    if b:
        mx, my = 0.08 * (b[2] - b[0] + 1), 0.08 * (b[3] - b[1] + 1)
        rapid = [s for s in rapid if b[0] - mx <= s[0] <= b[2] + mx and b[0] - mx <= s[2] <= b[2] + mx
                 and b[1] - my <= s[1] <= b[3] + my and b[1] - my <= s[3] <= b[3] + my]
    return _svg(_polylines(cut), _polylines(rapid) + _polylines(undone), b, stop_xy, label=label)


def svg_from_trace(trace, cut_below, stop=False, label="as-run trace"):
    """Top view of what the machine did, from its logged positions. Points below cut_below
    (machine Z) are cuts. The box is the box of the cuts."""
    cut, rapid, cur, cur_kind = [], [], [], None
    pts = [r for r in trace if r[4] is not None]
    cuts = [r for r in pts if cut_below is not None and r[3] < cut_below]
    box = None
    if cuts:
        box = [min(r[1] for r in cuts), min(r[2] for r in cuts), max(r[1] for r in cuts), max(r[2] for r in cuts)]
    for r in pts:
        if box is not None:
            mx, my = 0.08 * (box[2] - box[0] + 1), 0.08 * (box[3] - box[1] + 1)
            if not (box[0] - mx <= r[1] <= box[2] + mx and box[1] - my <= r[2] <= box[3] + my):
                if len(cur) > 1:
                    (cut if cur_kind else rapid).append(cur)
                cur, cur_kind = [], None
                continue
        kind = cut_below is not None and r[3] < cut_below
        if kind != cur_kind and cur:
            if len(cur) > 1:
                (cut if cur_kind else rapid).append(cur)
            cur = [cur[-1]]
        cur_kind = kind
        cur.append((r[1], r[2]))
    if len(cur) > 1:
        (cut if cur_kind else rapid).append(cur)
    stop_xy = (pts[-1][1], pts[-1][2]) if stop and pts else None
    return _svg(cut, rapid, box, stop_xy, label=label), box
