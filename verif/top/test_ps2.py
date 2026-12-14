# SPDX-License-Identifier: Apache-2.0
"""
test_ps2.py — an independent PS/2 *host* BFM against the PS/2 device programs.

Nothing here reads the device programs: the BFM drives and judges the wire the
way a PS/2 host does (an 8042 roughly), and the pin map / bit period / program
identity come out of build/<stem>.cfg.json through harness_top.load_program,
so the bench cannot silently disagree with the program about its own timing.

THE BUS MODEL IS OPEN-DRAIN, AND THAT IS THE WHOLE POINT.  Both lines are
pull-up + wired-AND: the wire is LOW iff *somebody* pulls it down.  The chip
top encodes its own pull-downs in `uio_oe` (pe_top.v:617-628: on an open-drain
vpin, uio_oe is asserted only for a low drive and uio_out is 0), so the model
is `wire = host_drive AND NOT chip_pulldown` — the same construction
verif/top/test_i2c_target.py uses.  PIN_CLASS is host configuration, not
something a program can state (tools/asm.py has no directive for it), so
bring_up_ps2() writes register 0x0C before the engine starts and asserts the
value reads back; a push-pull pin would drive HIGH into the host's pull-down
and look like a protocol bug.

TIMING, MEASURED (not asserted from a constant): one PS/2 data cell is
BIT_PERIOD = 600 core clocks, asserted below as the measured fall-to-fall
spacing of the device's own clock over the nine data/parity/stop boundaries
inside each frame.  The START cell is not a nominal cell: the device holds
CLK low for the inhibit (10 bit periods, the request-to-send) before it
releases the clock, so its low phase is measured and bounded separately.
At the 60 MHz ASIC target a cell is 10 us / ~99 kHz; the sim bench runs
100 MHz, so the same program measures ~6 us / ~166 kHz there.  Both numbers
are logged, and docs/PS2.md quotes what the run printed.  Real PS/2 devices
run 10-16 kHz: the bit period is one knob (.bit_period), and 600 was picked
because the I2C/UART programs already use it and every number in the repo
then lines up — see docs/PS2.md.

WHAT IS ASSERTED, AND WHAT WOULD KILL EACH ONE

  (a) FRAME STRUCTURE, device -> host: exactly 11 clock cells per byte pushed
      (no start bit, no parity bit or no stop bit all change the count), cell 0
      reads 0, cell 10 reads 1, and cells 1..8 assemble into the pushed byte
      LSB-first.  Killing mutations: dropping the inhibit/start (cell 0 would
      carry bit 0 instead of 0), driving the stop bit low (cell 10 == 0),
      flipping the codec to MSB-first (byte comes back bit-reversed).

  (b) THE PARITY BIT IS ODD, judged by a hand-written popcount oracle
      (`popcount8`, a shift-and-add loop — deliberately not int.bit_count()
      and not anything derived from the DUT) over a byte list that contains
      bytes of BOTH parities (0x00/0x55/0xAA even, 0x01/0x1C/0xE3 odd, and the
      test asserts both classes are present, so the check cannot go vacuous).
      Killing mutation: swapping the parity branch in ps2_device_tx.asm — the
      bit becomes even parity and every frame fails.

  (c) DATA STABILITY inside a cell: for every one of the device's 11*n cells,
      DATA must not move (i) between the falling edge and the following rising
      edge and (ii) across the CLK-high interval up to the next falling edge.
      Killing mutation: moving the `[CLK=LOW]` side-set off the SHIFT_OUT onto
      the next instruction — DATA then changes while CLK is still high, i.e.
      inside the previous cell's high phase.

  (d) DIRECTION device -> host: the decoded byte sequence equals exactly what
      was pushed through the host TX FIFO (0x19), in order, and the FIFO is
      drained at the end.  Killing mutation: replacing POP_TX with a SHIFT_IMM
      literal — every frame would carry the same byte.

  (e) DIRECTION host -> device: the device ACKs (pulls DATA low, then takes
      CLK low, and holds DATA low across its own rising edge) for a frame with
      correct odd parity, and does NOT ACK — and pushes nothing — for a
      frame whose parity bit is inverted (over bytes of BOTH weights, so
      both refusal instructions are exercised), for a data-bit flip, for a
      stop bit of 0 and for a start bit of 1.  The received byte is read back
      out of the engine RX FIFO, so "ACKed and delivered" is checked as well
      as "ACKed".  Killing mutations: making either parity branch
      unconditional (the bad frame is ACKed), dropping the stop-bit or
      start-bit check (the framing-error frame is ACKed), moving PUSH_RX
      before the parity check (a byte is queued for a frame the device
      refused).

  (f) THE CLOCK IS RELEASED (idle HIGH) BETWEEN FRAMES in both programs: the
      inter-frame gap is >= half a bit period of CLK high *and* DATA high, the
      bus is idle before the first frame and after the last one, and the chip
      is not pulling either line down there.  Killing mutation: dropping the
      `[CLK=HIGH]` release at the end of a cell or the idle `SET_PINS` — CLK
      then stays low into the next frame and the gap assertion fails.

Run it with:
  nix develop -c make asm
  nix develop -c bash tools/with_lock.sh verif-top \\
      sh -c 'cd verif/top && make SIM=icarus COCOTB_TEST_MODULES=test_ps2'
"""

