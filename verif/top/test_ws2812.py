# SPDX-License-Identifier: Apache-2.0
"""
test_ws2812.py — WS2812B / NeoPixel output as a microcode lane.

`programs/ws2812_tx.asm` drives one push-pull line (vpin 8 = `uio[3]`) and
encodes every WS2812 bit as THREE engine bit periods of `.bit_period 24`
(400 ns each at the 60 MHz target): '0' = one unit HIGH then two LOW,
'1' = two units HIGH then one LOW. A frame is N 24-bit pixels in **GRB**
order, MSB first per colour byte, followed by a LOW reset of >= 50 us.

This file decodes the wire and nothing else. It finds the edges, measures
every HIGH run and the LOW run after it in engine clock cycles, and classifies
each symbol from the measured HIGH alone:

* the class threshold is **36 cycles** (1.5 units = 0.6 us at 60 MHz), the
  midpoint between the WS2812B datasheet's T0H max (0.55 us) and its T1H min
  (0.65 us) — the two windows do not overlap, so no honest stimulus can walk
  a symbol near the boundary (see the note at the end);
* every HIGH is then checked against the datasheet band of the class it was
  classified into, and every LOW against T0L/T1L, so a mis-classified symbol
  would have to be outside a band as well;
* the symbols are reassembled MSB-first into 24-bit GRB words and compared
  with the bytes the host queued. Nothing here is compared against the
  program's own arithmetic;
* every bit cell's rise-to-rise distance is asserted to be **exactly** 72
  cycles (one sample per cycle, so the measurement is deterministic and a
  tolerance would only hide a regression), which is what pins the byte
  boundary: there the program's LOW constants are 3 cycles shorter (POP_TX's
  dispatch is inside the cell), so without that correction the boundary cells
  read 75 while the interior ones read 72 — measured, and the reason this
  file failed before the correction was restored.

The cases are chosen so each can fail:

* `test_single_pixel_grb_order` sends G=0x12, R=0x34, B=0x56 — the value for
  which the correct GRB/MSB-first decode (0x123456), an RGB byte order
  (0x341256) and an LSB-first shift (0x482C6A) are three *different* words, so
  a failure names the mechanism that went wrong (a palindromic pixel makes two
  wrong mechanisms collide on one diagnostic value);
* all-ones and all-zeros pixels stress one symbol class at a time: every data
  bit of such a frame is the same class (the wire still has 24 rises and 24
  falls — 24 bits cannot be edge-free, and the run structure above is what
  proves the two classes are all there is);
* a mixed pixel and a two-pixel frame exercise the byte boundary and the
  inter-pixel gap;
* `test_reset_rearms_the_frame` measures the reset as the **gap between two
  frames**: the host queues frame B immediately after frame A's last falling
  edge, so the low the program insists on before the next rising edge is the
  program's own reset plus a few dispatch cycles. A program without the reset
  would show a ~370-cycle gap; the assertion needs >= 3000.
* `test_push_pull_and_idles_low` asserts the electrical contract (driven,
  never released) instead of trusting the absence of `.pin_class`.

EVERY wait in this file is bounded and hitting the bound is an assertion: a
capture cap on the "last falling edge" search, and a fixed window for the
reset probe. The reset length is asserted twice, and both times from a record
position that does not depend on the assertion:

* as the gap between two frames (>= 3000 cycles), which a program that re-armed
  without a reset (~370 cycles) fails;
* as a **fixed 3000-cycle LOW window that starts at the frame's last falling
  edge** (`measure_reset`), which a program that raised the line again inside
  the reset, or emitted a spurious pulse after the frame, fails.

There is deliberately no "step until the line has been LOW long enough, then
assert that it was LOW long enough" loop: the exit condition of such a loop is
the assertion itself, so it can never fail.
"""

import cocotb

from harness_top import (bring_up, load_engine, load_program, spi_xfer,
                         start_engine)

# ---------------------------------------------------------------- the bench
TARGET_CYC_PER_US = 60   # the microcode's arithmetic is at the 60 MHz target

OUT_VPIN = 8             # uart_tx's TX pin, reused: uio[3]
OUT_BIT = OUT_VPIN - 5   # the uio_out/uio_oe bit of that vpin

