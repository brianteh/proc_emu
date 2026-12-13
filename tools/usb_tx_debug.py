#!/usr/bin/env python3
"""usb_tx_debug.py — golden-model-only dry run of usb_tx; decodes the
driven line with the re-arming-counter NRZI model
(`linecode.nrzi_decode_counter`, NOT the segment-anchored decode the
cocotb wire check uses — see the linecode module docstring for why the two
differ)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden import EngineModel  # noqa: E402
from linecode import (bits_of, crc16_ccitt, nrzi_decode_counter,  # noqa: E402
                      stuff_stream)

BUILD = Path(__file__).resolve().parents[1] / "build"

words = [int(w, 16) for w in (BUILD / "usb_tx.hex").read_text().split()]
cfg = json.loads((BUILD / "usb_tx.cfg.json").read_text())

BP = 8
PID, PAYLOAD = 0x03, 0xFF

m = EngineModel(words, BP, {"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                            "AIN": cfg["map"]["AIN"]},
                prog_depth=len(words), codec=cfg["codec"],
                crc_poly=cfg["crc_poly"], crc_ctrl=cfg["crc_ctrl"],
                crc_resid=cfg.get("crc_resid", 0))
m.push_tx(PAYLOAD)
m.start()

levels = []
for _ in range(5 * 11 * BP + 60):
    m.step(0, 0, 0)
    levels.append(m.drv["data"][0])

start = None
for i in range(1, len(levels)):
    if levels[i - 1] == 1 and levels[i] == 0:
        start = i
        break
print("start:", start)
pkt = levels[start:start + 72 * BP]
bits = nrzi_decode_counter(pkt, BP, start_level=1, max_bits=48)
print("decoded:", "".join(str(b) for b in bits))

crc = crc16_ccitt([PID, PAYLOAD])
exp = bits_of(0x01) + bits_of(PID) + bits_of(PAYLOAD) + \
    bits_of(crc >> 8) + bits_of(crc & 0xFF)
exp_stuff = stuff_stream(exp)
print("expected wire:", "".join(str(b) for b in exp_stuff[:48]))
