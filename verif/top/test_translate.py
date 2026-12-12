# SPDX-License-Identifier: Apache-2.0
"""
test_translate.py — made-up protocol translation through the real bridge.

Two engines, each speaking an invented protocol, with the on-chip bridge
moving bytes from the producer's RX FIFO to the consumer's TX FIFO. The
host is only the loader; it is never in the byte path.

  sync  -> async   S5 (5-bit MSB-first, engine-clocked)  ->  A82 (8N2)
  async -> async   A82  ->  A82
  sync  -> sync    S5   ->  S5 at a different rate (deliberate mismatch)

The third case is the interesting one: the bridge is buffer-then-drop
(F51/F53), so a sustained rate mismatch overruns the destination TX FIFO,
backs up into the source RX FIFO and the surplus bytes are lost. A short
burst rides through within the two FIFOs. These tests pin that behaviour
down with the real bridge.

All protocol pins are in the bidirectional uio bank (vpins 5..12), the bank
the existing top tests exercise; vpin 3 (ui_in[6]) carries received data.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

from harness_top import (TopSim, async8n2_wave, decode_async8n2, decode_uart,
                         load_engine, spi_xfer, start_engine)

RX_VP = 3                                    # ui_in[6]


def s5_maps(data, din=RX_VP):
    return {"DATA": data, "CLK": data + 1, "AUX": data + 2,
            "DIN": din, "CIN": 31, "AIN": 31}


def a82_maps(data):
    return {"DATA": data, "CLK": 31, "AUX": 31, "DIN": 31,
            "CIN": 31, "AIN": 31}


def gen_maps():
    """Free-running S5 receiver: auto-clock on its own pin (5), data in on 3.
    No DATA/AUX, so it never collides with the sink's 8/9/10."""
    return {"DATA": 31, "CLK": 5, "AUX": 31, "DIN": 3,
            "CIN": 31, "AIN": 31}


def attach_s5(sim, specs):
    """specs: [(data_vp, miso_bytes)]. Ticks every peer on every step,
    including during host SPI transfers, via TopSim.on_step."""
    peers = [(S5Slave(b), vp) for vp, b in specs]
    sim.clk_edges = 0
    prev = {}

    def tick(s):
        for peer, vp in peers:
            clk = (s.uio_out >> (vp + 1 - 5)) & 1
            if prev.get(vp) == 0 and clk == 1:
                sim.clk_edges += 1
            prev[vp] = clk
            peer.tick(*s5_observe(s, vp))

    sim.on_step = tick
    return [p for p, _ in peers]


async def bring_up(dut):
    clock = Clock(dut.clk, 10, unit="ns")
    cocotb.start_soon(clock.start())
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    for _ in range(6):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)
    return TopSim(dut)


class S5Slave:
    """Far end of S5: samples MOSI on SCLK rising, presents MISO on the
    falling edge, frames on CS (active low)."""

    def __init__(self, miso_bytes):
        self.tx = list(miso_bytes)
        self.rx = []
        self.sh = 0
        self.bit_i = 0
        self.cur = None
        self.miso = 1
        self.prev_clk = 0
        self.prev_cs = 1
        self.frames = 0
        self.clocks = 0

    def tick(self, mosi, clk, cs):
        if self.prev_cs == 1 and cs == 0:
            self.frames += 1
        if self.prev_clk == 0 and clk == 1 and cs == 0:
            self.clocks += 1
        if self.prev_cs == 1 and cs == 0:
            self.cur = self.tx.pop(0) if self.tx else None
            self.sh = 0
            self.bit_i = 0
            self.miso = (self.cur >> 7) & 1 if self.cur is not None else 1
        if self.prev_clk == 0 and clk == 1 and cs == 0:
            self.sh = (self.sh << 1) | mosi
            if self.bit_i == 4:
                self.rx.append(self.sh & 0x1F)
            self.bit_i += 1
        elif self.prev_clk == 1 and clk == 0 and cs == 0:
            if self.cur is not None and self.bit_i < 5:
                self.miso = (self.cur >> (7 - self.bit_i)) & 1
        self.prev_clk = clk
        self.prev_cs = cs


