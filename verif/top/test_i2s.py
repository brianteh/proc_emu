# SPDX-License-Identifier: Apache-2.0
"""
test_i2s.py — I2S stereo transmitter (programs/i2s_tx.asm) decoded by an
independent bit-level I2S receiver.

The receiver below knows the I2S format and nothing else about this design:
no BIT_PERIOD, no shift count, no engine, no config register. It recovers
BCLK from the clock pin's own edges, measures its period, frames each channel
on the WS (LRCLK) transition, waits the standard's one-bit delay and samples
SD on the BCLK rising edges. Every claim in this file is made on the recorded
pin trace; the constants below are expectations, and every one of them is
printed as a measurement too.

Wire format (16-bit words in 32-bit slots, MSB first):
  * WS low = left channel, WS high = right channel;
  * the standard's ONE-BIT DELAY: SD does not move at the WS transition. The
    MSB is launched one BIT_PERIOD later and sampled by the peer one and a
    half BIT_PERIODs after the transition;
  * 16 data cells, MSB first, then 16 pad cells;
  * SD changes on the BCLK falling edge, is sampled on the rising one.

Measured on this wire at BIT_PERIOD (BP) = 32 — all numbers in DUT cycles, so
the 100 MHz sim bench and the 60 MHz ASIC target see the same verdict:
  * 32 BCLK rising edges per channel, evenly spaced 32 cycles apart: no gap
    inside a window;
  * the gap ACROSS a channel boundary is 73 cycles = BP + 41 — **BCLK is not
    continuous**. It pauses for the 32-cycle one-bit-delay cell (no
    instruction drives the clock there: `NOP_DLY IMM=31` waits IMM+1
    *cycles*, not bit periods) plus 9 cycles of issue/fetch pipeline;
  * a channel window is 1065 cycles = 32 cells x 32 + 41 that carry no
    clock, and WS low and WS high are BOTH 1065, so LRCLK is a clean 50 %
    square wave and a stereo frame is 2130 cycles;
  * fs = f_clk / 2130 = 28.17 kHz at the 60 MHz target (46.9 kHz on the
    100 MHz bench) — docs/I2S.md has the arithmetic, the sample-rate
    derivation and how to retune;
  * the MSB is launched 48 - HALF = 32 cycles = 1*BP after the WS transition
    and sampled at 48 = 1.5*BP. The launch is *visible* as an SD level change
    only when it differs from the bit already on the wire; the test counts
    those windows and requires at least two of them.

WHAT THIS FILE DOES NOT CLAIM, and asserts instead of hiding:
  * **BCLK is not continuous across the WS edge.** A receiver that expects
    the standard's continuous BCLK needs a clock edge inside the delay cell
    and finds none. The proof is the rising-edge gap set: every gap is BP
    inside a window and BP + 41 = 73 across a WS edge, and a continuous clock
    can only ever present BP. A `windows(delay_cells=1)` call does *not*
    prove it — such a receiver skips any window with fewer than 33 rises and
    every window has 32, so its emptiness restates the rise count; the note
    at the assertion says so.
  * **A partially refilled FIFO can slip the byte pairing.** The ISA has no
    "at least 2 bytes queued" test (only TX_EMPTY), so a host that pushes the
    high byte of a sample while the FIFO is empty and its low byte only after
    the chained pop can shift the sample-to-channel mapping by one 16-bit
    word for ever. The streaming path therefore reads BASE+0xB before every
    push and tops up 2 bytes per channel (62 % host-SPI duty, never writing
    while full: the read-back count at each channel start it refills is 6-7
    of the 8 slots) and the starvation case shows silence consumes nothing,
    so a refill started just after a RISING WS edge lands on the left
    channel.
  * not 32-bit data, not TDM, no MCLK, no clock master/slave negotiation.
  * nothing here is a proof about *timing sign-off*: these are cycle counts
    of the zero-delay RTL.
"""

import cocotb

from harness_top import (bring_up, load_engine, load_program, spi_xfer,
                         start_engine)

# ---- the expectations, all measured on the trace as well -------------------
BP = 32                     # BIT_PERIOD (cycles) the program is loaded with
HALF = BP // 2              # one auto-clock half bit
SLOT = 16                   # data bits per channel (the I2S format's word)
SLOTS = 32                  # BCLK cells per channel: 16 data + 16 padding
WINDOW = SLOTS
CHANNEL = SLOTS * BP + BP + 9   # 1065: 32 cells + the delay cell + pipeline
FRAME = 2 * CHANNEL             # 2130: WS low + WS high
DELAY_CELL = BP                 # the one-bit-delay cell: NOP_DLY IMM=BP-1
                                # waits IMM+1 *cycles*, not bit periods, so
                                # changing BIT_PERIOD means changing IMM too
