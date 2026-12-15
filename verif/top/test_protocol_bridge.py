# SPDX-License-Identifier: Apache-2.0
"""
test_protocol_bridge.py — protocol-to-protocol translation through the
on-chip 4x4 bridge, with the host out of the byte path.

Coverage:
  * UART RX -> SPI master TX (modes 0..3)
  * SPI master RX -> UART TX (modes 0..3)
  * external SPI master -> SPI slave (modes 0..3) -> UART TX
  * UART <-> I2C master (bidirectional, with target clock stretch)
  * SPI slave (modes 0..3) <-> I2C master <-> SPI master (modes 0..3)

The host SPI bus is used only to load programs/routes and start engines.
Every byte crossing a protocol wire is checked against an independent
behavioural peer or waveform decoder written from the bus specification.
"""

import cocotb

from harness_top import (bring_up, decode_uart, load_engine, spi_xfer,
                         start_engine, uart_wave)


class SpiModePeer:
    """CPOL/CPHA-parameterised full-duplex SPI peer (from the bus spec)."""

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
            if leading if self.cpha == 0 else trailing:
                self.mosi_sh = (self.mosi_sh << 1) | mosi
                self.bit_i += 1
                if self.bit_i == 8:
                    self.rx.append(self.mosi_sh & 0xFF)
            if trailing if self.cpha == 0 else leading:
                self._present(self.bit_i)
        self.prev_clk = clk
        self.prev_cs = cs


class I2cTarget:
    """Minimal open-drain I2C target: address 0x50, write ACK, read byte,
    optional clock stretch on the address ACK.  Copied from the engine
    bench's spec-level model (test_engine.py::I2cSlave)."""

    ADDR_W, ADDR_R = 0x50, 0x51

    def __init__(self, read_byte, stretch_cycles=0):
        self.read_byte = read_byte
        self.stretch_cycles = stretch_cycles
        self.pull_sda = False
        self.pull_scl = False
        self.stretch_done = 0
        self.started = False
        self.prev_sda = 1
        self.prev_scl = 1
        self.bits = []
        self.rx_bytes = []
        self.mode = None
        self.await_ack = False
        self.ack_clock = 0
        self.tx_bit_i = 0

    def tick(self, wire):
        sda, scl = wire
        if self.prev_scl == 1 and scl == 1 and self.prev_sda == 1 and sda == 0:
            self.started = True
            self.bits = []
            self.mode = None
            self.tx_bit_i = 0
            self.pull_sda = False
        if self.prev_scl == 1 and scl == 1 and self.prev_sda == 0 and sda == 1:
            self.started = False
            self.pull_sda = False

        if self.started:
            if self.prev_scl == 0 and scl == 1:
                if not (self.ack_clock or self.await_ack):
                    self.bits.append(sda)
                    if len(self.bits) == 8:
                        b = 0
                        for bit in self.bits:
                            b = (b << 1) | bit
                        self.rx_bytes.append(b)
                        self.bits = []
                        if self.mode is None:
                            if (b >> 1) == self.ADDR_W:
                                self.mode = 'W' if (b & 1) == 0 else 'R'
                                self._begin_ack()
                            else:
                                self.mode = 'X'
                        elif self.mode == 'W':
                            self._begin_ack()

            if self.prev_scl == 1 and scl == 0:
                if self.await_ack:
                    self.pull_sda = True
                    self.await_ack = False
                    self.ack_clock = 1
                elif self.ack_clock:
                    self.ack_clock -= 1
                    if self.ack_clock == 0:
                        self.pull_sda = False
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
                        self.pull_sda = False

        if self.pull_scl:
            if scl == 0:
                self.stretch_cycles -= 1
                if self.stretch_cycles <= 0:
                    self.pull_scl = False
        self.prev_sda = sda
        self.prev_scl = scl

    def _begin_ack(self):
        self.await_ack = True
        self.tx_bit_i = 0


def term_level(sim, vp, ext_uio):
    """Resolved level on a bidirectional push-pull vpin (5..12)."""
    idx = vp - 5
    if (sim.uio_oe >> idx) & 1:
        return (sim.uio_out >> idx) & 1
    return (ext_uio >> idx) & 1


