# SPDX-License-Identifier: Apache-2.0
"""
test_codec_cpol.py — CODEC_CFG[10] CPOL / [11] CPHA on the engine bench.

Four checks per mode, as everywhere else in this suite:

  (a) cycle-exact co-simulation: the RTL and tools/golden.py must agree on
      every drive bit, PC, state, ISR/OSR and sticky flag for the whole
      transaction, so the model is a mirror of the clock phasing and not a
      second opinion about it;
  (b) the RTL's own half-bit timer, cross-checked against the wire it
      produced: at the shift's issue tick bit_cnt == 8, bit_dly == HALF and
      second_half == 1; the tick cycles are one HALF apart, the first is
      HALF-1 after the issue tick, and there are exactly 16 of them per byte.
      `harness.py` reads bit_dly/bit_cnt/second_half but its `compare()`
      ignores them, and the harness is shared with the rest of the suite, so
      they are asserted here rather than by editing the harness;
  (c) a wire-level peer, written from the SPI mode table alone, that says
      where the bit cell's sample edge and data-change edge are. It is given
      no bit period, no shift count and no knowledge of the engine, so it can
      only pass if the pins really carry the mode. It must also see SCLK at
      CPOL on the cycle CS asserts and exactly 16 edges per CS window;
  (d) the golden model's own receive log matches the bytes sent back.

All three SPI wires are pulled up (RELEASED = 1): this project's convention
is released = HIGH, so an undriven SCLK is a level the peer can see and not a
bench gap. Without that, a program that forgets to park the clock before CS
would look correct here.

Mode 0 (the shipped programs/spi_master.asm, CODEC_CFG[10:11] = 00) is the
frozen reference: with both phasing bits clear it must behave exactly as it
did before this work, and the four modes are otherwise held to one rule -
the clock is parked at CPOL before CS falls. That rule is what makes the
per-window edge count meaningful: 16 edges per byte, and no issue-tick edge
in the first window.
"""

import cocotb

from harness import (CoSim, WireWorld, engine_start, host_tx_push,
                     load_and_start)

MODES = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1)}
BP = 16

# One pull-up policy for the three SPI wires, in one place: verif/top/
# test_spi_modes.py carries the same values. This project's convention is
# released = HIGH (EMU_EXT_IN defaults to 0x1f in verif/top/test_emu.py,
# "released-high" in docs/EXTERNAL_CROSSCHECK.md), so an undriven SCLK reads
# 1 here. Without it an undriven CLK would read 0 and a program that forgets
# to park the clock before CS would look correct.
RELEASED = 1
PULL_UP = ("DATA", "CLK", "AUX")

# pe_engine.v, localparam S_SHIFT: the auto-clock shift state
S_SHIFT = 4


def edge_classes(mode):
    """(post-level of the sampling edge, post-level of the data-change
    edge): SCLK rests at CPOL, the leading edge takes it to 1-CPOL, and
    CPHA=0 samples on the leading edge with data changing on the trailing
    one (CPHA=1 swaps the two)."""
    cpol, cpha = MODES[mode]
    return (1 - cpol, cpol) if cpha == 0 else (cpol, 1 - cpol)


class ModePeer:
    """A bit-level SPI slave: samples MOSI on the mode's sample edge and
    presents MISO one edge class earlier. Records what the wire did so the
    test can check the edge assignment afterwards."""

    def __init__(self, mode, tx_bytes):
        self.mode = mode
        self.cpol, self.cpha = MODES[mode]
        self.sample_post, self.change_post = edge_classes(mode)
        self.stream = [(b >> i) & 1 for b in tx_bytes for i in range(7, -1, -1)]
        self.pos = 0
        self.miso = 1
        self.rx = []
        self.sh = 0
        self.nbits = 0
        self.prev_sck = 0
        self.prev_cs = 1
        self.edges = []          # (cycle, post) inside the last CS window
        self.sck_at_assert = None  # SCLK on the cycle CS first read low
        self.window_edges = []   # edge count of every closed CS window
        self.window_assert = []  # SCLK level at each window's CS assert
        self.mosi_change = 0
        self.prev_mosi = None
        self.stable = []         # (edge post, cycles since the last change)
        self.idle_sck = []
        self.pending = False     # a sample still owes its successor a bit

    def _next_miso(self):
        if self.pos < len(self.stream):
            self.miso = self.stream[self.pos]
            self.pos += 1

    def tick(self, cycle, mosi, sck, cs):
        if cs == 1:
            if self.prev_cs == 0:
                self.idle_sck.append(sck)
                self.window_edges.append(len(self.edges))
            self.prev_cs = 1
            self.prev_sck = sck
            return self.miso
        if self.prev_cs == 1:
            self.prev_cs = 0
            self.sck_at_assert = sck
            self.window_assert.append(sck)
            self.edges = []
            self.prev_mosi = None
            # CPHA=0 presents the first bit of the frame when CS falls; a
            # later frame already carries it from the previous frame's last
            # change edge (the level holds through the CS-high gap)
            self.pending = False
            if self.cpha == 0 and self.pos == 0:
                self._next_miso()
        if self.prev_mosi is not None and mosi != self.prev_mosi:
            self.mosi_change = cycle
        self.prev_mosi = mosi
        if sck != self.prev_sck:
            self.edges.append((cycle, sck))
            if sck == self.sample_post:
                self.sh = ((self.sh << 1) | mosi) & 0xFF
                self.stable.append((sck, cycle - self.mosi_change))
                self.pending = True
                self.nbits += 1
                if self.nbits % 8 == 0:
                    self.rx.append(self.sh)
                    self.sh = 0
            elif self.cpha == 1 or self.pending:
                self.pending = False
                self._next_miso()
        self.prev_sck = sck
        return self.miso


