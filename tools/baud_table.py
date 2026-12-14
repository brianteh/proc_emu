#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
baud_table.py — BIT_PERIOD versus standard baud rates, on paper.

No simulator, no RTL, no PDK: this is the arithmetic an engineer needs before
writing a program. The engine's baud rate is *exactly*

    baud = clock / BIT_PERIOD

because BIT_PERIOD is an integer count of clock cycles per bit (docs/ISA.md,
per-engine register +0x3). So every standard rate that is not an integer
division of the clock is off by the quantization error printed below, and the
error repeats per bit, so a frame of N bits accumulates (N-0.5) bit times of
it by the last sampled centre (the sample of bit 0 sits at 0.5 T and the last
one at (N-0.5) T).

Two parameters are reported, and they are different questions:

  * BP_MIN_ENGINE = 4   — the toolchain's own admission rule. A timed delay
    is (IMM * BIT_PERIOD) >> 1 cycles and must be at least 2, so the smallest
    expressible half bit is BP = 4. Below that no program can schedule a
    one-bit step at all (tools/asm.py rejects it). Not usable by any
    multi-step framing: a start edge plus a sample plus a messaging
    instruction is already 4 slots.
  * the microcode floors — measured, not derived. Each one is the BIT_PERIOD
    at which a test in verif/engine/test_parity_cosim.py (the parity
    programs) or the stock 8N1 receiver changes behaviour, asserted from both
    sides (works at the floor, breaks one cycle below it):

      BP_MIN_TX_PARITY = 16   programs/uart_parity_tx.asm: at 16 a
                              centre-sampling peer reads all eight test bytes
                              correctly, at 15 four of them misread — the
                              parity slot's 8-cycle instruction lateness is
                              past the stop-bit centre.
      BP_MIN_RX_OK    = 39    programs/uart_parity_rx.asm accepts a valid
                              frame from here; at 38 whether a byte arrives
                              depends on its parity bit (parity-1 bytes do).
      BP_MIN_RX_PARITY = 47   ... and only from here does it also *reject* a
                              low stop bit; at 46 the stop-bit check lands
                              past the bit, reads the idle level, and pushes
                              the corrupt frame. This is the binding floor for
                              a link that has to catch errors.
      BP_MIN_RX_8N1  = 23     programs/uart_rx.asm, the shipped 8N1
                              receiver, same shape with one check: a valid
                              byte arrives from BP = 17, a low stop bit is
                              only caught from BP = 23.

    Before these were measured this file carried BP_MIN_RX = 53 and derived
    BP_MIN_UART from it; 53 does not reproduce (the reject floor is 47) — see
    docs/UART_FRAMING.md §4.2.

Usage:
    python3 tools/baud_table.py               # 60, 50 and 40 MHz
    python3 tools/baud_table.py --clock 60e6  # one clock, in Hz