def open_drain_level(sim, vp, ext_uio):
    """Resolved open-drain level: only an engine driving 0 pulls low."""
    idx = vp - 5
    if ((sim.uio_oe >> idx) & 1) and ((sim.uio_out >> idx) & 1) == 0:
        return 0
    return (ext_uio >> idx) & 1


# ---------------------------------------------------------------- waveforms
def spi_frame_masks(byte, cpol, half, cs_vp, sclk_vp, mosi_vp,
                    setup=3, hold=2, gap=4):
    """External SPI master waveform for one byte, any CPOL/CPHA.

    Four half-period phases per bit hold MOSI stable at the leading edge
    (CPHA=0 capture) and the trailing edge (CPHA=1 capture).  Ends with CS
    high and clock idle, so concatenating frames and holding the last mask
    is a clean idle bus.
    """
    out = []

    def add(n, mosi, clk, cs):
        mask = ((cs & 1) << cs_vp) | ((clk & 1) << sclk_vp) | \
               ((mosi & 1) << mosi_vp)
        out.extend([mask] * n)

    add(setup * half, 0, cpol, 0)          # CS low setup
    for k in range(7, -1, -1):
        bit = (byte >> k) & 1
        add(half, bit, cpol, 0)
        add(half, bit, 1 - cpol, 0)        # leading edge
        add(half, bit, 1 - cpol, 0)
        add(half, bit, cpol, 0)            # trailing edge
    add(hold * half, 0, cpol, 0)
    add(gap * half, 0, cpol, 1)            # CS high idle
    return out


def uart_mask_wave(byte, bp, vp):
    """Leading idle, 8N1 frame and trailing idle on virtual pin `vp`."""
    idle = [1 << vp] * (2 * bp)
    wave = [((lvl & 1) << vp) for lvl in uart_wave(byte, bp)]
    return idle + wave + [1 << vp] * (4 * bp)


