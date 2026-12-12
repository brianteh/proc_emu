# SPDX-License-Identifier: Apache-2.0
"""
test_madeup.py — made-up protocols, cycle-exact against golden.py.

Each test is two checks in one: (a) the RTL and the golden model agree on
every drive bit, FIFO count, PC, state, ISR/OSR, CRC and sticky flag, and
(b) a wire-level/behavioural peer that trusts neither implementation.

The protocols are deliberately invented, not UART/SPI/I2C:

  S5   synchronous: 5-bit frames, MSB first, CS on AUX, engine-generated
       clock (CODEC auto-clock assist).
  A82  asynchronous: 8 data bits LSB first with TWO stop bits (so a
       receiver that only checks one stop bit accepts a broken frame).
  E5   externally clocked: the far end owns the clock and runs at a
       different rate from this engine's BIT_PERIOD; the program
       re-synchronises with WAIT_COND on the input clock edge.
"""

import cocotb

from harness import (CoSim, WireWorld, engine_start, host_tx_push,
                     load_and_start)


class Sync5Peer:
    """Behavioural far end for S5: samples MOSI on the engine's rising
    clock edge, presents the next MISO bit on the falling edge, frames on
    CS (active low). Five bits per frame, MSB first."""

    def __init__(self, miso_bytes):
        self.tx = list(miso_bytes)
        self.rx = []
        self.mosi_sh = 0
        self.miso_bit = 1
        self.prev_clk = 0
        self.prev_cs = 1
        self.bit_i = 0
        self.cur_tx = None

    def tick(self, wire):
        mosi, clk, cs = wire
        if self.prev_cs == 1 and cs == 0:          # frame select
            self.cur_tx = self.tx.pop(0) if self.tx else None
            self.mosi_sh = 0
            self.bit_i = 0
            self.miso_bit = (self.cur_tx >> 7) & 1 if self.cur_tx else 1
        if self.prev_clk == 0 and clk == 1 and cs == 0:      # sample MOSI
            self.mosi_sh = (self.mosi_sh << 1) | mosi
            if self.bit_i == 4:
                self.rx.append(self.mosi_sh & 0x1F)
            self.bit_i += 1
        elif self.prev_clk == 1 and clk == 0 and cs == 0:    # present MISO
            if self.cur_tx is not None and self.bit_i < 5:
                self.miso_bit = (self.cur_tx >> (7 - self.bit_i)) & 1
        self.prev_clk = clk
        self.prev_cs = cs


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


def async8n2_wave(byte, bp):
    bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1, 1]
    wave = []
    for b in bits:
        wave += [b] * bp
    return wave


@cocotb.test()
async def test_madeup_sync5_cosim(dut):
    """S5: 5-bit MSB-first, engine-clocked. Two frames in each direction."""
    dut._log.info("madeup S5 co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 8
    words, cfg, model = await load_and_start(dut, "madeup_sync5", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din_vp = cfg["map"]["DIN"]
    peer = Sync5Peer([0xB6, 0x4D])          # only bits 7..3 are exchanged

    for word in (0xA5, 0x3C):
        await host_tx_push(dut, model, word)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    world.pull_ups |= 1 << cfg["map"]["AUX"]

    for _ in range(2 * 12 * BP + 260):
        raw = world.compute_raw()
        wire = ((raw >> cfg["map"]["DATA"]) & 1,
                (raw >> cfg["map"]["CLK"]) & 1,
                (raw >> cfg["map"]["AUX"]) & 1)
        peer.tick(wire)
        ext = (peer.miso_bit << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)

    assert peer.rx == [0xA5 >> 3, 0x3C >> 3], (
        f"peer received {[hex(v) for v in peer.rx]}")
    # MSB-first sub-byte frames accumulate in the ISR (there is no
    # ISR-clear instruction), so the second 5-bit frame is pushed with the
    # previous frame still in the upper bits. That is what the RTL does and
    # what golden.py must reproduce; the low five bits of each push are the
    # frame just received.
    acc = [(0xB6 >> 3) & 0x1F, 0x4D >> 3]
    expected = [acc[0], ((acc[0] << 5) | acc[1]) & 0xFF]
    assert list(model.rx) == expected, (
        f"engine received {[hex(v) for v in model.rx]}, want "
        f"{[hex(v) for v in expected]}")
    assert [v & 0x1F for v in model.rx] == acc
    assert int(dut.rx_count.value) == 2


@cocotb.test()
async def test_madeup_async8n2_tx_cosim(dut):
    """A82 TX: 8 data bits LSB first + two stop bits, decoded from the pin."""
    dut._log.info("madeup A82 TX co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 8
    words, cfg, model = await load_and_start(dut, "madeup_async8n2_tx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups |= 1 << cfg["map"]["DATA"]     # idle high

    sent = [0x5A, 0xC3]
    for b in sent:
        await host_tx_push(dut, model, b)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(len(sent) * 12 * BP + 200):
        await sim.step()

    frames = decode_async8n2(sim.tx_pin_log, BP)
    assert frames[:len(sent)] == sent, (
        f"decoded {[hex(f) for f in frames]}, sent {[hex(s) for s in sent]}")


@cocotb.test()
async def test_madeup_async8n2_rx_cosim(dut):
    """A82 RX: two frames with two stop bits; both must be checked."""
    dut._log.info("madeup A82 RX co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 16
    words, cfg, model = await load_and_start(dut, "madeup_async8n2_rx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    sent = [0x27, 0xE1]
    wave = [1] * (4 * BP)
    for b in sent:
        wave += async8n2_wave(b, BP) + [1] * (2 * BP)
    wave += [1] * (4 * BP)

    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    for lvl in wave:
        await sim.step(ext=(lvl << cfg["map"]["DIN"]))

    assert list(model.rx) == sent, f"engine received {[hex(b) for b in model.rx]}"


@cocotb.test()
async def test_madeup_extclk_capture_cosim(dut):
    """E5: the far end clocks at 6 cycles/bit while the program's
    BIT_PERIOD is 16. WAIT_COND CLK_RISE makes the capture rate-agnostic."""
    dut._log.info("madeup E5 co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 16                       # program bit period (deliberately slow)
    EXT = 6                       # far-end clock: 6 cycles per bit
    words, cfg, model = await load_and_start(dut, "madeup_extclk_rx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din_vp, cin_vp = cfg["map"]["DIN"], cfg["map"]["CIN"]

    values = [0xA6, 0x59]
    wave = []
    for v in values:
        for k in range(8):
            bit = (v >> (7 - k)) & 1        # MSB first
            wave += [(bit, 0)] * 2
            wave += [(bit, 1)] * 2
            wave += [(bit, 0)] * (EXT - 4)
        wave += [(1, 0)] * (2 * BP)         # inter-frame gap

    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    for bit, clk in wave:
        ext = ((bit & 1) << din_vp) | ((clk & 1) << cin_vp)
        await sim.step(ext=ext)

    assert list(model.rx) == values, (
        f"engine captured {[bin(v) for v in model.rx]}, sent {[bin(v) for v in values]}")
