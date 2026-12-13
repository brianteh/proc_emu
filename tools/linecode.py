# SPDX-License-Identifier: Apache-2.0
"""
linecode.py — line-code helpers shared by the verification suites and the
debug scripts: UART framings, NRZI, USB bit stuffing and the CRC oracles.

Deliberately cocotb-free, simulator-free and IO-free: the suites import this
from `tools/` (both `verif/*/Makefile` put `tools/` on PYTHONPATH) and so do
the `tools/*_debug.py` golden-model dry runs. Nothing here may grow a
dependency on the RTL, on `golden.py`, or on a simulation process — these
models exist to trust NEITHER implementation (the F9 rule).

Three facts to keep in mind before "tidying" anything here:

1. A "log" is a list of `(cycle, level)` tuples as the harnesses record them
   (one sample per simulated clock). Every decoder below ignores the `cycle`
   field: it decodes the level sequence in *index space*, i.e. index k is
   k clock cycles after the first sample. Answers are therefore in cycles,
   not in nanoseconds, and only meaningful for the BIT_PERIOD they were
   recorded at.

2. The 8N1 and 8N2 decoders sample their stop bit(s) differently ON PURPOSE.
   8N1 samples stop at `start + 9*bp + bp//2 + 2` and resumes AT that index;
   the `+2` is the ISA timing of the uart_tx frame (see
   `decode_uart`). 8N2 samples at `start + 9*bp + bp//2` and
   `start + 10*bp + bp//2` with no `+2` and resumes at the second one.
   That is each framing's measured wire timing, not an oversight: do not
   unify the arithmetic.

3. There are THREE NRZI decoders, and two of them look alike and DISAGREE.
   `nrzi_decode_grid` samples a fixed grid (`start + k*bp + bp//2`) and is the
   strictest. `nrzi_decode_segment` is anchored on transitions and tolerates a
   stretched bit period: a held segment of length L yields `(L - bp) // bp`
   ones. `nrzi_decode_counter` re-arms a counter at every transition: it
   yields `(L - 1) // bp` ones. Concretely, bp=8 with a held segment of length
   18: segment says 1, counter says 2. They answer different questions (does
   the packet survive a stretch / how many holds did a fixed-cadence
   transmitter emit) and must not be "fixed" into each other --
   `tools/linecode_selftest.py` fails if anyone tries.
"""

import binascii


# --------------------------------------------------------------- UART 8N1
def decode_uart(log, bp):
    """Decode UART 8N1 LSB-first frames from a (cycle, level) TX log.
    Wire timing produced by the ISA: start change at t0, bit k change at
    t0 + bit_period + k*bit_period, stop at t0 + 9*bit_period + 2."""
    levels = [lvl for _, lvl in log]
    frames = []
    i = 0
    n = len(levels)
    while i < n - 1:
        # find a falling edge (start bit)
        if levels[i] == 1 and levels[i + 1] == 0:
            start = i + 1
            byte = 0
            ok = True
            for b in range(8):
                idx = start + bp + b * bp + bp // 2
                if idx >= n:
                    ok = False
                    break
                if levels[idx]:
                    byte |= 1 << b
            if ok:
                stop = start + 9 * bp + bp // 2 + 2
                if stop < n and levels[stop] == 1:
                    frames.append(byte)
                    # resume INSIDE this frame's stop bit so the next
                    # frame's start edge (as early as +2 cycles later)
                    # is not skipped over
                    i = stop
                    continue
        i += 1
    return frames


def uart_wave(byte, bp):
    """8N1 LSB-first levels, one bit period each."""
    bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
    wave = []
    for b in bits:
        wave += [b] * bp
    return wave


# --------------------------------------------------------------- A82 (8N2)
def async8n2_wave(byte, bp):
    """A82 levels: start + 8 data LSB-first + two stop bits."""
    bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1, 1]
    wave = []
    for b in bits:
        wave += [b] * bp
    return wave


def decode_async8n2(log, bp):
    """Decode A82 (8 data LSB first, two stop bits) from a (cycle, level) log."""
    levels = [lvl for _, lvl in log]
    frames = []
    i, n = 0, len(levels)
    while i < n - 1:
        if levels[i] == 1 and levels[i + 1] == 0:
            start = i + 1
            byte = 0
            ok = True
            for b in range(8):
                idx = start + bp + b * bp + bp // 2
                if idx >= n:
                    ok = False
                    break
                if levels[idx]:
                    byte |= 1 << b
            if ok:
                s1 = start + 9 * bp + bp // 2
                s2 = start + 10 * bp + bp // 2
                if s1 < n and s2 < n and levels[s1] == 1 and levels[s2] == 1:
                    frames.append(byte)
                    i = s2
                    continue
        i += 1
    return frames


