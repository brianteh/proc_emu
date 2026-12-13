# SPDX-License-Identifier: Apache-2.0
"""
test_cpu_port.py — the CPU's own byte port (programs/cpu_port.asm).

The host register bus is a control path: 5 bytes of wire per payload byte, so
~94 kB/s once the CPU polls.  cpu_port.asm gives the CPU a mode-0 SPI slave on
engine pins -- 8 wire bits per byte, clocked by the CPU, full duplex, with a
READY output driven from the engine's RX FIFO.

  CPU_CLK  vpin 0 (ui_in[3])      CPU_MOSI vpin 1 (ui_in[4])
  CPU_CS   vpin 2 (ui_in[5])      CPU_MISO vpin 5 (uio[0])
  READY    vpin 13 (uo_out[2], output-only)

Two claims are measured here, not inferred:

  1. both directions in the same frame -- MISO carries what was queued for the
     CPU while the byte the CPU clocked in lands on another engine
     (uart_tx, through the bridge), so the port is a real data path;
  2. READY follows the RX FIFO, as a per-frame signal: it goes low when the
     FIFO fills and comes back high after the FIFO is drained and one more
     frame completes.  It does NOT track host-side pops on its own, which is
     stated in the program header.
"""

import cocotb

from harness_top import bring_up, decode_uart, load_engine, spi_xfer, start_engine

CPU_CLK, CPU_MOSI, CPU_CS = 0, 1, 2       # engine vpins -> ui_in[3..5]
CPU_MISO = 5                              # uio[0]
CPU_READY = 13                            # uo_out[2]
CPU_OVR = 14                              # uo_out[3]
CPU_IDLE = 1 << CPU_CS                    # CS high
CPU_HALF = 8                              # SCLK half period: 3.75 MHz
UART_BP = 16                              # the sink engine in test 1


def ready(sim):
    """READY is vpin 13, i.e. uo_out[2] (pe_top: `uo_out_r[vp-11]`)."""
    return (sim.uo >> (CPU_READY - 11)) & 1


def ovr(sim):
    """OVR is vpin 14, i.e. uo_out[3]: the RX FIFO was full at the last frame."""
    return (sim.uo >> (CPU_OVR - 11)) & 1


async def cpu_frame(sim, mosi, half=CPU_HALF):
    """One mode-0 frame: 8 bits out on MOSI, 8 in on MISO, sampled just after
    the rising edge (where a real master samples, and before the slave
    replaces the bit).  Returns the MISO byte."""
    base = CPU_IDLE & ~(1 << CPU_CS)
    for _ in range(12):                      # CS setup: POP_TX + SHIFT_OUT
        await sim.step(ext_in=base)
    got, sample = 0, 3
    for k in range(7, -1, -1):
        lo = base | (((mosi >> k) & 1) << CPU_MOSI)
        hi = lo | (1 << CPU_CLK)
        for _ in range(half):
            await sim.step(ext_in=lo)
        for _ in range(sample):
            await sim.step(ext_in=hi)
        got = (got << 1) | ((sim.uio_out >> (CPU_MISO - 5)) & 1)
        for _ in range(half - sample):
            await sim.step(ext_in=hi)
    for _ in range(12):                      # CS high ends the frame
        await sim.step(ext_in=CPU_IDLE)
    return got


