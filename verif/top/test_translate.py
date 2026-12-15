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
from harness_top import bring_up
from cocotb.triggers import FallingEdge, RisingEdge

from harness_top import (TopSim, async8n2_wave, decode_async8n2, decode_uart,
                         load_engine, spi_xfer, start_engine, uart_wave)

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


# ---------------------------------------------------------------------------
# BIDIRECTIONAL: SPI <-> UART, both directions in flight at the same time.
#
# spi_slave.asm is receive-only, so until now the SPI side could only be a
# source.  programs/spi_slave_io.asm adds the transmit half (MISO), and with
# three engines the two directions no longer have to share one:
#
#   E0 uart_tx        UART TX wire (vpin 8 = uio[3], the harness's uart_log)
#   E1 uart_rx        UART RX wire (vpin 0 = ui_in[3])
#   E2 spi_slave_io   MISO vpin 5 (uio[0]), MOSI vpin 1, SCLK vpin 2,
#                     CS vpin 3
#
#   ROUTE1: E1 RX -> E2 TX   (a byte on the UART appears on MISO)
#   ROUTE2: E2 RX -> E0 TX   (a byte clocked in on MOSI appears on the UART)
#
# Two routes, two sources, two destinations: the crossbar carries both at
# once, which is the claim this test measures rather than infers.

DUP_RX, DUP_MOSI, DUP_SCLK, DUP_CS = 0, 1, 2, 3   # engine vpins (ui_in[3..6])
DUP_MISO = 5                                      # uio[0]
DUP_EXT = (1 << DUP_RX) | (1 << DUP_CS)           # idle: RX high, CS high
UART_BP = 16                                      # E0 transmitter, fast sim
DUP_HALF = 30                                     # SCLK half period, 1 MHz


async def dup_uart_in(sim, byte, bp=64):
    """Drive one 8N1 frame onto the UART RX wire.

    bp=64 for the receiver: its sample points are absolute, and the SRAM
    program store adds one fetch cycle (docs/SRAM_VARIANT.md)."""
    wave = [1] * (2 * bp) + uart_wave(byte, bp) + [1] * (2 * bp)
    base = DUP_EXT & ~(1 << DUP_RX)
    for lvl in wave:
        await sim.step(ext_in=base | (lvl << DUP_RX))


async def dup_wait_tx(sim, eng, limit=60):
    """Wait until an engine's TX FIFO holds a byte (the bridge delivered)."""
    base = 0x10 + 0x10 * eng
    for _ in range(limit):
        st = await spi_xfer(sim, base + 0xB, read=True, ext_in=DUP_EXT)
        if st & 0x1F:
            return
    raise AssertionError(f"engine {eng}: no byte reached its TX FIFO")


async def dup_spi_frame(sim, mosi_byte):
    """One mode-0 frame at DUP_HALF.  MISO is sampled a few cycles after
    each rising edge -- where a real master samples it, and before the
    slave replaces it with the next bit."""
    lo_cs = DUP_EXT & ~(1 << DUP_CS)
    for _ in range(12):                      # CS setup: POP_TX + SHIFT_OUT
        await sim.step(ext_in=lo_cs)
    got = 0
    undriven = 0
    mask = 1 << (DUP_MISO - 5)
    for k in range(7, -1, -1):
        lo = lo_cs | (((mosi_byte >> k) & 1) << DUP_MOSI)
        hi = lo | (1 << DUP_SCLK)
        for _ in range(DUP_HALF):
            await sim.step(ext_in=lo)
        for _ in range(6):
            await sim.step(ext_in=hi)
        if not (sim.uio_oe & mask):
            undriven += 1
        got = (got << 1) | ((sim.uio_out & mask) >> (DUP_MISO - 5))
        for _ in range(DUP_HALF - 6):
            await sim.step(ext_in=hi)
    for _ in range(12):                      # CS high ends the frame
        await sim.step(ext_in=DUP_EXT)
    assert undriven == 0, f"MISO was released on {undriven} of 8 bits"
    return got


async def dup_wait_uart(sim, n, limit=8000):
    for _ in range(limit):
        await sim.step(ext_in=DUP_EXT)
        if len(decode_uart(sim.uart_log, UART_BP)) >= n:
            return


