#!/usr/bin/env python3
"""pick_cutter.py: which cutters ON HAND can make this cut. Run it before writing any toolpath.

    pick_cutter.py --depth 0.777                 a 0.777 in deep cut, any diameter
    pick_cutter.py --depth 0.777 --dia 0.25      1/4 in cutters only
    pick_cutter.py --vee                         V-bits on hand (carving text)
    pick_cutter.py --depth 0.2 --kind flat       pocketing: flat cutters only

Why (2026-12-03): a jig program was written around the #251 downcut, whose flutes are 0.75 in, for a
0.777 in cut, while a compression bit with 0.874 in of flute sat in the same drawer. The cutter was a
constant in the generator and nobody asked the library. Jared: "it should be an explicit part of your
workflow where you optimize cuts against the IC tool library."

Reads tool_list.csv (what the shop owns, quantity, status) and cutter_geometry.csv (cutting length,
flutes, direction, with the source of each number). A cutter with no geometry row is listed as
UNKNOWN: look its page up and add the row, do not guess. Exit 1 when nothing on hand can make the cut.
"""
import argparse, csv, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
IN = 25.4
# for a through cut in sheet goods: compression first (clean both faces, lifts chips out of a deep kerf), then
# downcut (clean top), then plain flat
RANK = {"compression": 0, "flat": 1, "o-flute": 2, "ball": 3, "surfacing": 4, "vee": 5}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--depth", type=float, help="deepest cut below the stock top, inches")
    ap.add_argument("--dia", type=float, help="cutter diameter, inches")
    ap.add_argument("--kind", help="flat, compression, ball, o-flute, surfacing, vee")
    ap.add_argument("--vee", action="store_true", help="list V-bits")
    a = ap.parse_args()
    tools = {r["id"]: r for r in csv.DictReader(open(os.path.join(HERE, "tool_list.csv")))
             if r["kind"] == "cutter" and r["status"] == "active"}
    geo = {r["id"]: r for r in csv.DictReader(open(os.path.join(HERE, "cutter_geometry.csv")))}
    rows, unknown = [], []
    for tid, t in tools.items():
        g = geo.get(tid)
        if not g:
            unknown.append(f"{tid} {t['name']}")
            continue
        if g["kind"] == "drag" and a.kind != "drag":
            continue
        if a.vee != (g["kind"] == "vee"):
            continue
        if a.kind and g["kind"] != a.kind:
            continue
        d = float(g["cut_d_mm"]) / IN
        if a.dia and abs(d - a.dia) > 0.005:
            continue
        L = float(g["cut_len_mm"]) / IN if g["cut_len_mm"] else None
        ok = True if (a.depth is None or g["kind"] == "vee") else (L is not None and L >= a.depth)
        why = "" if ok else (f"flutes {L:.3f} in, {a.depth - L:.3f} short" if L else "no cutting length on file")
        rows.append((not ok, RANK.get(g["kind"], 9), -(L or 0), tid, t, g, d, L, ok, why))
    rows.sort(key=lambda r: r[:3])
    print(f"cut: depth {a.depth if a.depth is not None else 'any'} in, diameter {a.dia or 'any'} in, kind {a.kind or ('vee' if a.vee else 'any')}")
    for _, _, _, tid, t, g, d, L, ok, why in rows:
        geom = f"{g['angle_deg']} deg V" if g["kind"] == "vee" else (f"flutes {L:.3f} in" if L else "flutes ?")
        extra = f", upcut tip {float(g['upcut_len_mm']) / IN:.3f} in" if g["upcut_len_mm"] else ""
        print(f"  {'OK   ' if ok else 'NO   '}{tid}  {t['name'][:52]:52s} dia {d:.3f}  {geom}{extra}  {g['flutes'] or '?'}FL {g['direction'] or ''}  qty {t['qty']}"
              + (f"   <- {why}" if why else ""))
    for u in unknown:
        print(f"  UNKNOWN  {u}: no row in cutter_geometry.csv")
    good = [r for r in rows if r[8]]
    if not good:
        print("NOTHING ON HAND CAN MAKE THIS CUT. Change the cut, or order a cutter and say so.")
        sys.exit(1)
    best = good[0]
    print(f"pick: {best[3]} {best[4]['name']}")
    feeds = os.path.join(HERE, "..", "feeds", "feeds_library.csv")
    if os.path.exists(feeds):
        mine = [r for r in csv.reader(open(feeds)) if len(r) > 2 and r[2] == best[3]]
        print(f"feeds library rows for {best[3]}: " + (", ".join(r[0] for r in mine) if mine else "none yet; derive one and record it"))


if __name__ == "__main__":
    main()