@cocotb.test()
async def test_cpu_port_full_duplex(dut):
    """Both directions from one frame: MISO carries queued bytes while the
    clocked-in byte is transmitted by another engine through the bridge."""
    dut._log.info("CPU port: full duplex")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "cpu_port", ext_in=CPU_IDLE)
    await load_engine(sim, 1, "uart_tx", bp=UART_BP, ext_in=CPU_IDLE)
    await spi_xfer(sim, 0x08, 0x80 | 1, ext_in=CPU_IDLE)   # ROUTE0: E0 -> E1
    await spi_xfer(sim, 0x07, 0x01, ext_in=CPU_IDLE)       # source 0 on

    # Bytes the CPU will read back on MISO, queued through the host bus (the
    # bootstrap path) before the frames start.
    for b in (0xC3, 0x3C):
        await spi_xfer(sim, 0x19, b, ext_in=CPU_IDLE)

    for eng in (0, 1):
        await start_engine(sim, eng, ext_in=CPU_IDLE)

    assert ready(sim) == 1, "READY should be high with an empty RX FIFO"

    cycles0 = sim.cycle
    miso = [await cpu_frame(sim, 0xA5), await cpu_frame(sim, 0x5A)]
    per_frame = (sim.cycle - cycles0) / 2

    for _ in range(24 * UART_BP):
        await sim.step(ext_in=CPU_IDLE)

    uart = decode_uart(sim.uart_log, UART_BP)
    dut._log.info("MISO %s  UART %s  %.0f cycles/frame (%.0f kB/s)",
                  [hex(m) for m in miso], [hex(f) for f in uart[:4]],
                  per_frame, 60e6 / per_frame / 1000)
    assert miso == [0xC3, 0x3C], (
        f"MISO carried {[hex(m) for m in miso]}, want ['0xc3', '0x3c']")
    assert uart[:2] == [0xA5, 0x5A], (
        f"the clocked-in bytes reached the UART as "
        f"{[hex(f) for f in uart[:4]]}")
    assert per_frame < 200, (
        f"a frame took {per_frame:.0f} cycles; the port should stay near "
        f"8 x 2 x half = 128 + overhead")


@cocotb.test()
async def test_cpu_port_ready_follows_the_rx_fifo(dut):
    """READY is the pacing signal the CPU needs: low when the engine's RX
    FIFO is full, high again once it has room.  Per-frame semantics: the
    level is computed at the end of a frame, so recovery is measured after
    the drain plus one more frame."""
    dut._log.info("CPU port: READY follows RX_FULL")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "cpu_port", ext_in=CPU_IDLE)
    await start_engine(sim, 0, ext_in=CPU_IDLE)

    # No bridge route: the RX FIFO (8 deep) fills and nothing drains it.
    for i in range(8):
        await cpu_frame(sim, 0x11 + i)
    for _ in range(40):                       # let the frame tail settle
        await sim.step(ext_in=CPU_IDLE)
    st = await spi_xfer(sim, 0x1C, read=True, ext_in=CPU_IDLE)   # RX_STATUS
    # pe_top: {16'd0, head[15:8], 2'd0, count[5:1], full[0]}
    rx_count, rx_full = (st >> 1) & 0x1F, st & 1
    dut._log.info("RX count %d  full %d  READY %d", rx_count, rx_full,
                  ready(sim))
    assert rx_count == 8 and rx_full == 1, (
        f"the RX FIFO holds {rx_count} bytes (full={rx_full}), not 8, so the "
        f"frames did not all reach it")
    assert ready(sim) == 0, "READY stayed high with a full RX FIFO"
    assert ovr(sim) == 1, (
        "OVR did not report the full RX FIFO -- the drop would be invisible")
    dut._log.info("READY low and OVR high after 8 frames, as expected")

    for _ in range(8):                        # drain through the host bus
        await spi_xfer(sim, 0x1A, read=True, ext_in=CPU_IDLE)

    await cpu_frame(sim, 0x77)                # one more frame re-evaluates it
    for _ in range(40):
        await sim.step(ext_in=CPU_IDLE)
    assert ready(sim) == 1, (
        "READY did not come back after the FIFO was drained and a frame "
        "completed")
    assert ovr(sim) == 0, (
        "OVR stayed high after the FIFO had room, so it is not the per-frame "
        "signal it claims to be")
    dut._log.info("READY high, OVR low again after the drain plus one frame")