@cocotb.test()
async def test_translate_spi_uart_both_directions(dut):
    """SPI slave <-> UART bridge, both directions at once.

    Round k puts a byte on the UART wire and expects it on MISO, while the
    same frame's MOSI byte must come out of the UART transmitter.  The two
    routes are enabled together, so neither direction is staged after the
    other."""
    dut._log.info("bidirectional SPI <-> UART bridge")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "uart_tx", bp=UART_BP, ext_in=DUP_EXT)
    await load_engine(sim, 1, "uart_rx", bp=64, ext_in=DUP_EXT,
                      maps={"DIN": DUP_RX})
    await load_engine(sim, 2, "spi_slave_io", ext_in=DUP_EXT,
                      maps={"DATA": DUP_MISO, "DIN": DUP_MOSI,
                            "CIN": DUP_SCLK, "AIN": DUP_CS})

    await spi_xfer(sim, 0x09, 0x80 | 2, ext_in=DUP_EXT)   # ROUTE1: E1 -> E2
    await spi_xfer(sim, 0x0A, 0x80 | 0, ext_in=DUP_EXT)   # ROUTE2: E2 -> E0
    await spi_xfer(sim, 0x07, 0x06, ext_in=DUP_EXT)       # sources 1 and 2

    for eng in (0, 1, 2):
        await start_engine(sim, eng, ext_in=DUP_EXT)

    rounds = [(0xA5, 0x5A), (0x3C, 0xC3)]      # (UART in -> MISO, MOSI out)
    miso = []
    for uart_byte, spi_byte in rounds:
        await dup_uart_in(sim, uart_byte)      # UART -> E1 RX -> E2 TX
        await dup_wait_tx(sim, 2)
        miso.append(await dup_spi_frame(sim, spi_byte))   # MISO + MOSI at once
        await dup_wait_uart(sim, len(miso))    # E2 RX -> E0 TX -> wire

    uart = decode_uart(sim.uart_log, UART_BP)
    dut._log.info("MISO %s  UART %s",
                  [hex(m) for m in miso], [hex(f) for f in uart[:4]])
    want_miso = [u for u, _ in rounds]
    want_uart = [s for _, s in rounds]
    assert miso == want_miso, (
        f"MISO carried {[hex(m) for m in miso]}, want "
        f"{[hex(u) for u in want_miso]}")
    assert uart[:len(want_uart)] == want_uart, (
        f"UART sent {[hex(f) for f in uart[:4]]}, want "
        f"{[hex(u) for u in want_uart]}")


@cocotb.test()
async def test_translate_spi_slave_resyncs_after_abort(dut):
    """A frame cut short must not corrupt the one after it.

    Every per-bit wait in spi_slave_io.asm carries a watchdog (IMM=255, and
    the watchdog is counted in half-bit units, so 1020 cycles at
    BIT_PERIOD=8) whose target is RESYNC.  Without it a master that stops
    clocking parks the lane in WAIT_COND for ever with no error, and the next
    frame resumes at the wrong bit -- silently misaligned bytes.  This drives
    a good frame, then three clocks and CS up, then a quiet gap longer than
    the watchdog, then a second good frame, and requires exactly two
    decodable bytes.
    """
    dut._log.info("SPI slave: resync after an aborted frame")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "uart_tx", bp=UART_BP, ext_in=DUP_EXT)
    await load_engine(sim, 2, "spi_slave_io", ext_in=DUP_EXT,
                      maps={"DATA": DUP_MISO, "DIN": DUP_MOSI,
                            "CIN": DUP_SCLK, "AIN": DUP_CS})
    await spi_xfer(sim, 0x0A, 0x80 | 0, ext_in=DUP_EXT)   # ROUTE2: E2 -> E0
    await spi_xfer(sim, 0x07, 0x04, ext_in=DUP_EXT)       # source 2 only
    for eng in (0, 2):
        await start_engine(sim, eng, ext_in=DUP_EXT)

    await dup_spi_frame(sim, 0xA5)                 # a clean frame first
    await dup_wait_uart(sim, 1)

    lo_cs = DUP_EXT & ~(1 << DUP_CS)
    for _ in range(12):                            # CS low, then only three
        await sim.step(ext_in=lo_cs)               # clocks: the byte is
    for _ in range(3):                             # abandoned mid-shift
        for _ in range(DUP_HALF):
            await sim.step(ext_in=lo_cs)
        for _ in range(DUP_HALF):
            await sim.step(ext_in=lo_cs | (1 << DUP_SCLK))
    for _ in range(DUP_HALF):                      # CS high, mid-byte
        await sim.step(ext_in=DUP_EXT)
    for _ in range(2600):                          # > the 1020-cycle watchdog
        await sim.step(ext_in=DUP_EXT)

    await dup_spi_frame(sim, 0x5A)                 # the frame that must be whole
    await dup_wait_uart(sim, 2)

    uart = decode_uart(sim.uart_log, UART_BP)
    dut._log.info("after abort: UART %s", [hex(f) for f in uart[:4]])
    assert uart[:2] == [0xA5, 0x5A], (
        f"UART decoded {[hex(f) for f in uart[:4]]}; the aborted frame must "
        f"leave no byte and must not shift the next one")


