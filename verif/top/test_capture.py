# SPDX-License-Identifier: Apache-2.0
"""
test_capture.py — edge capture in engine 2's 64x32 program SRAM.

The ring records {cycle[15:0], vpin_sync[15:0]} on every edge of vpins
0-15. Engine 2 is halted while armed; port B writes the ring, port A feeds
the host dump at engine-2 +0x0E.  Control/status is global 0x0F.
"""

import cocotb

from harness_top import (bring_up, decode_uart, load_engine, spi_xfer,
                         start_engine, uart_wave)

CAP_CTRL = 0x0F
CAP_STATUS = 0x0F
CAP_DATA = 0x3E          # engine 2 base 0x30 + 0xE (read)
CAP_VPIN = 3             # ui_in[6] = vpin 3, driven by ext_in bit 3
CPIN = 1 << CAP_VPIN


async def cap_begin(sim, ext_in=0):
    await spi_xfer(sim, CAP_CTRL, 0x2, ext_in=ext_in)   # clear
    await spi_xfer(sim, CAP_CTRL, 0x1, ext_in=ext_in)   # arm


async def cap_stop(sim, ext_in=0):
    await spi_xfer(sim, CAP_CTRL, 0x4, ext_in=ext_in)


async def cap_status(sim, ext_in=0):
    return await spi_xfer(sim, CAP_STATUS, read=True, ext_in=ext_in)


async def cap_dump(sim, count, ext_in=0):
    return [await spi_xfer(sim, CAP_DATA, read=True, ext_in=ext_in)
            for _ in range(count)]


def ts(word):
    return (word >> 16) & 0xFFFF


def level(word, vp=CAP_VPIN):
    return (word >> vp) & 1


@cocotb.test()
async def test_capture_records_edges(dut):
    """Arm, drive eight known edges, dump: timestamps and levels match."""
    dut._log.info("capture records edges")
    sim = await bring_up(dut)
    await cap_begin(sim, ext_in=CPIN)
    # idle high after arming, then eight edges each held four cycles
    for _ in range(4):
        await sim.step(ext_in=CPIN)
    for i in range(8):
        lvl = i & 1
        for _ in range(4):
            await sim.step(ext_in=(lvl << CAP_VPIN))
    await cap_stop(sim, ext_in=CPIN)

    st = await cap_status(sim)
    count = st & 0x7F
    assert count == 8, f"captured {count} records, expected 8"
    assert (st >> 7) & 1 == 0, "full set with only eight edges"
    assert (st >> 8) & 1 == 0, "overrun set with only eight edges"
    assert (st >> 9) & 1 == 0, "armed still set after stop"

    recs = await cap_dump(sim, count)
    for i, w in enumerate(recs):
        assert level(w) == (i & 1), (
            f"record {i}: level {level(w)} != {i & 1} (word {w:#010x})")
    deltas = [((ts(recs[i + 1]) - ts(recs[i])) & 0xFFFF)
              for i in range(len(recs) - 1)]
    assert deltas and all(d == 4 for d in deltas), (
        f"edge spacing {deltas}, expected 4 cycles each")


@cocotb.test()
async def test_capture_stops_when_full(dut):
    """More than 64 edges: count saturates, full and overrun are sticky."""
    dut._log.info("capture stops when full")
    sim = await bring_up(dut)
    await cap_begin(sim)
    for i in range(80):
        await sim.step(ext_in=((i & 1) << CAP_VPIN))
    await cap_stop(sim)

    st = await cap_status(sim)
    count = st & 0x7F
    assert count == 64, f"count {count}, expected 64 (full)"
    assert (st >> 7) & 1 == 1, "full not set after 80 edges"
    assert (st >> 8) & 1 == 1, "overrun not set after 80 edges"
    assert (st >> 9) & 1 == 0, "armed still set after stop"

    recs = await cap_dump(sim, 64)
    assert len(recs) == 64
    assert all(w != 0 for w in recs), "empty records in a full ring"


@cocotb.test()
async def test_capture_is_passive(dut):
    """With capture armed on engine 2, engine 0's UART frame is unchanged."""
    dut._log.info("capture is passive")
    sim = await bring_up(dut)
    idle = CPIN
    await cap_begin(sim, ext_in=idle)

    await load_engine(sim, 0, "uart_tx", bp=16, ext_in=idle)
    await spi_xfer(sim, 0x19, 0xA7, ext_in=idle)      # engine 0 TX_DATA
    await start_engine(sim, 0, ext_in=idle)
    for _ in range(24 * 16):
        await sim.step(ext_in=idle)

    frames = decode_uart(sim.uart_log, 16)
    assert frames[:1] == [0xA7], (
        f"engine 0 UART changed while capture was armed: {frames}")

    st = await cap_status(sim, ext_in=idle)
    assert (st & 0x7F) > 0, "capture saw no engine-0 pin activity"
    await cap_stop(sim, ext_in=idle)


@cocotb.test()
async def test_capture_blocks_engine2_start(dut):
    """ENG_CTRL start is refused while capture is armed; stopping releases it."""
    dut._log.info("capture blocks engine2 start")
    sim = await bring_up(dut)
    await cap_begin(sim)
    await spi_xfer(sim, 0x37, 0x1)      # engine-2 ENG_CTRL: start
    st = await spi_xfer(sim, 0x01, read=True)   # global status, bit6 = run2
    assert (st >> 6) & 1 == 0, "engine 2 started while capture was armed"
    await cap_stop(sim)
    st = await cap_status(sim)
    assert (st >> 9) & 1 == 0, "capture still armed after stop"


def _level_at(recs, t_rel):
    """Level of CAP_VPIN at a relative cycle, from the edge log alone."""
    lvl = 1
    for w in recs:
        if ((ts(w) - ts(recs[0])) & 0xFFFF) <= t_rel:
            lvl = level(w)
    return lvl


@cocotb.test()
async def test_capture_decodes_uart_frame(dut):
    """The strong one: decode an 8N1 byte from the capture log alone."""
    dut._log.info("capture decodes a UART frame")
    BP = 16
    BYTE = 0xA5
    sim = await bring_up(dut)
    idle = CPIN
    await cap_begin(sim, ext_in=idle)
    for _ in range(3 * BP):
        await sim.step(ext_in=idle)

    wave = uart_wave(BYTE, BP)          # starts with the start bit (0)
    for lvl in wave:
        await sim.step(ext_in=(lvl << CAP_VPIN))
    for _ in range(3 * BP):
        await sim.step(ext_in=idle)
    await cap_stop(sim, ext_in=idle)

    st = await cap_status(sim, ext_in=idle)
    count = st & 0x7F
    assert count >= 4, f"only {count} capture records for a UART frame"
    recs = await cap_dump(sim, count, ext_in=idle)
    assert level(recs[0]) == 0, "first record is not the start-bit fall"

    val = 0
    for b in range(8):
        t = BP + b * BP + BP // 2       # data bit b centre
        if _level_at(recs, t):
            val |= 1 << b
    stop = _level_at(recs, 9 * BP + BP // 2)
    assert stop == 1, "stop bit sampled low"
    assert val == BYTE, (
        f"capture log decoded {val:#04x}, expected {BYTE:#04x}")
