#!/usr/bin/env python3
"""rx_debug.py — run the golden model alone against the uart_rx program and
the same stimulus the cocotb test uses, printing engine progress."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden import EngineModel  # noqa: E402

BUILD = Path(__file__).resolve().parents[1] / "build"

words = [int(w, 16) for w in (BUILD / "uart_rx.hex").read_text().split()]
cfg = json.loads((BUILD / "uart_rx.cfg.json").read_text())

BP = 16
m = EngineModel(words, BP, {"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                            "AIN": cfg["map"]["AIN"]}, prog_depth=len(words))


def frame_wave(byte):
    bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
    wave = []
    for b in bits:
        wave += [b] * BP
    return wave


stim = [1] * (4 * BP) + frame_wave(0x3C) + [1] * (2 * BP)

# pe_sync replica, calibrated against the RTL (see test_engine.py):
# engine at rise m consumes raw_(m-2), edges against raw_(m-3)
hist = [0, 0, 0, 0]
m.start()

for k in range(len(stim) + 3):
    raw = (stim[k] if k < len(stim) else 1) << cfg["map"]["DIN"]
    level = hist[1]
    rise = hist[1] & ~hist[2]
    fall = ~hist[1] & hist[2] & 0x7FFFF
    m.step(level, rise, fall)
    if m.state != 4 or k % 8 == 0 or m.rx_push:   # print non-SHIFT or every 8
        print(f"k={k:4d} st={m.state} pc={m.pc:2d} lvl={(level >> cfg['map']['DIN']) & 1} "
              f"drv={m.drv['data']} isr={m.isr:08b} rx={list(m.rx)}")
    if m.rx_push:
        print(f"  -> PUSH_RX byte={m.rx_byte:02x}")
    hist = [raw, hist[0], hist[1], hist[2]]