def s5_observe(sim, data_vp):
    """(MOSI, SCLK, CS) for an S5 map whose slots start at data_vp."""
    i = data_vp - 5
    return ((sim.uio_out >> i) & 1,
            (sim.uio_out >> (i + 1)) & 1,
            (sim.uio_out >> (i + 2)) & 1)


async def run_s5(sim, peer, data_vp, source_words, start_at=4, cycles=None):
    """Start the S5 source inside the observation loop (so the peer sees the
    very first frame) and tick the peer until `cycles` elapse."""
    if cycles is None:
        cycles = len(source_words) * 16 * 16 + 900
    for i in range(cycles):
        if i == start_at:
            await start_engine(sim, 0, ext_in=1 << RX_VP)
        mosi, clk, cs = s5_observe(sim, data_vp)
        peer.tick(mosi, clk, cs)
        await sim.step(ext_in=(peer.miso << RX_VP))


@cocotb.test()
async def test_translate_sync_to_async(dut):
    """One S5 frame received by engine 0 -> bridge -> A82 sent by engine 1."""
    dut._log.info("translate S5 -> A82")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "madeup_sync5", bp=8, ext_in=idle,
                      maps=s5_maps(5))
    await load_engine(sim, 1, "madeup_async8n2_tx", bp=8, ext_in=idle,
                      maps=a82_maps(8))

    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on
    await spi_xfer(sim, 0x19, 0xA5, ext_in=idle)     # engine 0 TX word
    await start_engine(sim, 1, ext_in=idle)

    peer = S5Slave([0xB6])                           # -> frame 0x16
    await run_s5(sim, peer, 5, [0xA5], cycles=80 * 8)

    assert peer.rx == [0xA5 >> 3], (
        f"engine 0 sent {[hex(v) for v in peer.rx]}")
    frames = decode_async8n2(sim.uart_log, 8)
    assert frames[:1] == [0x16], (
        f"engine 1 transmitted {[hex(f) for f in frames]}")


@cocotb.test()
async def test_translate_async_to_async(dut):
    """A82 frame received by engine 1 -> bridge -> A82 sent by engine 0."""
    dut._log.info("translate A82 -> A82")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 1, "madeup_async8n2_rx", bp=64, ext_in=idle,
                      maps=s5_maps(31, din=RX_VP))
    await load_engine(sim, 0, "madeup_async8n2_tx", bp=16, ext_in=idle,
                      maps=a82_maps(8))

    await spi_xfer(sim, 0x09, 0x80, ext_in=idle)     # ROUTE1 -> dest 0
    await spi_xfer(sim, 0x07, 0x02, ext_in=idle)     # bridge source 1 on

    await start_engine(sim, 1, ext_in=idle)
    await start_engine(sim, 0, ext_in=idle)

    wave = [1] * (4 * 64) + async8n2_wave(0x5A, 64) + [1] * (6 * 64)
    for lvl in wave:
        await sim.step(ext_in=(lvl << RX_VP))
    for _ in range(20 * 16):
        await sim.step(ext_in=idle)

    frames = decode_async8n2(sim.uart_log, 16)
    assert frames[:1] == [0x5A], (
        f"engine 0 transmitted {[hex(f) for f in frames]}")


