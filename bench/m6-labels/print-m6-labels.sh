#!/bin/sh
# M6 bench organizer labels for the Epson LW-PX400 (12 mm tape). One auto-cut label per PNG.
# Run from the mini once the organizer is on the bench. NOT run on 2026-12-07.
# Prints the PNGs in ./labels (rendered by build_labels.py through label-print.py's own
# render_label, ink centred on the tape) with label-print.py --image.
set -e
cd "$(dirname "$0")"
scp ~/labnode-scripts/label-print.py mac:/tmp/label-print.py
ssh mac "mkdir -p /tmp/m6-labels"
scp labels/*.png mac:/tmp/m6-labels/
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/01_B5.png"   # B5  M6×12 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/02_B1.png"   # B1  M6×16 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/03_B3.png"   # B3  M6×20 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/04_D1.png"   # D1  M6×25 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/05_D3.png"   # D3  M6×30 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/06_C5.png"   # C5  M6×40 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/07_D5.png"   # D5  M6×50 SHCS  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/08_A1.png"   # A1  M6 WASHER  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/09_A3.png"   # A3  M6 FENDER  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/10_B7.png"   # B7  M6 HEX NUT  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/11_D7.png"   # D7  M6 NYLOC  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/12_E5.png"   # E5  M6 INSERT  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/13_A5.png"   # A5  BITS 5+6  47 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/14_CASE.png"   # CASE  M6 · REASY BENCH STOCK · NOT SHOP STOCK  107 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/m6-labels/15_STACK.png"   # STACK  M6  20 mm
