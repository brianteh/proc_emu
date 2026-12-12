# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0
#
# Smoke test for tt_um_protoemu_smoke: decodes the UART TX stream on
# uo_out[0] and asserts the design transmits an incrementing byte
# counter, 8N1, LSB first.

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge


BIT_CYCLES = 434  # 50 MHz / 115200 baud
N_BYTES = 4       # bytes to capture and check


async def wait_reset_release(dut):
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)


def tx_bit(dut) -> int:
    return int(dut.uo_out.value) & 1


async def uart_read_byte(dut) -> int:
    """Read one byte: wait for start bit, sample 8 data bits mid-bit."""
    while tx_bit(dut) != 0:
        await RisingEdge(dut.clk)
    # first cycle of the start bit
    for _ in range(BIT_CYCLES // 2 + BIT_CYCLES):
        await RisingEdge(dut.clk)
    # now at the middle of data bit 0
    byte = 0
    for i in range(8):
        if tx_bit(dut):
            byte |= 1 << i
        for _ in range(BIT_CYCLES):
            await RisingEdge(dut.clk)
    # we are now in the middle of the stop bit
    assert tx_bit(dut) == 1, "stop bit is not high"
    return byte


@cocotb.test()
async def test_project(dut):
    dut._log.info("Start")

    # 20 ns period == 50 MHz, matching the design's baud divisor
    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    dut._log.info("Reset")
    await wait_reset_release(dut)

    dut._log.info("Capture UART stream")
    received = []
    for _ in range(N_BYTES):
        received.append(await uart_read_byte(dut))

    expected = [i & 0xFF for i in range(N_BYTES)]
    dut._log.info(f"Received bytes: {[hex(b) for b in received]}")
    assert received == expected, (
        f"UART stream mismatch: got {[hex(b) for b in received]}, "
        f"expected {[hex(b) for b in expected]}"
    )