import os

import cocotb

from harness_top import (bring_up, eng_base, load_engine, load_program,
                         rx_count_from, spi_xfer, start_engine)

# ---------------------------------------------------------------- the program
TX_STEM = "ps2_device_tx"
RX_STEM = "ps2_device_rx"
TX_WORDS, TX_CFG = load_program(TX_STEM)
RX_WORDS, RX_CFG = load_program(RX_STEM)
BP = TX_CFG["bit_period"]          # 600: one PS/2 clock cell
HALF = BP // 2                     # 300: nominal CLK low / high phase
CELLS_PER_FRAME = 11               # start + 8 data + parity + stop

DATA_VP = TX_CFG["map"]["DATA"]
CLK_VP = TX_CFG["map"]["CLK"]
# pe_top.v drives vpins 5..12 only (ui_in[] decodes below 5 are read-only), so
# a DATA/CLK map outside that range can never pull the bus down.
assert 5 <= DATA_VP < 13 and 5 <= CLK_VP < 13 and DATA_VP != CLK_VP, (
    f"ps2_device_tx.asm maps DATA/CLK to vpins {DATA_VP}/{CLK_VP}; the chip "
    f"top only drives vpins 5..12 (src/pe_top.v raw[]/uio rules)")
assert (RX_CFG["map"]["DATA"], RX_CFG["map"]["CLK"]) == (DATA_VP, CLK_VP), (
    f"the two PS/2 programs disagree about their pins: tx "
    f"{DATA_VP}/{CLK_VP} vs rx {RX_CFG['map']['DATA']}/{RX_CFG['map']['CLK']}")
assert RX_CFG["bit_period"] == BP, (
    "the two PS/2 programs use different bit periods "
    f"({BP} vs {RX_CFG['bit_period']})")

DATA_BIT = 1 << (DATA_VP - 5)      # uio_oe / uio_in bit of the DATA vpin
CLK_BIT = 1 << (CLK_VP - 5)
# PIN_CLASS is indexed by vpin id; 1 = open-drain.
OD_MASK = (1 << DATA_VP) | (1 << CLK_VP)
# The programs declare the class they need; the host (or the bench) is the one
# that writes it (reg 0x0C), so the two must agree EXACTLY. Admitting 0 here
# would make the check pass for the very case it exists to catch: a program that
# lost its `.pin_class` line, whose lines would then fight each other push-pull.
for _cfg, _stem in ((TX_CFG, TX_STEM), (RX_CFG, RX_STEM)):
    assert _cfg.get("pin_class") == OD_MASK, (
        f"{_stem}.asm declares .pin_class {_cfg.get('pin_class')!r}, but its "
        f"pins are vpins {DATA_VP} and {CLK_VP} -> {OD_MASK:#x}")


# ------------------------------------------------------- the parity oracle
def popcount8(v):
    """Hand-written population count: the oracle this file judges parity with.

    Not int.bit_count(), not a table, nothing from the RTL or the golden model
    — a shift-and-add loop over the eight bits, so an RTL/parity bug cannot be
    mirrored by the check.
    """
    n = 0
    x = v & 0xFF
    for _ in range(8):
        n += x & 1
        x >>= 1
    return n


def odd_parity_bit(byte):
    """The parity bit of an ODD-parity frame: 1 when the byte holds an even
    number of ones (so data + parity is always odd)."""
    return 1 if (popcount8(byte) & 1) == 0 else 0


# bytes of both parities: even Hamming weight -> parity bit 1, odd -> 0
TX_BYTES = [0x00, 0x01, 0x55, 0xAA, 0x1C, 0xE3]


