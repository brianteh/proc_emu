# SPDX-License-Identifier: Apache-2.0
"""
test_spi_modes.py — SPI modes 0..3 on the engine, master and slave programs.

Master programs (`spi_master_mode0..3.asm`) are exercised against a
CPOL/CPHA-parameterised behavioural peer written from the SPI bus spec.
Slave programs (`spi_slave_mode0..3.asm`) are driven by a matching external
master waveform.  Every test also runs the cycle-exact RTL/golden co-sim
(`harness.CoSim`), so a timing regression in the side-set or WAIT_COND
edge schedule is caught even if the byte values happen to match.
"""

import cocotb

from harness import (CoSim, WireWorld, engine_start, host_tx_push,
                     load_and_start)


class SpiModePeer:
    """Full-duplex SPI peer for any CPOL/CPHA mode.

    Written from the bus specification: CPOL selects the idle clock level,
    CPHA selects whether data is captured on the leading (0) or trailing
    (1) edge.  The peer clocks data on the opposite edge, so MISO is stable
    at the capture edge of a conforming master.
    """

    def __init__(self, cpol, cpha, tx_bytes):
        self.cpol = cpol
        self.cpha = cpha
        self.tx = list(tx_bytes)
        self.rx = []
        self.mosi_sh = 0
        self.miso_bit = 1
        self.prev_clk = cpol
        self.prev_cs = 1
        self.bit_i = 0
        self.cur_tx = None
        self.frames = 0

    def _present(self, idx):
        if self.cur_tx is not None and idx < 8:
            self.miso_bit = (self.cur_tx >> (7 - idx)) & 1
        else:
            self.miso_bit = 1

    def tick(self, wire):
        mosi, clk, cs = wire
        if self.prev_cs == 1 and cs == 0:
            self.cur_tx = self.tx.pop(0) if self.tx else None
            self.mosi_sh = 0
            self.bit_i = 0
            self._present(0)
            self.frames += 1
        if cs == 0:
            leading = (self.prev_clk == self.cpol and clk != self.cpol)
            trailing = (self.prev_clk != self.cpol and clk == self.cpol)
            sample_edge = leading if self.cpha == 0 else trailing
            shift_edge = trailing if self.cpha == 0 else leading
            if sample_edge:
                self.mosi_sh = (self.mosi_sh << 1) | mosi
                self.bit_i += 1
                if self.bit_i == 8:
                    self.rx.append(self.mosi_sh & 0xFF)
            if shift_edge:
                self._present(self.bit_i)
        self.prev_clk = clk
        self.prev_cs = cs


