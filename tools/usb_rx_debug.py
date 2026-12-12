#!/usr/bin/env python3
"""usb_rx_debug.py — golden-model-only dry run of usb_rx against the exact
test stimulus timing (harness pe_sync replica). Self-contained."""

import binascii
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden import EngineModel  # noqa: E402

BUILD = Path(__file__).resolve().parents[1] / "build"


def crc16_ccitt(data, init=0xFFFF):
    return binascii.crc_hqx(bytes(data), init)


def serial_crc_residue(bits, poly=0x1021, width=16, init=0xFFFF):
    mask = (1 << width) - 1
    crc = init
    for b in bits:
        fb = ((crc >> (width - 1)) & 1) ^ b
        crc = ((crc << 1) & mask) ^ (poly if fb else 0)
    return crc


def bits_of(byte):
    return [(byte >> (7 - i)) & 1 for i in range(8)]


def stuff_stream(bits):
    out, run = [], 0
    for b in bits:
        out.append(b)
        run = run + 1 if b else 0
        if run == 6:
            out.append(0)
            run = 0
    return out


def nrzi_encode(bits, start_level=1):
    lvl, line = start_level, []
    for b in bits:
        if not b:
            lvl ^= 1
        line.append(lvl)
    return line


words = [int(w, 16) for w in (BUILD / "usb_rx.hex").read_text().split()]
cfg = json.loads((BUILD / "usb_rx.cfg.json").read_text())

BP = 8
PID, PAYLOAD = 0x03, 0xFF
crc = crc16_ccitt([PID, PAYLOAD])
logical = bits_of(0x01) + bits_of(PID) + bits_of(PAYLOAD) + \
    bits_of(crc >> 8) + bits_of(crc & 0xFF)
resid = serial_crc_residue(logical)

m = EngineModel(words, BP, {"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                            "AIN": cfg["map"]["AIN"]},
                prog_depth=len(words), codec=cfg["codec"],
                crc_poly=cfg["crc_poly"], crc_ctrl=cfg["crc_ctrl"],
                crc_resid=resid)
m.start()

stream = stuff_stream(logical)
line = nrzi_encode(stream, start_level=1)
stim = [1] * (4 * BP)
for lvl in line:
    stim += [lvl] * BP
stim += [1] * (6 * BP)

din_vp = cfg["map"]["DIN"]
hist = [0, 0, 0, 0]

funnel_bits = []
_k = [0]
_orig_funnel = m._rx_funnel


def _spy(bit):
    funnel_bits.append((_k[0], bit))
    _orig_funnel(bit)


m._rx_funnel = _spy

for k in range(len(stim)):
    _k[0] = k
    raw = (stim[k] << din_vp) if din_vp < 19 else 0
    level = hist[1]
    rise = hist[1] & ~hist[2]
    fall = ~hist[1] & hist[2] & 0x7FFFF
    m.step(level, rise, fall)
    if 210 <= k <= 300:
        print(f"k={k:4d} st={m.state} pc={m.pc:2d} bit_dly={m.bit_dly:3d} "
              f"edge={int(m.edge_seen)} isr={m.isr:08x} "
              f"lvl={(level >> din_vp) & 1} r={int(bool(rise))} "
              f"f={int(bool(fall))}")
    prev_state = m.state
    hist = [raw, hist[0], hist[1], hist[2]]

print()
print("funneled bits:", "".join(str(b) for _, b in funnel_bits))
print("funnel times:", [t for t, _ in funnel_bits])
expected = logical[:40]
print("expected bits:", "".join(str(b) for b in expected))
print("rx_log:", [hex(b) for b in m.rx_log])
print("crc_ok:", m.crc_ok, "sticky_crcerr:", m.sticky_crcerr,
      "running:", m.running)
print("final crc:", hex(m.crc), "expected resid:", hex(resid))