# --------------------------------------------------------------------- the bus
class PS2Bus:
    """Open-drain PS/2 bus plus the host's own drive, logged per clock.

    h_clk / h_dat are the host's drive: 1 = released (the pull-up wins),
    0 = pulling the line down.  The wire is the AND of everybody's drive.
    """

    def __init__(self, sim):
        self.sim = sim
        self.h_clk = 1
        self.h_dat = 1
        self.log = []      # (cycle, wire_clk, wire_data, chip_clk_low, chip_dat_low)
        self.falls = 0
        self.rises = 0

    # ------------------------------------------------------- chip side
    def chip_clk_low(self):
        return bool(self.sim.uio_oe & CLK_BIT)

    def chip_dat_low(self):
        return bool(self.sim.uio_oe & DATA_BIT)

    def wire(self):
        clk = 1 if (self.h_clk and not self.chip_clk_low()) else 0
        dat = 1 if (self.h_dat and not self.chip_dat_low()) else 0
        return clk, dat

    def ext_uio(self):
        """What the chip sees on uio_in: the host's own drive, every other uio
        vpin released."""
        mine = DATA_BIT | CLK_BIT
        return (((self.h_dat & 1) << (DATA_VP - 5)) |
                ((self.h_clk & 1) << (CLK_VP - 5)) | (0xFF & ~mine))

    # ------------------------------------------------------- one clock
    async def tick(self, n=1):
        for _ in range(n):
            await self.sim.step(ext_uio=self.ext_uio())
            prev = self.log[-1] if self.log else (None, 1, 1, False, False)
            clk, dat = self.wire()
            entry = (self.sim.cycle, clk, dat,
                     self.chip_clk_low(), self.chip_dat_low())
            self.log.append(entry)
            if clk == 0 and prev[1] == 1:
                self.falls += 1
            elif clk == 1 and prev[1] == 0:
                self.rises += 1

    async def run(self, cycles):
        await self.tick(cycles)

    async def run_until_falls(self, target, limit, what="cells"):
        budget = limit
        while self.falls < target:
            step = min(64, budget)
            if step <= 0:
                _debug_dump(self, 0, len(self.log), what)
                raise AssertionError(
                    f"only {self.falls} CLK falling edges in {limit} cycles, "
                    f"want {target} {what} (uio_oe={self.sim.uio_oe:#04x} "
                    f"uio_out={self.sim.uio_out:#04x} "
                    f"h_clk={self.h_clk} h_dat={self.h_dat})")
            await self.tick(step)
            budget -= step

    # ------------------------------------------------------- host registers
    async def host(self, cmd, data=None, read=False):
        return await spi_xfer(self.sim, cmd, data, read=read,
                              ext_uio=self.ext_uio())

    async def rx_count(self):
        """Engine 0 RX FIFO depth (`+0xC` RX_STATUS: head[7:0] at 15:8,
        count[5:1], full at bit 0), decoded by harness_top.rx_count_from."""
        return rx_count_from(await self.host(eng_base(0) + 0xC, read=True))

    async def rx_bytes(self):
        st = await self.host(eng_base(0) + 0xC, read=True)
        n = rx_count_from(st)
        return [(await self.host(0x1A, read=True)) & 0xFF for _ in range(n)]

    async def tx_count(self):
        """Engine 0 TX FIFO depth (0x1B: [0] full, [5:1] count)."""
        return ((await self.host(0x1B, read=True)) >> 1) & 0x1F

    async def tx_push(self, byte):
        await self.host(0x19, byte)

    # --------------------------------------------------- host -> device frame
    async def send_host_frame(self, byte, parity=None, inhibit=10 * BP,
                              start=0, stop=1):
        """Drive one host->device frame the way a host does.

        Inhibit (CLK low, DATA released) for >= 100 us, then the start bit, 8
        data bits LSB-first, parity and stop.  DATA changes only while CLK is
        LOW and is held across the whole high phase, so the device's
        rising-edge sample cannot see a moving line.  `start`/`stop` default
        to a legal frame; a refusal case passes `stop=0` (framing error) or
        `start=1` (there is no start bit at all), which is how the bench pins
        those checks instead of only the parity one.  Afterwards both lines
        are released and the host waits to see whether the device
        acknowledges.
        """
        par = odd_parity_bit(byte) if parity is None else (parity & 1)
        bits = [start & 1] + [(byte >> k) & 1 for k in range(8)] + \
               [par, stop & 1]

        self.h_clk = 1
        self.h_dat = 1
        await self.tick(HALF)                # idle
        self.h_clk = 0                       # the inhibit: CLK low ...
        await self.tick(inhibit)
        self.h_dat = bits[0]                 # ... start bit asserted while low
        await self.tick(HALF)
        self.h_clk = 1                       # release: the 1st rising edge
        await self.tick(HALF)
        for k, b in enumerate(bits[1:]):
            self.h_clk = 0                   # cell boundary
            await self.tick(4)
            self.h_dat = b                   # DATA changes inside the low phase
            await self.tick(HALF - 4)
            self.h_clk = 1                   # rising edge: the device samples
            if k + 2 < len(bits):
                await self.tick(HALF)        # the high phase before the next
                                             #   falling edge
            else:
                # The last bit (stop) needs its own high phase too: release
                # to idle-high in the same step as the rise and the device's
                # synchronized sample sees a released line, so a stop bit of
                # 0 would be indistinguishable from stop 1.  Eight cycles is
                # well past the input synchronizer and still far short of the
                # ACK, which starts half a bit period later.
                await self.tick(8)
        # the frame is complete: the host releases both lines after the stop
        # bit's short high phase.  It does NOT wait a further half period --
        # the device answers a good frame with its own ACK clock, and the
        # capture window must be open before that pull-down, or the ACK lands
        # outside the transcript.
        self.h_clk = 1
        self.h_dat = 1
        # one settling cycle: the log's last capture is then the released
        # bus, and the host's own release edge is counted before the ACK
        # window opens (otherwise the window starts on a CLK=0 capture that
        # the next tick turns into a rise the refused-frame check cannot
        # attribute to anybody).
        await self.tick(1)
        return bits

    async def observe_ack(self, limit=6 * BP):
        """Watch what the DEVICE does after a host frame.

        An acknowledge is the device pulling DATA low and then taking CLK low,
        holding DATA low across the rising edge of its own ACK clock.  Returns
        a dict: acked, ack_fall_data (the DATA level when CLK fell),
        ack_level (the DATA level at the rising edge the host would read),
        ack_from_chip (the chip, not the host, was holding DATA low),
        clk_from_chip at the fall/rise, released (both lines idle high again),
        and the capture indices.
        """
        res = {"acked": False, "ack_fall_data": None, "ack_level": None,
               "ack_from_chip": False, "data_from_chip": False,
               "clk_from_chip": False, "released": False,
               "fall_idx": None, "rise_idx": None,
               "data_low_run": 0, "cycles": 0}
        prev = self.wire()
        if prev[0] == 0:
            # CLK was already low when the window opened: the device began
            # its ACK inside the tail of send_host_frame, so there is no
            # 1 -> 0 transition left to observe.  Count the last capture as
            # the fall, or an ACK that started early reads as "not acked"
            # and the negative case would pass for the wrong reason.
            res["acked"] = True
            res["fall_idx"] = len(self.log) - 1
            res["ack_fall_data"] = prev[1]
            if self.log:
                res["clk_from_chip"] = bool(self.log[-1][3])
                res["data_from_chip"] = bool(self.log[-1][4])
            else:
                res["clk_from_chip"] = self.chip_clk_low()
                res["data_from_chip"] = self.chip_dat_low()
        for _ in range(limit):
            await self.tick()
            res["cycles"] += 1
            cur = self.wire()
            i = len(self.log) - 1
            # Every capture, not just the ACK fall: a DATA pull-down between
            # two CLK transitions is still a DATA pull-down.
            res["data_from_chip"] |= bool(self.log[i][4])
            if cur[1] == 0:
                res["data_low_run"] += 1
            if prev[0] == 1 and cur[0] == 0 and res["fall_idx"] is None:
                res["acked"] = True
                res["fall_idx"] = i
                res["ack_fall_data"] = cur[1]
                res["clk_from_chip"] = bool(self.log[i][3])
            elif prev[0] == 0 and cur[0] == 1 and res["rise_idx"] is None:
                res["rise_idx"] = i
                res["ack_level"] = cur[1]
                res["ack_from_chip"] = bool(self.log[i][4])
            if res["rise_idx"] is not None and cur == (1, 1) and \
                    not self.log[i][3] and not self.log[i][4]:
                res["released"] = True
                break
            prev = cur
        return res