PIPELINE = 9                    # issue/fetch cycles around POP_TX and the
                                # loop-back NOP_DLY (measured, BP-independent)
BOUNDARY = BP + DELAY_CELL + PIPELINE    # 73: rising edge to rising edge
                                # across the WS edge (BP + the 41 no-clock
                                # cycles, NOT 2*BP+9 — that was a coincidence
                                # at BP=32; measured 57 at BP=16)
WS_TO_MSB = BP + HALF           # 48: the one-bit delay plus the sampling half
ENG0_BASE = 0x10
FIFO_DEPTH = 8              # src/pe_top.v:62; a push into a full one is DROPPED
STATE_POP_WAIT = 5          # src/pe_engine.v localparams
STATE_HALTED = 6


def read_wire(sim, cfg):
    """SD / BCLK / WS as the chip drives them. None means "not driven": the
    pins are push-pull, so a released pin is not a level and the receiver
    must not invent one."""
    out = {}
    for key, slot in (("DATA", "sd"), ("CLK", "bclk"), ("AUX", "ws")):
        vp = cfg["map"][key]
        assert 5 <= vp <= 12, (
            f"vpin {vp} ({key}) is not a bidirectional uio pin, so the wire "
            f"cannot be observed")
        i = vp - 5
        out[slot] = ((sim.uio_out >> i) & 1) if (sim.uio_oe >> i) & 1 else None
    return out