# ----------------------------------------------------- SPI master <-> UART
async def _run_spi_master_to_uart(dut, cpol, cpha):
    """Engine 0 SPI master RX -> bridge -> engine 1 UART TX."""
    mode = (cpol << 1) | cpha
    dut._log.info("bridge SPI master mode%d RX -> UART TX", mode)
    sim = await bring_up(dut)
    peer = SpiModePeer(cpol, cpha, [0x3C])
    state = {"ext_uio": 0}
    DATA_VP, CLK_VP, CS_VP, MISO_VP = 5, 6, 7, 4
    cs_pullup = 1 << (CS_VP - 5)

    def ext_hook(s, ext_in, ext_uio, loopback):
        eu = cs_pullup
        state["ext_uio"] = eu
        ei = (peer.miso_bit << MISO_VP)
        return ei, eu, loopback

    def after_step(s):
        eu = state["ext_uio"]
        peer.tick((term_level(s, DATA_VP, eu),
                   term_level(s, CLK_VP, eu),
                   term_level(s, CS_VP, eu)))

    sim.ext_in_fn = ext_hook
    sim.on_step = after_step

    await load_engine(sim, 0, f"spi_master_mode{mode}", bp=16,
                      maps={"DATA": DATA_VP, "CLK": CLK_VP, "AUX": CS_VP,
                            "DIN": MISO_VP, "CIN": 31, "AIN": 31})
    await load_engine(sim, 1, "uart_tx", bp=16,
                      maps={"DATA": 8, "CLK": 31, "AUX": 31,
                            "DIN": 31, "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x08, 0x80 | 1)       # source 0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01)           # enable source 0
    await spi_xfer(sim, 0x19, 0xA5)           # engine 0 TX byte -> MOSI
    await start_engine(sim, 1)
    await start_engine(sim, 0)

    guard = 80 * 8 * 16 + 1500
    for _ in range(guard):
        await sim.step()
        if peer.rx == [0xA5] and \
                decode_uart(sim.uart_log, 16)[:1] == [0x3C]:
            break
        if len(peer.rx) > 1:
            break

    assert peer.frames == 1, f"mode {mode}: {peer.frames} SPI frames"
    assert peer.rx == [0xA5], (
        f"mode {mode}: SPI peer captured {[hex(b) for b in peer.rx]}")
    frames = decode_uart(sim.uart_log, 16)
    assert frames[:1] == [0x3C], (
        f"mode {mode}: UART decoded {[hex(b) for b in frames[:4]]}")


@cocotb.test()
async def test_bridge_spi_master_mode0_to_uart(dut):
    await _run_spi_master_to_uart(dut, 0, 0)


@cocotb.test()
async def test_bridge_spi_master_mode1_to_uart(dut):
    await _run_spi_master_to_uart(dut, 0, 1)


@cocotb.test()
async def test_bridge_spi_master_mode2_to_uart(dut):
    await _run_spi_master_to_uart(dut, 1, 0)


@cocotb.test()
async def test_bridge_spi_master_mode3_to_uart(dut):
    await _run_spi_master_to_uart(dut, 1, 1)


async def _run_uart_to_spi_master(dut, cpol, cpha):
    """Engine 1 UART RX -> bridge -> engine 0 SPI master TX."""
    mode = (cpol << 1) | cpha
    dut._log.info("bridge UART RX -> SPI master mode%d TX", mode)
    sim = await bring_up(dut)
    peer = SpiModePeer(cpol, cpha, [0x5A])
    stim = uart_mask_wave(0x77, 64, 3)
    state = {"ext_uio": 0, "idx": 0, "active": False}
    DATA_VP, CLK_VP, CS_VP, MISO_VP = 5, 6, 7, 4
    cs_pullup = 1 << (CS_VP - 5)
    idle_uart = 1 << 3

    def ext_hook(s, ext_in, ext_uio, loopback):
        eu = cs_pullup
        state["ext_uio"] = eu
        idx = state["idx"]
        if state["active"] and idx < len(stim):
            um = stim[idx]
        else:
            um = idle_uart
        return um | (peer.miso_bit << MISO_VP), eu, loopback

    def after_step(s):
        eu = state["ext_uio"]
        peer.tick((term_level(s, DATA_VP, eu),
                   term_level(s, CLK_VP, eu),
                   term_level(s, CS_VP, eu)))
        if state["active"] and state["idx"] < len(stim):
            state["idx"] += 1

    sim.ext_in_fn = ext_hook
    sim.on_step = after_step

    await load_engine(sim, 0, f"spi_master_mode{mode}", bp=16,
                      maps={"DATA": DATA_VP, "CLK": CLK_VP, "AUX": CS_VP,
                            "DIN": MISO_VP, "CIN": 31, "AIN": 31})
    await load_engine(sim, 1, "uart_rx", bp=64,
                      maps={"DATA": 31, "CLK": 31, "AUX": 31,
                            "DIN": 3, "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x09, 0x80 | 0)       # source 1 -> dest 0
    await spi_xfer(sim, 0x07, 0x02)           # enable source 1
    await start_engine(sim, 0)
    await start_engine(sim, 1)
    state["active"] = True

    guard = 80 * 8 * 16 + 1500
    for _ in range(guard):
        await sim.step()
        if peer.rx == [0x77]:
            break
        if len(peer.rx) > 1:
            break
    for _ in range(80):                       # let the master finish RX FIFO
        await sim.step()

    assert peer.frames == 1, f"mode {mode}: {peer.frames} SPI frames"
    assert peer.rx == [0x77], (
        f"mode {mode}: SPI peer captured {[hex(b) for b in peer.rx]}")
    # Engine RX_STATUS: {head[15:8], 2'b0, count[5:1], full[0]}.
    st = await spi_xfer(sim, 0x1C, read=True, ext_in=idle_uart)
    cnt = (st >> 1) & 0x1F
    assert cnt == 1, f"mode {mode}: engine 0 RX count {cnt} (st={st:#x})"
    got = await spi_xfer(sim, 0x1A, read=True, ext_in=idle_uart)
    assert (got & 0xFF) == 0x5A, (
        f"mode {mode}: engine 0 received {got & 0xFF:#x}, expected 0x5a")


@cocotb.test()
async def test_bridge_uart_to_spi_master_mode0(dut):
    await _run_uart_to_spi_master(dut, 0, 0)


@cocotb.test()
async def test_bridge_uart_to_spi_master_mode1(dut):
    await _run_uart_to_spi_master(dut, 0, 1)


@cocotb.test()
async def test_bridge_uart_to_spi_master_mode2(dut):
    await _run_uart_to_spi_master(dut, 1, 0)


@cocotb.test()
async def test_bridge_uart_to_spi_master_mode3(dut):
    await _run_uart_to_spi_master(dut, 1, 1)


# ------------------------------------------------------ SPI slave -> UART
async def _run_spi_slave_to_uart(dut, cpol, cpha):
    mode = (cpol << 1) | cpha
    dut._log.info("bridge external SPI mode%d -> slave RX -> UART TX", mode)
    sim = await bring_up(dut)
    HALF = 24
    CS_VP, SCLK_VP, MOSI_VP = 1, 2, 3
    idle_mask = (1 << CS_VP) | (cpol << SCLK_VP)
    sent = [0xA5, 0x3C]
    stim = [idle_mask] * (4 * HALF)
    for b in sent:
        stim += spi_frame_masks(b, cpol, HALF, CS_VP, SCLK_VP, MOSI_VP)
    stim += [idle_mask] * (20 * HALF)

    state = {"mask": idle_mask}

    def ext_hook(s, ext_in, ext_uio, loopback):
        return state["mask"], 0, loopback

    sim.ext_in_fn = ext_hook

    await load_engine(sim, 0, f"spi_slave_mode{mode}", bp=16,
                      maps={"DATA": 31, "CLK": 31, "AUX": 31,
                            "DIN": MOSI_VP, "CIN": SCLK_VP,
                            "AIN": CS_VP})
    await load_engine(sim, 1, "uart_tx", bp=16,
                      maps={"DATA": 8, "CLK": 31, "AUX": 31,
                            "DIN": 31, "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x08, 0x80 | 1)       # source 0 -> dest 1
    await spi_xfer(sim, 0x07, 0x01)           # enable source 0
    await start_engine(sim, 1)
    await start_engine(sim, 0)

    for mask in stim:
        state["mask"] = mask
        await sim.step()

    frames = decode_uart(sim.uart_log, 16)
    assert frames[:len(sent)] == sent, (
        f"mode {mode}: UART decoded {[hex(b) for b in frames[:4]]}, "
        f"expected {[hex(b) for b in sent]}")


@cocotb.test()
async def test_bridge_spi_slave_mode0_to_uart(dut):
    await _run_spi_slave_to_uart(dut, 0, 0)


@cocotb.test()
async def test_bridge_spi_slave_mode1_to_uart(dut):
    await _run_spi_slave_to_uart(dut, 0, 1)


@cocotb.test()
async def test_bridge_spi_slave_mode2_to_uart(dut):
    await _run_spi_slave_to_uart(dut, 1, 0)


@cocotb.test()
async def test_bridge_spi_slave_mode3_to_uart(dut):
    await _run_spi_slave_to_uart(dut, 1, 1)


# ------------------------------------------------------- UART <-> I2C
@cocotb.test()
async def test_bridge_uart_i2c_bidirectional(dut):
    """UART RX -> I2C master TX (write), I2C master RX -> UART TX (read)."""
    dut._log.info("bridge UART <-> I2C bidirectional")
    sim = await bring_up(dut)
    target = I2cTarget(read_byte=0x5A, stretch_cycles=3)
    stim = uart_mask_wave(0x77, 64, 3) + [1 << 3] * 3000
    state = {"ext_uio": 0b11, "idx": 0, "active": False}
    SDA_VP, SCL_VP = 5, 6
    stretched = {"cycles": 0}

    def ext_hook(s, ext_in, ext_uio, loopback):
        eu = (0 if target.pull_sda else 1 << 0) | \
             (0 if target.pull_scl else 1 << 1)
        state["ext_uio"] = eu
        idx = state["idx"]
        if state["active"] and idx < len(stim):
            ei = stim[idx]
        else:
            ei = 1 << 3
        return ei, eu, loopback

    def after_step(s):
        eu = state["ext_uio"]
        sda = open_drain_level(s, SDA_VP, eu)
        scl = open_drain_level(s, SCL_VP, eu)
        target.tick((sda, scl))
        if target.pull_scl:
            stretched["cycles"] += 1
        if state["active"] and state["idx"] < len(stim):
            state["idx"] += 1

    sim.ext_in_fn = ext_hook
    sim.on_step = after_step

    await load_engine(sim, 0, "uart_tx", bp=16,
                      maps={"DATA": 8, "CLK": 31, "AUX": 31,
                            "DIN": 31, "CIN": 31, "AIN": 31})
    await load_engine(sim, 1, "uart_rx", bp=64,
                      maps={"DATA": 31, "CLK": 31, "AUX": 31,
                            "DIN": 3, "CIN": 31, "AIN": 31})
    await load_engine(sim, 2, "i2c_master", bp=24,
                      maps={"DATA": SDA_VP, "CLK": SCL_VP, "AUX": 31,
                            "DIN": SDA_VP, "CIN": SCL_VP, "AIN": 31})
    await spi_xfer(sim, 0x0C, (1 << SDA_VP) | (1 << SCL_VP))
    await spi_xfer(sim, 0x09, 0x80 | 2)       # source 1 -> dest 2
    await spi_xfer(sim, 0x0A, 0x80 | 0)       # source 2 -> dest 0
    await spi_xfer(sim, 0x07, 0x06)           # enable sources 1 and 2
    for eng in (0, 1, 2):
        await start_engine(sim, eng)
    state["active"] = True

    guard = 5000
    for _ in range(guard):
        await sim.step()
        frames = decode_uart(sim.uart_log, 16)
        if len(target.rx_bytes) >= 2 and 0x5A in frames:
            break
    for _ in range(100):
        await sim.step()

    frames = decode_uart(sim.uart_log, 16)
    assert target.rx_bytes[:2] == [0xA0, 0x77], (
        f"I2C target captured {[hex(b) for b in target.rx_bytes]}")
    assert frames[:1] == [0x5A], (
        f"UART decoded {[hex(b) for b in frames[:4]]}, expected [5a]")
    assert stretched["cycles"] > 0, "scripted I2C clock stretch never fired"


# ------------------------------------------------------- SPI <-> I2C
async def _run_spi_i2c_bridge(dut, cpol, cpha):
    """External SPI master -> slave mode X -> bridge -> I2C master -> target,
    then target read byte -> bridge -> SPI master mode X -> external peer."""
    mode = (cpol << 1) | cpha
    dut._log.info("bridge SPI mode%d <-> I2C", mode)
    sim = await bring_up(dut)
    HALF = 24
    SLV_CS, SLV_SCLK, SLV_MOSI = 1, 2, 3
    MISO_VP = 4
    SDA_VP, SCL_VP = 5, 6
    SPI_DATA, SPI_CLK, SPI_CS = 8, 9, 10      # engine 2 master outputs
    idle_slv = (1 << SLV_CS) | (cpol << SLV_SCLK)
    stim = [idle_slv] * (4 * HALF)
    stim += spi_frame_masks(0x77, cpol, HALF, SLV_CS, SLV_SCLK, SLV_MOSI)
    stim += [idle_slv] * (20 * HALF)

    peer = SpiModePeer(cpol, cpha, [0xEE])
    target = I2cTarget(read_byte=0x5A, stretch_cycles=2)
    state = {"ext_uio": 0, "idx": 0, "active": False, "mask": idle_slv}
    stretched = {"cycles": 0}

    def ext_hook(s, ext_in, ext_uio, loopback):
        eu = (1 << (SPI_CS - 5)) | \
             (0 if target.pull_sda else 1 << 0) | \
             (0 if target.pull_scl else 1 << 1) | \
             (((cpol if not state["active"] else cpol) & 1) << (SPI_CLK - 5))
        # engine 2 drives CLK itself once its program executes SET_PINS;
        # before that the uio input bit supplies the CPOL idle level.
        state["ext_uio"] = eu
        if state["active"] and state["idx"] < len(stim):
            mask = stim[state["idx"]]
        else:
            mask = idle_slv
        ei = mask | (peer.miso_bit << MISO_VP)
        return ei, eu, loopback

    def after_step(s):
        eu = state["ext_uio"]
        sda = open_drain_level(s, SDA_VP, eu)
        scl = open_drain_level(s, SCL_VP, eu)
        target.tick((sda, scl))
        if target.pull_scl:
            stretched["cycles"] += 1
        peer.tick((term_level(s, SPI_DATA, eu),
                   term_level(s, SPI_CLK, eu),
                   term_level(s, SPI_CS, eu)))
        if state["active"] and state["idx"] < len(stim):
            state["idx"] += 1

    sim.ext_in_fn = ext_hook
    sim.on_step = after_step

    await load_engine(sim, 0, f"spi_slave_mode{mode}", bp=16,
                      maps={"DATA": 31, "CLK": 31, "AUX": 31,
                            "DIN": SLV_MOSI, "CIN": SLV_SCLK,
                            "AIN": SLV_CS})
    await load_engine(sim, 1, "i2c_master", bp=24,
                      maps={"DATA": SDA_VP, "CLK": SCL_VP, "AUX": 31,
                            "DIN": SDA_VP, "CIN": SCL_VP, "AIN": 31})
    await load_engine(sim, 2, f"spi_master_mode{mode}", bp=16,
                      maps={"DATA": SPI_DATA, "CLK": SPI_CLK,
                            "AUX": SPI_CS, "DIN": MISO_VP,
                            "CIN": 31, "AIN": 31})
    await spi_xfer(sim, 0x0C, (1 << SDA_VP) | (1 << SCL_VP))
    await spi_xfer(sim, 0x08, 0x80 | 1)       # source 0 (SPI slave) -> dest 1
    await spi_xfer(sim, 0x09, 0x80 | 2)       # source 1 (I2C master) -> dest 2
    await spi_xfer(sim, 0x07, 0x03)           # enable sources 0 and 1
    for eng in (2, 1, 0):
        await start_engine(sim, eng)
    state["active"] = True

    guard = 8000
    for _ in range(guard):
        await sim.step()
        if peer.rx == [0x5A] and len(target.rx_bytes) >= 2:
            break
        if len(peer.rx) > 1:
            break
    for _ in range(160):
        await sim.step()

    assert target.rx_bytes[:2] == [0xA0, 0x77], (
        f"mode {mode}: I2C target captured "
        f"{[hex(b) for b in target.rx_bytes[:4]]}")
    assert peer.frames == 1, f"mode {mode}: SPI master {peer.frames} frames"
    assert peer.rx == [0x5A], (
        f"mode {mode}: SPI master sent {[hex(b) for b in peer.rx]}, "
        f"expected [5a]")
    # Engine 2's RX FIFO holds the peer's MISO byte for this frame.
    base = 0x10 + 0x10 * 2
    st = await spi_xfer(sim, base + 0xC, read=True, ext_in=idle_slv)
    cnt = (st >> 1) & 0x1F
    assert cnt == 1, f"mode {mode}: engine 2 RX count {cnt} (st={st:#x})"
    got = await spi_xfer(sim, base + 0xA, read=True, ext_in=idle_slv)
    assert (got & 0xFF) == 0xEE, (
        f"mode {mode}: engine 2 RX got {got & 0xFF:#x}, expected 0xee")


@cocotb.test()
async def test_bridge_spi_i2c_mode0(dut):
    await _run_spi_i2c_bridge(dut, 0, 0)


@cocotb.test()
async def test_bridge_spi_i2c_mode1(dut):
    await _run_spi_i2c_bridge(dut, 0, 1)


@cocotb.test()
async def test_bridge_spi_i2c_mode2(dut):
    await _run_spi_i2c_bridge(dut, 1, 0)


@cocotb.test()
async def test_bridge_spi_i2c_mode3(dut):
    await _run_spi_i2c_bridge(dut, 1, 1)