# ------------------------------------------------------------- wire decoding
def clk_cells(log):
    """[(fall_idx, rise_idx)] for every CLK low phase in the log.

    A "cell" is one CLK low phase followed by the high phase that follows it;
    the bit is valid at the fall and is sampled by the host at the rise.
    Raises on a truncated final low phase (the run stopped mid-cell) so a
    too-short capture cannot be read as a short frame.
    """
    out = []
    i = 1
    while i < len(log):
        prev, cur = log[i - 1], log[i]
        if prev is None or cur is None:
            i += 1
            continue
        if cur[1] == 0 and prev[1] == 1:
            j = i
            while j < len(log) and log[j] is not None and log[j][1] == 0:
                j += 1
            if j >= len(log) or log[j] is None:
                raise AssertionError(
                    f"the CLK low phase that began at capture {i} never "
                    f"ended inside the capture window: run the bench longer")
            out.append((i, j))
            i = j
        else:
            i += 1
    return out


def decode_device_frames(log, n_frames):
    """(a) frame structure: n_frames x 11 cells, start 0, stop 1, LSB-first."""
    cells = clk_cells(log)
    assert len(cells) == n_frames * CELLS_PER_FRAME, (
        f"{len(cells)} CLK low cells for {n_frames} pushed bytes, want "
        f"{n_frames * CELLS_PER_FRAME}: the frame is not start + 8 data + "
        f"parity + stop, or the capture caught a partial frame")
    frames = []
    for f in range(n_frames):
        group = cells[f * CELLS_PER_FRAME:(f + 1) * CELLS_PER_FRAME]
        bits = []
        for k, (fall, rise) in enumerate(group):
            at_fall = log[fall][2]
            at_rise = log[rise][2]
            assert at_fall == at_rise, (
                f"frame {f} cell {k}: DATA moved between the falling edge "
                f"(capture {fall}) and the rising edge (capture {rise}) the "
                f"host samples on: {at_fall} -> {at_rise}")
            bits.append(at_rise)          # the host samples on the rising edge
        byte = 0
        for k in range(8):
            byte |= bits[1 + k] << k      # LSB first
        frames.append({"start": bits[0], "byte": byte, "parity": bits[9],
                       "stop": bits[10], "cells": group, "bits": bits})
    return frames