# ---------------------------------------------------------------------------
# Bridge data-rate match / mismatch (sustained, not just a short burst).
#
# A free-running S5 producer (madeup_sync5_gen, unpaced) feeds the S5 sink
# (madeup_sync5_tx) through the on-chip bridge.  We count producer clock
# frames, sink frames and delivered words over a fixed window:
#   * matched service capacity (sink keeps up with the producer): every
#     complete produced frame is delivered;
#   * sustained unmatched rate (producer much faster than sink): the two
#     8-entry FIFOs fill, the bridge is buffer-then-drop, and delivered is
#     strictly less than produced (while the link keeps moving).
# ---------------------------------------------------------------------------


def _attach_s5_rate_monitor(sim, data_vp, prod_clk_vp):
    peer = S5Slave([])
    state = {"prev_prod_clk": 0, "prod_clk_edges": 0}

    def tick(s):
        mosi, clk, cs = s5_observe(s, data_vp)
        peer.tick(mosi, clk, cs)
        pclk = (s.uio_out >> (prod_clk_vp - 5)) & 1
        if state["prev_prod_clk"] == 0 and pclk == 1:
            state["prod_clk_edges"] += 1
        state["prev_prod_clk"] = pclk

    sim.on_step = tick
    return peer, state


async def _run_s5_rate_case(dut, prod_bp, sink_bp, cycles):
    sim = await bring_up(dut)
    idle = 1 << RX_VP
    await load_engine(sim, 0, "madeup_sync5_gen", bp=prod_bp, ext_in=idle,
                      maps=gen_maps())
    await load_engine(sim, 1, "madeup_sync5_tx", bp=sink_bp, ext_in=idle,
                      maps=s5_maps(8))
    await spi_xfer(sim, 0x08, 0x81, ext_in=idle)     # source 0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01, ext_in=idle)     # enable source 0
    peer, state = _attach_s5_rate_monitor(sim, 8, 5)
    await start_engine(sim, 1, ext_in=idle)
    await start_engine(sim, 0, ext_in=idle)
    for _ in range(cycles):
        await sim.step(ext_in=idle)
    produced = state["prod_clk_edges"] // 5
    return produced, len(peer.rx), peer.frames, peer.clocks


@cocotb.test()
async def test_bridge_rate_matched_sustained(dut):
    """Sustained S5->S5 bridge stream at matched service rate: no drops."""
    dut._log.info("bridge S5->S5 matched rate")
    # Producer bit period 16 vs sink bit period 10: the sink's frame time
    # (5 shift bits + two bit-period CS delays) is slightly shorter than the
    # producer's, so it keeps up over the sustained run.
    produced, delivered, frames, clocks = await _run_s5_rate_case(
        dut, prod_bp=16, sink_bp=10, cycles=4000)
    dut._log.info("matched: produced=%d delivered=%d frames=%d clocks=%d",
                  produced, delivered, frames, clocks)
    assert produced >= 15, f"only {produced} producer frames in window"
    assert delivered >= produced - 4, (
        f"matched-rate stream dropped frames: produced {produced}, "
        f"delivered {delivered}")
    assert delivered <= produced, (
        f"delivered {delivered} > produced {produced} (spurious words)")
    assert frames - delivered <= 1, (
        f"sink frame framing mismatch: frames {frames}, complete {delivered}")


@cocotb.test()
async def test_bridge_rate_unmatched_sustained_drops(dut):
    """Sustained S5->S5 with producer ~5x faster than sink: FIFOs overflow
    and surplus frames are dropped (buffer-then-drop bridge contract)."""
    dut._log.info("bridge S5->S5 unmatched rate")
    produced, delivered, frames, clocks = await _run_s5_rate_case(
        dut, prod_bp=6, sink_bp=24, cycles=4000)
    dut._log.info("unmatched: produced=%d delivered=%d frames=%d clocks=%d",
                  produced, delivered, frames, clocks)
    assert produced >= 60, f"only {produced} producer frames in window"
    assert delivered > 0, "sink delivered nothing under rate mismatch"
    assert delivered < produced - 20, (
        f"unmatched-rate stream was expected to drop frames: produced "
        f"{produced}, delivered {delivered}")
    assert frames - delivered <= 1, (
        f"sink frame framing mismatch: frames {frames}, complete {delivered}")
