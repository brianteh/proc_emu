# SPDX-License-Identifier: Apache-2.0
"""
test_capture.py — edge capture in engine 2's 256x32 program SRAM.

The ring records {cycle[15:0], vpin_sync[15:0]} on every edge of vpins
0-15. Engine 2 is halted while armed; port B writes the ring, port A feeds
the host dump at engine-2 +0x0E.  Control/status is global 0x0F.
"""

import json

import cocotb

from capture_infer import (Capture, analyze_many, infer_linecode, infer_spi,
                           infer_uart)
from harness_top import (BUILD, bring_up, decode_uart, load_engine, spi_xfer,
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


def cap_count(st):
    """Decode the 9-bit CAP_STATUS count: [6:0] low, [11:10] high."""
    return (st & 0x7F) | (((st >> 10) & 0x3) << 7)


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
    count = cap_count(st)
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
    """More than 256 edges: count saturates at 256 (9-bit count), full and
    overrun are sticky, and records beyond the old 64-entry bound are stored."""
    dut._log.info("capture stops when full (256 records)")
    sim = await bring_up(dut)
    await cap_begin(sim)
    for i in range(270):
        await sim.step(ext_in=((i & 1) << CAP_VPIN))
    await cap_stop(sim)

    st = await cap_status(sim)
    count = cap_count(st)
    assert count == 256, f"count {count}, expected 256 (full)"
    assert (st >> 7) & 1 == 1, "full not set after 270 edges"
    assert (st >> 8) & 1 == 1, "overrun not set after 270 edges"
    assert (st >> 9) & 1 == 0, "armed still set after stop"

    # Read past record 64 to prove the ring uses the full 256-word SRAM.
    recs = await cap_dump(sim, 81)
    assert len(recs) == 81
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
    assert cap_count(st) > 0, "capture saw no engine-0 pin activity"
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
    count = cap_count(st)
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


def _write_capture_json(name, st, recs):
    """Write a capture dump with raw 256 SRAM words + CAP_STATUS metadata.

    Hardware gives 256 raw words ({cycle[31:16], levels[15:0]}); only the first
    CAP_STATUS.count words are valid, and trailing words may be stale/zero.
    sample_clock_hz is null: the host knows cycle counts, not Hz.
    """
    BUILD.mkdir(exist_ok=True)
    count = cap_count(st)
    raw = [int(w) & 0xFFFFFFFF for w in recs][:count]
    raw += [0] * (256 - len(raw))
    out = {
        "schema": 1,
        "sample_clock_hz": None,
        "capture": {
            "count": count,
            "full": bool((st >> 7) & 1),
            "overrun": bool((st >> 8) & 1),
            "armed": bool((st >> 9) & 1),
        },
        "raw_words": raw,
    }
    path = BUILD / f"capture_{name}.json"
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return path


def _load_capture_json(path):
    cap = Capture.from_json(path)
    assert cap.status_present, "capture JSON lost CAP_STATUS"
    assert cap.complete(), "capture reported overrun (missing edges)"
    assert cap.sample_clock_hz is None, "test captures should exercise unknown clock"
    return cap


@cocotb.test()
async def test_capture_infer_uart_and_run_engine(dut):
    """Infer UART bit period + byte from a real capture dump, then use the
    inferred BIT_PERIOD to configure uart_rx on engine 0 and receive the same
    frame on the wire.  This closes capture -> inference -> ISA config ->
    communication on RTL."""
    dut._log.info("capture infers UART and configures uart_rx")
    BP = 64
    BYTE = 0xA5
    sim = await bring_up(dut)
    idle = CPIN
    await cap_begin(sim, ext_in=idle)
    for _ in range(3 * BP):
        await sim.step(ext_in=idle)
    wave = uart_wave(BYTE, BP)
    for lvl in wave:
        await sim.step(ext_in=(lvl << CAP_VPIN))
    for _ in range(3 * BP):
        await sim.step(ext_in=idle)
    await cap_stop(sim, ext_in=idle)

    st = await cap_status(sim, ext_in=idle)
    count = cap_count(st)
    recs = await cap_dump(sim, count, ext_in=idle)
    path = _write_capture_json("uart", st, recs)

    cap = _load_capture_json(path)
    model = infer_uart(cap)
    assert model is not None, "capture_infer rejected a real UART capture"
    assert model["bit_period"] == BP, model
    assert model["bytes"] == [BYTE], model
    assert model["clock_hz"] is None and model["cycles_per_bit"] == BP, model

    # Use the inferred parameters on engine 0 (engine 2 was the capture
    # engine and is halted); read the received byte from its RX FIFO.
    await load_engine(sim, 0, "uart_rx", bp=model["bit_period"],
                      ext_in=idle)
    await start_engine(sim, 0, ext_in=idle)
    for _ in range(4 * BP):
        await sim.step(ext_in=idle)       # let the engine reach WAIT_COND
    for lvl in wave:
        await sim.step(ext_in=(lvl << CAP_VPIN))
    for _ in range(4 * BP):
        await sim.step(ext_in=idle)
    got = await spi_xfer(sim, 0x1A, read=True, ext_in=idle)
    assert (got & 0xFF) == BYTE, (
        f"uart_rx with inferred BP={model['bit_period']} got {got & 0xFF:#04x}")


@cocotb.test()
async def test_capture_infer_spi_mode0(dut):
    """Drive an external SPI mode-0 byte into two vpins, capture it, and
    infer clock/data roles, CPOL/CPHA, bit period and byte from the log."""
    dut._log.info("capture infers SPI mode 0")
    HP = 8
    CLK_VP, MOSI_VP = 4, 3
    BYTE = 0x9B
    bits = [(BYTE >> i) & 1 for i in range(7, -1, -1)]
    sim = await bring_up(dut)
    idle_mask = bits[0] << MOSI_VP      # SCLK low (CPOL=0), first MOSI bit
    await cap_begin(sim, ext_in=idle_mask)
    for _ in range(2 * HP):
        await sim.step(ext_in=idle_mask)
    for i, b in enumerate(bits):
        # leading (rising) edge: sample edge, data stable
        mask = (1 << CLK_VP) | (b << MOSI_VP)
        for _ in range(HP):
            await sim.step(ext_in=mask)
        # trailing (falling) edge: shift the next MOSI bit
        nb = bits[i + 1] if i + 1 < len(bits) else b
        mask = (0 << CLK_VP) | (nb << MOSI_VP)
        for _ in range(HP):
            await sim.step(ext_in=mask)
    for _ in range(2 * HP):
        await sim.step(ext_in=idle_mask)
    await cap_stop(sim, ext_in=idle_mask)

    st = await cap_status(sim, ext_in=idle_mask)
    count = cap_count(st)
    recs = await cap_dump(sim, count, ext_in=idle_mask)
    path = _write_capture_json("spi", st, recs)

    cap = _load_capture_json(path)
    model = infer_spi(cap)
    assert model is not None, "capture_infer rejected a real SPI capture"
    assert model["clk_pin"] == CLK_VP and model["data_pin"] == MOSI_VP, model
    assert model["cpol"] == 0 and model["cpha"] == 0 and model["mode"] == 0, model
    assert model["half_period"] == HP and model["bit_period"] == 2 * HP, model
    assert model["bytes_msb_first"] == [BYTE], model
    assert model["clock_hz"] is None, model


@cocotb.test()
async def test_capture_infer_usb_nrzi(dut):
    """Capture a USB-stuffed NRZI waveform on one vpin and infer the line
    code, bit period and destuffed data bits from the log alone."""
    dut._log.info("capture infers USB NRZI + bit stuffing")
    BP = 16
    # 0x7E LSB-first = 0,1,1,1,1,1,1,0: six 1s -> one stuffed 0 symbol.
    data_bits = [0, 1, 1, 1, 1, 1, 1, 0]
    raw = []
    run = 0
    for b in data_bits:
        raw.append(b)
        run = run + 1 if b else 0
        if run == 6:
            raw.append(0)
            run = 0
    # NRZI (0 = transition, 1 = hold), idle line high.
    lvl = 1
    levels = []
    for b in raw:
        if b == 0:
            lvl ^= 1
        levels.append(lvl)

    sim = await bring_up(dut)
    idle = CPIN
    await cap_begin(sim, ext_in=idle)
    for _ in range(3 * BP):
        await sim.step(ext_in=idle)
    for lvl in levels:
        for _ in range(BP):
            await sim.step(ext_in=(lvl << CAP_VPIN))
    await cap_stop(sim, ext_in=(levels[-1] << CAP_VPIN))

    st = await cap_status(sim, ext_in=idle)
    count = cap_count(st)
    recs = await cap_dump(sim, count, ext_in=idle)
    path = _write_capture_json("linecode", st, recs)

    cap = _load_capture_json(path)
    model = infer_linecode(cap)
    assert model is not None, "capture_infer rejected USB NRZI capture"
    assert model["codec"] == "usb_nrzi", model
    assert model["bit_period"] == BP, model
    assert model["data_bits"][:len(data_bits)] == data_bits, model
    assert model["stuffed_symbols"] >= 1, model
    assert model["clock_hz"] is None, model


def _uart_even_wave(byte, bp):
    """8E1 LSB-first levels (start, 8 data, even parity, stop)."""
    data = [(byte >> i) & 1 for i in range(8)]
    parity = sum(data) & 1
    vals = [0] + data + [parity, 1]
    return [v for v in vals for _ in range(bp)]


async def _capture_cycles(sim, cycles, idle_mask):
    await cap_begin(sim, ext_in=idle_mask)
    for mask in cycles:
        await sim.step(ext_in=mask)
    await cap_stop(sim, ext_in=cycles[-1] if cycles else idle_mask)
    st = await cap_status(sim, ext_in=idle_mask)
    count = cap_count(st)
    recs = await cap_dump(sim, count, ext_in=idle_mask)
    return st, recs


@cocotb.test()
async def test_capture_infer_uart_variants_and_multi(dut):
    """Real captures: two 8N1 frames in one snapshot, an 8E1 frame, and
    consensus across two independent snapshots; CAP_STATUS metadata and
    unknown-clock semantics are carried through the capture JSON."""
    dut._log.info("capture infers UART variants and multi-capture consensus")
    BP = 64
    sim = await bring_up(dut)
    idle = CPIN

    # Snapshot 1: two 8N1 frames (0xA5, 0x3C) in one capture window.
    cycles = ([1] * (2 * BP) + uart_wave(0xA5, BP) + [1] * (3 * BP) +
              uart_wave(0x3C, BP) + [1] * (2 * BP))
    st, recs = await _capture_cycles(
        sim, [lvl << CAP_VPIN for lvl in cycles], idle)
    p1 = _write_capture_json("uart_multi", st, recs)
    cap1 = _load_capture_json(p1)
    m1 = infer_uart(cap1)
    assert m1 is not None and m1["bit_period"] == BP, m1
    assert m1["bytes"] == [0xA5, 0x3C], m1
    assert m1["data_bits"] == 8 and m1["parity"] == "none" \
        and m1["stop_bits"] == 1, m1

    # Snapshot 2: 8E1; byte 0xA5 has even parity bit 0, so an 8N1 parse
    # samples 0 in the stop-bit position and must be rejected.
    wave = _uart_even_wave(0xA5, BP)
    cycles = [1] * (2 * BP) + wave + [1] * (2 * BP)
    st, recs = await _capture_cycles(
        sim, [lvl << CAP_VPIN for lvl in cycles], idle)
    p2 = _write_capture_json("uart_parity", st, recs)
    cap2 = _load_capture_json(p2)
    m2 = infer_uart(cap2)
    assert m2 is not None and m2["bytes"] == [0xA5], m2
    assert m2["parity"] == "even" and m2["data_bits"] == 8 \
        and m2["bit_period"] == BP, m2

    # Snapshot 3: second 8N1 capture for host-side consensus across windows.
    cycles = [1] * (2 * BP) + uart_wave(0x0F, BP) + [1] * (2 * BP)
    st, recs = await _capture_cycles(
        sim, [lvl << CAP_VPIN for lvl in cycles], idle)
    p3 = _write_capture_json("uart_second", st, recs)
    cap3 = _load_capture_json(p3)
    cons = analyze_many([cap1, cap3])["consensus"]["uart"]
    assert cons is not None and cons["support"] == 2, cons
    assert cons["bytes"] == [0xA5, 0x3C, 0x0F], cons
    assert cons["bit_period"] == BP and cons["clock_hz"] is None, cons


def _spi_masks(bits, hp, cpol, cpha, clk_vp, dat_vp):
    idle_clk = cpol
    dat_lvl = bits[0] if cpha == 0 else 1 - bits[0]
    idle_mask = (idle_clk << clk_vp) | (dat_lvl << dat_vp)
    cycles = [idle_mask] * (2 * hp)
    for i, b in enumerate(bits):
        leading = ((1 - cpol) << clk_vp) | (b << dat_vp)
        cycles += [leading] * hp
        if cpha == 0:
            nb = bits[i + 1] if i + 1 < len(bits) else bits[-1]
            dat = nb
        else:
            dat = b
        trailing = (cpol << clk_vp) | (dat << dat_vp)
        cycles += [trailing] * hp
    return idle_mask, cycles


@cocotb.test()
async def test_capture_infer_spi_modes_and_bytes(dut):
    """Real captures: SPI modes 0..3, two bytes per snapshot, clock/data
    role detection, CPOL/CPHA, period and byte order."""
    dut._log.info("capture infers SPI modes 0..3 with two bytes")
    HP = 8
    CLK_VP, MOSI_VP = 4, 3
    bytes_in = [0x9B, 0x5A]
    bits = []
    for byte in bytes_in:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    sim = await bring_up(dut)
    for mode in range(4):
        cpol, cpha = (mode >> 1) & 1, mode & 1
        idle_mask, cycles = _spi_masks(bits, HP, cpol, cpha,
                                       CLK_VP, MOSI_VP)
        st, recs = await _capture_cycles(sim, cycles, idle_mask)
        path = _write_capture_json(f"spi_mode{mode}", st, recs)
        cap = _load_capture_json(path)
        model = infer_spi(cap)
        assert model is not None, f"SPI mode {mode} not inferred"
        assert model["clk_pin"] == CLK_VP and model["data_pin"] == MOSI_VP, model
        assert model["cpol"] == cpol and model["cpha"] == cpha, model
        assert model["mode"] == mode, model
        assert model["half_period"] == HP and model["bit_period"] == 2 * HP, model
        assert model["bytes_msb_first"] == bytes_in, model
        assert model["clock_hz"] is None, model