def assert_data_stable(log, cells):
    """(c) no DATA transition inside any cell, in either half of it."""
    in_low = in_high = 0
    for k, (fall, rise) in enumerate(cells):
        nxt = cells[k + 1][0] if k + 1 < len(cells) else len(log)
        for lo, hi, name in ((fall, rise + 1, "low phase"),
                             (rise, nxt, "CLK-high interval")):
            vals = {log[i][2] for i in range(lo, hi) if log[i] is not None}
            assert len(vals) == 1, (
                f"DATA moved inside the {name} of the CLK cell at capture "
                f"{fall} (captures {lo}..{hi - 1}, levels {sorted(vals)}): a "
                f"PS/2 bit must be constant from its falling edge to the next "
                f"falling edge")
            if name == "low phase":
                in_low += 1
            else:
                in_high += 1
    return in_low, in_high


def _debug_dump(bus, lo, hi, tag):
    """PS2_DEBUG=1 prints every wire change in a capture window.

    Kept in the bench (not a scratch file) because it is the tool that says
    which cell of which frame disagreed with the program; it is silent unless
    the environment asks for it.
    """
    if not os.environ.get("PS2_DEBUG"):
        return
    print(f"--- {tag}: captures {lo}..{hi} ---")
    prev = None
    for i in range(max(0, lo), min(len(bus.log), hi)):
        e = bus.log[i]
        if e is None:
            continue
        key = (e[1], e[2], e[3], e[4])
        if key != prev:
            print(f"  cap {i} cyc {e[0]}: clk={e[1]} dat={e[2]} "
                  f"chip_clk_low={e[3]} chip_dat_low={e[4]}")
        prev = key


def assert_idle(log, lo, hi, what):
    """(f) the bus is released (both lines high) over a window."""
    bad = [(i, log[i][1], log[i][2], log[i][3], log[i][4])
           for i in range(lo, hi)
           if log[i] is not None and (log[i][1] != 1 or log[i][2] != 1)]
    assert not bad, (
        f"{what}: the bus is not released-high (clk, data, chip_clk_low, "
        f"chip_data_low) at captures {bad[:4]}")
    driven = [i for i in range(lo, hi)
              if log[i] is not None and (log[i][3] or log[i][4])]
    assert not driven, (
        f"{what}: the device is still pulling a line down at captures "
        f"{driven[:4]} while the bus should be idle")
    return hi - lo


# ------------------------------------------------------------------- bring-up
async def bring_up_ps2(dut, stem, tx_bytes=()):
    """Reset, load, classify the pins open-drain, (optionally pre-load the TX
    FIFO) and start the engine 0 program.

    The bytes are queued before the engine runs so the very first frame starts
    inside the capture window and no host SPI burst has to be spliced into the
    wire log.
    """
    sim = await bring_up(dut)
    bus = PS2Bus(sim)
    await load_engine(sim, 0, stem, ext_uio=bus.ext_uio())
    await spi_xfer(sim, 0x0C, OD_MASK, ext_uio=bus.ext_uio())
    pc = await spi_xfer(sim, 0x0C, read=True, ext_uio=bus.ext_uio())
    assert (pc & OD_MASK) == OD_MASK, (
        f"PIN_CLASS reads {pc:#08x}: vpins {DATA_VP}/{CLK_VP} are not "
        f"open-drain, so a released line would be driven high into the "
        f"pull-up bus model and the wire decode would be meaningless")
    for b in tx_bytes:
        await bus.tx_push(b)
    await start_engine(sim, 0, ext_uio=bus.ext_uio())
    return sim, bus


