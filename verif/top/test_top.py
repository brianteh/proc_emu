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

# --------------------------------------------------- host sticky flags / flow
@cocotb.test()
async def test_host_tx_overflow_flag_and_clear(dut):
    """Host push into a full HOST_TX FIFO is dropped and sets a sticky flag
    (0x05 bit6 and 0x0E bit4); 0x02 clears the flag without disturbing data."""
    dut._log.info("host TX overflow sticky test")
    sim = await bring_up(dut)

    for i in range(8):
        await spi_xfer(sim, 0x03, 0x40 + i)
    st = await spi_xfer(sim, 0x05, read=True)
    assert ((st >> 1) & 0x1F) == 8 and (st & 1) == 1, (
        f"host TX count/full wrong: {st:#010x}")
    assert ((st >> 6) & 1) == 0, "overflow set before the 9th push"
    fl = await spi_xfer(sim, 0x0E, read=True)
    assert ((fl >> 4) & 1) == 0, f"HOST_TX_OVR set early: {fl:#010x}"

    await spi_xfer(sim, 0x03, 0xEE)              # dropped push
    st = await spi_xfer(sim, 0x05, read=True)
    assert ((st >> 1) & 0x1F) == 8 and (st & 1) == 1
    assert ((st >> 6) & 1) == 1, (
        f"host_tx_ovr not set on 0x05: {st:#010x}")
    fl = await spi_xfer(sim, 0x0E, read=True)
    assert (fl & 0xF) == 0, f"BRIDGE_EN readback corrupted: {fl:#010x}"
    assert ((fl >> 4) & 1) == 1, f"HOST_TX_OVR missing in 0x0E: {fl:#010x}"

    await spi_xfer(sim, 0x02, 0)                 # clear IRQ/stickies
    st = await spi_xfer(sim, 0x05, read=True)
    assert ((st >> 6) & 1) == 0, "host_tx_ovr did not clear"
    assert ((st >> 1) & 0x1F) == 8, "0x02 clear must not empty HOST_TX"
    fl = await spi_xfer(sim, 0x0E, read=True)
    assert ((fl >> 4) & 1) == 0, "HOST_TX_OVR still set in 0x0E after clear"


@cocotb.test()
async def test_engine_tx_overflow_flag_and_clear(dut):
    """Direct host push into a full engine TX FIFO sets tx_ovr:
    engine TX_STATUS bit6 and global 0x0E bit (11 + engine)."""
    dut._log.info("engine TX overflow sticky test")
    sim = await bring_up(dut)
    base = 0x10

    for i in range(8):
        await spi_xfer(sim, base + 0x9, 0x20 + i)
    st = await spi_xfer(sim, base + 0xB, read=True)
    assert ((st >> 1) & 0x1F) == 8 and (st & 1) == 1
    assert ((st >> 6) & 1) == 0, "engine tx_ovr set before overflow"

    await spi_xfer(sim, base + 0x9, 0xEE)        # 9th push dropped
    st = await spi_xfer(sim, base + 0xB, read=True)
    assert ((st >> 1) & 0x1F) == 8 and (st & 1) == 1
    assert ((st >> 6) & 1) == 1, f"engine 0 tx_ovr missing: {st:#010x}"
    fl = await spi_xfer(sim, 0x0E, read=True)
    assert ((fl >> 11) & 1) == 1, f"ENG_TX_OVR0 missing in 0x0E: {fl:#010x}"
    assert ((fl >> 12) & 1) == 0 and ((fl >> 13) & 1) == 0, (
        f"tx overflow leaked to another engine: {fl:#010x}")
    st1 = await spi_xfer(sim, 0x2B, read=True)
    assert ((st1 >> 6) & 1) == 0, "engine 1 tx_ovr set by engine 0 push"

    await spi_xfer(sim, 0x02, 0)
    st = await spi_xfer(sim, base + 0xB, read=True)
    assert ((st >> 6) & 1) == 0, "engine 0 tx_ovr did not clear"
    assert ((st >> 1) & 0x1F) == 8, "0x02 clear must not empty engine TX"
    fl = await spi_xfer(sim, 0x0E, read=True)
    assert ((fl >> 11) & 1) == 0, "ENG_TX_OVR0 still set after clear"


