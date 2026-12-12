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


@cocotb.test()
async def test_madeup_sync5_tx_cosim(dut):
    """S5 transmit-only sink: no PUSH_RX, no data input, two frames out."""
    dut._log.info("madeup S5 TX-only co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 8
    words, cfg, model = await load_and_start(dut, "madeup_sync5_tx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    peer = Sync5Peer([])
    sent = [0xA5, 0x3C]
    for w in sent:
        await host_tx_push(dut, model, w)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    world.pull_ups |= 1 << cfg["map"]["AUX"]

    for _ in range(len(sent) * 12 * BP + 200):
        raw = world.compute_raw()
        wire = ((raw >> cfg["map"]["DATA"]) & 1,
                (raw >> cfg["map"]["CLK"]) & 1,
                (raw >> cfg["map"]["AUX"]) & 1)
        peer.tick(wire)
        await sim.step()

    assert peer.rx == [w >> 3 for w in sent], (
        f"peer received {[hex(v) for v in peer.rx]}")
    assert int(dut.rx_count.value) == 0
    assert int(dut.sticky_rxovr.value) == 0


@cocotb.test()
async def test_madeup_sync5_paced_stops_at_rx_full(dut):
    """S5 paced producer: fill the bench RX FIFO, offer one more word, prove
    the program parks on WAIT_COND RX_NOT_FULL — no frame, no overflow."""
    dut._log.info("madeup S5 paced co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    DEPTH = 16                       # tb_engine.v: FIFO_DEPTH(16)
    BP = 8
    words, cfg, model = await load_and_start(dut, "madeup_sync5_paced", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    peer = Sync5Peer([0x40 + i for i in range(DEPTH + 1)])
    for i in range(DEPTH):
        await host_tx_push(dut, model, 0xA0 + i)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    world.pull_ups |= 1 << cfg["map"]["AUX"]

    async def tick_world():
        raw = world.compute_raw()
        wire = ((raw >> cfg["map"]["DATA"]) & 1,
                (raw >> cfg["map"]["CLK"]) & 1,
                (raw >> cfg["map"]["AUX"]) & 1)
        peer.tick(wire)
        din_vp = cfg["map"]["DIN"]
        ext = (peer.miso_bit << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)

    guard = 14 * DEPTH * BP + 400
    while len(model.rx) < DEPTH and sim.cycle < guard:
        await tick_world()
    assert len(model.rx) == DEPTH, (
        f"only {len(model.rx)} of {DEPTH} frames received")
    assert int(dut.rx_count.value) == DEPTH

    # The RX FIFO is full. Offer a 17th word and watch the bus.
    await host_tx_push(dut, model, 0xD9)
    before = len(peer.rx)
    for _ in range(30 * BP):
        await tick_world()

    assert len(peer.rx) == before, (
        "paced S5 started a frame while its RX FIFO was full")
    assert int(dut.sticky_rxovr.value) == 0, (
        "RX FIFO overflowed: pacing did not prevent the drop")
    assert len(model.rx) == DEPTH
    assert int(dut.sticky_config.value) == 0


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

    BP = 64   # scaled up: SRAM fetch overhead is absolute cycles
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

    BP = 64                       # program bit period (deliberately slow)
    EXT = 16                      # far-end clock: 4x mismatch, SRAM margin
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


# --------------------------------------------------------------------------
# Flow-control matrix at the engine level
#
# The producer is the free-running S5 receiver (madeup_sync5_gen[_paced]):
# SHIFT_IN 5 + PUSH_RX, one frame every ~5 bit periods, no host feeding.
# The consumer is the test itself: it pops the RX FIFO every `drain` cycles,
# which is exactly the rate-mismatch knob. Cycle-exact co-sim still runs on
# every step, so the golden model proves the FIFO/flag behaviour too.
# --------------------------------------------------------------------------

DEPTH = 16                       # tb_engine.v: FIFO_DEPTH(16)


async def _flow_run(dut, paced, drain, idle_cycles=1200, run_cycles=6000):
    BP = 6
    stem = "madeup_sync5_gen_paced" if paced else "madeup_sync5_gen"
    words, cfg, model = await load_and_start(dut, stem, BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    din = cfg["map"]["DIN"]
    ext = (1 << din) if din < 19 else 0        # MISO idles high

    await engine_start(dut, model)
    sim = CoSim(dut, world, model)

    # Phase 1: no consumer at all. An unpaced producer overruns immediately;
    # a paced one parks with a full FIFO and no overflow.
    for _ in range(idle_cycles):
        await sim.step(ext=ext)
    full = int(dut.rx_count.value)
    sticky = int(dut.sticky_rxovr.value)

    # Phase 2: drain slowly. The paced program should resume on demand and
    # keep sticky_rxovr clear for the whole run.
    pops = 0
    for i in range(run_cycles):
        pop = (i % drain == 0) and int(dut.rx_count.value) > 0
        await sim.step(ext=ext, rx_pop=pop)
        pops += int(pop)
    return dict(full=full, sticky=sticky, pops=pops,
                sticky_end=int(dut.sticky_rxovr.value), model=model)


@cocotb.test()
async def test_flow_unpaced_slow_consumer_overflows(dut):
    """Unpaced producer, 3x slower consumer: the RX FIFO overruns."""
    r = await _flow_run(dut, paced=False, drain=120)
    assert r["full"] == DEPTH, f"RX did not fill ({r['full']})"
    assert r["sticky"] == 1, "expected sticky_rxovr without pacing"
    assert r["sticky_end"] == 1


@cocotb.test()
async def test_flow_paced_slow_consumer_never_overflows(dut):
    """Paced producer, 3x slower consumer: full FIFO, zero overflow, and the
    program resumes as the consumer drains."""
    r = await _flow_run(dut, paced=True, drain=120)
    assert r["full"] == DEPTH, f"RX did not fill ({r['full']})"
    assert r["sticky"] == 0, "paced program overflowed"
    assert r["sticky_end"] == 0, "paced program overflowed while draining"
    assert r["pops"] >= 20, f"consumer drained only {r['pops']} bytes"


@cocotb.test()
async def test_flow_unpaced_matched_consumer_ok(dut):
    """Unpaced producer with a consumer that keeps up: no overflow."""
    r = await _flow_run(dut, paced=False, drain=20, idle_cycles=0)
    assert r["sticky"] == 0 and r["sticky_end"] == 0
    assert r["pops"] >= 100, f"consumer drained only {r['pops']} bytes"


@cocotb.test()
async def test_flow_paced_matched_consumer_ok(dut):
    """Paced producer with a consumer that keeps up: pacing is free."""
    r = await _flow_run(dut, paced=True, drain=20, idle_cycles=0)
    assert r["sticky"] == 0 and r["sticky_end"] == 0
    assert r["pops"] >= 100, f"consumer drained only {r['pops']} bytes"

# --------------------------------------------------------------------------
# Flow-control variant 2: the ready line
#
# Consumer (madeup_sync5_tx_rdy) raises AUX before the stalling POP_TX and
# drops it on the instruction that claims the byte. Producer
# (madeup_sync5_gen_rdy) waits on its AIN slot before each frame. No RTL.
# --------------------------------------------------------------------------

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


@cocotb.test()
async def test_madeup_sync5_tx_rdy_handshake(dut):
    """READY is high while the TX FIFO is empty, low while a frame is
    clocked out, and high again afterwards."""
    dut._log.info("madeup S5 ready-line consumer")
    BP = 8
    words, cfg, model = await load_and_start(dut, "madeup_sync5_tx_rdy", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    peer = S5ClockPeer()
    await engine_start(dut, model)
    sim = CoSim(dut, world, model)

    def tick_world():
        return sim.step()

    # Empty FIFO: the program must be parked with READY high.
    for _ in range(40):
        mosi = int(dut.drv_data_lvl.value) if int(dut.drv_data_oe.value) else 0
        clk = int(dut.drv_clk_lvl.value)
        peer.tick(mosi, clk)
        await sim.step()
    assert int(dut.drv_aux_lvl.value) == 1 and int(dut.drv_aux_oe.value) == 1, (
        "READY not asserted while the TX FIFO is empty")
    assert peer.words == []

    # Offer a byte through the modelled host path (a mid-run host_tx_push()
    # would step the clock without the golden model). READY must drop during
    # the frame and come back afterwards.
    low = False
    pushed = False
    for _ in range(14 * BP + 80):
        mosi = int(dut.drv_data_lvl.value) if int(dut.drv_data_oe.value) else 0
        clk = int(dut.drv_clk_lvl.value)
        peer.tick(mosi, clk)
        if int(dut.drv_aux_lvl.value) == 0:
            low = True
        if not pushed:
            await sim.step(tx_push=True, tx_byte=0xA5)
            pushed = True
        else:
            await sim.step()

    assert low, "READY never dropped while the frame was being sent"
    assert peer.words == [0xA5 >> 3], (
        f"peer decoded {[hex(v) for v in peer.words]}")
    assert int(dut.drv_aux_lvl.value) == 1, "READY not re-asserted"


@cocotb.test()
async def test_madeup_sync5_gen_rdy_waits(dut):
    """The producer sends nothing while READY is low and resumes when it is
    high again."""
    dut._log.info("madeup S5 ready-line producer")
    BP = 8
    words, cfg, model = await load_and_start(dut, "madeup_sync5_gen_rdy", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din = cfg["map"]["DIN"]
    ain = cfg["map"]["AIN"]
    idle_din = (1 << din) if din < 19 else 0

    await engine_start(dut, model)
    sim = CoSim(dut, world, model)

    # READY low: no frame may start.
    for _ in range(400):
        await sim.step(ext=idle_din)
    assert len(model.rx) == 0 and int(dut.rx_count.value) == 0, (
        "producer clocked a frame while READY was low")

    # READY high: frames start.
    for _ in range(400):
        await sim.step(ext=idle_din | (1 << ain))
    assert len(model.rx) >= 2, (
        f"producer did not resume: {len(model.rx)} frames after READY")

# --------------------------------------------------------------------------
# The two flow-control variants applied to the stock protocols
#
# The framing must be untouched: UART stays 8N1 at BIT_PERIOD, SPI stays
# mode 0 / 8-bit / CS-framed. Only an inter-frame gate is added.
# --------------------------------------------------------------------------

@cocotb.test()
async def test_uart_tx_rdy_keeps_8n1(dut):
    """uart_tx_rdy: the decoded wire is still standard 8N1, and READY is
    high while idle, low while a frame is on the line."""
    from harness import decode_uart_from_log

    dut._log.info("uart_tx_rdy (8N1 unchanged)")
    BP = 16
    words, cfg, model = await load_and_start(dut, "uart_tx_rdy", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups |= 1 << cfg["map"]["DATA"]

    sent = [0xA7, 0x53]
    for b in sent:
        await host_tx_push(dut, model, b)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    low = False
    for _ in range(len(sent) * 12 * BP + 200):
        await sim.step()
        if int(dut.drv_aux_lvl.value) == 0:
            low = True

    frames = decode_uart_from_log(sim.tx_pin_log, BP)
    assert frames[:len(sent)] == sent, (
        f"decoded {[hex(f) for f in frames]}, sent {[hex(s) for s in sent]}")
    assert low, "READY never dropped while a UART frame was on the line"
    assert int(dut.drv_aux_lvl.value) == 1, "READY not re-asserted when idle"


@cocotb.test()
async def test_spi_master_rdy_keeps_mode0(dut):
    """spi_master_rdy: no transaction while READY is low; standard mode-0
    frames (MSB first, CS-framed) once it is high."""
    from test_engine import SpiResponder

    dut._log.info("spi_master_rdy (mode 0 unchanged)")
    BP = 6
    words, cfg, model = await load_and_start(dut, "spi_master_rdy", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups |= 1 << cfg["map"]["AUX"]

    din_vp = cfg["map"]["DIN"]
    ain_vp = cfg["map"]["AIN"]
    peer = SpiResponder([0x11, 0x22])

    sent = [0xA5, 0x3C]
    for b in sent:
        await host_tx_push(dut, model, b)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)

    async def tick_world(ready):
        raw = world.compute_raw()
        wire = ((raw >> cfg["map"]["DATA"]) & 1,
                (raw >> cfg["map"]["CLK"]) & 1,
                (raw >> cfg["map"]["AUX"]) & 1)
        peer.tick(wire)
        ext = (peer.miso_bit << din_vp) if din_vp < 19 else 0
        ext |= (ready << ain_vp) if ain_vp < 19 else 0
        await sim.step(ext=ext)

    # READY low: the master must not clock.
    for _ in range(120):
        await tick_world(0)
    assert peer.rx == [], f"clocked with READY low: {peer.rx}"

    # READY high: two standard frames.
    for _ in range(2 * 14 * BP + 160):
        await tick_world(1)
    assert peer.rx == sent, f"peer received {[hex(v) for v in peer.rx]}"
    assert list(model.rx) == [0x11, 0x22], (
        f"engine received {[hex(v) for v in model.rx]}")

# --------------------------------------------------------------------------
# SPI slave (engine as the receiver) — the missing role
#
# The engine waits on the external master's SCLK edges and samples MOSI one
# bit at a time. This is a real mode-0 slave receiver: CS-framed, MSB first.
# --------------------------------------------------------------------------

@cocotb.test()
async def test_spi_slave_cosim(dut):
    """Mode-0 slave: a behavioural master clocks two bytes in; the engine
    queues them, cycle-exact against golden.py."""
    dut._log.info("spi_slave co-sim start")
    BP = 16
    words, cfg, model = await load_and_start(dut, "spi_slave", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)

    din = cfg["map"]["DIN"]      # MOSI
    cin = cfg["map"]["CIN"]      # SCLK
    ain = cfg["map"]["AIN"]      # CS

    await engine_start(dut, model)
    sim = CoSim(dut, world, model)

    HALF = 10                    # cycles per SCLK half period

    async def frame(byte):
        # CS low, settle, then 8 bits MSB first, then CS high
        for _ in range(HALF):
            await sim.step(ext=0)
        for k in range(7, -1, -1):
            mosi = (byte >> k) & 1
            lo = (mosi << din) | (0 << cin) | (0 << ain)
            hi = lo | (1 << cin)
            for _ in range(HALF):
                await sim.step(ext=lo)
            for _ in range(HALF):
                await sim.step(ext=hi)
        for _ in range(2 * HALF):
            await sim.step(ext=(1 << ain))

    sent = [0xA5, 0x3C]
    for b in sent:
        await frame(b)

    assert list(model.rx) == sent, (
        f"engine received {[hex(v) for v in model.rx]}, sent "
        f"{[hex(v) for v in sent]}")
    assert int(dut.rx_count.value) == len(sent)