# --------------------------------------------------------------------- tests
@cocotb.test()
async def test_device_to_host_frames(dut):
    """(a) frame structure, (b) odd parity against the popcount oracle,
    (c) data stability inside every cell, (d) the byte sequence, (f) idle."""
    dut._log.info("PS/2 device TX: %d bytes, frame/parity/stability/sequence",
                  len(TX_BYTES))
    sim, bus = await bring_up_ps2(dut, TX_STEM, tx_bytes=TX_BYTES)

    # the byte list must exercise both parity classes or (b) is vacuous
    ones = [b for b in TX_BYTES if odd_parity_bit(b) == 1]
    zeros = [b for b in TX_BYTES if odd_parity_bit(b) == 0]
    assert ones and zeros, (
        f"the byte list {[hex(b) for b in TX_BYTES]} has only one parity "
        f"class: the parity assertion could not tell odd from even")
    assert popcount8(0x00) == 0 and popcount8(0xFF) == 8 and \
        popcount8(0x55) == 4 and popcount8(0x1C) == 3, (
        f"the popcount oracle is broken: {popcount8(0x00)}/8, "
        f"{popcount8(0xFF)}/0, {popcount8(0x55)}/4, {popcount8(0x1C)}/3")

    # the very first capture must be the released bus (the program's idle)
    await bus.tick(2)
    assert all(e[1] == 1 and e[2] == 1 for e in bus.log[:2]), (
        f"the capture starts with the bus driven ({bus.log[:2]}): the program "
        f"did not idle before its first frame")

    n_cells = len(TX_BYTES) * CELLS_PER_FRAME
    await bus.run_until_falls(n_cells, limit=(len(TX_BYTES) + 2) * 40 * BP,
                              what="frame cells")
    # a tail after the last cell: the stability window of the stop bit and the
    # trailing idle (f) are both inside it
    await bus.run(2 * BP)

    log = bus.log
    frames = decode_device_frames(log, len(TX_BYTES))
    cells = clk_cells(log)
    # the device owns CLK in this direction: every falling edge in the
    # transcript must be the chip's own pull-down.  Without this, a host
    # drive that leaked into the window could fabricate the very clock the
    # frame decode reads.
    assert all(log[f][3] for f, _ in cells), (
        "a d2h CLK edge was not the chip's pull-down")

    # (a) frame structure
    for f, fr in enumerate(frames):
        assert fr["start"] == 0, (
            f"frame {f}: the start bit reads {fr['start']}, want 0")
        assert fr["stop"] == 1, (
            f"frame {f}: the stop bit reads {fr['stop']}, want 1")
    dut._log.info("(a) %d frames x %d cells: start 0, stop 1, LSB-first",
                  len(frames), CELLS_PER_FRAME)

    # (b) the parity bit, judged by the hand-written oracle
    for f, (fr, sent) in enumerate(zip(frames, TX_BYTES)):
        want = odd_parity_bit(sent)
        assert fr["byte"] == sent, (
            f"frame {f} carries byte {fr['byte']:#04x}, pushed {sent:#04x}")
        assert fr["parity"] == want, (
            f"frame {f} ({sent:#04x}, {popcount8(sent)} ones) carries parity "
            f"{fr['parity']}, want {want}: parity must be ODD (data + parity "
            f"has an odd number of ones)")
        assert (popcount8(fr["byte"]) + fr["parity"]) & 1 == 1, (
            f"frame {f}: {popcount8(fr['byte'])} ones + parity "
            f"{fr['parity']} is even, so the frame is not odd-parity")
    dut._log.info("(b) odd parity verified with the popcount oracle over "
                  "%d frames (%d even-weight, %d odd-weight bytes)",
                  len(frames), len(ones), len(zeros))

    # (c) data stability, both halves of every cell
    in_low, in_high = assert_data_stable(log, cells)
    dut._log.info("(c) DATA stable across %d low phases and %d CLK-high "
                  "intervals", in_low, in_high)

    # (d) the byte sequence
    got = [fr["byte"] for fr in frames]
    assert got == TX_BYTES, (
        f"the device sent {[hex(b) for b in got]}, the host queued "
        f"{[hex(b) for b in TX_BYTES]}")
    assert await bus.tx_count() == 0, (
        f"the TX FIFO still holds {await bus.tx_count()} bytes after "
        f"{len(frames)} frames were decoded")
    assert await bus.rx_count() == 0, "the transmit program queued an RX byte"
    dut._log.info("(d) %d bytes received in order, TX FIFO drained",
                  len(got))

    # (f) the clock is released between frames and after the last one
    gaps = []
    for f in range(len(frames)):
        stop_rise = frames[f]["cells"][10][1]
        nxt = frames[f + 1]["cells"][0][0] if f + 1 < len(frames) else len(log)
        length = assert_idle(log, stop_rise, nxt,
                             f"inter-frame gap after frame {f}")
        assert length >= HALF, (
            f"only {length} cycles of idle-high after frame {f} (want >= "
            f"{HALF}, half a bit period): CLK is not released between frames")
        gaps.append(length)
    busy = [k for k in range(1, len(cells))
            if cells[k][0] - cells[k - 1][0] < HALF]
    assert not busy, (
        f"cells at {busy[:4]} are closer than half a bit period: the clock is "
        f"not being released for a full high phase")
    dut._log.info("(f) CLK released high for %s cycles between frames "
                  "(>= %d)", gaps, HALF)

    # MEASURED, not assumed: the device's own clock.  The START cell is not a
    # nominal cell: the device holds CLK low for the inhibit (10 bit periods)
    # before it releases the clock, so cell 0's fall-to-fall distance is ~10.5
    # BP by design (the request-to-send), and the stop->next-inhibit distance
    # includes the inter-frame idle.  The nominal 1/BIT_PERIOD is measured
    # over the nine data/parity/stop cell boundaries inside each frame.
    per = []
    for f in range(len(frames)):
        g = frames[f]["cells"]
        per += [g[k + 1][0] - g[k][0] for k in range(1, len(g) - 1)]
    assert per, "no in-frame cell boundaries to measure the clock with"
    assert all(abs(p - BP) <= BP // 8 for p in per), (
        f"the measured cell period {sorted(set(per))} is not BIT_PERIOD={BP} "
        f"(+-{BP // 8})")
    # ... and the inhibit really is a long START cell, not a cell like the
    # others: its low phase (fall -> release) must be many bit periods.
    inh = [log[fr["cells"][0][1]][0] - log[fr["cells"][0][0]][0]
           for fr in frames]
    assert all(n >= 10 * BP for n in inh), (
        f"the start cell's CLK low phase is {inh} cycles, want >= 10*{BP}: "
        f"the inhibit (request-to-send) is what a PS/2 host recognises as a "
        f"frame start")
    dut._log.info("MEASURED: cell period %d..%d core cycles over %d in-frame "
                  "boundaries = %.2f..%.2f us at 60 MHz (%.1f..%.1f kHz, the "
                  "PS/2 legal band is 10-16 kHz) and %.2f..%.2f us in the "
                  "100 MHz sim bench; inhibit/start cell %d..%d cycles",
                  min(per), max(per), len(per), min(per) / 60.0,
                  max(per) / 60.0, 60000.0 / max(per), 60000.0 / min(per),
                  min(per) / 100.0, max(per) / 100.0, min(inh), max(inh))


