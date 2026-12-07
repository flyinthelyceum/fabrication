"""Render the bench hardware cabinet labels through label-print.py's own renderer.

The cabinet is one 18-drawer steel drawer cabinet, six drawers wide and three
high. A drawer is named by column (A to F, left to right) and row (1 to 3, top
to bottom); a compartment by its position front to back (1 to 4). D1-2 is
column D, top row, second compartment.

DRAWERS below is the drawer map, and the only place it is written. This script
turns it into one 70 px tall PNG per label (the raster the LW-PX400 gets), a
preview laid out like the cabinet face, drawer-map.txt, and
print-hardware-labels.sh (NOT run here).

Three kinds of label, all on 12 mm tape:
  front        one per drawer, on the drawer face
  compartment  one per filled compartment, on the divider behind it (the rear
               compartment's goes on the drawer's back wall)
  cabinet      one, on the cabinet top edge
"""
import importlib.util, os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'labels')
spec = importlib.util.spec_from_file_location('label_print', '/Users/jared/labnode-scripts/label-print.py')
lp = importlib.util.module_from_spec(spec); spec.loader.exec_module(lp)

COMPARTMENT_IN = 2.4   # CHOICE: printed label length, shorter than a divider is wide  # lint: not-a-measurement
FRONT_IN = 4.25        # CHOICE: printed label length, shorter than a drawer face is wide  # lint: not-a-measurement
MARGIN_PX = 24         # CHOICE: clear tape at each end of the text  # lint: not-a-measurement
SIZES = (44, 40, 36, 32, 28)   # CHOICE: type sizes tried largest first  # lint: not-a-measurement