async def _run_master(dut, cpol, cpha):
    mode = (cpol << 1) | cpha
    dut._log.info("spi_master_mode%d co-sim start", mode)
    stem = f"spi_master_mode{mode}"
    BP = 16
    words, cfg, model = await load_and_start(dut, stem, BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din_vp = cfg["map"]["DIN"]
    sent = [0xA5, 0x5A]
    got = [0xC3, 0x3C]
    peer = SpiModePeer(cpol, cpha, got)

    for b in sent:
        await host_tx_push(dut, model, b)
    await engine_start(dut, model)

    # Initial wire state: idle clock = CPOL, CS released high.
    world.pull_ups |= 1 << cfg["map"]["AUX"]
    sim = CoSim(dut, world, model)
    guard = 80 * 8 * BP + 1200
    while sim.cycle < guard:
        wire_raw = world.compute_raw()
        wire = (
            (wire_raw >> cfg["map"]["DATA"]) & 1,
            (wire_raw >> cfg["map"]["CLK"]) & 1,
            (wire_raw >> cfg["map"]["AUX"]) & 1,
        )
        peer.tick(wire)
        ext = (peer.miso_bit << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)
        if len(peer.rx) == len(sent) and len(model.rx_log) == len(got):
            break

    assert peer.frames == len(sent), (
        f"mode {mode}: saw {peer.frames} CS frames, expected {len(sent)}")
    assert peer.rx == sent, (
        f"mode {mode}: peer captured {[hex(b) for b in peer.rx]}, "
        f"expected {[hex(b) for b in sent]}")
    assert model.rx_log == got, (
        f"mode {mode}: engine received {[hex(b) for b in model.rx_log]}, "
        f"expected {[hex(b) for b in got]}")
    assert int(dut.sticky_config.value) == 0


@cocotb.test()
async def test_spi_master_mode0(dut):
    await _run_master(dut, 0, 0)


@cocotb.test()
async def test_spi_master_mode1(dut):
    await _run_master(dut, 0, 1)


@cocotb.test()
async def test_spi_master_mode2(dut):
    await _run_master(dut, 1, 0)


@cocotb.test()
async def test_spi_master_mode3(dut):
    await _run_master(dut, 1, 1)


async def _run_slave(dut, cpol, cpha):
    mode = (cpol << 1) | cpha
    dut._log.info("spi_slave_mode%d external-master test", mode)
    stem = f"spi_slave_mode{mode}"
    BP = 16
    words, cfg, model = await load_and_start(dut, stem, BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    cs_vp = cfg["map"]["AIN"]
    mosi_vp = cfg["map"]["DIN"]
    sclk_vp = cfg["map"]["CIN"]
    idle = (1 << cs_vp) | (cpol << sclk_vp)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    sent = [0xA5, 0x3C, 0x81]
    HALF = 48

    # Build the waveform explicitly; each step drives the same external bus.
    stim = []

    def add(cycles, mosi=0, clk=None, cs=1):
        c = cpol if clk is None else clk
        ext = ((cs & 1) << cs_vp) | ((c & 1) << sclk_vp) | \
              ((mosi & 1) << mosi_vp)
        stim.extend([ext] * cycles)

    add(4 * HALF)                         # idle, CS high, clock at CPOL
    for b in sent:
        add(3 * HALF, mosi=0, clk=cpol, cs=0)   # CS setup
        for k in range(7, -1, -1):
            bit = (b >> k) & 1
            # Four half-period phases per bit: MOSI is held from the idle
            # (CPOL) phase through the active phase and back to CPOL at the
            # trailing edge, so it is stable at both possible capture edges:
            # leading for CPHA=0, trailing for CPHA=1.
            add(HALF, mosi=bit, clk=cpol, cs=0)
            add(HALF, mosi=bit, clk=1 - cpol, cs=0)   # leading edge
            add(HALF, mosi=bit, clk=1 - cpol, cs=0)
            add(HALF, mosi=bit, clk=cpol, cs=0)       # trailing edge
        add(2 * HALF, mosi=0, clk=cpol, cs=0)   # hold CS low, clock idle
        add(4 * HALF, mosi=0, clk=cpol, cs=1)   # CS high, inter-frame idle

    for ext in stim:
        await sim.step(ext=ext)

    # Drain the RX FIFO through the real RTL port and compare with golden.
    received = []
    while int(dut.rx_count.value) > 0:
        received.append(int(dut.rx_head.value))
        await sim.step(ext=idle, rx_pop=True)
    assert received == sent, (
        f"mode {mode}: RTL received {[hex(b) for b in received]}, "
        f"expected {[hex(b) for b in sent]}")
    assert model.rx_log == sent, (
        f"mode {mode}: golden received {[hex(b) for b in model.rx_log]}")
    assert int(dut.sticky_timeout.value) == 0
    assert int(dut.sticky_config.value) == 0


@cocotb.test()
async def test_spi_slave_mode0(dut):
    await _run_slave(dut, 0, 0)


@cocotb.test()
async def test_spi_slave_mode1(dut):
    await _run_slave(dut, 0, 1)


@cocotb.test()
async def test_spi_slave_mode2(dut):
    await _run_slave(dut, 1, 0)


@cocotb.test()
async def test_spi_slave_mode3(dut):
    await _run_slave(dut, 1, 1)