class I2sCapture:
    """One recorded cycle per DUT cycle: the three wires, nothing else."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.cycle = []
        self.bclk = []
        self.ws = []
        self.sd = []
        # maintained incrementally: the wait loops would otherwise rescan the
        # whole trace once per cycle (O(n^2) over a 10 kcycle run)
        self.n_ws_edges = 0
        self.n_ws_rises = 0

    def tick(self, sim):
        w = read_wire(sim, self.cfg)
        self.cycle.append(sim.cycle)
        self.bclk.append(w["bclk"])
        self.ws.append(w["ws"])
        self.sd.append(w["sd"])
        if len(self.ws) > 1:
            a, b = self.ws[-2], self.ws[-1]
            if a is not None and b is not None and a != b:
                self.n_ws_edges += 1
                if b == 1:
                    self.n_ws_rises += 1

    # ---- trace primitives: no format knowledge, just edges
    @staticmethod
    def _known(trace, i):
        return 0 <= i < len(trace) and trace[i] is not None

    def changes(self, trace):
        """(index, new level) for every change between two known samples."""
        return [(i, trace[i]) for i in range(1, len(trace))
                if self._known(trace, i) and self._known(trace, i - 1)
                and trace[i] != trace[i - 1]]

    def rises(self, trace):
        return [i for i, l in self.changes(trace) if l == 1]

    def first_known(self, trace):
        for i, v in enumerate(trace):
            if v is not None:
                return i, v
        return None

    def measure_bclk_period(self):
        """The BCLK period the clock actually presents, as the most common
        rising-edge gap. The receiver has no prior knowledge of BIT_PERIOD."""
        rises = self.rises(self.bclk)
        gaps = [rises[i + 1] - rises[i] for i in range(len(rises) - 1)]
        if not gaps:
            return None, []
        counts = {}
        for g in gaps:
            counts[g] = counts.get(g, 0) + 1
        best = max(counts, key=lambda g: counts[g])
        return best, sorted(set(gaps))

    def channel_starts(self):
        """Where a channel begins: a WS transition, or — on acquisition — the
        first cycle the WS pin is driven at all (a real receiver has no other
        way to start)."""
        got = self.first_known(self.ws)
        assert got is not None, (
            "WS (the AUX pin) was never driven: the program did not produce a "
            "channel-select line, so nothing can be framed")
        starts = [(got[0], got[1], "acquire")]
        for i, lvl in self.changes(self.ws):
            starts.append((i, lvl, "edge"))
        return starts

    def windows(self, delay_cells=0):
        """Decode every complete channel window.

        `delay_cells` is the receiver's assumption about the standard's
        one-bit delay: 0 = "the MSB is the first BCLK rising edge after the
        WS transition" (what this wire carries, because the delay cell has no
        clock edge of its own), 1 = "the delay cell itself carries a rising
        edge, so the MSB is the second one" (the standard's continuous clock).
        Both are the same format rule; they differ only in whether the clock
        runs through the delay cell.
        """
        starts = self.channel_starts()
        rises = self.rises(self.bclk)
        sd_changes = self.changes(self.sd)
        out = []
        for k in range(len(starts) - 1):
            t, lvl, kind = starts[k]
            t_end = starts[k + 1][0]
            win = [i for i in rises if t < i < t_end]
            if len(win) < WINDOW + delay_cells:
                continue                      # truncated window: skip
            first = win[delay_cells]
            bits = [self.sd[i] for i in win[delay_cells:delay_cells + SLOT]]
            word = 0
            for b in bits:
                word = (word << 1) | (1 if b else 0)
            change = next((i for i, _ in sd_changes if i > t), None)
            out.append({
                "start": t, "end": t_end, "length": t_end - t, "level": lvl,
                "kind": kind, "rises": len(win), "msb_rise": first,
                "ws_to_msb": first - t, "word": word, "bits": bits,
                "bits_known": all(b is not None for b in bits),
                "first_change": change,
                # diagnostic only: the first SD *level change* after the WS
                # edge. It is BP only when the launched MSB differs from the
                # level already on the wire (see held / sd_at_launch)
                "first_move": None if change is None else change - t,
                # the level held through the delay cell, one cycle before the
                # MSB launch: the standard's "data does not move yet" bit
                "held": (self.sd[t + BP - 1] if 0 <= t + BP - 1 < len(self.sd)
                         else None),
                # the level at the launch tick itself: the MSB is re-driven
                # 1*BIT_PERIOD after the WS transition
                "sd_at_launch": (self.sd[t + BP] if t + BP < len(self.sd)
                                  else None),
                "gaps": sorted({win[i + 1] - win[i]
                                for i in range(len(win) - 1)}),
                "pad_bits": [self.sd[i] for i in
                             win[delay_cells + SLOT:delay_cells + WINDOW]],
            })
        return out


def bytes_of(pairs):
    """Host FIFO order: per stereo sample, left high/low then right high/low,
    MSB first — the order the program pops."""
    out = []
    for left, right in pairs:
        out += [left >> 8, left & 0xFF, right >> 8, right & 0xFF]
    return out


def rev16(word):
    return int(f"{word:016b}"[::-1], 2)


# Values whose bit order and channel order both matter: every value here
# differs from its own bit reversal AND from its partner's (asserted in
# test_bit_order_would_be_caught), so an LSB-first shift, a half-word swap or
# a channel swap decodes a different number. (0x8001 would be its own
# reversal and proves nothing about bit order.)
SAMPLES = [(0x1234, 0xA5C3), (0x0F87, 0x5A19), (0xC3D2, 0x2468)]
SWAP_LEFT, SWAP_RIGHT = 0x1234, 0xEDCB
PALINDROME = 0x8001


class Rig:
    """The DUT plus a passive capture of every cycle it runs.

    `sim.on_step` records one sample per DUT step, so the trace stays
    contiguous *inside* host SPI transfers too. Without it a refill (332
    cycles per byte) hides whole channel windows from the receiver — that is
    what made an earlier version of this test time out with fewer WS
    transitions than it demanded. The engine's PC and state are sampled in
    the same hook for the same reason: a status read is a 5-byte SPI
    transaction, longer than a channel window's instruction sequence, so a
    per-`step()` sample left holes in the visited-PC set."""

    def __init__(self, sim, cfg, cap_cycles, dut=None):
        self.sim = sim
        self.cfg = cfg
        self.cap = I2sCapture(cfg)
        self.t0 = sim.cycle
        self.cap_cycles = cap_cycles
        self.e0 = None
        if dut is not None:
            self.e0 = dut.dut.u_top.u_e0    # internal, for "parked or running"
        self.pc_trace = []      # (cycle, pc, state), one entry per DUT cycle
        self.cap_base = None    # sim cycle of capture index 0
        sim.on_step = self.sample

    def sample(self, sim):
        """Pins and engine, once per DUT cycle, wherever the stepping came
        from (the rig's own waits or a host SPI transfer)."""
        if self.cap_base is None:
            self.cap_base = sim.cycle
        self.cap.tick(sim)
        if self.e0 is None:
            return
        self.pc_trace.append((sim.cycle, int(self.e0.pc.value),
                              int(self.e0.state.value)))

    def cycle_of(self, cap_index):
        """A capture index as an absolute sim cycle. The capture holds one
        entry per DUT cycle and is contiguous, so an index is an offset from
        its first entry; `channel_starts()` speaks in capture indices, the
        PC trace in cycles."""
        assert self.cap_base is not None, (
            "the capture never recorded a cycle: the rig was not stepped")
        return self.cap_base + cap_index

    def pcs_between(self, t_from, t_to):
        """(sorted PCs, state histogram) over the cycles [t_from, t_to)."""
        pcs, states = set(), {}
        for t, pc, st in self.pc_trace:
            if t_from <= t < t_to:
                pcs.add(pc)
                states[st] = states.get(st, 0) + 1
        return sorted(pcs), states

    @property
    def spent(self):
        return self.sim.cycle - self.t0

    def start_clock(self):
        """Restart the cycle budget: the host's own load/queue time (3.3 k
        cycles of SPI before the engine runs) must not count against a wait
        that bounds the *transmission*."""
        self.t0 = self.sim.cycle

    @property
    def n_starts(self):
        return self.cap.n_ws_edges + (
            1 if self.cap.first_known(self.cap.ws) else 0)

    async def step(self):
        assert self.spent < self.cap_cycles, (
            f"hard cycle cap: {self.spent} cycles elapsed "
            f"({self.spent / FRAME:.1f} stereo frames) with "
            f"{self.cap.n_ws_edges} WS transitions seen (cap "
            f"{self.cap_cycles} cycles): the transmitter stopped producing "
            f"channel windows")
        await self.sim.step()

    async def wait_ws_edges(self, want, label=""):
        """Step until `want` WS transitions have been seen, bounded by the
        rig's cycle cap, with the assertion naming what was and was not
        observed (a wait with no bound is a hung test)."""
        while self.cap.n_ws_edges < want:
            assert self.spent < self.cap_cycles, (
                f"{label}waited {self.spent} cycles for {want} WS transitions "
                f"and saw {self.cap.n_ws_edges}: the transmitter is not "
                f"producing channel windows (cap {self.cap_cycles} cycles = "
                f"{self.cap_cycles / FRAME:.1f} stereo frames)")
            await self.step()

    async def tx_status(self):
        st = await spi_xfer(self.sim, ENG0_BASE + 0xB, read=True)
        # +0xB = {26'd0, tx_count[4:0], tx_full}  (src/pe_top.v:398)
        return (st >> 1) & 0x1F, st & 1

    async def push(self, data, limit=FIFO_DEPTH):
        """Push up to `limit` bytes from `data`, never past the FIFO depth.
        The count is read first: it can only FALL while the bytes go out (the
        engine pops), so `room` from that read is a safe upper bound and
        nothing is dropped silently."""
        count, full = await self.tx_status()
        n = min(FIFO_DEPTH - count, len(data), limit)
        for _ in range(n):
            await spi_xfer(self.sim, ENG0_BASE + 0x9, data.pop(0))
        return count, full, n

    async def write(self, data):
        """Push every byte of `data` with no room check: the caller has just
        read the count and knows they fit (and timing-critical refills must
        not spend 332 cycles on a status read first)."""
        for _ in range(len(data)):
            await spi_xfer(self.sim, ENG0_BASE + 0x9, data.pop(0))


async def stream(rig, pending, want_starts, limit=2):
    """Run the transmitter, topping the FIFO up as channels go by.

    `limit` bytes are pushed at the start of every channel, which is exactly
    the program's drain rate (2 bytes per 1065-cycle channel). Returns the
    (count before the read, full) pairs, which the caller logs as the evidence
    that the feed kept up and that nothing was written while full."""
    fed_at = 0
    fed = []
    while rig.n_starts < want_starts:
        starts = rig.n_starts
        if starts > fed_at and pending:
            fed_at = starts
            fed.append(await rig.push(pending, limit))
            continue
        await rig.step()
    return fed


async def bring_up_frames(dut, frames, cap_cycles):
    """Load i2s_tx, queue the first frame or two (the FIFO is 8 deep, so two
    stereo frames at most), start the engine and hand back a rig that is
    recording every cycle."""
    sim = await bring_up(dut)
    _, cfg = await load_engine(sim, 0, "i2s_tx", bp=BP)
    pre = bytes_of(frames[:2])
    want = len(pre)
    rig = Rig(sim, cfg, cap_cycles, dut)
    count, full, n = await rig.push(pre, limit=FIFO_DEPTH)
    assert n == want and count == 0 and not full, (
        f"queued {n} of {want} bytes (read back count={count} full={full})"
        f"; src/pe_top.v FIFO_DEPTH is {FIFO_DEPTH} and a further push is "
        f"DROPPED SILENTLY (docs/ISA.md hazard)")
    await start_engine(sim, 0)
    rig.start_clock()
    return sim, cfg, rig, bytes_of(frames)[want:]


def report(dut, rig, wins, tag):
    """Log the measurements once, in the shape docs/I2S.md quotes."""
    bp, gaps = rig.cap.measure_bclk_period()
    dut._log.info(f"[{tag}] {len(wins)} channel windows, BCLK most common "
                  f"rising gap {bp} cycles, distinct gap set {gaps}")
    for w in wins:
        dut._log.info(
            f"[{tag}]   ws={w['level']} [{w['kind']}] start={w['start']} "
            f"len={w['length']} rises={w['rises']} gaps={w['gaps']} "
            f"word={w['word']:#06x} ws->msb={w['ws_to_msb']} "
            f"first_move={w['first_move']} held={w['held']} "
            f"pad={[int(b) if b is not None else -1 for b in w['pad_bits'][:4]]}")


def check_windows(wins, tag):
    """The format checks that hold for every window, data or silence."""
    assert wins, f"[{tag}] no complete channel window decoded"
    for w in wins:
        assert w["rises"] == SLOTS, (
            f"[{tag}] a channel window carries {w['rises']} BCLK rising "
            f"edges, not {SLOTS}")
        assert w["gaps"] == [BP], (
            f"[{tag}] BCLK is not uniform inside a window: rising-edge gaps "
            f"{w['gaps']} (expected [{BP}])")
        assert w["ws_to_msb"] == WS_TO_MSB, (
            f"[{tag}] the MSB is sampled {w['ws_to_msb']} cycles after the WS "
            f"transition, not {WS_TO_MSB} (1.5 x BIT_PERIOD)")
        assert w["length"] == CHANNEL, (
            f"[{tag}] a channel window is {w['length']} cycles, not {CHANNEL}: "
            f"LRCLK is not a 50 % square wave")
        assert w["bits_known"], (
            f"[{tag}] SD was not driven at every sampling instant inside the "
            f"window: {w['bits']}")


@cocotb.test()
async def test_i2s_stereo_stream(dut):
    """Three continuous frames decode to the samples the host queued, MSB
    first, on the right channels, with the standard's one-bit delay."""
    want_starts = 7                    # 6 complete windows = 3 stereo frames
    sim, cfg, rig, pending = await bring_up_frames(
        dut, SAMPLES, cap_cycles=want_starts * CHANNEL + FRAME)
    fed = await stream(rig, pending, want_starts)
    dut._log.info(f"[stream] feed: (TX count at read, full) per channel "
                  f"start = {[(c, int(f)) for c, f, _n in fed]}")
    assert all(not f for _c, f, _n in fed), (
        f"a top-up was issued while the FIFO reported full: {fed}")

    wins = rig.cap.windows()
    report(dut, rig, wins, "stream")
    check_windows(wins, "stream")
    assert len(wins) == 6, (
        f"decoded {len(wins)} complete channel windows, expected 6 for three "
        f"stereo frames; the trace has {rig.cap.n_ws_edges} WS transitions")

    expected = [v for pair in SAMPLES for v in pair]
    for k, want in enumerate(expected):
        want_level = k % 2                      # 0 = left = WS low
        assert wins[k]["level"] == want_level, (
            f"window {k} is WS {'high' if wins[k]['level'] else 'low'}: left "
            f"must be WS low, right WS high")
        assert wins[k]["word"] == want, (
            f"window {k} (WS {'high' if want_level else 'low'}) decoded "
            f"{wins[k]['word']:#06x}, expected {want:#06x}: bit order, "
            f"channel order or frame order is wrong")

    # ---- the one-bit delay, measured on the data line itself
    biters = 0
    for k in range(1, len(wins)):
        prev_lsb = wins[k - 1]["bits"][-1]
        msb = wins[k]["bits"][0]
        assert wins[k]["held"] == prev_lsb, (
            f"one cycle before the launch tick (window {k}) SD is "
            f"{wins[k]['held']}, not the previous word's last bit "
            f"{prev_lsb}: SD moved inside the delay cell, so there is no "
            f"one-bit delay")
        assert wins[k]["sd_at_launch"] == msb, (
            f"at WS+{BP} (window {k}) SD is {wins[k]['sd_at_launch']}, not the "
            f"MSB {msb}: the word is not launched one BIT_PERIOD after the "
            f"WS transition")
        if wins[k]["held"] != msb:
            # only these windows can *show* the launch as a level change; the
            # others launch a bit equal to the level already on the wire
            biters += 1
            assert wins[k]["first_change"] - wins[k]["start"] == BP, (
                f"SD changed {wins[k]['first_change'] - wins[k]['start']} "
                f"cycles after the WS edge in window {k}, expected {BP}")
    assert biters >= 2, (
        "the one-bit-delay launch was never observable as a level change: "
        f"every window happens to have MSB == the previous word's LSB, so a "
        f"transmitter with no delay would pass too ({biters} windows "
        f"discriminate)")

    # ---- the hole a continuous BCLK cannot have.
    # The line that used to stand here was `assert rig.cap.windows(
    # delay_cells=1) == []`. It was vacuous, and deliberately deleted: a
    # receiver with delay_cells=1 skips every window with fewer than
    # WINDOW + 1 = 33 rising edges, check_windows() above already pins each
    # window at 32, so the empty list was a restatement of the rise count and
    # could not see the 73-cycle hole it was quoted for. The hole is a
    # property of the *gap set*, so that is where it is asserted.
    #
    # BCLK pauses at every WS edge: uniform BP inside a window, and BP +
    # DELAY_CELL + PIPELINE = 32 + 41 = 73 from the last rising edge of one
    # channel to the first of the next. A continuous BCLK — the standard's
    # assumption — presents BP at *every* rising edge including the one inside
    # the delay cell; a gap of BP + 41 can only exist if the delay cell carries
    # a pause instead of a clock edge. This is the measured cost, not a
    # tolerance: `NOP_DLY IMM=31` waits IMM+1 *cycles*, it does not request a
    # bit period of clocking.
    bclk_period, gaps = rig.cap.measure_bclk_period()
    assert bclk_period == BP, (
        f"measured BCLK period {bclk_period}, expected {BP} cycles")
    assert BOUNDARY in gaps, (
        f"BCLK rising-edge gaps {gaps} do not contain {BOUNDARY} = BP + "
        f"{DELAY_CELL + PIPELINE}: no rising edge is missing at a WS edge, "
        f"so the delay cell is a clocked cell and BCLK is continuous — the "
        f"transmitter would then be indistinguishable from the standard's "
        f"continuous-clock format on this wire")
    assert gaps == [BP, BOUNDARY], (
        f"BCLK rising-edge gaps {gaps}, expected [{BP}, {BOUNDARY}]: uniform "
        f"inside a window and BP + {DELAY_CELL + PIPELINE} across it, where "
        f"BP + {DELAY_CELL + PIPELINE} is the one-bit-delay cell as a PAUSE "
        f"(no BCLK edge) plus {PIPELINE} issue/fetch cycles, not a clock edge")
    boundary = [wins[k + 1]["msb_rise"]
                - (wins[k]["msb_rise"] + (SLOTS - 1) * BP)
                for k in range(len(wins) - 1)]
    dut._log.info(f"[stream] measured: ws->msb {WS_TO_MSB}, channel "
                  f"{wins[0]['length']}, frame {FRAME}, boundary extras "
                  f"{boundary}")
    assert set(boundary) == {BOUNDARY}, (
        f"WS-to-WS clock gaps vary: {boundary} (expected {BOUNDARY})")
    count, full = await rig.tx_status()
    dut._log.info(f"[stream] {rig.cap.n_ws_edges} WS transitions, TX count "
                  f"{count} full {int(full)}, {rig.spent} cycles elapsed")
    assert count == 0, (
        f"the host queued 3 frames (12 bytes) and the FIFO ends with {count} "
        f"bytes: the feed and the drain did not match")
    assert int(dut.dut.u_top.st_cf0.value) == 0
    assert int(dut.dut.u_top.st_ro0.value) == 0


@cocotb.test()
async def test_starved_transmitter_keeps_clocking(dut):
    """With the FIFO dry the transmitter does not park: WS keeps toggling,
    BCLK keeps running, the 16 data bits are zero, and every window stays
    1065 cycles. Resuming the feed lands the samples on the right channels."""
    sim, cfg, rig, pending = await bring_up_frames(
        dut, SAMPLES[:1], cap_cycles=13 * CHANNEL)
    assert not pending, (
        "this case queues exactly one frame: after it is sent the FIFO is "
        f"empty for good ({len(pending)} bytes left over)")
    resume = bytes_of(SAMPLES[1:2])

    await rig.wait_ws_edges(4, label="starved: ")
    count, full = await rig.tx_status()
    assert count == 0 and not full, (
        f"the FIFO must be dry for this case (count={count} full={full})")
    await rig.wait_ws_edges(5, label="starved: ")
    wins = rig.cap.windows()
    report(dut, rig, wins, "starved")
    check_windows(wins, "starved")
    # ---- the starved loop's address set, exactly.
    # The window used is "frame two onward, up to the resume write": frame one
    # (the one queued sample) has all four of its bytes popped inside it —
    # PC 0 / 3 for the left high and low, PC 6 / 9 for the right — so frame
    # one's right window closing at the second WS edge is the last cycle the
    # engine can still have been on the data path. The status read above
    # confirms the dry FIFO at the fourth edge; the trace after that is the
    # same loop.
    #
    # The reachable set is enumerated from the assembled image itself
    # (build/i2s_tx.lst, 22 words, programs/i2s_tx.asm):
    #   word  0: POP_TX  SIL_L, 1, NEVER   -> FIFO empty: jump to 12 (SIL_L)
    #   word  6: POP_TX  SIL_R, 1, NEVER   -> FIFO empty: jump to 17 (SIL_R)
    #   word 12: NOP_DLY ., 31, [AUX=LOW]    13: SHIFT_IMM 0x00
    #   word 14: SHIFT_IMM 0x00             15: SHIFT_IN ., 16
    #   word 16: NOP_DLY R_POP, 0            (-> 6, re-checks the FIFO)
    #   word 17: NOP_DLY ., 31, [AUX=HIGH]  18: SHIFT_IMM 0x00
    #   word 19: SHIFT_IMM 0x00             20: SHIFT_IN ., 16
    #   word 21: NOP_DLY FRAME, 0            (-> 0)
    # so the starved loop is {0, 6, 12, 13, ..., 21} — 12 of the 22 addresses.
    # The other ten are the data path (1..5 and 7..11: NOP_DLY 31, SHIFT_OUT,
    # SHIFT_OUT, SHIFT_IN, NOP_DLY) and are *unreachable* with an empty FIFO:
    # that is the claim, and "len(pcs) >= 4" could not stand for it, because a
    # single queued frame visits the data path and satisfies it on its own.
    starved_pcs = {0, 6} | set(range(12, 22))
    starts = rig.cap.channel_starts()
    assert len(starts) >= 3, (
        f"only {len(starts)} channel starts recorded: the starved window "
        f"starts at the second WS edge, which was never reached")
    t_starved = rig.cycle_of(starts[2][0])
    pcs, states = rig.pcs_between(t_starved, rig.sim.cycle)
    assert pcs == sorted(starved_pcs), (
        f"the starved loop visited PCs {pcs}, expected exactly "
        f"{sorted(starved_pcs)} (0, 6 and the silence block 12..21): a "
        f"missing address means a different branch was taken, an extra one "
        f"(1..5 or 7..11) means the engine went through the data path — a "
        f"FIFO byte was there after all — instead of the silence block")
    assert STATE_POP_WAIT not in states and STATE_HALTED not in states, (
        f"the transmitter parked: engine states sampled while starved "
        f"{sorted(states)} include POP_WAIT({STATE_POP_WAIT})/"
        f"HALTED({STATE_HALTED})")
    dut._log.info(f"[starved] engine visited PCs {pcs}, states "
                  f"{sorted(states)} with the FIFO empty")
    assert len(wins) >= 5, f"only {len(wins)} windows decoded while starved"
    assert (wins[0]["word"], wins[1]["word"]) == SAMPLES[0], (
        f"the one queued frame did not decode: "
        f"{wins[0]['word']:#06x} / {wins[1]['word']:#06x}")
    for w in wins[2:]:
        assert w["word"] == 0 and not any(w["bits"]), (
            f"a starved window decoded {w['word']:#06x}: silence must be 16 "
            f"zero data bits")

    # ---- resume. The refill must start just after a RISING WS edge (the
    # right channel's start), so the next primary pop is the left channel's:
    # the ISA can only test the FIFO for EMPTY, so phase is what keeps the
    # two bytes of a sample together. The write below spends no status read,
    # so all four bytes are queued 1336 cycles after the edge — before the
    # pops at +1061 (left high) and +1348 (left low).
    await rig.write(resume)
    assert not resume, "the resume frame was not fully queued"
    await rig.wait_ws_edges(9, label="resume: ")

    wins = rig.cap.windows()
    report(dut, rig, wins, "resume")
    check_windows(wins, "resume")
    assert len(wins) >= 9, f"only {len(wins)} windows decoded after the resume"
    assert wins[5]["word"] == 0, (
        f"the right channel the refill started in decoded "
        f"{wins[5]['word']:#06x}; its pop happened before the bytes arrived, "
        f"so it must stay silent")
    assert (wins[6]["level"], wins[6]["word"]) == (0, SAMPLES[1][0]), (
        f"after silence the left sample decoded as {wins[6]['word']:#06x} on "
        f"WS {'high' if wins[6]['level'] else 'low'}, expected "
        f"{SAMPLES[1][0]:#06x} on WS low (a refill timed inside a channel "
        f"would leave the channels swapped for ever)")
    assert (wins[7]["level"], wins[7]["word"]) == (1, SAMPLES[1][1]), (
        f"after silence the right sample decoded as {wins[7]['word']:#06x} on "
        f"WS {'high' if wins[7]['level'] else 'low'}, expected "
        f"{SAMPLES[1][1]:#06x} on WS high")
    assert wins[8]["word"] == 0, (
        f"the FIFO is dry again after one frame, so the next window must be "
        f"silent, not {wins[8]['word']:#06x}")
    silent = [w for w in wins[2:6] if w["word"] == 0]
    dut._log.info(f"[resume] recovered {wins[6]['word']:#06x} / "
                  f"{wins[7]['word']:#06x} after {len(silent)} silent windows")


@cocotb.test()
async def test_channels_do_not_swap(dut):
    """A frame whose two samples cannot be confused: the WS-low window must
    carry the left sample. A transmitter that swapped channels, or that sent
    the right sample first, decodes the reverse."""
    sim, cfg, rig, pending = await bring_up_frames(
        dut, [(SWAP_LEFT, SWAP_RIGHT)], cap_cycles=3 * CHANNEL + FRAME)
    await rig.wait_ws_edges(2, label="swap: ")
    wins = rig.cap.windows()
    report(dut, rig, wins, "swap")
    check_windows(wins, "swap")
    assert len(wins) >= 2, f"only {len(wins)} windows decoded"
    assert (wins[0]["level"], wins[0]["word"]) == (0, SWAP_LEFT), (
        f"WS low carried {wins[0]['word']:#06x}, expected the left sample "
        f"{SWAP_LEFT:#06x}")
    assert (wins[1]["level"], wins[1]["word"]) == (1, SWAP_RIGHT), (
        f"WS high carried {wins[1]['word']:#06x}, expected the right sample "
        f"{SWAP_RIGHT:#06x}")
    assert not pending


@cocotb.test()
async def test_delay_cell_is_one_bit_period(dut):
    """The one-bit delay is a *timed* NOP_DLY: `NOP_DLY IMM, ...` waits IMM+1
    cycles, not bit periods, so the program must carry IMM = BIT_PERIOD-1 for
    the delay cell to be exactly one BCLK period. Checked against the
    assembled image, because the wire only shows the result: load the same
    program with BIT_PERIOD=16 and the unchanged IMM=31 and the delay is two
    bit periods (measured ws->msb = 40 = 2.5*16 instead of 1.5*16)."""
    words, cfg = load_program("i2s_tx")
    assert cfg["bit_period"] == BP, (
        f"the program assembles with BIT_PERIOD {cfg['bit_period']}, the "
        f"receiver is written for {BP}")
    delays = [(i, w) for i, w in enumerate(words)
              if (w >> 28) & 0xF == 0x0 and (w & 0x7F) != 0]   # NOP_DLY + side-set
    assert len(delays) == 4, (
        f"found {len(delays)} delay cells in the image, expected 4 (left and "
        f"right, data path and silence path)")
    for i, w in delays:
        imm = (w >> 7) & 0xFF
        assert imm == BP - 1, (
            f"word {i} is a delay cell with IMM={imm}; it waits IMM+1 cycles "
            f"while one BCLK period is {BP}, so the one-bit delay would be "
            f"{imm + 1} cycles = {(imm + 1) / BP:.2f} bit periods, not 1")


@cocotb.test()
async def test_bit_order_would_be_caught(dut):
    """The stimulus is chosen so the decode is not self-fulfilling: no sample
    equals its own bit reversal or its partner's, so an LSB-first shift, a
    half-word swap or a channel swap decodes a different value. 0x8001 is
    asserted to be its own reversal — it would prove nothing about bit order."""
    values = [v for pair in SAMPLES for v in pair] + [SWAP_LEFT, SWAP_RIGHT]
    for v in values:
        assert rev16(v) != v, (
            f"{v:#06x} is its own bit reversal: it cannot tell MSB-first from "
            f"LSB-first")
        for w in values:
            assert rev16(v) != w, (
                f"{v:#06x} reversed equals {w:#06x}: bit order and channel "
                f"order would be indistinguishable")
    assert rev16(PALINDROME) == PALINDROME, (
        "0x8001 must be its own reversal, which is why it is not used")
    straight = [v for pair in SAMPLES for v in pair]
    swapped = [S[1] for S in SAMPLES] + [S[0] for S in SAMPLES]
    assert straight[0::2] != swapped[0::2], (
        "a channel swap would decode the same left-channel values")