# BTN = button head socket screw, SHCS = socket head cap screw, PAN = pan head,
# M-F = male-female standoff, F-F = female-female standoff.
# (drawer, front label, [(compartment label, what is in it) front to back]); None = spare
DRAWERS = [
    ('A1', 'A1 · M2 SCREWS 6-20', [
        ('M2×6 PAN', 'M2 x 6 pan head screws, 40 (standoff kit)'),
        ('M2×8 BTN', 'M2 x 8 button heads, 30 (bolt kit)'),
        ('M2×12 BTN', 'M2 x 12 button heads, 30 (bolt kit)'),
        ('M2×16+20 BTN', 'M2 x 16 and M2 x 20 button heads, 30 each (bolt kit)')]),
    ('A2', 'A2 · M2 + M2.5 NUTS', [
        ('M2 NUT', 'M2 hex nuts, 130 (bolt kit) and 40 (standoff kit)'),
        ('M2 WASHER', 'M2 flat washers, 130; M2 lock washers, 130, in a zip bag (bolt kit)'),
        ('M2.5×6 PAN', 'M2.5 x 6 pan head screws, 40 (standoff kit)'),
        ('M2.5 NUT', 'M2.5 hex nuts, 40 (standoff kit)')]),
    ('A3', 'A3 · STANDOFFS M2 + M2.5', [
        ('M2 STANDOFF M-F', 'M2 male-female brass standoffs 6, 10, 15, 20 mm, 10 each (standoff kit)'),
        ('M2 STANDOFF F-F', 'M2 female-female brass standoffs 6, 10, 15, 20 mm, 10 each (standoff kit)'),
        ('M2.5 STANDOFF M-F', 'M2.5 male-female brass standoffs 6, 10, 15, 20 mm, 10 each (standoff kit)'),
        ('M2.5 STANDOFF F-F', 'M2.5 female-female brass standoffs 6, 10, 15, 20 mm, 10 each (standoff kit)')]),
    ('B1', 'B1 · M3 SCREWS 6-16', [
        ('M3×6 PAN', 'M3 x 6 pan head screws, 40 (standoff kit)'),
        ('M3×8 BTN', 'M3 x 8 button heads, 30 (bolt kit)'),
        ('M3×12 BTN', 'M3 x 12 button heads, 30 (bolt kit)'),
        ('M3×16 BTN', 'M3 x 16 button heads, 30 (bolt kit)')]),
    ('B2', 'B2 · M3 SCREWS 20-30 + NUT', [
        ('M3×20 BTN', 'M3 x 20 button heads, 30 (bolt kit)'),
        ('M3×25 SHCS', 'M3 x 25 socket head cap screws, 100 (Bolt Depot 13640)'),
        ('M3×30 SHCS', 'M3 x 30 socket head cap screws, 100 (Bolt Depot 13641)'),
        ('M3 NUT', 'M3 hex nuts, 130 (bolt kit) and 40 (standoff kit)')]),
    ('B3', 'B3 · M3 NYLOC, WASHER, STANDOFF', [
        ('M3 NYLOC', 'M3 nylon insert lock nuts, 100 (Bolt Depot 4370)'),
        ('M3 WASHER', 'M3 flat washers, 130; M3 lock washers, 130, in a zip bag (bolt kit)'),
        ('M3 STANDOFF M-F', 'M3 male-female brass standoffs 6, 10, 15, 20 mm, 10 each (standoff kit)'),
        ('M3 STANDOFF F-F', 'M3 female-female brass standoffs 6, 10, 15, 20 mm, 10 each (standoff kit)')]),
    ('C1', 'C1 · M4 SCREWS 8-20', [
        ('M4×8 BTN', 'M4 x 8 button heads, 20 (bolt kit)'),
        ('M4×12 BTN+SHCS', 'M4 x 12: button heads, 20 (bolt kit); socket head cap screws, 100 (Bolt Depot 6507)'),
        ('M4×16 BTN', 'M4 x 16 button heads, 20 (bolt kit)'),
        ('M4×20 BTN+SHCS', 'M4 x 20: button heads, 20 (bolt kit); socket head cap screws, 100 (Bolt Depot 6510)')]),
    ('C2', 'C2 · M4×30, NUTS, WASHER', [
        ('M4×30 SHCS', 'M4 x 30 socket head cap screws, 100 (Bolt Depot 6512)'),
        ('M4 NUT', 'M4 hex nuts, 90 (bolt kit)'),
        ('M4 NYLOC', 'M4 nylon insert lock nuts, 100 (Bolt Depot 4802)'),
        ('M4 WASHER', 'M4 flat washers, 90; M4 lock washers, 90, in a zip bag (bolt kit)')]),
    ('C3', 'C3 · M5', [
        ('M5×8+12 BTN', 'M5 x 8 and M5 x 12 button heads, 15 each (bolt kit)'),
        ('M5×16+20 BTN', 'M5 x 16 and M5 x 20 button heads, 15 each (bolt kit)'),
        ('M5 NUT', 'M5 hex nuts, 65 (bolt kit)'),
        ('M5 WASHER', 'M5 flat washers, 65; M5 lock washers, 65, in a zip bag (bolt kit)')]),
    ('D1', 'D1 · M6 × 12, 16, 20', [
        ('M6×12 SHCS', 'M6 x 12 socket head cap screws, 25 (Bolt Depot 6537)'),
        ('M6×16 SHCS', 'M6 x 16 socket head cap screws, 100 (Bolt Depot 6539)'),
        ('M6×20 SHCS', 'M6 x 20 socket head cap screws, 100 (Bolt Depot 6540)')]),
    ('D2', 'D2 · M6 × 25, 30', [
        ('M6×25 SHCS', 'M6 x 25 socket head cap screws, 100 (Bolt Depot 6541)'),
        ('M6×30 SHCS', 'M6 x 30 socket head cap screws, 100 (Bolt Depot 6542)'),
        None]),
    ('D3', 'D3 · M6 × 40, 50', [
        ('M6×40 SHCS', 'M6 x 40 socket head cap screws, 25 (Bolt Depot 6544)'),
        ('M6×50 SHCS', 'M6 x 50 socket head cap screws, 25 (Bolt Depot 6546)'),
        None]),
    ('E1', 'E1 · M6 WASHERS + NUTS', [
        ('M6 WASHER', 'M6 flat washers, 100 (Bolt Depot 4527)'),
        ('M6 FENDER', 'M6 fender washers, 100 (Bolt Depot 17831)'),
        ('M6 HEX NUT', 'M6 hex nuts, 100 (Bolt Depot 4786)'),
        ('M6 NYLOC', 'M6 nylon insert lock nuts, 100 (Bolt Depot 4804)')]),
    ('E2', 'E2 · M6 WOOD INSERT + BITS', [
        ('M6 WOOD INSERT', 'M6 flush threaded inserts for wood and MDF, 50 (Bolt Depot 23881); they take the M6 screws in D1 to D3'),
        ('BITS 5+6', '5 mm Allen bit (M6 cap screws) and 6 mm Allen bit (M6 wood inserts) (Bolt Depot 19501, 19502)'),
        None,
        None]),
    ('E3', 'E3 · HEAT-SET M5', [
        ('M5×6 HEAT-SET', 'M5 x 6 heat-set brass inserts, 20 (insert kit); they take the M5 screws in C3'),
        ('M5×8 HEAT-SET', 'M5 x 8 heat-set brass inserts, 20 (insert kit)'),
        ('M5×10 HEAT-SET', 'M5 x 10 heat-set brass inserts, 20 (insert kit)'),
        None]),
    ('F1', 'F1 · HEAT-SET M2', [
        ('M2×4 HEAT-SET', 'M2 x 4 heat-set brass inserts, 40 (insert kit); they take the M2 screws in A1'),
        ('M2×6 HEAT-SET', 'M2 x 6 heat-set brass inserts, 40 (insert kit)'),
        ('M2×8 HEAT-SET', 'M2 x 8 heat-set brass inserts, 40 (insert kit)'),
        ('M2×10 HEAT-SET', 'M2 x 10 heat-set brass inserts, 40 (insert kit)')]),
    ('F2', 'F2 · HEAT-SET M3', [
        ('M3×4 HEAT-SET', 'M3 x 4 heat-set brass inserts, 40 (insert kit); they take the M3 screws in B1 and B2'),
        ('M3×6 HEAT-SET', 'M3 x 6 heat-set brass inserts, 40 (insert kit)'),
        ('M3×8 HEAT-SET', 'M3 x 8 heat-set brass inserts, 40 (insert kit)'),
        ('M3×10 HEAT-SET', 'M3 x 10 heat-set brass inserts, 40 (insert kit)')]),
    ('F3', 'F3 · HEAT-SET M4', [
        ('M4×4 HEAT-SET', 'M4 x 4 heat-set brass inserts, 30 (insert kit); they take the M4 screws in C1 and C2'),
        ('M4×6 HEAT-SET', 'M4 x 6 heat-set brass inserts, 30 (insert kit)'),
        ('M4×8 HEAT-SET', 'M4 x 8 heat-set brass inserts, 30 (insert kit)'),
        ('M4×10 HEAT-SET', 'M4 x 10 heat-set brass inserts, 30 (insert kit)')]),
]
CABINET = 'REASY BENCH STOCK · M2 TO M6 · NOT SHOP STOCK'