"""

import argparse
import math

# The rates a UART peer will actually offer.
STD_BAUD = [300, 1200, 2400, 4800, 9600, 19200, 38400, 57600,
            115200, 230400, 460800, 921600]

# Demo board (60 MHz), the FPGA target (50 MHz), and the next round number
# down (40 MHz) — see docs/SETUP_NIX.md and the AGENTS.md clock table.
DEFAULT_CLOCKS = [60e6, 50e6, 40e6]

BP_MIN_ENGINE = 4       # (IMM * BP) >> 1 >= 2 with IMM = 1: the half-bit step
BP_MIN_TX_PARITY = 16   # uart_parity_tx: the append + hold construction
BP_MIN_RX_OK = 39       # uart_parity_rx accepts a valid frame from here
BP_MIN_RX_PARITY = 47   # uart_parity_rx accepts AND rejects from here
BP_MIN_RX_8N1 = 23      # uart_rx: accept from 17, reject a low stop from 23
BP_MIN_UART_PARITY = BP_MIN_RX_PARITY   # the parity UART's own floor
BP_MAX = 65535          # BIT_PERIOD is a 16-bit register (docs/ISA.md, +0x3)

# Frame lengths in bit times: start + 8 data + stop, and the same + parity.
FRAMES = [("8N1", 10), ("8E1/8O1", 11)]


def bp_for(clock, baud):
    """The integer BIT_PERIOD closest to a nominal baud rate.

    Rounds halves *down*: floor(x + 0.5) rather than round(x), which is
    banker's rounding and would pick 1562 for 60 MHz / 38400 (= 1562.5) while
    picking 1046 for ... / 57.6 kbaud-style ties the other way. A tie means
    the two candidates are equally wrong, so the choice cannot matter for the
    error; what matters is that it is one rule everywhere."""
    return max(1, math.floor(clock / baud + 0.5))


def err_pct(clock, baud, bp):
    """Signed baud error of an integer BIT_PERIOD, in percent."""
    return (clock / bp / baud - 1.0) * 100.0


def frame_tolerance_pct(bits):
    """How far the *baud* may be off and still have a frame of `bits` bit
    times sampled correctly by a receiver that starts at the start edge and
    samples at every bit centre.

    The last sample sits at (bits - 0.5) bit times. A clock that is `e` fast
    drifts the sampling point to (bits - 0.5)(1 + e); it must still land
    inside the last bit, whose far edge is at `bits`:

        (bits - 0.5)(1 + e) < bits   ->   e < 0.5 / (bits - 0.5)

    and symmetrically on the slow side (the sample of bit 0 must not fall
    back into the start bit). 10 bits -> +-5.26%, 11 bits -> +-4.76%."""
    return 100.0 * 0.5 / (bits - 0.5)


def parse_clock(text):
    try:
        v = float(text)
    except ValueError:
        raise SystemExit(f"--clock wants a number in Hz, got {text!r}")
    if v < 1000.0:                 # "--clock 60" is MHz, not Hz
        raise SystemExit(f"--clock wants Hz, got {text!r} "
                         f"(did you mean {text}e6?)")
    return v


def print_clock(clock):
    print(f"clock {clock / 1e6:g} MHz")
    print(f"  BP_MIN_ENGINE    = {BP_MIN_ENGINE:5d} -> "
          f"{clock / BP_MIN_ENGINE / 1e3:,.1f} kbaud (assembler floor; no "
          f"multi-step framing fits)")
    print(f"  BP_MIN_TX_PARITY = {BP_MIN_TX_PARITY:5d} -> "
          f"{clock / BP_MIN_TX_PARITY / 1e3:,.1f} kbaud (parity TX, "
          f"append + hold)")
    print(f"  BP_MIN_RX_OK     = {BP_MIN_RX_OK:5d} -> "
          f"{clock / BP_MIN_RX_OK / 1e3:,.1f} kbaud (parity RX, valid frame "
          f"accepted)")
    print(f"  BP_MIN_RX_PARITY = {BP_MIN_RX_PARITY:5d} -> "
          f"{clock / BP_MIN_RX_PARITY / 1e3:,.1f} kbaud (parity RX, valid "
          f"accepted AND bad rejected)")
    print(f"  BP_MIN_RX_8N1    = {BP_MIN_RX_8N1:5d} -> "
          f"{clock / BP_MIN_RX_8N1 / 1e3:,.1f} kbaud (stock 8N1 receiver)")
    print(f"  BP_MAX           = {BP_MAX:5d} -> "
          f"{clock / BP_MAX:,.2f} baud (16-bit BIT_PERIOD register)")

    head = (f"  {'baud':>8}  {'BP':>6}  {'actual':>10}  {'err %':>7}  "
            f"{'ppm':>8}  {'8N1':>6}  {'8E1':>6}")
    print(head)
    print("  " + "-" * (len(head) - 2))

    for baud in STD_BAUD:
        bp = bp_for(clock, baud)
        actual = clock / bp
        e = err_pct(clock, baud, bp)
        note = ""
        if bp > BP_MAX:
            note = f"  <- BP exceeds {BP_MAX}: not representable"
            print(f"  {baud:8d}  {bp:6d}  {'n/a':>10}  {'n/a':>7}  "
                  f"{'n/a':>8}  {'n/a':>6}  {'n/a':>6}{note}")
            continue
        flags = ["ok" if abs(e) <= frame_tolerance_pct(bits) else "FAIL"
                 for _, bits in FRAMES]
        if bp < BP_MIN_UART_PARITY:
            note = ("  <- below the parity UART microcode floor "
                    f"(BP {BP_MIN_UART_PARITY})")
        if bp < BP_MIN_ENGINE:
            note = "  <- BP below the engine floor, not schedulable"
        print(f"  {baud:8d}  {bp:6d}  {actual:10.1f}  {e:+7.3f}  "
              f"{e * 1e4:+8.0f}  {flags[0]:>6}  {flags[1]:>6}{note}")

    print("  " + "-" * (len(head) - 2))
    print(f"  at {clock / 1e6:g} MHz the parity UART microcode covers "
          f"{clock / BP_MAX:,.1f} baud .. "
          f"{clock / BP_MIN_UART_PARITY / 1e3:,.0f} kbaud, the top end "
          f"assuming at least one stop bit of idle between frames "
          f"(back-to-back frames need BP >= 71) and the bottom end only up "
          f"to the 16-bit BIT_PERIOD register")
    print()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--clock", action="append", default=None,
                    metavar="HZ",
                    help="clock in Hz, e.g. 60e6 (repeatable; "
                         "default: 60e6, 50e6, 40e6)")
    args = ap.parse_args()
    clocks = ([parse_clock(c) for c in args.clock] if args.clock
              else DEFAULT_CLOCKS)

    print("UART BIT_PERIOD table — baud = clock / BIT_PERIOD exactly, because")
    print("BIT_PERIOD is an integer count of clock cycles. The error column is")
    print("that quantization: it is the same absolute error every bit, so the")
    print("sampling point drifts (N-0.5) bit times away by the last sampled")
    print("bit of an N-bit frame. Compare it against the frame tolerance at the")
    print("end, not against zero. Integer BP rounds ties down.")
    print()
    for clock in clocks:
        print_clock(clock)

    print("frame tolerance for a receiver that samples every bit centre:")
    for name, bits in FRAMES:
        print(f"  {name:8} ({bits:2d} bit times): "
              f"+-{frame_tolerance_pct(bits):.2f}% at the last sampled bit")
    print()
    print("the shipped 115200 setting, per clock (8E1 is the same BP with one")
    print("more bit per frame, not a slower bit):")
    for clock in clocks:
        bp = bp_for(clock, 115200)
        print(f"  {clock / 1e6:g} MHz: BP={bp} -> {clock / bp:,.1f} baud "
              f"({err_pct(clock, 115200, bp):+.3f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