@cocotb.test()
async def test_engine_rx_overflow_flag_and_clear(dut):
    """Engine RX FIFO overflow (9th PUSH_RX with no consumer) on each of
    engines 0..2 is host-visible in RX_STATUS bit16 and global 0x0E bit
    (8 + engine), does not leak to the other engines, and 0x02 clears it."""
    dut._log.info("engine RX overflow sticky test (engines 0..2)")
    sim = await bring_up(dut)
    idle = 1 << 3

    for eng in (0, 1, 2):
        base = 0x10 + 0x10 * eng
        await load_engine(sim, eng, "uart_rx", bp=16, ext_in=idle)
        await start_engine(sim, eng, ext_in=idle)

        for b in (0x11 + i for i in range(9)):
            wave = [1] * (2 * 16) + uart_wave(b, 16) + [1] * (2 * 16)
            for lvl in wave:
                await sim.step(ext_in=(lvl << 3))
        for _ in range(200):
            await sim.step(ext_in=idle)

        st = await spi_xfer(sim, base + 0x0C, read=True, ext_in=idle)
        assert ((st >> 1) & 0x1F) == 8 and (st & 1) == 1, (
            f"engine {eng} RX FIFO not full: {st:#010x}")
        assert ((st >> 16) & 1) == 1, (
            f"engine {eng} rx_ovr missing in RX_STATUS: {st:#010x}")
        fl = await spi_xfer(sim, 0x0E, read=True, ext_in=idle)
        assert ((fl >> (8 + eng)) & 1) == 1, (
            f"ENG_RX_OVR{eng} missing in 0x0E: {fl:#010x}")
        for other in (0, 1, 2):
            if other != eng:
                assert ((fl >> (8 + other)) & 1) == 0, (
                    f"rx overflow leaked from engine {eng} to {other}: "
                    f"{fl:#010x}")

        await spi_xfer(sim, 0x02, 0, ext_in=idle)
        st = await spi_xfer(sim, base + 0x0C, read=True, ext_in=idle)
        assert ((st >> 16) & 1) == 0, (
            f"engine {eng} rx_ovr did not clear")
        assert ((st >> 1) & 0x1F) == 8, "0x02 clear must not empty engine RX"
        fl = await spi_xfer(sim, 0x0E, read=True, ext_in=idle)
        assert ((fl >> (8 + eng)) & 1) == 0, (
            f"ENG_RX_OVR{eng} still set after clear")

        # Halt this engine before exercising the next one so it does not
        # receive the later UART waves.
        await spi_xfer(sim, base + 0x07, 2, ext_in=idle)


# --------------------------------------------------------- USB LS pair mode
def _crc16_ccitt(data, init=0xFFFF):
    import binascii
    return binascii.crc_hqx(bytes(data), init)


def _bits_of(byte):
    return [(byte >> (7 - i)) & 1 for i in range(8)]


def _stuff_stream(bits):
    out, run = [], 0
    for b in bits:
        out.append(b)
        run = run + 1 if b else 0
        if run == 6:
            out.append(0)
            run = 0
    return out


def _destuff_stream(bits):
    out, run, i = [], 0, 0
    while i < len(bits):
        b = bits[i]
        if run == 6:
            assert b == 0, "stuff error in decoded wire stream"
            run = 0
            i += 1
            continue
        out.append(b)
        run = run + 1 if b else 0
        i += 1
    return out


