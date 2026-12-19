# SPDX-License-Identifier: Apache-2.0
"""
test_engine.py — protocol suites for the engine's core opcodes.

Every test is two checks in one: (a) cycle-exact RTL vs golden-model
co-simulation on every drive bit, FIFO count, PC, state, ISR/OSR, CRC and
sticky flag (harness.compare), and (b) a wire-level or behavioural-peer
check that trusts NEITHER implementation (the F9 rule).

Suites: UART TX / UART RX (week 1, the regression gate), SPI mode-0
full duplex, I2C write-then-read with a clock stretch.
"""

import os

import cocotb
from cocotb.clock import Clock

from harness import (CoSim, WireWorld, cfg_write, decode_uart_from_log,
                     engine_start, host_tx_push, load_and_start)


@cocotb.test()
async def test_uart_tx_matches_golden(dut):
    """TX program: 3 bytes, wire decode + cycle-exact RTL/golden co-sim."""
    dut._log.info("uart_tx co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 16  # scaled bit period keeps the sim short; timing is relative
    words, cfg, model = await load_and_start(dut, "uart_tx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 1 << cfg["map"]["DATA"]   # released line idles high

    # preload two bytes, start, stream a third mid-run
    await host_tx_push(dut, model, 0xA7)
    await host_tx_push(dut, model, 0x53)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    pushed_third = False
    target_cycles = 4 * 11 * BP + 20
    while sim.cycle < target_cycles:
        push_now = False
        val = 0
        if not pushed_third and sim.cycle == 2 * 11 * BP:
            push_now, val, pushed_third = True, 0x00, True
        await sim.step(tx_push=push_now, tx_byte=val)

    # the third byte may still be shifting; give it a frame's worth more
    while sim.cycle < target_cycles + 11 * BP:
        await sim.step()

    frames = decode_uart_from_log(sim.tx_pin_log, BP)
    dut._log.info(f"decoded frames: {[hex(f) for f in frames]}")
    assert frames[:3] == [0xA7, 0x53, 0x00], (
        f"expected [a7, 53, 00] on the wire, got {[hex(f) for f in frames]}"
    )
    # FIFO accounting: everything queued was transmitted
    assert len(model.tx) == 0, "golden TX FIFO should have drained"


@cocotb.test()
async def test_uart_rx_matches_golden(dut):
    """RX program: scripted UART waveform on the input vpin + co-sim."""
    dut._log.info("uart_rx co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 64   # scaled up: the SRAM fetch adds ~4 cycles end-to-end,
              # which is only negligible when BP >> 4 (real BP is 521)
    words, cfg, model = await load_and_start(dut, "uart_rx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    din_vp = cfg["map"]["DIN"]

    await engine_start(dut, model)

    # Stimulus: two frames, then a false-start glitch (a low pulse
    # shorter than half a bit), then a third frame. Each bit lasts BP
    # cycles.
    def frame_wave(byte):
        bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
        wave = []
        for b in bits:
            wave += [b] * BP
        return wave

    stim = []
    stim += [1] * (4 * BP)            # idle
    stim += frame_wave(0x3C)          # frame 1
    stim += [1] * (2 * BP)            # inter-frame idle
    stim += frame_wave(0xC3)          # frame 2
    stim += [1] * (2 * BP)
    stim += [0] * (BP // 4) + [1] * (2 * BP)   # false start
    stim += frame_wave(0x5A)          # frame 3 follows the glitch
    stim += [1] * (6 * BP)

    sim = CoSim(dut, world, model)
    received_rtl = []
    for idx in range(len(stim)):
        ext = (stim[idx] << din_vp) if din_vp < 19 else 0
        # pop any received byte every 8 cycles (drain both FIFOs in lockstep)
        rx_pop = (sim.cycle % 8 == 0) and int(dut.rx_count.value) > 0
        if rx_pop:
            received_rtl.append(int(dut.rx_head.value))
        await sim.step(ext=ext, rx_pop=rx_pop)

    # drain the rest, then check RTL and golden agree on the payload
    while int(dut.rx_count.value) > 0:
        received_rtl.append(int(dut.rx_head.value))
        await sim.step(rx_pop=True)
    assert received_rtl == model.rx_log, (
        f"RTL drained bytes {[hex(b) for b in received_rtl]} vs golden "
        f"received {[hex(b) for b in model.rx_log]}"
    )

    # Wire-level truth, independent of the golden model:
    got = received_rtl[:]
    dut._log.info(f"RTL received: {[hex(b) for b in got]}")
    assert got == [0x3C, 0xC3, 0x5A], (
        f"expected [3c, c3, 5a], got {[hex(b) for b in got]}"
    )
    assert int(dut.sticky_timeout.value) == 0
    assert int(dut.sticky_config.value) == 0


# ---------------------------------------------------------------- SPI peer
class SpiResponder:
    """Mode-0 SPI peer written from the bus spec. Sees the wire each cycle
    (as real hardware would, no synchronizer): MOSI is sampled on the
    rising edge, MISO is presented after the falling edge, so it is stable
    well before the master's mid-bit sample."""

    def __init__(self, tx_bytes):
        self.tx = list(tx_bytes)
        self.rx = []
        self.mosi_sh = 0
        self.miso_bit = 1
        self.prev_clk = 0
        self.prev_cs = 1
        self.bit_i = 0
        self.cur_tx = None

    def tick(self, wire):
        mosi, clk, cs = wire
        if self.prev_cs == 1 and cs == 0:
            # falling CS: load the first response byte
            self.cur_tx = self.tx.pop(0) if self.tx else None
            self.mosi_sh = 0
            self.bit_i = 0
            self.miso_bit = (self.cur_tx >> 7) & 1 if self.cur_tx else 1
        if self.prev_clk == 0 and clk == 1 and cs == 0:
            # rising edge: sample MOSI (MSB first)
            self.mosi_sh = (self.mosi_sh << 1) | mosi
            if self.bit_i == 7:
                self.rx.append(self.mosi_sh & 0xFF)
            self.bit_i += 1
        elif self.prev_clk == 1 and clk == 0 and cs == 0:
            # falling edge: present the next MISO bit
            if self.cur_tx is not None and self.bit_i < 8:
                self.miso_bit = (self.cur_tx >> (7 - self.bit_i)) & 1
        self.prev_clk = clk
        self.prev_cs = cs


@cocotb.test()
async def test_spi_master_matches_golden(dut):
    """SPI mode 0: 2 bytes exchanged against a behavioural responder,
    plus the cycle-exact RTL/golden co-sim."""
    dut._log.info("spi_master co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 6  # bit period: 6 cycles per bit at the scaled clock
    words, cfg, model = await load_and_start(dut, "spi_master", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din_vp = cfg["map"]["DIN"]
    responder = SpiResponder([0xC3, 0x3C])

    await host_tx_push(dut, model, 0xA5)
    await host_tx_push(dut, model, 0x5A)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    world.pull_ups |= 1 << cfg["map"]["AUX"]      # CS idles high when released
    target = 2 * 12 * BP + 40
    while sim.cycle < target:
        wire_raw = world.compute_raw()
        wire = (
            (wire_raw >> cfg["map"]["DATA"]) & 1,
            (wire_raw >> cfg["map"]["CLK"]) & 1,
            (wire_raw >> cfg["map"]["AUX"]) & 1,
        )
        responder.tick(wire)
        ext = (responder.miso_bit << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)

    assert responder.rx == [0xA5, 0x5A], (
        f"responder captured {[hex(b) for b in responder.rx]}, "
        f"expected [a5, 5a]"
    )
    assert model.rx_log == [0xC3, 0x3C], (
        f"engine received {[hex(b) for b in model.rx_log]}, "
        f"expected [c3, 3c]"
    )
    assert int(dut.sticky_config.value) == 0


@cocotb.test()
async def test_spi_master_paced_stops_at_rx_full(dut):
    """Stage-0 flow control: the paced SPI master refuses to start a
    transaction while its RX FIFO (the producing buffer) is full.

    The bench instantiates pe_engine with FIFO_DEPTH=16 and the golden model
    is constructed with the same depth, so 16 received bytes fill the RX FIFO.
    """
    dut._log.info("spi_master_paced co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    DEPTH = 16                       # tb_engine.v: FIFO_DEPTH(16)
    BP = 8
    words, cfg, model = await load_and_start(dut, "spi_master_paced", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din_vp = cfg["map"]["DIN"]
    responder = SpiResponder([0x10 + i for i in range(DEPTH + 1)])

    for i in range(DEPTH):
        await host_tx_push(dut, model, 0xA0 + i)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    world.pull_ups |= 1 << cfg["map"]["AUX"]

    async def tick_world():
        wire_raw = world.compute_raw()
        wire = (
            (wire_raw >> cfg["map"]["DATA"]) & 1,
            (wire_raw >> cfg["map"]["CLK"]) & 1,
            (wire_raw >> cfg["map"]["AUX"]) & 1,
        )
        responder.tick(wire)
        ext = (responder.miso_bit << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)

    guard = 12 * DEPTH * BP + 400
    while len(model.rx) < DEPTH and sim.cycle < guard:
        await tick_world()
    assert len(model.rx) == DEPTH, (
        f"only {len(model.rx)} of {DEPTH} transactions completed")
    assert len(responder.rx) == DEPTH

    # RX FIFO is now full. Offer one more byte and watch the bus: the
    # producer must stall on WAIT_COND RX_NOT_FULL instead of shifting.
    await host_tx_push(dut, model, 0xD9)
    before = len(responder.rx)
    for _ in range(6 * 12 * BP + 200):
        await tick_world()

    assert len(responder.rx) == before, (
        "paced master started a transaction while its RX FIFO was full")
    assert int(dut.sticky_rxovr.value) == 0
    assert len(model.rx) == DEPTH
    assert int(dut.sticky_config.value) == 0


# ---------------------------------------------------------------- I2C peer
class I2cSlave:
    """Minimal I2C target peer written from the bus spec: START / repeated
    START detection (SDA falls while SCL high), samples on SCL rising
    edges, ACKs its address+bytes by pulling SDA low during the 9th clock
    (starting when SCL is LOW — an ACK pull while SCL is high would look
    like a START, the F14 lesson), and drives SDA while SCL is low during
    reads. Can be scripted to stretch one clock."""

    DEBUG = False

    def _dbg(self, msg):
        if self.DEBUG:
            print(f"[slave] {msg}")

    ADDR_W, ADDR_R = 0x50, 0x51

    def __init__(self, read_byte, stretch_cycles=0):
        self.read_byte = read_byte
        self.stretch_cycles = stretch_cycles
        self.pull_sda = False      # SDA pulldown active
        self.pull_scl = False      # SCL pulldown active (stretch)
        self.stretch_done = 0
        self.started = False
        self.prev_sda = 1
        self.prev_scl = 1
        self.bits = []
        self.rx_bytes = []
        self.mode = None           # 'W' or 'R'
        self.byte_i = 0
        self.tx_bit_i = 0
        self.await_ack = False     # byte collected; pull on the next SCL fall
        self.ack_clock = 0         # pulling now; release on the next fall

    def tick(self, wire):
        sda, scl = wire
        # START / repeated START
        if self.prev_scl == 1 and scl == 1 and self.prev_sda == 1 and sda == 0:
            self.started = True
            self.bits = []
            self.mode = None
            self.byte_i = 0
            self.tx_bit_i = 0
            self.pull_sda = False
        # STOP
        if self.prev_scl == 1 and scl == 1 and self.prev_sda == 0 and sda == 1:
            self.started = False
            self.pull_sda = False

        if self.started:
            # sample on rising edges
            if self.prev_scl == 0 and scl == 1:
                if self.ack_clock or self.await_ack:
                    # 9th clock: our ACK pull is being sampled
                    pass
                else:
                    self.bits.append(sda)
                    self._dbg(f"sample bit {sda} (have {len(self.bits)})")
                    if len(self.bits) == 8:
                        b = 0
                        for bit in self.bits:
                            b = (b << 1) | bit
                        self.rx_bytes.append(b)
                        self._dbg(f"byte collected: {b:#04x} mode={self.mode}")
                        self.bits = []
                        if self.mode is None:
                            # address phase decides the direction
                            if (b >> 1) == self.ADDR_W:
                                self.mode = 'W' if (b & 1) == 0 else 'R'
                                self._begin_ack()
                            else:
                                # not our address: stay quiet
                                self.mode = 'X'
                        elif self.mode == 'W':
                            self._begin_ack()

            if self.prev_scl == 1 and scl == 0:
                # falling edge
                if self.await_ack:
                    # SCL just went low: pull SDA down for the ACK bit
                    self.pull_sda = True
                    self.await_ack = False
                    self.ack_clock = 1      # release on the next fall
                elif self.ack_clock:
                    self.ack_clock -= 1
                    if self.ack_clock == 0:
                        self.pull_sda = False
                        # schedule the stretch on the address ACK only
                        if self.stretch_cycles and not self.stretch_done:
                            self.stretch_done = 1
                            self.pull_scl = True
                if self.mode == 'R' and not self.ack_clock \
                        and not self.await_ack:
                    if self.tx_bit_i < 8:
                        bit = (self.read_byte >> (7 - self.tx_bit_i)) & 1
                        self.pull_sda = (bit == 0)
                        self.tx_bit_i += 1
                    else:
                        # master-ACK clock: SDA driven by the master
                        self.pull_sda = False

        # stretch bookkeeping: hold SCL low while pulled
        if self.pull_scl:
            if scl == 0:
                self.stretch_cycles -= 1
                if self.stretch_cycles <= 0:
                    self.pull_scl = False
        self.prev_sda = sda
        self.prev_scl = scl

    def _begin_ack(self):
        # the actual pull waits for SCL to fall (F14: pulling while SCL
        # is high would look like a START to every receiver on the bus)
        self.await_ack = True
        self.tx_bit_i = 0


@cocotb.test()
async def test_i2c_master_matches_golden(dut):
    """I2C: full write-then-read transaction against a behavioural target,
    including one clock-stretch event, plus the cycle-exact co-sim."""
    dut._log.info("i2c_master co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 24
    words, cfg, model = await load_and_start(dut, "i2c_master", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.od_mask = (1 << cfg["map"]["DATA"]) | (1 << cfg["map"]["CLK"])
    world.pull_ups |= world.od_mask      # open-drain lines idle high

    sda_vp, scl_vp = cfg["map"]["DATA"], cfg["map"]["CLK"]
    slave = I2cSlave(read_byte=0x5A, stretch_cycles=3)
    I2cSlave.DEBUG = bool(int(os.environ.get("PE_I2C_DEBUG", "0")))

    await host_tx_push(dut, model, 0x77)   # the byte to write
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    target = 46 * BP + 120          # write + repeated-START + read + STOP
    stretched_cycles = 0
    while sim.cycle < target:
        # the slave observes the actual wire, including its own pulls
        wire_raw = world.compute_raw()
        sda_now = (wire_raw >> sda_vp) & 1
        scl_now = (wire_raw >> scl_vp) & 1
        slave.tick((sda_now, scl_now))
        if slave.pull_scl:
            stretched_cycles += 1
        world.pull_downs = (slave.pull_sda << sda_vp) | (slave.pull_scl << scl_vp)
        await sim.step()

    assert slave.rx_bytes[0] == 0xA0, (
        f"slave saw address {hex(slave.rx_bytes[0])}, expected 0xa0"
    )
    assert slave.rx_bytes[1] == 0x77, (
        f"slave captured write byte {hex(slave.rx_bytes[1])}, expected 0x77"
    )
    assert model.rx_log == [0x5A], (
        f"engine read {[hex(b) for b in model.rx_log]}, expected [5a]"
    )
    assert stretched_cycles > 0, "the scripted clock stretch never fired"
    assert int(dut.sticky_config.value) == 0
    assert int(dut.sticky_timeout.value) == 0


@cocotb.test()
async def test_wide_program_256_words(dut):
    """A >64-word program fetches and executes correctly from the 256x32
    program store (8-bit PC/address path, no 6-bit truncation)."""
    dut._log.info("wide 256-word program fetch")
    BP = 64
    words, cfg, model = await load_and_start(dut, "wide256_probe", BP)
    assert len(words) >= 72, f"wide256_probe assembled to {len(words)} words"
    world = WireWorld(dut)
    world.set_maps(cfg)
    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    for _ in range(260):
        await sim.step()
    assert int(dut.drv_data_lvl.value) == 1, "far word 70 did not drive DATA high"
    assert int(dut.drv_data_oe.value) == 1, "far word 70 did not enable DATA OE"
    assert int(dut.running.value) == 1, "test program should still be running"
    assert model.pc >= 70, f"golden pc {model.pc} did not reach the far word"