# ---------------------------------------------------------------------------
# Chip-to-chip ACK: the slave's returned byte, captured by the master.
#
# Both ends of the link are engines on this die with their pins wired
# together by the harness, which is the same topology as two chips on a board:
#
#   eng0 spi_master     MOSI vpin 5, SCLK vpin 6, CS vpin 7, MISO in vpin 8
#   eng1 spi_slave_io   MOSI in 5,  SCLK in 6,  CS in 7,  MISO out vpin 8
#
# No engine may read another's output, so the harness models the wire: every
# uio pin an engine drives is the level the next step's inputs carry.

LINK_MOSI, LINK_CLK, LINK_CS, LINK_MISO = 5, 6, 7, 8
LINK_OK, LINK_NACK = 0xAC, 0xFF


def attach_wire(sim):
    """A PCB wire between the two engines: driven uio pins reach uio_in."""
    sim.wire = 0xFF
    orig = sim.step

    async def step(ext_in=0, ext_uio=None, loopback=False):
        await orig(ext_in, sim.wire, loopback)
        sim.wire = (sim.uio_out & sim.uio_oe) | (~sim.uio_oe & 0xFF)

    sim.step = step


@cocotb.test()
async def test_link_ack_byte(dut):
    """The link acknowledges in band: the slave's returned byte is 0xAC while
    it has room and 0xFF once its RX FIFO is full.  A sender that reads MISO
    therefore learns, per frame, whether the far end took the byte -- the one
    piece of information a local OVR pin cannot give it."""
    dut._log.info("link: in-band ACK byte")
    sim = await bring_up(dut)
    attach_wire(sim)

    await load_engine(sim, 0, "spi_master", bp=96,
                      maps={"DATA": LINK_MOSI, "CLK": LINK_CLK,
                            "AUX": LINK_CS, "DIN": LINK_MISO})
    await load_engine(sim, 1, "spi_slave_io",
                      maps={"DATA": LINK_MISO, "DIN": LINK_MOSI,
                            "CIN": LINK_CLK, "AIN": LINK_CS})

    # The slave's answer for accepted frames: eight copies, one per frame.
    for _ in range(8):
        await spi_xfer(sim, 0x29, LINK_OK)
    # Eight payload bytes; the master's TX FIFO is exactly 8 deep.
    for b in range(1, 9):
        await spi_xfer(sim, 0x19, b)

    # Start the SLAVE first and let it reach its wait-for-CS state: the master
    # sends as soon as it is started (its TX FIFO is already full), and a
    # slave still executing its own START would miss the first frames.
    await start_engine(sim, 1)
    for _ in range(300):
        await sim.step()
    await start_engine(sim, 0)

    async def wait_rx(eng, n, limit=400):
        base = 0x10 + 0x10 * eng
        st = 0
        for _ in range(limit):
            st = await spi_xfer(sim, base + 0xC, read=True)
            if ((st >> 1) & 0x1F) >= n:
                return
        raise AssertionError(
            f"engine {eng}: only {((st >> 1) & 0x1F)} of {n} bytes arrived")

    async def pop_rx(eng, n):
        base = 0x10 + 0x10 * eng
        return [(await spi_xfer(sim, base + 0xA, read=True)) & 0xFF
                for _ in range(n)]

    # Eight frames into an empty slave: the returned byte is the ACK.  The
    # master's RX FIFO is 8 deep, so drain it before the ninth frame.
    await wait_rx(0, 8)
    acks = await pop_rx(0, 8)

    await spi_xfer(sim, 0x19, 0x09)           # the ninth, with the slave full
    await wait_rx(0, 1)
    acks += await pop_rx(0, 1)

    dut._log.info("master captured %s", [hex(a) for a in acks])
    assert acks[:8] == [LINK_OK] * 8, (
        f"the first eight frames were acknowledged with "
        f"{[hex(a) for a in acks[:8]]}, not {hex(LINK_OK)}")
    assert acks[8] == LINK_NACK, (
        f"the frame sent into a full RX FIFO came back {acks[8]:#04x}, not "
        f"{LINK_NACK:#04x}: the ACK does not signal a drop")
