# SPDX-License-Identifier: Apache-2.0
"""
test_top.py — chip-top suites: host SPI, register file, loader, host FIFOs,
the 4x4 bridge, and the zero-host SPI-UART bridge demo.

The checks are wire-level: the UART frames are decoded from the pin, the
RX bytes are compared to the values that were actually driven on the wire,
and the bridge is exercised without the host touching the byte path.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

from harness_top import (TopSim, decode_uart, load_engine, spi_xfer,
                         start_engine, uart_wave)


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


def host_rx_count(status):
    return status & 0x1F


@cocotb.test()
async def test_top_id_and_registers(dut):
    """The host bus reads the ID and round-trips a control register."""
    dut._log.info("top ID/register test")
    sim = await bring_up(dut)

    ident = await spi_xfer(sim, 0x00, read=True)
    assert ident == 0x50450001, f"ID read {ident:#010x}"

    await spi_xfer(sim, 0x07, 0x5)
    rb = await spi_xfer(sim, 0x07, read=True)
    assert (rb & 0xF) == 0x5, f"BRIDGE_EN readback {rb:#x}"

    await spi_xfer(sim, 0x0B, 0x83)          # route 3 -> dest 3, valid
    rb = await spi_xfer(sim, 0x0B, read=True)
    assert (rb & 0xFF) == 0x83, f"ROUTE3 readback {rb:#x}"


@cocotb.test()
async def test_crc_hi_config_roundtrip(dut):
    """Engine +0x0 is the 32-bit packed CRC-32 high half
    {CRC_RESID[31:16], CRC_POLY[31:16]}; verify per-engine isolation and
    that the low halves remain 16-bit readbacks."""
    dut._log.info("top CRC_HI config roundtrip")
    sim = await bring_up(dut)
    packed = {0x10: 0x340BEDB8, 0x20: 0x12345678, 0x30: 0xCAFEBABE}
    for addr, val in packed.items():
        await spi_xfer(sim, addr, val)
    for addr, val in packed.items():
        rb = await spi_xfer(sim, addr, read=True)
        assert rb == val, f"CRC_HI[{addr:#04x}] read {rb:#010x} != {val:#010x}"

    await spi_xfer(sim, 0x15, 0x8320)      # engine 0 CRC_POLY low
    await spi_xfer(sim, 0x18, 0xC6D9)      # engine 0 CRC_RESID low
    assert (await spi_xfer(sim, 0x15, read=True)) == 0x8320
    assert (await spi_xfer(sim, 0x18, read=True)) == 0xC6D9


@cocotb.test()
async def test_uart_tx_from_engine_fifo(dut):
    """Load uart_tx, push a byte into the engine TX FIFO, decode the wire."""
    dut._log.info("top UART TX test")
    sim = await bring_up(dut)
    idle = 1 << 3                     # vpin 3 (ui_in[6]) idles high

    await load_engine(sim, 0, "uart_tx", bp=16, ext_in=idle)
    await spi_xfer(sim, 0x19, 0xA7, ext_in=idle)   # engine 0 TX_DATA
    await start_engine(sim, 0, ext_in=idle)

    for _ in range(24 * 16):
        await sim.step(ext_in=idle)

    frames = decode_uart(sim.uart_log, 16)
    assert frames[:1] == [0xA7], (
        f"decoded UART frames {[hex(f) for f in frames]}")


@cocotb.test()
async def test_bridge_host_tx_to_uart(dut):
    """HOST_TX -> engine 0 TX, with the host out of the byte path."""
    dut._log.info("top bridge host TX -> UART test")
    sim = await bring_up(dut)
    idle = 1 << 3

    await load_engine(sim, 0, "uart_tx", bp=16, ext_in=idle)
    await spi_xfer(sim, 0x0B, 0x80, ext_in=idle)   # route 3 -> dest 0
    await spi_xfer(sim, 0x07, 0x08, ext_in=idle)   # enable source 3
    await start_engine(sim, 0, ext_in=idle)

    for b in (0x11, 0x22, 0x33):
        await spi_xfer(sim, 0x03, b, ext_in=idle)

    for _ in range(48 * 16):
        await sim.step(ext_in=idle)

    frames = decode_uart(sim.uart_log, 16)
    assert frames[:3] == [0x11, 0x22, 0x33], (
        f"decoded UART frames {[hex(f) for f in frames]}")


@cocotb.test()
async def test_bridge_uart_rx_to_host(dut):
    """Drive UART frames on vpin 3; engine 1 receives, bridge -> HOST_RX."""
    dut._log.info("top bridge UART RX -> host test")
    sim = await bring_up(dut)
    idle = 1 << 3

    await load_engine(sim, 1, "uart_rx", bp=64, ext_in=idle)
    await spi_xfer(sim, 0x09, 0x83, ext_in=idle)   # route 1 -> dest 3
    await spi_xfer(sim, 0x07, 0x02, ext_in=idle)   # enable source 1
    await start_engine(sim, 1, ext_in=idle)

    wave = ([1] * (4 * 64) + uart_wave(0x3C, 64) + [1] * (2 * 64) +
            uart_wave(0xC3, 64) + [1] * (6 * 64))
    for lvl in wave:
        await sim.step(ext_in=(lvl << 3))

    got = []
    for _ in range(6):
        st = await spi_xfer(sim, 0x06, read=True, ext_in=idle)
        if host_rx_count(st) == 0:
            break
        got.append((await spi_xfer(sim, 0x04, read=True, ext_in=idle)) & 0xFF)

    assert got == [0x3C, 0xC3], f"host received {[hex(b) for b in got]}"


@cocotb.test()
async def test_spi_uart_zero_host_bridge(dut):
    """Host SPI -> E0 UART TX -> wire -> E1 UART RX -> host SPI, twice."""
    dut._log.info("zero-host SPI<->UART bridge test")
    sim = await bring_up(dut)
    idle = 1 << 3

    await load_engine(sim, 0, "uart_tx", bp=64, ext_in=idle)
    await load_engine(sim, 1, "uart_rx", bp=64, ext_in=idle)

    await spi_xfer(sim, 0x0B, 0x80, ext_in=idle)   # route 3 -> dest 0
    await spi_xfer(sim, 0x09, 0x83, ext_in=idle)   # route 1 -> dest 3
    await spi_xfer(sim, 0x07, 0x0A, ext_in=idle)   # enable 3 and 1
    await start_engine(sim, 0, ext_in=idle)
    await start_engine(sim, 1, ext_in=idle)

    for b in (0x5A, 0xA5, 0x00):
        await spi_xfer(sim, 0x03, b, ext_in=idle, loopback=True)

    for _ in range(70 * 64):
        await sim.step(loopback=True)

    got = []
    for _ in range(6):
        st = await spi_xfer(sim, 0x06, read=True, loopback=True)
        if host_rx_count(st) == 0:
            break
        got.append((await spi_xfer(sim, 0x04, read=True,
                                   loopback=True)) & 0xFF)

    assert got == [0x5A, 0xA5, 0x00], (
        f"zero-host loopback received {[hex(b) for b in got]}")

# ---------------------------------------------------------------- F65 regression
# The host FIFO pointers are $clog2(HOST_DEPTH) wide; before F65 they were four
# bits into eight-entry arrays, so the 17th operation aliased. Both tests move
# more than 16 bytes through one host FIFO and check the ORDER, which is what a
# wrapping pointer corrupts.


@cocotb.test()
async def test_host_tx_fifo_wraps_without_reordering(dut):
    """24 bytes through HOST_TX -> engine 0 UART: order is preserved."""
    dut._log.info("top host TX FIFO wrap test")
    sim = await bring_up(dut)
    idle = 1 << 3

    await load_engine(sim, 0, "uart_tx", bp=16, ext_in=idle)
    await spi_xfer(sim, 0x0B, 0x80, ext_in=idle)   # route 3 -> dest 0
    await spi_xfer(sim, 0x07, 0x08, ext_in=idle)   # enable source 3
    await start_engine(sim, 0, ext_in=idle)

    sent = [0x30 + i for i in range(24)]
    for b in sent:
        for _ in range(4000):                      # wait for HOST_TX room
            st = await spi_xfer(sim, 0x05, read=True, ext_in=idle)
            if (st & 0x01) == 0:                   # full bit is [0]
                break
            await sim.step(ext_in=idle)
        await spi_xfer(sim, 0x03, b, ext_in=idle)
        for _ in range(4):
            await sim.step(ext_in=idle)

    for _ in range(24 * 12 * 16 + 4000):
        await sim.step(ext_in=idle)

    frames = decode_uart(sim.uart_log, 16)
    assert frames[:len(sent)] == sent, (
        f"host TX FIFO order broken after the wrap: "
        f"{[hex(f) for f in frames[:len(sent)]]}")


@cocotb.test()
async def test_host_rx_fifo_wraps_without_reordering(dut):
    """20 received bytes -> bridge -> HOST_RX, popped as they arrive."""
    dut._log.info("top host RX FIFO wrap test")
    sim = await bring_up(dut)
    idle = 1 << 3

    await load_engine(sim, 1, "uart_rx", bp=64, ext_in=idle)
    await spi_xfer(sim, 0x09, 0x83, ext_in=idle)   # route 1 -> dest 3
    await spi_xfer(sim, 0x07, 0x02, ext_in=idle)   # enable source 1
    await start_engine(sim, 1, ext_in=idle)

    sent = [0x40 + i for i in range(20)]
    got = []
    for b in sent:
        wave = [1] * (2 * 64) + uart_wave(b, 64) + [1] * (2 * 64)
        for lvl in wave:
            await sim.step(ext_in=(lvl << 3))
        while True:
            st = await spi_xfer(sim, 0x06, read=True, ext_in=idle)
            if (st & 0x1F) == 0:
                break
            got.append((await spi_xfer(sim, 0x04, read=True,
                                       ext_in=idle)) & 0xFF)

    assert got == sent, (
        f"host RX FIFO order broken after the wrap: {[hex(b) for b in got]}")