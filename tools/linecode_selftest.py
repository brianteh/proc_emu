#!/usr/bin/env python3
"""
linecode_selftest — pins the three facts tools/linecode.py documents.

The point is not to re-test the decoders against themselves; it is to make
falsifiable the claims that a future "tidy-up" would otherwise break silently:

  1. the 8N1 stop-bit sample carries the ISA `+2`, and the resume point sits
     inside that stop bit, so back-to-back frames are not skipped;
  2. 8N1 accepts an 8N2 stream but 8N2 REJECTS an 8N1 stream (one extra bit
     of idle is demanded) — the two framings are not interchangeable;
  3. the segment-anchored and counter NRZI decoders disagree by construction
     (bp=8, held segment L=18 -> 1 vs 2 ones) and neither may be "fixed" into
     the other.

Plus the CRC oracles are cross-checked byte-wise vs bit-serial, which is the
only independent thing they can be checked against.

Usage: python3 tools/linecode_selftest.py   ->  LINECODE_SELFTEST_OK (exit 0)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linecode  # noqa: E402

cases = []


def case(name, fn):
    try:
        fn()
        cases.append((name, True, ""))
    except Exception as e:  # noqa: BLE001 - a failing assertion is a finding
        cases.append((name, False, f"{type(e).__name__}: {e}"))


def log(levels):
    return [(i, lvl) for i, lvl in enumerate(levels)]


# ---------------------------------------------------------------- 1. 8N1
def f_8n1_roundtrip():
    for bp in (8, 16, 64):
        for byte in (0x00, 0x53, 0xA7, 0xFF):
            wave = [1] * (2 * bp) + linecode.uart_wave(byte, bp)
            assert linecode.decode_uart(log(wave), bp) == [byte], (bp, hex(byte))


def f_8n1_back_to_back():
    """Resume-inside-stop-bit: two frames separated by no extra idle."""
    bp = 16
    wave = [1] * (2 * bp) + linecode.uart_wave(0xA7, bp) + linecode.uart_wave(0x53, bp)
    assert linecode.decode_uart(log(wave), bp) == [0xA7, 0x53]


def f_8n1_accepts_8n2():
    bp = 16
    wave = [1] * (2 * bp) + linecode.async8n2_wave(0x3C, bp)
    assert linecode.decode_uart(log(wave), bp) == [0x3C]


def f_8n1_rejects_bad_stop():
    """Stop bit low => frame dropped, not reported."""
    bp = 16
    wave = [1] * (2 * bp) + linecode.uart_wave(0x53, bp)
    start = 2 * bp
    stop_idx = start + 9 * bp + bp // 2 + 2     # the `+2` the ISA defines
    wave[stop_idx] = 0                          # clobber the SAMPLED stop
    assert linecode.decode_uart(log(wave), bp) == []


# ---------------------------------------------------------------- 2. A82
def f_8n2_roundtrip():
    for bp in (8, 16, 64):
        wave = [1] * (2 * bp) + linecode.async8n2_wave(0x5A, bp)
        assert linecode.decode_async8n2(log(wave), bp) == [0x5A], bp


def f_8n2_rejects_8n1():
    """The second stop sample lands past a 10-period 8N1 wave: dropped."""
    for bp in (8, 16, 64):
        wave = [1] * (2 * bp) + linecode.uart_wave(0x53, bp)
        assert linecode.decode_async8n2(log(wave), bp) == [], bp


def f_8n2_requires_both_stops():
    bp = 16
    wave = [1] * (2 * bp) + linecode.async8n2_wave(0x11, bp)
    start = 2 * bp                              # levels[2*bp-1]==1 -> levels[2*bp]==0
    s2 = start + 10 * bp + bp // 2              # second stop sample
    wave[s2] = 0
    assert linecode.decode_async8n2(log(wave), bp) == []


# ---------------------------------------------------------------- 3. NRZI
def f_nrzi_divergence():
    """The documented disagreement: 1 vs 2 ones for a held segment."""
    bp = 8
    levels = [1] * 4 + [0] * 18
    seg = linecode.nrzi_decode_segment(levels, bp)
    cnt = linecode.nrzi_decode_counter(levels, bp)
    assert seg == [0, 1], seg
    assert cnt == [0, 1, 1], cnt
    assert seg != cnt


def f_nrzi_roundtrip():
    for bp in (8, 16):
        bits = [0, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0]
        levels = []
        for lvl in linecode.nrzi_encode(bits):
            levels += [lvl] * bp
        assert linecode.nrzi_decode_segment(levels, bp)[:len(bits)] == bits, bp


def f_nrzi_grid_truncation():
    bp = 8
    levels = [1] * bp
    try:
        linecode.nrzi_decode_grid(levels, 0, bp, 4)   # 4 bits from 1 bit
    except AssertionError as e:
        assert "truncated" in str(e)
        return
    raise AssertionError("grid decoder accepted a truncated packet")


# ------------------------------------------------------- 4. stuff / CRC
def f_stuff_roundtrip():
    for bits in ([1] * 20, [0, 1, 1, 1, 1, 1, 1, 0], [1] * 5 + [0] * 5):
        assert linecode.destuff_stream(linecode.stuff_stream(bits)) == bits


def f_stuff_error():
    try:
        linecode.destuff_stream([1] * 6 + [1])
    except ValueError as e:
        assert "stuff error" in str(e)
        return
    raise AssertionError("destuff accepted 7 runs of ones")


def f_crc_crosscheck():
    msg = bytes(range(256)) * 2
    bytewise = linecode.crc16_ccitt(msg)
    bits = []
    for b in msg:
        bits += linecode.bits_of(b)
    assert bytewise == linecode.serial_crc_residue(bits)
    # the canonical CRC-16/CCITT-FALSE check value
    assert linecode.crc16_ccitt(b"123456789") == 0x29B1


def f_bits_of_defaults():
    assert linecode.bits_of(0xA7) == [1, 0, 1, 0, 0, 1, 1, 1]
    assert linecode.bits_of(0xA7, msb=False) == [1, 1, 1, 0, 0, 1, 0, 1]


for name, fn in list(globals().items()):
    if name.startswith("f_"):
        case(name[2:].replace("_", " "), fn)

fail = 0
for name, ok, err in cases:
    print(f"  {'ok  ' if ok else 'FAIL'}  {name:28s} {err}")
    if not ok:
        fail += 1

if fail:
    print(f"LINECODE_SELFTEST_FAILED ({fail}/{len(cases)} cases)")
    sys.exit(1)
print(f"LINECODE_SELFTEST_OK ({len(cases)} cases)")
