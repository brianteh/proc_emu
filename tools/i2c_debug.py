#!/usr/bin/env python3
"""i2c_debug.py — golden-model-only dry run of the i2c_master program with
a stripped I2C slave peer, printing the wire timeline. Used to debug the
peer model without the simulator."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden import EngineModel  # noqa: E402

BUILD = Path(__file__).resolve().parents[1] / "build"

words = [int(w, 16) for w in (BUILD / "i2c_master.hex").read_text().split()]
cfg = json.loads((BUILD / "i2c_master.cfg.json").read_text())

BP = 24
CODEC = cfg["codec"]
m = EngineModel(words, BP, {"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                           "AIN": cfg["map"]["AIN"]},
               prog_depth=len(words), codec=CODEC)
m.push_tx(0x77)
m.start()

sda_vp, scl_vp = cfg["map"]["DATA"], cfg["map"]["CLK"]

# open-drain wire model (engine side only)
pull_sda = False   # slave pulls
pull_scl = False


def wire(sda, scl, pull_sda, pull_scl):
    s = 0 if pull_sda else 1
    if sda[1] and sda[0] == 0:
        s = 0
    c = 0 if pull_scl else 1
    if scl[1] and scl[0] == 0:
        c = 0
    return s, c


prev = (1, 1)
hist = [0, 0, 0, 0]
edge_hist = [(0, 0)]
printed = 0
sda_lvl = scl_lvl = 1
for k in range(26 * BP + 80):
    # engine drives are applied to the wire the cycle they are read out
    sda_now, scl_now = wire(m.drv["data"], m.drv["clk"], pull_sda, pull_scl)
    level = (sda_now << sda_vp) | (scl_now << scl_vp)
    rise = level & ~hist[1]
    fall = ~level & hist[1] & 0x7FFFF
    m.step(level, rise, fall)
    if printed < 120:
        print(f"k={k:4d} st={m.state} pc={m.pc:2d} SDA={sda_now} SCL={scl_now} "
              f"pull=({int(pull_sda)},{int(pull_scl)}) "
              f"drv={m.drv['data']}/{m.drv['clk']} rx={list(m.rx)}")
        printed += 1
    hist = [level, hist[0], hist[1], hist[2]]