ENG0 = 0x10
TX_DATA, TX_STATUS = 0x9, 0xB

# --------------------------------------- the WS2812B table, in engine cycles
# Datasheet (WS2812B / 800 kHz): bit period 1.25 us +-600 ns, T0H 0.4 +-0.15,
# T1H 0.8 +-0.15, T0L 0.85 +-0.15, T1L 0.45 +-0.15. A cycle of the engine's
# clock is 1/60 us at the 60 MHz target, so these are the wire's windows.
# T0L is the one window that is not symmetric about 0.8 us: 0.85 +-0.15 is
# 0.70..1.00, not 0.65..0.95 (the T0L figure is the datasheet's, and it is the
# reason this file's T0L band is 42..60 cycles and not 39..57).
T0H_US = (0.25, 0.55)
T1H_US = (0.65, 0.95)
T0L_US = (0.70, 1.00)
T1L_US = (0.30, 0.60)


def cyc(us):
    """Datasheet microseconds -> cycles of the engine's clock."""
    return int(round(us * TARGET_CYC_PER_US))


BAND_T0H = (cyc(T0H_US[0]), cyc(T0H_US[1]))
BAND_T1H = (cyc(T1H_US[0]), cyc(T1H_US[1]))
BAND_T0L = (cyc(T0L_US[0]), cyc(T0L_US[1]))
BAND_T1L = (cyc(T1L_US[0]), cyc(T1L_US[1]))

# The class threshold: the middle of the gap between the two T_H windows.
T_H_SPLIT = (BAND_T0H[1] + BAND_T1H[0]) // 2      # 36 cycles = 0.6 us

RESET_MIN_UNITS = 125     # 50 us, expressed in the same 400 ns unit
UNITS_PER_BIT = 3
PIXEL_BITS = 24

# The benchmark's own unit: 400 ns, i.e. the `.bit_period 24` the program
# declares. `start_frame` asserts the assembled image agrees, so this is a
# checked constant rather than a second source of truth.
BP = 24

# The reset a WS2812B needs, in cycles: 50 us = 125 units at the program's
# 400 ns unit = 3000 engine cycles. Asserted from two fixed starting points
# (the inter-frame gap and a fixed window at the frame's last falling edge),
# never by waiting until the line has been LOW that long and then measuring
# the wait.
RESET_CYCLES = RESET_MIN_UNITS * BP


def units(n):
    """Units -> engine cycles, at the unit the program declares."""
    return n * BP


# ------------------------------------------------------------------- oracles
def grb_word(g, r, b):
    """The 24 wire bits of one pixel as a clean-room GRB word: G7..G0 R7..R0
    B7..B0, which is what "GRB, MSB first" says."""
    return (g << 16) | (r << 8) | b


def wire_bits(word):
    """The MSB-first bit order of a 24-bit word, G byte first."""
    return [(word >> (23 - k)) & 1 for k in range(PIXEL_BITS)]


def classify(high_cycles):
    """A receiver's decision, from the measured HIGH width alone."""
    return 1 if high_cycles > T_H_SPLIT else 0


# ------------------------------------------------------------- observables
def line_level(sim):
    """The line as a wire would see it: driven level, else pulled up.

    This project's idle convention is released-HIGH (`docs/ISA.md`); the
    WS2812 program never releases, and `test_push_pull_and_idles_low` asserts
    the output enable is on for every recorded cycle."""
    if (sim.uio_oe >> OUT_BIT) & 1:
        return (sim.uio_out >> OUT_BIT) & 1
    return 1


def line_driven(sim):
    return ((sim.uio_oe >> OUT_BIT) & 1) == 1


class LineTap:
    """Per-cycle recorder for the WS2812 line.

    Installed as `TopSim.on_step` so it also records the cycles inside a host
    SPI transfer: a frame opens two cycles after its first byte is pushed,
    which is *during* the next transaction, and a capture that began after
    the pushes would miss the first rising edge."""

    def __init__(self, sim):
        self.levels = []
        self.driven = []
        self._prev = sim.on_step
        sim.on_step = self._hook

    def _hook(self, sim):
        self.levels.append(line_level(sim))
        self.driven.append(line_driven(sim))
        if self._prev is not None:
            self._prev(sim)

    def detach(self, sim):
        sim.on_step = self._prev