def render(text, length_in):
    """Largest type from SIZES whose text fits the fixed length, ink centred on the tape."""
    for size in SIZES:
        natural = lp.render_label([text], size=size)          # width = text + 2 x 30 px
        if length_in is None or natural.size[0] - 60 + 2 * MARGIN_PX <= int(length_in * lp.DPI):
            break
    img = lp.render_label([text], size=size, length_in=length_in)
    ink = img.point(lambda p: 255 if p < 128 else 0).getbbox()
    if ink:
        band = img.crop((0, ink[1], img.size[0], ink[3]))
        centred = Image.new('L', img.size, 255)
        centred.paste(band, (0, (img.size[1] - band.size[1]) // 2))
        img = centred
        assert ink[0] >= MARGIN_PX - 2 and ink[2] <= img.size[0] - MARGIN_PX + 2, 'text overruns the label: %s' % text
    return img, size


def main():
    for f in os.listdir(OUT):
        if f.endswith('.png'):
            os.remove(os.path.join(OUT, f))
    labels = []      # (file, where, text, size px, image)
    for drawer, front, comps in DRAWERS:
        img, size = render(front, FRONT_IN)
        labels.append(('%s_0_front.png' % drawer, drawer + ' front', front, size, img))
        for n, comp in enumerate(comps, 1):
            if comp is None:
                continue
            img, size = render(comp[0], COMPARTMENT_IN)
            labels.append(('%s_%d.png' % (drawer, n), '%s-%d' % (drawer, n), comp[0], size, img))
    img, size = render(CABINET, None)
    labels.append(('CABINET.png', 'cabinet', CABINET, size, img))
    for fn, where, text, size, img in labels:
        img.save(os.path.join(OUT, fn))
    by_file = {l[0]: l for l in labels}

    # preview: the cabinet face, six columns by three rows, labels at actual pixels
    cap = ImageFont.truetype('/System/Library/Fonts/Menlo.ttc', 20)
    pad, gap = 20, 10
    cell_w = int(FRONT_IN * lp.DPI) + 2 * pad
    cell_h = pad + 5 * (70 + gap) + pad
    cols, rows = 'ABCDEF', '123'
    W = len(cols) * cell_w + pad * 2
    H = 60 + len(rows) * cell_h + 70 + 3 * pad
    sheet = Image.new('RGB', (W, H), (200, 204, 201))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 18), 'Bench hardware cabinet, drawers as they sit (A to F left to right, 1 to 3 top to bottom). '
           'Per drawer: the face label, then the compartment labels front to back. 12 mm tape, 180 dpi, actual pixels.',
           fill=(40, 40, 40), font=cap)
    for drawer, front, comps in DRAWERS:
        x0 = pad + cols.index(drawer[0]) * cell_w
        y0 = 60 + rows.index(drawer[1]) * cell_h
        d.rectangle((x0 + 4, y0 + 4, x0 + cell_w - 4, y0 + cell_h - 4), outline=(120, 124, 121), width=2)
        y = y0 + pad
        sheet.paste(by_file['%s_0_front.png' % drawer][4].convert('RGB'), (x0 + pad, y))
        y += 70 + gap
        for n, comp in enumerate(comps, 1):
            d.text((x0 + pad, y + 24), str(n), fill=(40, 40, 40), font=cap)
            if comp is None:
                d.text((x0 + pad + 40, y + 24), 'spare', fill=(90, 90, 90), font=cap)
            else:
                sheet.paste(by_file['%s_%d.png' % (drawer, n)][4].convert('RGB'), (x0 + pad + 40, y))
            y += 70 + gap
    sheet.paste(by_file['CABINET.png'][4].convert('RGB'), (pad, 60 + len(rows) * cell_h + pad))
    sheet.save(os.path.join(HERE, 'hardware-labels-preview.png'))

    with open(os.path.join(HERE, 'drawer-map.txt'), 'w') as f:
        f.write('drawer\tcompartment\tlabel\tcontents\n')
        for drawer, front, comps in DRAWERS:
            f.write('%s\tface\t%s\t\n' % (drawer, front))
            for n, comp in enumerate(comps, 1):
                f.write('%s\t%d\t%s\t%s\n' % ((drawer, n) + (comp if comp else ('', 'spare'))))

    with open(os.path.join(HERE, 'print-hardware-labels.sh'), 'w') as f:
        f.write("""#!/bin/sh
# Bench hardware cabinet labels for the Epson LW-PX400 (12 mm tape). One auto-cut label per PNG.
# Run from the mini once the cabinet is on the wall. NOT run on 2026-12-07.
# Prints the PNGs in ./labels (rendered by build_labels.py through label-print.py's own
# render_label, ink centred on the tape) with label-print.py --image, in drawer order:
# the face label first, then that drawer's compartments front to back.
set -e
cd "$(dirname "$0")"
scp ~/labnode-scripts/label-print.py mac:/tmp/label-print.py
ssh mac "mkdir -p /tmp/hardware-labels"
scp labels/*.png mac:/tmp/hardware-labels/
""")
        for fn, where, text, size, img in labels:
            f.write('ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/%s"   # %s  %s  %d mm\n'
                    % (fn, where, text, round(img.size[0] / lp.DPI * 25.4)))
    os.chmod(os.path.join(HERE, 'print-hardware-labels.sh'), 0o755)

    for fn, where, text, size, img in labels:
        print('%-10s %-46s %2dpx %4d px = %5.1f mm  %s' % (where, text, size, img.size[0], img.size[0] / lp.DPI * 25.4, fn))
    filled = sum(1 for _, _, comps in DRAWERS for c in comps if c)
    laid = sum(len(comps) for _, _, comps in DRAWERS)
    print('%d labels: %d faces, %d compartments, 1 cabinet. %d compartments laid out, %d spare, %d dividers in use.'
          % (len(labels), len(DRAWERS), filled, laid, laid - filled, sum(len(comps) - 1 for _, _, comps in DRAWERS)))


if __name__ == '__main__':
    main()