@cocotb.test()
async def test_device_idles_with_an_empty_tx_fifo(dut):
    """(f) with nothing queued the device must sit with both lines released:
    a device that holds CLK low while idle would inhibit the whole bus."""
    dut._log.info("PS/2 device TX: idle with an empty TX FIFO")
    sim, bus = await bring_up_ps2(dut, TX_STEM)
    bus.log = []
    await bus.run(4 * BP)
    assert_idle(bus.log, 0, len(bus.log), "empty-FIFO idle")
    assert bus.falls == 0, (
        f"the idle device clocked {bus.falls} times with nothing to send")
    assert not bus.chip_clk_low() and not bus.chip_dat_low(), (
        f"the idle device is pulling a line down "
        f"(uio_oe={sim.uio_oe:#04x})")
    dut._log.info("(f) %d cycles idle, both lines released, no CLK edges",
                  len(bus.log))


@cocotb.test()
async def test_host_frame_acknowledged(dut):
    """(e) a host frame with correct odd parity is ACKed and delivered, and
    (f) the bus goes back to released-high and works for the next frame."""
    dut._log.info("PS/2 device RX: acknowledged host frames")
    sim, bus = await bring_up_ps2(dut, RX_STEM)

    bus.log = []
    await bus.run(2 * BP)
    assert_idle(bus.log, 0, len(bus.log), "idle before the first frame")

    # 0x1C: three ones -> the odd parity bit is 0; 0xE3: five ones -> also 0.
    # 0x41: two ones -> the parity bit is 1. Both classes are covered.
    sent = [(0x1C, odd_parity_bit(0x1C)), (0x41, odd_parity_bit(0x41))]
    for byte, par in sent:
        mark = len(bus.log)
        await bus.send_host_frame(byte)
        res = await bus.observe_ack()
        _debug_dump(bus, mark, len(bus.log), f"host frame {byte:#04x}")
        if os.environ.get("PS2_DEBUG"):
            print("  engine 0 PC after the frame:",
                  await bus.host(0x1D, read=True))
        assert res["acked"], (
            f"the device did not acknowledge the frame for {byte:#04x} "
            f"(parity bit {par}): it never pulled CLK low "
            f"(uio_oe={sim.uio_oe:#04x} log={bus.log[mark:][-6:]})")
        assert res["clk_from_chip"], (
            f"the ACK clock for {byte:#04x} was not pulled by the device")
        assert res["ack_fall_data"] == 0, (
            f"at the ACK clock's falling edge DATA read "
            f"{res['ack_fall_data']}, want 0: the device must pull DATA low "
            f"before it takes the clock")
        assert res["ack_level"] == 0, (
            f"the ACK level read at the ACK clock's rising edge is "
            f"{res['ack_level']}, want 0")
        assert res["ack_from_chip"], (
            f"DATA read low at the ACK for {byte:#04x}, but not the device's "
            f"pull-down: the level is not an acknowledge")
        assert res["released"], (
            f"the device did not release both lines after ACKing {byte:#04x} "
            f"(uio_oe={sim.uio_oe:#04x})")
        # (f) idle-high between frames, long enough to be a real release
        gap = len(bus.log)
        await bus.run(HALF)
        assert_idle(bus.log, gap, len(bus.log),
                    f"idle after the frame for {byte:#04x}")

    got = await bus.rx_bytes()
    assert got == [b for b, _ in sent], (
        f"the engine RX FIFO holds {[hex(b) for b in got]}, want "
        f"{[hex(b) for b, _ in sent]}")
    assert await bus.rx_count() == 0, "the FIFO did not drain"
    dut._log.info("(e) both frames ACKed at level 0 by the device's own clock "
                  "and delivered: %s", [hex(b) for b in got])