def runs_of(levels):
    """(level, cycles) for every run of one level."""
    runs = []
    for lvl in levels:
        if runs and runs[-1][0] == lvl:
            runs[-1][1] += 1
        else:
            runs.append([lvl, 1])
    return [(lvl, n) for lvl, n in runs]


async def settle(sim, cycles):
    for _ in range(int(cycles)):
        await sim.step()


def count_rises(levels, since=0):
    """Rising edges in a record, from index `since`."""
    return sum(1 for i in range(max(1, since + 1), len(levels))
               if levels[i] and not levels[i - 1])


async def run_to_last_fall(sim, tap, n_symbols, cap_cycles, what, since=0):
    """Step until the falling edge that closes the `n_symbols`th HIGH pulse
    counted from record index `since`; return the index of that edge. The cap
    is an assertion, never a pass by timeout.

    `since` is how a second frame in one record counts its own pulses: pass
    the index of the cycle before its first rising edge, so the earlier
    frame's edges are not counted again."""
    highs = count_rises(tap.levels, since)
    start = len(tap.levels)
    for _ in range(int(cap_cycles)):
        await sim.step()
        if len(tap.levels) >= 2:
            cur, prev = tap.levels[-1], tap.levels[-2]
            if cur and not prev:
                highs += 1
            elif not cur and prev and highs >= n_symbols:
                return len(tap.levels) - 1
    raise AssertionError(
        f"{what}: the falling edge after the {n_symbols}th HIGH pulse never "
        f"arrived inside {cap_cycles} cycles ({highs} HIGH pulses in "
        f"{len(tap.levels) - start} elapsed cycles): the wait cap was hit")


async def measure_reset(sim, tap, t_fall, what):
    """Assert the reset from the frame's last falling edge, over a FIXED
    window that does not depend on the assertion.

    A WS2812B latches and re-arms on a LOW of >= 50 us = 125 units = 3000
    cycles. This steps *exactly* that window from the falling edge and fails on
    the one thing that can break it: any rising edge inside the window (an
    early re-arm, or a spurious pulse after the frame). A program that idles
    LOW forever passes, which is correct — a permanent LOW *is* a valid reset
    (the strip is latched); `test_reset_rearms_the_frame` is what proves the
    reset also ends when the host pushes another frame."""
    for k in range(RESET_CYCLES):
        await sim.step()
        if tap.levels[-1]:
            raise AssertionError(
                f"{what}: the line rose {k + 1} cycle(s) after the frame's "
                f"last falling edge, inside the {RESET_CYCLES}-cycle "
                f"({RESET_CYCLES / TARGET_CYC_PER_US:.1f} us) reset window a "
                f"WS2812B needs before it latches")


# ------------------------------------------------------------- the host view
async def tx_count(sim):
    """pe_top engine +0xB TX_STATUS is {26'd0, tx_count, tx_full}: the count
    is shifted by one, it is not the host layout."""
    st = await spi_xfer(sim, ENG0 + TX_STATUS, read=True)
    return (st >> 1) & 0x1F


async def push_bytes(sim, data):
    for b in data:
        await spi_xfer(sim, ENG0 + TX_DATA, b)