async def engine_duplex(dut, mode, program, sent, received, parked=True):
    """Engine as SPI master in `mode`: two bytes, full duplex, both the
    cycle-exact co-sim and the peer's view of the wire checked, plus the RTL's
    own half-bit timer against the wire it produced.

    `parked` = the program drives SCLK to CPOL before CS falls. Modes 1..3
    do; programs/spi_master.asm (mode 0, the frozen reference) predates that
    rule and is not edited here, so its window is asserted against the exact
    bad signature (released HIGH at CS assert, +1 issue-tick edge) instead of
    being skipped.
    """
    words, cfg, model = await load_and_start(dut, program, BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    # one pull-up policy for the three SPI wires: this bus releases HIGH (see
    # RELEASED above), so CS idles high, an undriven MOSI/MISO line reads 1
    # and - the point of the change - an undriven SCLK is 1 until the program
    # drives it. CS alone would not be enough: a clock park could then still
    # hide behind "undriven".
    for key in PULL_UP:
        vp = cfg["map"][key]
        if vp < 19:
            world.pull_ups |= 1 << vp
    din = cfg["map"]["DIN"]
    clk_vp = cfg["map"]["CLK"]
    peer = ModePeer(mode, received)

    for b in sent:
        await host_tx_push(dut, model, b)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    issues = []          # one dict per auto-clock shift, in order
    prev_state = None
    while sim.cycle < 2 * 13 * BP + 6 * BP:
        raw = world.compute_raw()
        wire = ((raw >> cfg["map"]["DATA"]) & 1,
                (raw >> cfg["map"]["CLK"]) & 1,
                (raw >> cfg["map"]["AUX"]) & 1)
        # the RTL's own view of this cycle: the harness reads these signals
        # but its shared compare() ignores them
        state = int(dut.dut.state.value)
        bit_dly = int(dut.dut.bit_dly.value)
        if state == S_SHIFT:
            if prev_state != S_SHIFT:
                # entering S_SHIFT is the issue tick of an auto-clock shift
                issues.append({"cycle": sim.cycle,
                               "cnt": int(dut.dut.bit_cnt.value),
                               "dly": bit_dly,
                               "half": int(dut.dut.second_half.value),
                               "sck": (raw >> clk_vp) & 1,
                               "ticks": []})
            if bit_dly == 1:            # the half-bit tick the RTL acts on
                issues[-1]["ticks"].append(sim.cycle)
        prev_state = state
        miso = peer.tick(sim.cycle, *wire)
        await sim.step(ext=(miso << din) if din < 19 else 0)

    nbytes = len(sent)
    cpol = MODES[mode][0]

    # ---- (a) the shift's issue tick, straight from the RTL
    assert len(issues) == nbytes, (
        f"mode {mode}: {len(issues)} auto-clock shifts for {nbytes} bytes")
    for k, is_ in enumerate(issues):
        assert (is_["cnt"], is_["dly"], is_["half"]) == (8, BP // 2, 1), (
            f"mode {mode}: shift {k} issued with bit_cnt={is_['cnt']} "
            f"bit_dly={is_['dly']} second_half={is_['half']}, expected "
            f"8/{BP // 2}/1 (8 bits, a half bit to the first edge, leading "
            f"half first)")
        assert is_["sck"] == cpol, (
            f"mode {mode}: shift {k} issued at cycle {is_['cycle']} with SCLK "
            f"at {is_['sck']}; the issue tick drives SCLK to CPOL={cpol}")
        ticks = is_["ticks"]
        assert len(ticks) == 16, (
            f"mode {mode}: shift {k} produced {len(ticks)} half-bit ticks, "
            f"expected 16 (8 bits x 2 edge classes)")
        assert ticks[0] - is_["cycle"] == BP // 2 - 1, (
            f"mode {mode}: shift {k} first tick {ticks[0] - is_['cycle']} "
            f"cycles after the issue tick, expected {BP // 2 - 1} (the tick "
            f"registers the drive, so the first wire edge is at issue+HALF)")
        assert {b - a for a, b in zip(ticks, ticks[1:])} == {BP // 2}, (
            f"mode {mode}: shift {k} tick gaps "
            f"{sorted({b - a for a, b in zip(ticks, ticks[1:])})}, expected "
            f"{BP // 2}")

    # ---- (b) the wire, per CS window: no hidden issue-tick edge
    # An unparked program exposes its behaviour in the FIRST window only: once
    # a shift has driven SCLK it leaves the drive enabled at CPOL, so every
    # later window opens already parked (through the CS-high gap). That is
    # exactly why the flaw is worth pinning - a cold start is the case a peer
    # sees, and it is the case a single-byte transfer cannot average away.
    off = 0 if parked else 1
    want_edges = [16 + off] + [16] * (nbytes - 1)
    want_assert = ([cpol] if parked else [RELEASED]) + [cpol] * (nbytes - 1)
    assert len(peer.window_edges) == nbytes, (
        f"mode {mode}: {len(peer.window_edges)} CS windows, expected {nbytes}")
    assert peer.window_edges == want_edges, (
        f"mode {mode}: SCLK edges per CS window {peer.window_edges}, "
        f"expected {want_edges} (8 bits x 2 edge classes per window"
        f"{'' if parked else ', +1 issue-tick edge in the first window'})")
    assert peer.window_assert == want_assert, (
        f"mode {mode}: SCLK read {peer.window_assert} on the CS assert "
        f"cycles, expected {want_assert} "
        f"({'CPOL: the program parks it before CS' if parked else 'released level first: spi_master.asm does not park'})")
    assert sum(peer.window_edges) == len(
        [t for is_ in issues for t in is_["ticks"]]) + off, (
        f"mode {mode}: the wire carried {sum(peer.window_edges)} edges for "
        f"{sum(len(is_['ticks']) for is_ in issues)} timer ticks; anything "
        f"beyond the pinned issue-tick edge is a glitch")

    # ---- (c) the wire, judged by the mode table alone
    assert peer.rx == sent, (
        f"mode {mode}: peer decoded {[hex(b) for b in peer.rx]} on MOSI, "
        f"expected {[hex(b) for b in sent]}")
    gaps = [peer.edges[i + 1][0] - peer.edges[i][0]
            for i in range(len(peer.edges) - 1)]
    assert set(gaps) == {BP // 2}, (
        f"mode {mode}: SCLK edge gaps {sorted(set(gaps))}, expected "
        f"{BP // 2} (a half bit) — one bit period per bit, no start gap")
    assert {p for p, _ in peer.stable} == {peer.sample_post}, (
        f"mode {mode}: bits taken on levels "
        f"{sorted({p for p, _ in peer.stable})}, expected the "
        f"{peer.sample_post}-level edge only")
    assert min(d for _, d in peer.stable) >= BP // 2 - 1, (
        f"mode {mode}: MOSI changed {min(d for _, d in peer.stable)} cycles "
        f"before a sample; the data-valid window is half a bit")
    assert set(peer.idle_sck) == {MODES[mode][0]}, (
        f"mode {mode}: SCLK rests at {sorted(set(peer.idle_sck))} outside a "
        f"frame, expected CPOL={MODES[mode][0]}")

    # ---- (d) the golden model saw the same transaction, bit for bit
    assert model.rx_log == received, (
        f"mode {mode}: the model received {[hex(b) for b in model.rx_log]}, "
        f"expected {[hex(b) for b in received]}")
    assert int(dut.sticky_config.value) == 0


@cocotb.test()
async def test_mode0_cosim(dut):
    """Mode 0 on the shipped spi_master program: the unchanged reference.

    spi_master.asm parks SCLK at CPOL before CS like the other modes, so this
    frame carries exactly 16 edges per byte from the first window on and the
    window opens at the idle level."""
    await engine_duplex(dut, 0, "spi_master", [0x96, 0x1D], [0x2C, 0xD3],
                        parked=True)


@cocotb.test()
async def test_mode1_cosim(dut):
    """Mode 1 (CPOL=0, CPHA=1) against the cycle-exact model."""
    await engine_duplex(dut, 1, "spi_master_mode1", [0x96, 0x1D], [0x2C, 0xD3])


@cocotb.test()
async def test_mode2_cosim(dut):
    """Mode 2 (CPOL=1, CPHA=0) against the cycle-exact model."""
    await engine_duplex(dut, 2, "spi_master_mode2", [0x96, 0x1D], [0x2C, 0xD3])


@cocotb.test()
async def test_mode3_cosim(dut):
    """Mode 3 (CPOL=1, CPHA=1) against the cycle-exact model."""
    await engine_duplex(dut, 3, "spi_master_mode3", [0x96, 0x1D], [0x2C, 0xD3])