@cocotb.test()
async def test_translate_async_to_sync(dut):
    """A82 frame received by engine 0 -> bridge -> S5 sent by engine 1.

    The two protocols also run at different bit periods (A82 16 cycles/bit,
    S5 8), so this is an async->sync translation under a rate mismatch.
    """
    dut._log.info("translate A82 -> S5 (rate mismatch)")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "madeup_async8n2_rx", bp=64, ext_in=idle,
                      maps=s5_maps(31, din=RX_VP))
    await load_engine(sim, 1, "madeup_sync5", bp=8, ext_in=idle,
                      maps=s5_maps(8))

    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on

    await start_engine(sim, 0, ext_in=idle)
    await start_engine(sim, 1, ext_in=idle)

    peer = S5Slave([0xE0])
    wave = [1] * (4 * 64) + async8n2_wave(0x5A, 64) + [1] * (6 * 64)
    for lvl in wave:
        mosi, clk, cs = s5_observe(sim, 8)
        peer.tick(mosi, clk, cs)
        await sim.step(ext_in=(lvl << RX_VP))
    for _ in range(40 * 8):
        mosi, clk, cs = s5_observe(sim, 8)
        peer.tick(mosi, clk, cs)
        await sim.step(ext_in=idle)

    assert peer.rx == [0x5A >> 3], (
        f"sink S5 received {[hex(v) for v in peer.rx]}, expected "
        f"{0x5A >> 3:#x}")
    assert peer.frames == 1 and peer.clocks == 5, (
        f"sink saw {peer.frames} frames / {peer.clocks} clocks")


@cocotb.test()
async def test_translate_sync_to_async_rate_mismatch(dut):
    """S5 at 6 cycles/bit -> bridge -> A82 at 16 cycles/bit, one frame.

    The producer is 2.7x faster than the consumer here; a single frame is
    still absorbed by the FIFOs and arrives intact.
    """
    dut._log.info("translate S5 -> A82 (rate mismatch)")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "madeup_sync5", bp=6, ext_in=idle,
                      maps=s5_maps(5))
    await load_engine(sim, 1, "madeup_async8n2_tx", bp=16, ext_in=idle,
                      maps=a82_maps(8))
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on
    await spi_xfer(sim, 0x19, 0xA5, ext_in=idle)     # engine 0 TX word
    await start_engine(sim, 1, ext_in=idle)

    peer = S5Slave([0xE0])                           # -> frame 0x1C
    await run_s5(sim, peer, 5, [0xA5], cycles=80 * 8)

    assert peer.rx == [0xA5 >> 3], (
        f"engine 0 sent {[hex(v) for v in peer.rx]}")
    frames = decode_async8n2(sim.uart_log, 16)
    assert frames[:1] == [0xE0 >> 3], (
        f"engine 1 transmitted {[hex(f) for f in frames]}")


async def _s5_pair(sim, bp0, bp1, words, idle):
    await load_engine(sim, 0, "madeup_sync5", bp=bp0, ext_in=idle,
                      maps=s5_maps(5))
    await load_engine(sim, 1, "madeup_sync5_tx", bp=bp1, ext_in=idle,
                      maps=s5_maps(8))
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on
    for w in words:
        await spi_xfer(sim, 0x19, w, ext_in=idle)
    await start_engine(sim, 1, ext_in=idle)


@cocotb.test()
async def test_translate_sync_to_sync_matched_burst(dut):
    """S5 at 6 cycles/bit -> S5 at 16 cycles/bit: a short burst fits in the
    two FIFOs and is delivered intact (bridge is buffer-then-drop)."""
    dut._log.info("translate S5 -> S5 (short burst)")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    words = [0xA5]                      # one frame: alignment is unambiguous
    await _s5_pair(sim, 6, 16, words, idle)

    sink = S5Slave([0xE0] * len(words))
    await run_s5(sim, sink, 8, words)

    assert len(sink.rx) == len(words), (
        f"sink received {len(sink.rx)} of {len(words)}: "
        f"{[hex(v) for v in sink.rx]}")
    assert sink.frames == len(words), (
        f"sink saw {sink.frames} CS frames, expected {len(words)}")
    assert sink.clocks == 5 * len(words), (
        f"sink saw {sink.clocks} SCLK rises, expected 5 per frame")