# --------------------------------------------------------------- the decoder
def decode_frame(levels, n_pixels, what="the frame"):
    """Measure a frame off the record and check its structure.

    The record must end at the frame's last falling edge. The reset tail is
    asserted separately (`measure_reset`, from that same edge): a record that
    runs on until the line has been LOW long enough cannot be used to assert
    how long it was LOW, because that is its exit condition.

    Returns (words, highs, lows): the decoded GRB words and the measured
    widths of every symbol's HIGH and LOW run. Every waveform assertion lives
    here, so each case below only has to say which pixels it queued.
    """
    runs = runs_of(levels)
    # The record starts with the idle LOW while the engine waits in POP_TX,
    # so run 0 is LOW and the symbols are (HIGH, LOW) pairs after it.
    assert runs[0][0] == 0, (
        f"{what}: the record does not start on an idle LOW (first run is "
        f"level {runs[0][0]} for {runs[0][1]} cycles): the recorder was "
        f"installed before the engine had taken the line low")
    n_symbols = PIXEL_BITS * n_pixels
    assert len(runs) == 2 * n_symbols + 1, (
        f"{what}: the wire shows {len(runs)} runs for {n_pixels} pixel(s); "
        f"{n_symbols} WS2812 bits are HIGH/LOW pairs between the leading idle "
        f"and the trailing low = {2 * n_symbols + 1}. Runs: {runs[:6]} ... "
        f"{runs[-4:]}")
    for k in range(n_symbols):
        assert runs[1 + 2 * k][0] == 1 and runs[2 + 2 * k][0] == 0, (
            f"{what}: symbol {k} is not a HIGH/LOW pair: "
            f"{runs[1 + 2 * k:3 + 2 * k]}")

    highs = [runs[1 + 2 * k][1] for k in range(n_symbols)]
    lows = [runs[2 + 2 * k][1] for k in range(n_symbols)]
    bits = [classify(h) for h in highs]

    # --- the HIGH widths, against the datasheet, per class
    for k, (h, bit) in enumerate(zip(highs, bits)):
        band = BAND_T1H if bit else BAND_T0H
        assert band[0] <= h <= band[1], (
            f"{what}: symbol {k} (pixel {k // PIXEL_BITS}, bit "
            f"{k % PIXEL_BITS}) is HIGH for {h} cycles = "
            f"{h / TARGET_CYC_PER_US:.3f} us, classified {bit} against the "
            f"{T_H_SPLIT}-cycle threshold, but the datasheet band for that "
            f"class is {band[0]}..{band[1]} cycles "
            f"({band[0] / TARGET_CYC_PER_US:.3f}.."
            f"{band[1] / TARGET_CYC_PER_US:.3f} us)")

    # --- the LOW widths, against the datasheet (the last symbol's LOW is the
    #     start of the reset, asserted by `measure_reset`, and the record ends
    #     at that falling edge)
    for k, (l, bit) in enumerate(zip(lows[:-1], bits[:-1])):
        band = BAND_T0L if bit == 0 else BAND_T1L
        assert band[0] <= l <= band[1], (
            f"{what}: symbol {k} is LOW for {l} cycles = "
            f"{l / TARGET_CYC_PER_US:.3f} us, classified {bit}, but the "
            f"datasheet band for that class is {band[0]}..{band[1]} cycles")

    # --- the cell grid: one WS2812 bit is three units, everywhere
    period = units(UNITS_PER_BIT)
    for k in range(n_symbols - 1):
        cell = highs[k] + lows[k]
        assert cell == period, (
            f"{what}: the bit cell of symbol {k} is {cell} cycles "
            f"rise-to-rise, not {period} ({highs[k]} HIGH + {lows[k]} "
            f"LOW): a byte boundary or a branch path left the 3-unit grid "
            f"(one sample per cycle, so this is exact rather than +-2: 72 "
            f"cycles = three units of 24 = 1.200 us)")
        # No separate datasheet-window check on the cell: with cell == 72
        # exactly (1.200 us) any window that contains 1.200 us is implied,
        # and a window check here could only be dead code.

    # --- the 0/1 HIGH difference is one unit
    zero_highs = [h for h, b in zip(highs, bits) if b == 0]
    one_highs = [h for h, b in zip(highs, bits) if b == 1]
    if zero_highs and one_highs:
        hz, ho = min(zero_highs), max(one_highs)
        assert abs((ho - hz) - units(1)) <= 2, (
            f"{what}: a 0-symbol is HIGH for {hz} cycles and a 1-symbol for "
            f"{ho}: the difference is {ho - hz}, not one unit ({units(1)} "
            f"cycles) +-2")

    # --- the reset: not here. `runs[-1][0] == 0` is already asserted by the
    #     HIGH/LOW pair loop above (the record ends on the falling edge that
    #     closes the last symbol), and the reset *length* is asserted by
    #     `measure_reset` from that same edge, not from this record.

    words = []
    for p in range(n_pixels):
        w = sum(bits[p * PIXEL_BITS + j] << (PIXEL_BITS - 1 - j)
                for j in range(PIXEL_BITS))
        words.append(w)
    return words, highs, lows


