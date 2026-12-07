#!/bin/sh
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
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A1_0_front.png"   # A1 front  A1 · M2 SCREWS 6-20  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A1_1.png"   # A1-1  M2×6 PAN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A1_2.png"   # A1-2  M2×8 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A1_3.png"   # A1-3  M2×12 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A1_4.png"   # A1-4  M2×16+20 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A2_0_front.png"   # A2 front  A2 · M2 + M2.5 NUTS  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A2_1.png"   # A2-1  M2 NUT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A2_2.png"   # A2-2  M2 WASHER  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A2_3.png"   # A2-3  M2.5×6 PAN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A2_4.png"   # A2-4  M2.5 NUT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A3_0_front.png"   # A3 front  A3 · STANDOFFS M2 + M2.5  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A3_1.png"   # A3-1  M2 STANDOFF M-F  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A3_2.png"   # A3-2  M2 STANDOFF F-F  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A3_3.png"   # A3-3  M2.5 STANDOFF M-F  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/A3_4.png"   # A3-4  M2.5 STANDOFF F-F  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B1_0_front.png"   # B1 front  B1 · M3 SCREWS 6-16  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B1_1.png"   # B1-1  M3×6 PAN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B1_2.png"   # B1-2  M3×8 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B1_3.png"   # B1-3  M3×12 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B1_4.png"   # B1-4  M3×16 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B2_0_front.png"   # B2 front  B2 · M3 SCREWS 20-30 + NUT  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B2_1.png"   # B2-1  M3×20 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B2_2.png"   # B2-2  M3×25 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B2_3.png"   # B2-3  M3×30 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B2_4.png"   # B2-4  M3 NUT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B3_0_front.png"   # B3 front  B3 · M3 NYLOC, WASHER, STANDOFF  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B3_1.png"   # B3-1  M3 NYLOC  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B3_2.png"   # B3-2  M3 WASHER  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B3_3.png"   # B3-3  M3 STANDOFF M-F  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/B3_4.png"   # B3-4  M3 STANDOFF F-F  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C1_0_front.png"   # C1 front  C1 · M4 SCREWS 8-20  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C1_1.png"   # C1-1  M4×8 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C1_2.png"   # C1-2  M4×12 BTN+SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C1_3.png"   # C1-3  M4×16 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C1_4.png"   # C1-4  M4×20 BTN+SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C2_0_front.png"   # C2 front  C2 · M4×30, NUTS, WASHER  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C2_1.png"   # C2-1  M4×30 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C2_2.png"   # C2-2  M4 NUT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C2_3.png"   # C2-3  M4 NYLOC  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C2_4.png"   # C2-4  M4 WASHER  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C3_0_front.png"   # C3 front  C3 · M5  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C3_1.png"   # C3-1  M5×8+12 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C3_2.png"   # C3-2  M5×16+20 BTN  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C3_3.png"   # C3-3  M5 NUT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/C3_4.png"   # C3-4  M5 WASHER  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D1_0_front.png"   # D1 front  D1 · M6 × 12, 16, 20  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D1_1.png"   # D1-1  M6×12 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D1_2.png"   # D1-2  M6×16 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D1_3.png"   # D1-3  M6×20 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D2_0_front.png"   # D2 front  D2 · M6 × 25, 30  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D2_1.png"   # D2-1  M6×25 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D2_2.png"   # D2-2  M6×30 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D3_0_front.png"   # D3 front  D3 · M6 × 40, 50  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D3_1.png"   # D3-1  M6×40 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/D3_2.png"   # D3-2  M6×50 SHCS  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E1_0_front.png"   # E1 front  E1 · M6 WASHERS + NUTS  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E1_1.png"   # E1-1  M6 WASHER  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E1_2.png"   # E1-2  M6 FENDER  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E1_3.png"   # E1-3  M6 HEX NUT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E1_4.png"   # E1-4  M6 NYLOC  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E2_0_front.png"   # E2 front  E2 · M6 WOOD INSERT + BITS  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E2_1.png"   # E2-1  M6 WOOD INSERT  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E2_2.png"   # E2-2  BITS 5+6  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E3_0_front.png"   # E3 front  E3 · HEAT-SET M5  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E3_1.png"   # E3-1  M5×6 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E3_2.png"   # E3-2  M5×8 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/E3_3.png"   # E3-3  M5×10 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F1_0_front.png"   # F1 front  F1 · HEAT-SET M2  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F1_1.png"   # F1-1  M2×4 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F1_2.png"   # F1-2  M2×6 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F1_3.png"   # F1-3  M2×8 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F1_4.png"   # F1-4  M2×10 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F2_0_front.png"   # F2 front  F2 · HEAT-SET M3  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F2_1.png"   # F2-1  M3×4 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F2_2.png"   # F2-2  M3×6 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F2_3.png"   # F2-3  M3×8 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F2_4.png"   # F2-4  M3×10 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F3_0_front.png"   # F3 front  F3 · HEAT-SET M4  108 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F3_1.png"   # F3-1  M4×4 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F3_2.png"   # F3-2  M4×6 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F3_3.png"   # F3-3  M4×8 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/F3_4.png"   # F3-4  M4×10 HEAT-SET  61 mm
ssh mac "arch -x86_64 python3 /tmp/label-print.py --image /tmp/hardware-labels/CABINET.png"   # cabinet  REASY BENCH STOCK · M2 TO M6 · NOT SHOP STOCK  174 mm