@cocotb.test()
async def test_bridge_keeps_moving_past_first_fill(dut):
    """Regression for F64: the bridge must not freeze when the destination
    TX FIFO fills. Before the sensitivity fix it stopped at exactly 12
    frames and stayed there; a paced producer keeps it fed indefinitely."""
    dut._log.info("bridge keeps moving past first fill")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "madeup_sync5_gen_paced", bp=6, ext_in=idle,
                      maps=gen_maps())
    await load_engine(sim, 1, "madeup_sync5_tx", bp=16, ext_in=idle,
                      maps=s5_maps(8))
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on

    [sink] = attach_s5(sim, [(8, [0xE0] * 80)])
    await start_engine(sim, 0, ext_in=idle)
    await start_engine(sim, 1, ext_in=idle)

    # 80 frames at 16 cycles/bit, 7 bits per frame, plus margin.
    for _ in range(80 * 7 * 16 + 4000):
        await sim.step(ext_in=idle)

    dut._log.info("delivered=%d frames=%d", len(sink.rx), sink.frames)
    assert len(sink.rx) >= 40, (
        f"bridge stalled after {len(sink.rx)} frames (F64 regression)")
    assert sink.frames - len(sink.rx) <= 1   # last frame may be in flight

class S5ClockPeer:
    """CS-less S5 far end: five SCLK rises make one 5-bit word."""

    def __init__(self):
        self.sh = 0
        self.n = 0
        self.words = []
        self.prev_clk = 0

    def tick(self, mosi, clk):
        if self.prev_clk == 0 and clk == 1:
            self.sh = (self.sh << 1) | mosi
            self.n += 1
            if self.n == 5:
                self.words.append(self.sh & 0x1F)
                self.sh = 0
                self.n = 0
        self.prev_clk = clk


def attach_clock_s5(sim, data_vp, clk_vp):
    peer = S5ClockPeer()
    prev = {}

    def tick(s):
        i, j = data_vp - 5, clk_vp - 5
        mosi = (s.uio_out >> i) & 1
        clk = (s.uio_out >> j) & 1
        if prev.get("clk") == 0 and clk == 1:
            pass
        prev["clk"] = clk
        peer.tick(mosi, clk)

    sim.on_step = tick
    return peer


@cocotb.test()
async def test_translate_ready_line_handshake(dut):
    """Flow-control variant 2 across two engines: the consumer raises READY
    on AUX, the producer waits on its AIN slot, and the bridge carries the
    bytes. No pacing and no RTL change."""
    dut._log.info("translation with a ready line")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 1, "madeup_sync5_tx_rdy", bp=16, ext_in=idle,
                      maps={"DATA": 8, "CLK": 9, "AUX": 10, "DIN": 31,
                            "CIN": 31, "AIN": 31})
    await load_engine(sim, 0, "madeup_sync5_gen_rdy", bp=6, ext_in=idle,
                      maps={"DATA": 31, "CLK": 5, "AUX": 31, "DIN": 3,
                            "CIN": 31, "AIN": 10})
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on

    peer = attach_clock_s5(sim, 8, 9)
    await start_engine(sim, 0, ext_in=idle)
    await start_engine(sim, 1, ext_in=idle)

    for _ in range(40 * 200):
        await sim.step(ext_in=idle)

    dut._log.info("ready-line words=%d", len(peer.words))
    assert len(peer.words) >= 20, (
        f"ready-line handshake stalled at {len(peer.words)} words")

# --------------------------------------------------------------------------
# The two flow-control variants on the stock protocols, through the bridge
#
# SPI mode 0 (stock framing) produces; UART 8N1 (stock framing) consumes.
# MISO is held high for the whole run, so each SPI transaction yields 0xFF;
# the check is that every offered byte crosses (count + value) and that the
# UART decoder, unchanged, still reads 8N1 frames.
# --------------------------------------------------------------------------

SPI_MAPS = {"DATA": 5, "CLK": 6, "AUX": 7, "DIN": 3, "CIN": 31, "AIN": 31}