async def expect_refused(bus, label, byte, par, start=0, stop=1):
    """Send one frame the device must refuse and assert every observable.

    Refusal means no ACK clock, no DATA pull-down, no FIFO byte, and nothing
    on the wire after the host's own release.  Returns the ACK observation.
    """
    await bus.send_host_frame(byte, parity=par, start=start, stop=stop)
    # Count edges from HERE: send_host_frame's settling tick has already let
    # the host's own release edge be counted, so any later CLK edge belongs
    # to the device.  A device ACK contributes a matched fall and rise, so a
    # cumulative `rises == falls` would be satisfied by the very thing this
    # check means to exclude; compare both snapshots instead.
    falls0, rises0 = bus.falls, bus.rises
    res = await bus.observe_ack()
    assert not res["acked"], (
        f"the device acknowledged a refused frame ('{label}': {byte:#04x}, "
        f"parity {par}, start {start}, stop {stop}) by pulling CLK low at "
        f"capture {res['fall_idx']}: an ACK here is the bug this case exists "
        f"to catch")
    assert not res["data_from_chip"], (
        f"the device pulled DATA low for the refused frame ('{label}') even "
        f"though it did not ACK")
    assert res["data_low_run"] == 0, (
        f"in the ACK slot the wire DATA was low for {res['data_low_run']} "
        f"cycles on the refused frame ('{label}')")
    assert (bus.falls, bus.rises) == (falls0, rises0), (
        f"after the refused frame ('{label}') the device clocked "
        f"({bus.falls - falls0} falls, {bus.rises - rises0} rises)")
    end = len(bus.log)
    await bus.run(HALF)
    assert (bus.falls, bus.rises) == (falls0, rises0), (
        f"the device clocked in the idle window after the refused frame "
        f"('{label}') ({bus.falls - falls0} falls, "
        f"{bus.rises - rises0} rises)")
    assert_idle(bus.log, end, len(bus.log),
                f"bus after the refused frame ('{label}')")
    assert await bus.rx_count() == 0, (
        f"the refused frame ('{label}') queued a byte in the RX FIFO")
    return res


@cocotb.test()
async def test_host_frame_with_bad_parity_is_not_acknowledged(dut):
    """(e), the negative half: a wrong parity of either byte weight and a
    stop bit of 0 must be refused — no ACK, nothing queued — and the device
    must still receive the next good frame.  A start bit of 1 is refused too,
    but that frame is aborted rather than complete, so it is checked after
    the recovery case (see below)."""
    dut._log.info("PS/2 device RX: bad-parity and framing-error frames "
                  "are refused")
    sim, bus = await bring_up_ps2(dut, RX_STEM)

    bus.log = []
    await bus.run(2 * BP)

    cases = [
        # (label, byte sent, parity bit driven, start bit, stop bit)
        # Both Hamming-weight classes appear: an even-weight byte is refused
        # at 0x11, an odd-weight one at 0x13.  Those are separate
        # instructions, so one case cannot stand in for the other.
        ("parity bit inverted", 0x41, 1 - odd_parity_bit(0x41), 0, 1),
        ("data bit flipped, parity left as sent", 0x1D,
         odd_parity_bit(0x1C), 0, 1),
        ("odd weight, parity 1", 0x1C, 1, 0, 1),
        # Parity is CORRECT here: the refusal must come from the stop check
        # (0x19), not from the parity check.
        ("stop bit 0", 0x1C, odd_parity_bit(0x1C), 0, 0),
    ]
    for label, byte, par, start, stop in cases:
        if start == 0 and stop == 1:
            assert (popcount8(byte) + par) & 1 == 0, (
                f"the negative case '{label}' is not actually a parity error: "
                f"{popcount8(byte)} ones + parity {par} is odd")
        else:
            assert (popcount8(byte) + par) & 1 == 1, (
                f"the framing case '{label}' does not carry valid odd parity: "
                f"{popcount8(byte)} ones + parity {par} is even, so the "
                f"frame would be refused by the parity check instead")
        await expect_refused(bus, label, byte, par, start, stop)
        dut._log.info("(e) refused without an ACK: %s (%#04x, parity %d, "
                      "start %d, stop %d, %d ones)", label, byte, par,
                      start, stop, popcount8(byte))

    # ... and the device still receives: a good frame right afterwards
    mark = len(bus.log)
    await bus.send_host_frame(0x1C)
    res = await bus.observe_ack()
    assert res["acked"] and res["ack_level"] == 0 and res["released"], (
        f"the device did not ACK a good frame after the refused ones: the "
        f"refusal path does not resynchronise (uio_oe={sim.uio_oe:#04x})")
    assert await bus.rx_bytes() == [0x1C], (
        "the good frame after the refusals was not delivered")
    dut._log.info("(e) recovered: the next good frame was ACKed and delivered")

    # A start bit of 1 is refused at 0x05.  This is an ABORTED frame, not a
    # complete one: the receiver has already consumed the inhibit and the
    # start's rising edge, so the rest of the host's cells reach the monitor
    # as ordinary pulses.  It must still ACK nothing and push nothing; the
    # recovery guarantee above is stated for complete frames (parity/stop),
    # and the monitor re-arms on its own watchdog after this one.
    label, byte, par = "start bit 1", 0x1C, odd_parity_bit(0x1C)
    assert (popcount8(byte) + par) & 1 == 1, (
        "the start-bit case must fail on framing, not parity")
    await expect_refused(bus, label, byte, par, start=1)
    dut._log.info("(e) refused without an ACK: %s (%#04x, parity %d, "
                  "start 1, stop 1, %d ones)", label, byte, par,
                  popcount8(byte))