def log_frame(dut, words, highs, lows, what):
    """The measured numbers a reader wants in the run log. The record ends at
    the frame's last falling edge, so there is no tail to report here; the
    reset window is logged by `capture_frame`."""
    sym = [classify(h) for h in highs]
    for p, w in enumerate(words):
        dut._log.info("%s: pixel %d wire bits %s -> 0x%06X", what, p,
                      "".join(str(b) for b in
                              sym[p * PIXEL_BITS:(p + 1) * PIXEL_BITS]), w)
    h0 = [h for h, b in zip(highs, sym) if b == 0]
    h1 = [h for h, b in zip(highs, sym) if b == 1]
    cells = [highs[k] + lows[k] for k in range(len(highs) - 1)]
    dut._log.info("%s: HIGH 0-symbol %s cycles, 1-symbol %s cycles; "
                  "LOW %d..%d cycles; cell %d..%d cycles",
                  what,
                  f"{min(h0)}..{max(h0)}" if h0 else "-",
                  f"{min(h1)}..{max(h1)}" if h1 else "-",
                  min(lows[:-1]), max(lows[:-1]),
                  min(cells) if cells else 0, max(cells) if cells else 0)


# -------------------------------------------------------------------- setup
async def start_frame(dut):
    """Bring the chip up, load and start the transmitter, and leave the line
    driven LOW in its idle state."""
    sim = await bring_up(dut)
    words, cfg = load_program("ws2812_tx")
    assert cfg["eng"] == 0, f"ws2812_tx targets engine {cfg['eng']}, not 0"
    assert cfg["bit_period"] == BP, (
        f"ws2812_tx declares BIT_PERIOD={cfg['bit_period']}; this bench "
        f"converts the datasheet's microseconds at {BP} cycles = "
        f"{BP * (1000 // TARGET_CYC_PER_US)} ns and would be measuring a rate "
        f"the program does not run at")
    assert cfg["codec"] & 0x10, (
        "ws2812_tx does not declare MSB-first (CODEC_CFG[4]): POP_TX would "
        "load the byte at OSR[7:0] and the pixel would go out LSB first")
    assert cfg.get("pin_class", 0) == 0, (
        f"ws2812_tx declares PIN_CLASS {cfg.get('pin_class'):#x}: a WS2812 "
        f"DIN is a plain CMOS input, so the line must stay push-pull")
    assert cfg["map"]["DATA"] == OUT_VPIN, (
        f"ws2812_tx maps DATA to vpin {cfg['map']['DATA']}; this bench "
        f"watches vpin {OUT_VPIN}")
    await load_engine(sim, 0, "ws2812_tx")
    await start_engine(sim, 0)
    await settle(sim, 12)                 # SET_PINS dispatches 3 cycles after start
    assert line_level(sim) == 0 and line_driven(sim), (
        f"the line is not driven LOW in the frame's idle state (level "
        f"{line_level(sim)}, driven {line_driven(sim)})")
    return sim


def frame_cap(n_pixels):
    return 4 * (units(UNITS_PER_BIT) * PIXEL_BITS * n_pixels + 64)


async def capture_frame(dut, sim, pixels, what):
    """Push one frame's pixels and measure it.

    The record is stopped at the last sound falling edge of the frame and the
    reset is then measured from that edge over a fixed window, so neither is
    the exit condition of the other. Returns (words, highs, lows, tap)."""
    assert await tx_count(sim) == 0, (
        f"{what}: the TX FIFO is not empty before the frame")
    assert line_level(sim) == 0, (
        f"{what}: the line is not idle LOW before the frame")
    data = [b for (g, r, bm) in pixels for b in (g, r, bm)]
    assert len(data) <= 8, (
        f"{what}: {len(data)} bytes is more than the chip top's 8-deep FIFO "
        f"(src/pe_top.v:62); the rest would be dropped silently and the "
        f"decode would report a truncated stream")
    tap = LineTap(sim)
    await push_bytes(sim, data)
    t_fall = await run_to_last_fall(sim, tap, PIXEL_BITS * len(pixels),
                                    frame_cap(len(pixels)), what)
    await measure_reset(sim, tap, t_fall, what)
    tap.detach(sim)
    dut._log.info("%s: reset window %d cycles = %.1f us of LOW from the "
                  "frame's last falling edge (needs %d cycles = %.1f us)",
                  what, RESET_CYCLES + 1,
                  (RESET_CYCLES + 1) / TARGET_CYC_PER_US, RESET_CYCLES,
                  RESET_CYCLES / TARGET_CYC_PER_US)
    return (*decode_frame(tap.levels[:t_fall + 1], len(pixels), what=what), tap)