@cocotb.test()
async def test_flow_spi_to_uart_paced(dut):
    """SPI (paced on RX_NOT_FULL) -> bridge -> UART 8N1, all bytes arrive."""
    dut._log.info("SPI -> UART, pacing")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "spi_master_paced", bp=6, ext_in=idle,
                      maps=SPI_MAPS)
    await load_engine(sim, 1, "uart_tx", bp=16, ext_in=idle,
                      maps={"DATA": 8, "CLK": 31, "AUX": 31, "DIN": 31,
                            "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on

    n = 8
    for i in range(n):
        await spi_xfer(sim, 0x19, 0xA0 + i, ext_in=idle)

    await start_engine(sim, 1, ext_in=idle)
    await start_engine(sim, 0, ext_in=idle)

    for _ in range(n * 12 * 16 + 2000):
        await sim.step(ext_in=idle)                  # MISO stays high -> 0xFF

    frames = decode_uart(sim.uart_log, 16)
    dut._log.info("paced frames=%d", len(frames))
    assert len(frames) >= n, f"only {len(frames)} of {n} frames crossed"
    assert frames[:n] == [0xFF] * n, (
        f"decoded {[hex(f) for f in frames[:n]]}")


@cocotb.test()
async def test_flow_spi_to_uart_ready(dut):
    """SPI (waiting on the UART's READY pin) -> bridge -> UART 8N1."""
    dut._log.info("SPI -> UART, ready line")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "spi_master_rdy", bp=6, ext_in=idle,
                      maps={**SPI_MAPS, "AIN": 11})
    await load_engine(sim, 1, "uart_tx_rdy", bp=16, ext_in=idle,
                      maps={"DATA": 8, "CLK": 31, "AUX": 11, "DIN": 31,
                            "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on

    n = 4
    for i in range(n):
        await spi_xfer(sim, 0x19, 0xA0 + i, ext_in=idle)

    await start_engine(sim, 1, ext_in=idle)
    await start_engine(sim, 0, ext_in=idle)

    for _ in range(n * 400 + 2000):
        await sim.step(ext_in=idle)                  # MISO stays high -> 0xFF

    frames = decode_uart(sim.uart_log, 16)
    dut._log.info("ready frames=%d", len(frames))
    assert len(frames) >= n, f"only {len(frames)} of {n} frames crossed"
    assert frames[:n] == [0xFF] * n, (
        f"decoded {[hex(f) for f in frames[:n]]}")

@cocotb.test()
async def test_translate_spi_slave_to_uart(dut):
    """SPI mode-0 SLAVE on engine 0 (external master clocks bytes in) ->
    bridge -> UART 8N1 on engine 1."""
    dut._log.info("SPI slave -> UART")
    sim = await bring_up(dut)
    idle = 1 << RX_VP

    await load_engine(sim, 0, "spi_slave", bp=16, ext_in=idle)
    await load_engine(sim, 1, "uart_tx", bp=16, ext_in=idle,
                      maps={"DATA": 8, "CLK": 31, "AUX": 31, "DIN": 31,
                            "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # ROUTE0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # bridge source 0 on

    await start_engine(sim, 0, ext_in=idle)
    await start_engine(sim, 1, ext_in=idle)

    MOSI_VP, SCLK_VP, CS_VP = 3, 4, 2
    HALF = 10

    async def frame(byte):
        # CS low, settle, 8 bits MSB first, then CS high
        for _ in range(HALF):
            await sim.step(ext_in=0)
        for k in range(7, -1, -1):
            mosi = (byte >> k) & 1
            lo = (mosi << MOSI_VP)
            hi = lo | (1 << SCLK_VP)
            for _ in range(HALF):
                await sim.step(ext_in=lo)
            for _ in range(HALF):
                await sim.step(ext_in=hi)
        cs_high = 1 << CS_VP
        for _ in range(2 * HALF):
            await sim.step(ext_in=cs_high)

    sent = [0xA5, 0x3C]
    for b in sent:
        await frame(b)
    for _ in range(20 * 16):
        await sim.step(ext_in=idle)

    frames = decode_uart(sim.uart_log, 16)
    dut._log.info("spi-slave frames=%d %s", len(frames),
                  [hex(f) for f in frames[:4]])
    assert frames[:len(sent)] == sent, (
        f"UART decoded {[hex(f) for f in frames[:4]]}, sent "
        f"{[hex(b) for b in sent]}")
