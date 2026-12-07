"""Render the M6 bench organizer labels through label-print.py's own renderer.
Writes one 70 px tall PNG per label (the raster the LW-PX400 gets), a contact
sheet preview, and print-m6-labels.sh (NOT run here)."""
import importlib.util, os, shlex
from PIL import Image, ImageDraw, ImageFont
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'labels')
spec = importlib.util.spec_from_file_location('label_print', '/Users/jared/labnode-scripts/label-print.py')
lp = importlib.util.module_from_spec(spec); spec.loader.exec_module(lp)

# (bin, text, font size px)
LABELS = [
    ('B5', 'M6×12 SHCS', 44), ('B1', 'M6×16 SHCS', 44), ('B3', 'M6×20 SHCS', 44),
    ('D1', 'M6×25 SHCS', 44), ('D3', 'M6×30 SHCS', 44), ('C5', 'M6×40 SHCS', 44),
    ('D5', 'M6×50 SHCS', 44), ('A1', 'M6 WASHER', 44), ('A3', 'M6 FENDER', 44),
    ('B7', 'M6 HEX NUT', 44), ('D7', 'M6 NYLOC', 44), ('E5', 'M6 INSERT', 44),
    ('A5', 'BITS 5+6', 44),
    ('CASE', 'M6 · REASY BENCH STOCK · NOT SHOP STOCK', 30),
    ('STACK', 'M6', 56),
]
rows = []
for i, (binid, text, size) in enumerate(LABELS, 1):
    length = 1.86 if binid not in ('CASE', 'STACK') else None
    img = lp.render_label([text], size=size, length_in=length)
    ink = img.point(lambda p: 255 if p < 128 else 0).getbbox()
    if ink:
        band = img.crop((0, ink[1], img.size[0], ink[3]))
        centred = Image.new('L', img.size, 255)
        centred.paste(band, (0, (img.size[1] - band.size[1]) // 2))
        img = centred
    fn = '%02d_%s.png' % (i, binid)
    img.save(os.path.join(OUT, fn))
    rows.append((binid, text, size, img, fn, length))

# contact sheet: actual pixels x2, grey ground so the white tape edge shows
S = 2
pad = 24
cap = ImageFont.truetype('/System/Library/Fonts/Menlo.ttc', 22)
W = max(r[3].size[0] for r in rows) * S + 2 * pad + 330
H = sum(r[3].size[1] * S + pad for r in rows) + pad + 60
sheet = Image.new('RGB', (W, H), (200, 204, 201))
d = ImageDraw.Draw(sheet)
d.text((pad, 16), 'M6 bench organizer labels, 12 mm tape, 180 dpi, shown 2x', fill=(40, 40, 40), font=cap)
y = 60
for binid, text, size, img, fn, length in rows:
    big = img.resize((img.size[0] * S, img.size[1] * S), Image.NEAREST).convert('RGB')
    sheet.paste(big, (pad + 330, y))
    d.text((pad, y + 40), '%-5s %3d mm  %dpx' % (binid, round(img.size[0] / 180 * 25.4), size), fill=(40, 40, 40), font=cap)
    y += img.size[1] * S + pad
sheet.save(os.path.join(HERE, 'm6-labels-preview.png'))

with open(os.path.join(HERE, 'print-m6-labels.sh'), 'w') as f:
    f.write("""#!/bin/sh
# M6 bench organizer labels for the Epson LW-PX400 (12 mm tape). One auto-cut label per PNG.
# Run from the mini once the organizer is on the bench. NOT run on 2026-12-07.
# Prints the PNGs in ./labels (rendered by build_labels.py through label-print.py's own
# render_label, ink centred on the tape) with label-print.py --image.
set -e
cd "$(dirname "$0")"
scp ~/labnode-scripts/label-print.py mac:/tmp/label-print.py
ssh mac "mkdir -p /tmp/m6-labels"
scp labels/*.png mac:/tmp/m6-labels/
""")
    for binid, text, size, img, fn, length in rows:
        f.write('ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/%s"   # %s  %s  %d mm\n' % (fn, binid, text, round(img.size[0] / 180 * 25.4)))
os.chmod(os.path.join(HERE, 'print-m6-labels.sh'), 0o755)
for binid, text, size, img, fn, length in rows:
    print('%-6s %-42s %2dpx %4d px = %5.1f mm  %s' % (binid, text, size, img.size[0], img.size[0] / 180 * 25.4, fn))