async def frame_of(dut, pixels, what):
    sim = await start_frame(dut)
    return sim, await capture_frame(dut, sim, pixels, what)


# -------------------------------------------------------------------- cases
@cocotb.test()
async def test_single_pixel_grb_order(dut):
    """G=0x12, R=0x34, B=0x56: the byte order and the bit order both show.

    On the wire this pixel is 00010010 00110100 01010110 (MSB first per
    byte). An RGB byte order would emit 00110100 00010010 01010110
    (0x341256), and an LSB-first shift 01001000 00101100 01101010
    (0x482C6A) — three different words, so a failure names the mechanism that
    went wrong. (This case used to send G=0x01/R=0x80, where an RGB order and
    an LSB-first shift both decode to 0x800100: one diagnostic value, two
    mechanisms.)"""
    what = "one pixel, GRB order"
    dut._log.info("WS2812: %s, MSB first", what)
    g, r, b = 0x12, 0x34, 0x56
    sim, (words, highs, lows, tap) = await frame_of(dut, [(g, r, b)], what)
    want = grb_word(g, r, b)
    log_frame(dut, words, highs, lows, what)
    assert words == [want], (
        f"the wire decodes to 0x{words[0]:06X}; the host queued G={g:02X} "
        f"R={r:02X} B={b:02X}, which is 0x{want:06X} in GRB order, MSB "
        f"first. RGB order would decode to 0x{grb_word(r, g, b):06X}, "
        f"LSB-first to 0x{int(f'{want:024b}'[::-1], 2):06X}")
    assert [classify(h) for h in highs] == wire_bits(want), (
        "the measured symbol sequence is not the MSB-first bit sequence of "
        "the word the case queued")
    assert await tx_count(sim) == 0, "the frame left bytes in the FIFO"


@cocotb.test()
async def test_all_zero_and_all_one_pixels(dut):
    """The two symbol classes on their own: every data bit of the frame has
    the same class, so a lone wrong symbol is the only way to fail.

    A 24-bit frame cannot be edge-free: all-ones still gives 24 rising and 24
    falling edges. What is special is that all 24 symbols share one class, so
    `highs` has a single value and the 0-vs-1 unit-difference assertion has
    nothing to compare."""
    sim = await start_frame(dut)
    for g, r, b, name in ((0xFF, 0xFF, 0xFF, "all-ones pixel"),
                          (0x00, 0x00, 0x00, "all-zeros pixel")):
        want = grb_word(g, r, b)
        words, highs, lows, tap = await capture_frame(dut, sim, [(g, r, b)],
                                                     name)
        log_frame(dut, words, highs, lows, name)
        assert words == [want], (
            f"{name}: the wire decodes to 0x{words[0]:06X}, queued "
            f"0x{want:06X}")
        assert {classify(h) for h in highs} == {(want >> 23) & 1}, (
            f"{name}: the frame mixes symbol classes "
            f"{sorted({classify(h) for h in highs})}; every bit of that pixel "
            f"is {(want >> 23) & 1}")
        assert len(highs) == PIXEL_BITS, (
            f"{name}: {len(highs)} symbols for 24 bits")
        assert await tx_count(sim) == 0, f"{name}: bytes left in the FIFO"


