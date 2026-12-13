# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0
#
# Repository gate bench (the Tiny Tapeout flow runs `make -C test`).
#
# The template bench still instantiated `tt_um_protoemu_smoke`, a module that
# no longer exists, so this gate could not even compile. It is retargeted at
# the real chip top and drives the chip's own host SPI port, which is the
# interface every host uses.
#
# Scope on purpose: it checks what answers with no program loaded - the ID
# register and the control/route registers. The engines, the FIFOs and the
# bridge are proven in `verif/` (cycle-exact co-sim against the golden model,
# chip-top suite), which needs the assembler and the build tree and is not
# duplicated here. This bench keeps the TT gate honest and fast (seconds).

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

HALF = 4          # SCLK half period in clk cycles; inside the 3-flop sync
ID_REG = 0x50450001
BRIDGE_EN = 0x07  # low nibble: bridge source enables
ROUTE3 = 0x0B     # value written as 0x80 | dst


class Pins:
    """The three host SPI pins, held between steps."""

    def __init__(self):
        self.cs = 1
        self.sclk = 0
        self.mosi = 0

    def ui(self, ext_in=0):
        return ((self.cs & 1) | ((self.sclk & 1) << 1) |
                ((self.mosi & 1) << 2) | ((ext_in & 0x1F) << 3))


async def step(dut, p, ext_in=0):
    """Drive pins on the falling edge, sample uo_out after the rise."""
    await FallingEdge(dut.clk)
    dut.ui_in.value = p.ui(ext_in)
    await RisingEdge(dut.clk)
    await ReadOnly()
    return int(dut.uo_out.value)


async def idle(dut, p, n=4, ext_in=0):
    for _ in range(n):
        await step(dut, p, ext_in)


async def xfer(dut, p, cmd, data=0, read=False):
    """One 5-byte transaction: {R/W, A[6:0]}, then four big-endian bytes."""
    p.cs, p.sclk, p.mosi = 1, 0, 0
    await idle(dut, p)
    p.cs = 0
    await idle(dut, p)

    payload = [((cmd & 0x7F) | (0x80 if read else 0)) & 0xFF]
    if read:
        payload += [0, 0, 0, 0]
    else:
        v = data & 0xFFFFFFFF
        payload += [(v >> 24) & 0xFF, (v >> 16) & 0xFF,
                    (v >> 8) & 0xFF, v & 0xFF]

    miso = 0
    for bi, b in enumerate(payload):
        for i in range(7, -1, -1):
            p.mosi = (b >> i) & 1
            p.sclk = 0
            await idle(dut, p, HALF)
            p.sclk = 1
            bit = 0
            for k in range(HALF):
                uo = await step(dut, p)
                if k == 1:
                    bit = uo & 1          # MISO is uo_out[0]
            if bi >= 1:                   # first byte is the command
                miso = ((miso << 1) | bit) & 0xFFFFFFFF

    p.cs, p.sclk, p.mosi = 1, 0, 0
    await idle(dut, p)
    return miso if read else None


async def wait_reset_release(dut):
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    for _ in range(10):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)


@cocotb.test()
async def test_id_register(dut):
    """The chip answers on its host SPI port with the documented ID."""
    dut._log.info("Start")
    clock = Clock(dut.clk, 20, unit="ns")     # 50 MHz, as on the bench
    cocotb.start_soon(clock.start())
    await wait_reset_release(dut)

    p = Pins()
    ident = await xfer(dut, p, 0x00, read=True)
    dut._log.info(f"ID = {ident:#010x}")
    assert ident == ID_REG, f"ID read {ident:#010x}, expected {ID_REG:#010x}"


@cocotb.test()
async def test_control_registers(dut):
    """Control and route registers write and read back over host SPI."""
    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())
    await wait_reset_release(dut)

    p = Pins()
    await xfer(dut, p, BRIDGE_EN, 0x5)
    rb = await xfer(dut, p, BRIDGE_EN, read=True)
    assert (rb & 0xF) == 0x5, f"BRIDGE_EN readback {rb:#x}"

    await xfer(dut, p, ROUTE3, 0x83)          # route 3 -> destination 3
    rb = await xfer(dut, p, ROUTE3, read=True)
    assert (rb & 0xFF) == 0x83, f"ROUTE3 readback {rb:#x}"