def _nrzi_grid(levels, start, bp, nbits, start_level=0):
    bits, prev = [], start_level
    for k in range(nbits):
        lvl = levels[start + k * bp + bp // 2]
        bits.append(1 if lvl == prev else 0)
        prev = lvl
    return bits


@cocotb.test()
async def test_usb_tx_pair_pins_and_open_drain(dut):
    """Top-level USB LS pair: D+ push-pull on vpin 8, D- open-drain on vpin 9
    with an external pull-up.  Decodes SYNC/PID/payload/CRC, checks J/K
    complement, EOP SE0 and the idle tail."""
    dut._log.info("top USB LS pair-mode test")
    sim = await bring_up(dut)
    BP = 8
    PULL = 1 << 4                # uio[4] = vpin 9: D- external pull-up
    PID, PAYLOAD = 0x03, 0xFF

    await spi_xfer(sim, 0x0C, 1 << 9, ext_uio=PULL)  # D- open-drain
    await load_engine(sim, 0, "usb_tx_pair", bp=BP, ext_uio=PULL)
    codec_rb = await spi_xfer(sim, 0x14, read=True, ext_uio=PULL)
    assert codec_rb == 0x4215, f"CODEC_CFG readback {codec_rb:#x} != 0x4215"
    await spi_xfer(sim, 0x19, PAYLOAD, ext_uio=PULL)

    log = []

    def on_step(s):
        oe_d = (s.uio_oe >> 3) & 1
        oe_c = (s.uio_oe >> 4) & 1
        dp = ((s.uio_out >> 3) & 1) if oe_d else 0       # external 0 on D+
        dm = 0 if oe_c else 1                            # external 1 pull-up on D-
        log.append((s.cycle, dp, dm, oe_d, oe_c))

    sim.on_step = on_step
    await start_engine(sim, 0, ext_uio=PULL)
    for _ in range(2500):
        await sim.step(ext_uio=PULL)
    sim.on_step = None

    pair = [(v[1], v[2]) for v in log]
    start = next((i for i, p in enumerate(pair) if p != (0, 1)), None)
    assert start is not None, "D+/D- never left idle J"
    assert start >= BP, (
        f"initial idle J held {start} cycles (< {BP}-cycle bit period)")
    assert pair[start] == (1, 0), (
        f"first SYNC 0 should drive K (1,0), got {pair[start]}")

    crc = _crc16_ccitt([0x01, PID, PAYLOAD])
    logical = (_bits_of(0x01) + _bits_of(PID) + _bits_of(PAYLOAD) +
               _bits_of(crc >> 8) + _bits_of(crc & 0xFF))
    stuffed = _stuff_stream(logical)
    n = len(stuffed)
    pkt_end = start + n * BP
    assert pkt_end <= len(pair)

    dp = [v[1] for v in log]
    for i in range(start, pkt_end):
        a, b, oe_d, oe_c = log[i][1], log[i][2], log[i][3], log[i][4]
        assert (a, b) in ((0, 1), (1, 0)), (
            f"cycle {i}: pair {(a, b)} is not J/K in the packet")
        assert b == 1 - a, f"pair not complementary at cycle {i}"
        assert oe_d == 1, f"D+ push-pull not driven at cycle {i}"
    bits = _nrzi_grid(dp, start, BP, n, start_level=0)
    assert bits == stuffed, "fixed-grid NRZI pair decode != stuffed stream"
    assert _destuff_stream(bits) == logical
    dut._log.info(
        f"top pair packet decoded: sync, pid={PID:#04x}, payload="
        f"{PAYLOAD:#04x}, crc={crc:#06x}, {n} wire bits")

    # D- is open-drain throughout: high means the pin is released.
    for i, (_, a, b, _, oe_c) in enumerate(log):
        assert oe_c == (1 - b), (
            f"cycle {i}: open-drain D- oe={oe_c} but level={b}")
        assert (a, b) != (1, 1), f"SE1 seen at cycle {i}"

    eop_start = next((i for i in range(pkt_end, len(pair))
                      if pair[i] == (0, 0)), None)
    assert eop_start is not None, "no EOP SE0 on the pair"
    eop_end = eop_start
    while eop_end < len(pair) and pair[eop_end] == (0, 0):
        eop_end += 1
    assert eop_end - eop_start >= 2 * BP, (
        f"EOP SE0 {eop_end - eop_start} cycles < 2 bit periods")
    assert pair[eop_end] == (0, 1), "EOP did not return to idle J"
    tail = pair[eop_end:]
    assert len(tail) >= BP and all(v == (0, 1) for v in tail), (
        "line did not stay at idle J for >= 1 bit period after EOP")
    dut._log.info(
        f"top pair EOP: SE0={eop_end - eop_start} cycles, "
        f"J tail={len(tail)} cycles")