# ------------------------------------------------------------------- NRZI
def nrzi_encode(bits, start_level=1):
    """0 = transition, 1 = hold. Per-bit line levels (caller stretches)."""
    lvl = start_level
    line = []
    for b in bits:
        if not b:
            lvl ^= 1
        line.append(lvl)
    return line


def nrzi_decode_grid(levels, start, bp, nbits, start_level=1):
    """Fixed-grid NRZI decode: sample at start + k*bp + bp//2. This is the
    receiver model that would FAIL if packet chaining left any 2-4 cycle
    inter-instruction stretch (the F19 finding)."""
    bits = []
    prev = start_level
    for k in range(nbits):
        idx = start + k * bp + bp // 2
        assert idx < len(levels), "packet truncated"
        lvl = levels[idx]
        bits.append(1 if lvl == prev else 0)
        prev = lvl
    return bits


def nrzi_decode_segment(levels, bp, start_level=1, max_bits=64):
    """Segment-anchored NRZI decode — how a transition-tolerant receiver
    sees the wire: every level change is a 0 bit; between transitions, a
    held segment of length L carries (L - bp) // bp ones. Absorbs the
    2-4 cycle bit-period stretch the engine's inter-instruction gaps add
    (a real receiver would need the USB-week chaining mode; recorded in
    docs/W2_PROGRESS.md).

    NOT the same function as nrzi_decode_counter (see the module
    docstring): for a held segment of length L the two disagree, e.g.
    bp=8, L=18 -> 1 here, 2 there."""
    bits = []
    prev = start_level
    seg_start = 0
    n = len(levels)
    k = 0
    while k < n and len(bits) < max_bits:
        if levels[k] != prev:
            ones = max(0, (k - seg_start - bp) // bp)
            bits += [1] * int(ones)
            bits.append(0)
            prev = levels[k]
            seg_start = k
        k += 1
    if len(bits) < max_bits and n > seg_start:
        # final held segment
        ones = max(0, (n - seg_start - bp) // bp)
        bits += [1] * int(ones)
    return bits[:max_bits]


def nrzi_decode_counter(levels, bp, start_level=1, max_bits=64):
    """Re-arming-counter NRZI decode: a level change is a 0 bit and re-arms
    a hold counter for the next bp cycles; every bp cycles of held line
    emit another 1. This is what the TX dry run uses, matching a
    transmitter that emits one bit per bp.

    NOT the same function as nrzi_decode_segment (see the module
    docstring) and deliberately kept separate: a held segment of length L
    gives (L - 1) // bp ones here versus (L - bp) // bp there, e.g.
    bp=8, L=18 -> 2 here, 1 there."""
    bits = []
    prev = start_level
    k = 0
    n = len(levels)
    next_hold = None
    while k < n and len(bits) < max_bits:
        if levels[k] != prev:
            prev = levels[k]
            bits.append(0)
            next_hold = k + bp
            k += 1
            continue
        if next_hold is not None and k >= next_hold:
            bits.append(1)
            next_hold = k + bp
        k += 1
    # same contract as nrzi_decode_segment: never more than max_bits
    return bits[:max_bits]


# --------------------------------------------------- USB stuffing and CRC
def crc16_ccitt(data, init=0xFFFF):
    """binascii's MSB-first non-reflected CRC-16 — the independent oracle."""
    return binascii.crc_hqx(bytes(data), init)


def serial_crc_residue(bits, poly=0x1021, width=16, init=0xFFFF):
    """LFSR state after feeding data AND its received CRC bits — the
    magic residue the engine's CRC_OP verify compares against."""
    mask = (1 << width) - 1
    crc = init
    for b in bits:
        fb = ((crc >> (width - 1)) & 1) ^ b
        crc = ((crc << 1) & mask) ^ (poly if fb else 0)
    return crc


def bits_of(byte, msb=True):
    return [(byte >> (7 - i)) & 1 for i in range(8)] if msb \
        else [(byte >> i) & 1 for i in range(8)]


def stuff_stream(bits):
    """USB rule: after six consecutive 1s insert a 0."""
    out = []
    run = 0
    for b in bits:
        out.append(b)
        run = run + 1 if b else 0
        if run == 6:
            out.append(0)
            run = 0
    return out


def destuff_stream(bits):
    """USB rule: the bit after six 1s is discarded (must be 0)."""
    out = []
    run = 0
    i = 0
    while i < len(bits):
        b = bits[i]
        if run == 6:
            if b != 0:
                raise ValueError("stuff error in stream")
            run = 0
            i += 1
            continue
        out.append(b)
        run = run + 1 if b else 0
        i += 1
    return out