@cocotb.test()
async def test_two_pixel_frame_byte_boundary(dut):
    """Two pixels in one frame: 48 symbols and five byte boundaries.

    The boundary cells are the interesting ones: a byte's last LOW ends at
    POP_TX rather than at the next bit's BR_BIT, so the program shortens that
    LOW by the 3 cycles POP_TX spends being dispatched, and the cell stays 72
    cycles. A program that dropped that correction reads 75 there (measured
    on the uncorrected constants: 48 HIGH + 27 LOW for a 1-symbol)."""
    what = "two pixels, one frame"
    dut._log.info("WS2812: %s", what)
    pixels = [(0x01, 0x80, 0x00), (0x12, 0x34, 0x56)]
    sim, (words, highs, lows, tap) = await frame_of(dut, pixels, what)
    want = [grb_word(*p) for p in pixels]
    log_frame(dut, words, highs, lows, what)
    assert words == want, (
        f"the wire decodes to {[f'0x{w:06X}' for w in words]}, queued "
        f"{[f'0x{w:06X}' for w in want]}")
    assert await tx_count(sim) == 0, "the frame left bytes in the FIFO"
    # the two pixels are one frame: no reset-length LOW between them
    between = lows[PIXEL_BITS - 1]
    assert between < units(RESET_MIN_UNITS), (
        f"the LOW after the first pixel is {between} cycles: that is a reset, "
        f"so the pixels went out as two frames and the strip would latch the "
        f"first one alone")


@cocotb.test()
async def test_mixed_pixel_walks_both_classes(dut):
    """An asymmetric pixel, then a second frame on the same wire."""
    what = "mixed pixel 0x55AA0F"
    dut._log.info("WS2812: %s, then a second frame", what)
    sim, (words, highs, lows, tap) = await frame_of(dut, [(0x55, 0xAA, 0x0F)],
                                                   what)
    want = grb_word(0x55, 0xAA, 0x0F)
    log_frame(dut, words, highs, lows, what)
    assert words == [want], (
        f"the wire decodes to 0x{words[0]:06X}, queued 0x{want:06X}")
    sym = [classify(h) for h in highs]
    assert sym == wire_bits(want), (
        "the symbol sequence off the wire is not the word's bit sequence")
    assert len(set(sym)) == 2, (
        "0x55AA0F carries both symbol classes; a frame with one class means "
        "the encoder is not reading the data bits")

    second = (0xFE, 0x00, 0x81)
    what2 = "second frame 0xFE0081"
    words2, highs2, lows2, _ = await capture_frame(dut, sim, [second], what2)
    log_frame(dut, words2, highs2, lows2, what2)
    assert words2 == [grb_word(*second)], (
        f"the second frame decodes to 0x{words2[0]:06X}, queued "
        f"0x{grb_word(*second):06X}: the transmitter did not re-arm on the "
        f"reset")


