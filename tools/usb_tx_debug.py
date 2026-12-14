#!/usr/bin/env python3
"""usb_tx_debug.py — golden-model-only dry run of usb_tx (no simulator),
checked against the same wire model `verif/engine/test_usb.py` asserts:

  * bit-exact on the BIT_PERIOD grid: `nrzi_decode_grid` == `stuff_stream`,
    which is the F19 no-stretch proof of `test_usb_tx_chain_no_stretch`;
  * the segment-anchored decode (`nrzi_decode_segment`) + destuffer returns
    sync + PID + payload + CRC, the checking-model path of
    `test_usb_tx_matches_golden`;
  * the CRC is `crc16_ccitt([SYNC, PID, PAYLOAD])` — binascii.crc_hqx, the
    independent oracle. SYNC (0x01) IS part of the CRC input of this design;
    omitting it (as this script used to) gives 0x56ac instead of the 0xb00f
    the engine puts on the wire, and every printed wire then disagrees with
    the decoded one from bit 24 on.
  * the decode is NOT `nrzi_decode_counter`: that helper answers a different
    question (how many holds a fixed-cadence transmitter emitted) and
    disagrees with the segment/grid decoders by design — see the
    `tools/linecode.py` module docstring. A dry run built on it can only
    report a disagreement.

Exit status: 0 = the dry run agrees with both wire models; 1 = it does not
(the disagreement is printed); 2 = the build image is missing (run
`make asm`). This is a manual aid, so it must be usable as evidence: a tool
that always printed a disagreement and always exited 0 was worse than none.

Usage: python3 tools/usb_tx_debug.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden import EngineModel  # noqa: E402
from linecode import (bits_of, crc16_ccitt, destuff_stream,  # noqa: E402
                      nrzi_decode_grid, nrzi_decode_segment, stuff_stream)

BUILD = Path(__file__).resolve().parents[1] / "build"

BP = 8
SYNC, PID, PAYLOAD = 0x01, 0x03, 0xFF   # 0xFF forces stuff inserts
WIN_BITS = 72                            # packet window, in bit times


def first_diff(a, b):
    """Index of the first differing bit, or None. Printing the index is the
    difference between "the model is wrong" and "the engine is wrong"."""
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


def main():
    hexf = BUILD / "usb_tx.hex"
    cf = BUILD / "usb_tx.cfg.json"
    if not hexf.is_file() or not cf.is_file():
        print(f"usb_tx_debug: {hexf.name} / {cf.name} not built; "
              f"run `make asm` first", file=sys.stderr)
        return 2

    words = [int(w, 16) for w in hexf.read_text().split()]
    cfg = json.loads(cf.read_text())

    m = EngineModel(words, BP,
                    {"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                     "AIN": cfg["map"]["AIN"]},
                    prog_depth=len(words), codec=cfg["codec"],
                    crc_poly=cfg["crc_poly"], crc_ctrl=cfg["crc_ctrl"],
                    crc_resid=cfg.get("crc_resid", 0))
    m.push_tx(PAYLOAD)
    m.start()

    levels = []
    for _ in range(5 * 11 * BP + 80):
        m.step(0, 0, 0)
        levels.append(m.drv["data"][0])

    # The packet's first bit is SYNC bit 0 (a transition), so the first
    # falling edge on the line is the packet start (as in test_usb.py).
    start = None
    for i in range(1, len(levels)):
        if levels[i - 1] == 1 and levels[i] == 0:
            start = i
            break
    if start is None:
        print("usb_tx_debug: no packet start edge on the wire", file=sys.stderr)
        return 1

    crc = crc16_ccitt([SYNC, PID, PAYLOAD])
    logical = (bits_of(SYNC) + bits_of(PID) + bits_of(PAYLOAD) +
               bits_of(crc >> 8) + bits_of(crc & 0xFF))
    stuffed = stuff_stream(logical)

    print(f"start: {start}  BP: {BP}  crc_hqx([sync,pid,payload]): {crc:#06x}")
    print(f"logical   : {''.join(str(b) for b in logical)}")
    print(f"stuffed   : {''.join(str(b) for b in stuffed)}")

    grid = nrzi_decode_grid(levels, start, BP, len(stuffed))
    seg = nrzi_decode_segment(levels[start:start + WIN_BITS * BP], BP,
                              start_level=1, max_bits=len(stuffed))
    data = destuff_stream(seg)

    print(f"grid wire : {''.join(str(b) for b in grid)}")
    print(f"seg  wire : {''.join(str(b) for b in seg)}")
    print(f"destuffed : {''.join(str(b) for b in data)}")

    bad = 0
    d = first_diff(grid, stuffed)
    if d is not None:
        print(f"MISMATCH grid != stuffed at bit {d}: "
              f"{grid[d] if d < len(grid) else '-'} vs "
              f"{stuffed[d] if d < len(stuffed) else '-'}")
        bad = 1
    d = first_diff(seg, stuffed)
    if d is not None:
        print(f"MISMATCH segment != stuffed at bit {d}")
        bad = 1
    d = first_diff(data, logical)
    if d is not None:
        print(f"MISMATCH destuffed != logical at bit {d} "
              f"({len(data)} bits vs {len(logical)})")
        bad = 1
    if len(grid) != len(stuffed):
        print(f"MISMATCH grid length {len(grid)} != stuffed {len(stuffed)}")
        bad = 1

    if bad:
        print("USB_TX_DRYRUN_FAIL")
        return 1
    print(f"USB_TX_DRYRUN_OK: {len(stuffed)} wire bits on an exact {BP}-cycle "
          f"grid, destuffed to sync/pid/payload/CRC, CRC {crc:#06x}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
