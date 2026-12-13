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
CPU_IDLE = 1 << CPU_CS                    # CS high
CPU_HALF = 8                              # SCLK half period: 3.75 MHz
UART_BP = 16                              # the sink engine in test 1


def ready(sim):
    """READY is vpin 13, i.e. uo_out[2] (pe_top: `uo_out_r[vp-11]`)."""
    return (sim.uo >> (CPU_READY - 11)) & 1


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
    dut._log.info("READY low after 8 frames, as expected")

    for _ in range(8):                        # drain through the host bus
        await spi_xfer(sim, 0x1A, read=True, ext_in=CPU_IDLE)

    await cpu_frame(sim, 0x77)                # one more frame re-evaluates it
    for _ in range(40):
        await sim.step(ext_in=CPU_IDLE)
    assert ready(sim) == 1, (
        "READY did not come back after the FIFO was drained and a frame "
        "completed")
    dut._log.info("READY high again after the drain plus one frame")