@cocotb.test()
async def test_reset_rearms_the_frame(dut):
    """The reset as an inter-frame gap, which is the only honest place a
    reset length is observable.

    The host queues frame B the cycle after frame A's last falling edge.
    Anything the program emits before B's first rising edge (its reset waits)
    is in the gap; a program with no reset would show a gap of a few hundred
    cycles (host push + POP_TX dispatch), and the assertion needs 3000. Frame
    B's own tail is then asserted the same way every other frame's is
    (`measure_reset`, from B's last falling edge), so this case carries both
    forms of the reset assertion."""
    dut._log.info("WS2812: frame A, reset, frame B")
    sim = await start_frame(dut)
    tap = LineTap(sim)

    a, b = (0x01, 0x80, 0x00), (0x12, 0x34, 0x56)
    await push_bytes(sim, list(a))
    t_fall = await run_to_last_fall(sim, tap, PIXEL_BITS, frame_cap(1),
                                    "frame A")
    assert len(runs_of(tap.levels)) == 2 * PIXEL_BITS + 1, (
        f"frame A left {len(runs_of(tap.levels))} runs, expected the leading "
        f"idle, {PIXEL_BITS} HIGH/LOW pairs and the falling edge = "
        f"{2 * PIXEL_BITS + 1}")

    # queue frame B as early as the host can: the program is inside its own
    # reset waits, so the gap is as short as the program allows
    await push_bytes(sim, list(b))
    rise = None
    for _ in range(frame_cap(1)):
        await sim.step()
        if tap.levels[-1] and not tap.levels[-2]:
            rise = len(tap.levels) - 1
            break
    assert rise is not None, (
        f"frame B did not start within {frame_cap(1)} cycles of frame A's "
        f"last falling edge: the transmitter never re-armed")
    gap = rise - t_fall
    dut._log.info("frame A's last fall at record cycle %d, frame B's first "
                  "rise at %d: reset gap %d cycles = %.1f us", t_fall, rise,
                  gap, gap / TARGET_CYC_PER_US)
    assert gap >= units(RESET_MIN_UNITS), (
        f"the gap between frame A's last falling edge and frame B's first "
        f"rising edge is {gap} cycles = "
        f"{gap / TARGET_CYC_PER_US:.1f} us; a WS2812B needs >= 125 units = "
        f"{units(RESET_MIN_UNITS)} cycles = 50 us, and the host queued frame "
        f"B immediately, so the program's own reset is what has to fill it")

    # both frames still decode as frames on their own sides of the gap, and
    # frame B's reset is asserted from its own last falling edge (frame A's
    # is the gap above). run_to_last_fall counts from `rise - 1`, so frame
    # A's 24 pulses are not counted again.
    t_fall_b = await run_to_last_fall(sim, tap, PIXEL_BITS, frame_cap(1),
                                      "frame B after the reset",
                                      since=rise - 1)
    await measure_reset(sim, tap, t_fall_b, "frame B")
    tap.detach(sim)
    wa, ha, la = decode_frame(tap.levels[:t_fall + 1], 1, what="frame A")
    wb, hb, lb = decode_frame(tap.levels[rise - 1:t_fall_b + 1], 1,
                              what="frame B")
    log_frame(dut, wa, ha, la, "frame A")
    log_frame(dut, wb, hb, lb, "frame B")
    assert wa == [grb_word(*a)], (
        f"frame A decodes to {wa[0]:06X}, queued {grb_word(*a):06X}")
    assert wb == [grb_word(*b)], (
        f"frame B decodes to {wb[0]:06X}, queued {grb_word(*b):06X}")


@cocotb.test()
async def test_push_pull_and_idles_low(dut):
    """The electrical contract, asserted rather than declared.

    There is no `.pin_class` in the program, so nothing writes PIN_CLASS
    (`0x0C`) and the line must be *driven* at every recorded cycle: a release
    would be read as HIGH by this project's convention, and the strip's DIN
    has no pull-up."""
    what = "push-pull drive and idle level"
    dut._log.info("WS2812: %s", what)
    sim, (words, highs, lows, tap) = await frame_of(dut, [(0x80, 0x00, 0x00)],
                                                   what)
    log_frame(dut, words, highs, lows, what)
    assert words == [grb_word(0x80, 0x00, 0x00)], (
        f"the wire decodes to 0x{words[0]:06X}")
    assert all(tap.driven), (
        f"{tap.driven.count(False)} of {len(tap.driven)} recorded cycles have "
        f"the output disabled: the line was released, not driven")
    assert tap.levels[-1] == 0, (
        "the line does not idle LOW after the frame: a WS2812 idle *is* the "
        "reset level, LOW")
    st = await spi_xfer(sim, 0x0C, read=True)
    dut._log.info("PIN_CLASS readback after the run: %#x", st)
    assert st == 0, (
        f"PIN_CLASS is {st:#x}: something configured an open-drain class for "
        f"a push-pull WS2812 line")


# -----------------------------------------------------------------------------
# Why there is no "walks the decoder near the boundary" case: this encoding
# cannot produce one honestly. A 0-symbol is HIGH for exactly one unit (24
# cycles) and a 1-symbol for two (48), and the WS2812B windows around them are
# 15..33 and 39..57 cycles at 60 MHz — three cycles of daylight either side of
# the 36-cycle threshold, which the band assertions above already pin. A
# stimulus within a cycle of the threshold would need a *different* program
# (a deliberately mis-sized NOP_DLY), and a test that installed one would stop
# being a test of the shipped program. The threshold is therefore exercised by
# its two ends, and the datasheet bands are what make a mis-classification
# impossible to hide.
