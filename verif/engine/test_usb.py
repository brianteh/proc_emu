# SPDX-License-Identifier: Apache-2.0
"""
test_usb.py — USB-style NRZI / bit-stuffing / DPLL / CRC suites (2b).

The wire checks here are deliberately independent of both the RTL and the
golden model: the CRC oracle is binascii.crc_hqx (a third implementation),
the NRZI codec and the stuffer are written from the USB spec
(models now live in `tools/linecode.py`; still written from the spec, not from
the RTL), and the
residue the engine verifies against is derived from a serial-LFSR
reference. Per the F9 rule, a green co-sim plus these checks is the only
state that counts.
"""

import cocotb

from harness import CoSim, WireWorld, cfg_write, engine_start, \
    host_tx_push, load_and_start
from linecode import (bits_of, crc16_ccitt, destuff_stream, nrzi_encode,
                      nrzi_decode_grid, nrzi_decode_segment,
                      serial_crc_residue, stuff_stream)


# ------------------------------------------------------------------ tests
@cocotb.test()
async def test_usb_tx_matches_golden(dut):
    """NRZI TX + USB stuffing + CRC append; the wire is decoded by an
    independent Python model and checked against binascii.crc_hqx."""
    dut._log.info("usb_tx co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 8
    PID, PAYLOAD = 0x03, 0xFF   # 0xFF forces stuff inserts mid-packet
    words, cfg, model = await load_and_start(dut, "usb_tx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 0           # the line is actively driven

    await host_tx_push(dut, model, PAYLOAD)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    target = 5 * 11 * BP + 60
    while sim.cycle < target:
        await sim.step()

    # ---- independent wire decode (trusts neither RTL nor golden) ----
    levels = [lvl for _, lvl in sim.tx_pin_log]
    # The packet's first bit is SYNC bit0 (a transition), so the first
    # falling edge IS the packet start.
    start = None
    for i in range(1, len(levels)):
        if levels[i - 1] == 1 and levels[i] == 0:
            start = i
            break
    assert start is not None, "no packet start edge found on the wire"
    pkt_levels = levels[start:start + 72 * BP]
    # segment-anchored decode (see nrzi_decode_segment): tolerates the
    # engine's inter-instruction gap stretch, catches the stuffed bits
    bits = nrzi_decode_segment(pkt_levels, BP, start_level=1, max_bits=44)
    data = destuff_stream(bits)
    sync = data[:8]
    pid = int("".join(str(b) for b in data[8:16]), 2)
    payload = int("".join(str(b) for b in data[16:24]), 2)
    crc = int("".join(str(b) for b in data[24:40]), 2)
    expected_crc = crc16_ccitt([0x01, PID, PAYLOAD])

    assert sync == [0, 0, 0, 0, 0, 0, 0, 1], f"bad sync: {sync}"
    assert pid == PID, f"PID decode: {pid:#04x} expected {PID:#04x}"
    assert payload == PAYLOAD, \
        f"payload decode: {payload:#04x} expected {PAYLOAD:#04x}"
    assert crc == expected_crc, \
        f"CRC on wire {crc:#06x} != crc_hqx {expected_crc:#06x}"
    # the stuff insert actually happened: the raw packet carries more
    # wire bits than the 40 logical ones of sync+PID+payload+CRC
    assert len(bits) > 40, \
        "expected at least one stuffed bit in the packet"
    dut._log.info(
        f"wire decode ok: sync, pid={pid:#04x}, payload={payload:#04x}, "
        f"crc={crc:#06x} (crc_hqx={expected_crc:#06x})")


async def _run_usb_rx(dut, pid, payload, corrupt_crc=False,
                      program="usb_rx"):
    """Shared stimulus driver for the RX packets. The engine receives
    sync+PID+payload+CRC in two logical-count shifts; the LFSR covers all
    40 bits. For the corrupt case the residue stays the GOOD packet's —
    only the wire carries the flipped CRC bit."""
    crc = crc16_ccitt([pid, payload])
    good_logical = bits_of(0x01) + bits_of(pid) + bits_of(payload) + \
        bits_of(crc >> 8) + bits_of(crc & 0xFF)
    resid = serial_crc_residue(good_logical)   # always the good residue
    wire_crc = crc ^ 0x0001 if corrupt_crc else crc
    logical = bits_of(0x01) + bits_of(pid) + bits_of(payload) + \
        bits_of(wire_crc >> 8) + bits_of(wire_crc & 0xFF)

    words, cfg, model = await load_and_start(dut, program, 8)
    await cfg_write(dut, 0x8, resid)          # the magic residue
    model.crc_resid = resid
    world = WireWorld(dut)
    world.set_maps(cfg)
    din_vp = cfg["map"]["DIN"]

    await engine_start(dut, model)

    stream = stuff_stream(logical)
    line = nrzi_encode(stream, start_level=1)
    # per-cycle stimulus: idle J, then the packet, then idle
    stim = [1] * (4 * 8)
    for lvl in line:
        stim += [lvl] * 8
    stim += [1] * (6 * 8)

    sim = CoSim(dut, world, model)
    for idx in range(len(stim)):
        ext = (stim[idx] << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)
    for _ in range(20):
        await sim.step()
    return model


@cocotb.test()
async def test_usb_rx_good_packet(dut):
    """NRZI RX + destuff + DPLL lock + CRC verify on a good packet."""
    dut._log.info("usb_rx good co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    PID, PAYLOAD = 0x03, 0xFF
    model = await _run_usb_rx(dut, PID, PAYLOAD, corrupt_crc=False)

    assert model.rx_log == [PID, PAYLOAD], (
        f"engine received {[hex(b) for b in model.rx_log]}, "
        f"expected [{PID:#04x}, {PAYLOAD:#04x}]"
    )
    assert not model.sticky_crcerr, "good packet flagged a CRC error"
    assert not model.sticky_stuff, "good packet flagged a stuff error"
    assert model.running, "engine should loop back to RXIDLE on good CRC"
    assert model.crc_ok, "CRC_OK condition should be set"


@cocotb.test()
async def test_usb_tx_chain_no_stretch(dut):
    """The chained packet is bit-exact on a FIXED grid: every transition
    falls on a bit boundary and the fixed-grid decode equals the stuffed
    stream. This is the F19 proof (the old gap decoder tolerated the
    stretch; this check does not)."""
    dut._log.info("usb_tx chained (no-stretch) test")
    # clock: tb_engine.v is the single driver (see its comment)

    BP = 8
    PID, PAYLOAD = 0x03, 0xFF
    words, cfg, model = await load_and_start(dut, "usb_tx", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 0

    await host_tx_push(dut, model, PAYLOAD)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    while sim.cycle < 5 * 11 * BP + 80:
        await sim.step()

    levels = [lvl for _, lvl in sim.tx_pin_log]
    start = None
    for i in range(1, len(levels)):
        if levels[i - 1] == 1 and levels[i] == 0:
            start = i
            break
    assert start is not None, "no packet start edge"

    crc = crc16_ccitt([0x01, PID, PAYLOAD])
    logical = (bits_of(0x01) + bits_of(PID) + bits_of(PAYLOAD) +
               bits_of(crc >> 8) + bits_of(crc & 0xFF))
    stuffed = stuff_stream(logical)

    bits = nrzi_decode_grid(levels, start, BP, len(stuffed))
    if bits != stuffed:
        dut._log.info(f"start={start} levels={levels[start:start+48]}")
        dut._log.info(f"stuffed={''.join(map(str, stuffed[:24]))}")
        dut._log.info(f"bits   ={''.join(map(str, bits[:24]))}")
    assert bits == stuffed, (
        "fixed-grid decode does not match the stuffed stream: "
        "the packet has an inter-instruction stretch")

    for i in range(start + 1, start + len(stuffed) * BP):
        if levels[i] != levels[i - 1]:
            assert (i - start) % BP == 0, (
                f"transition at +{i - start} is off the {BP}-cycle grid")

    assert destuff_stream(bits) == logical
    dut._log.info(f"chained TX: {len(stuffed)} wire bits on an exact "
                  f"{BP}-cycle grid, CRC {crc:#06x}")


@cocotb.test()
async def test_usb_rx_chain_no_dpll(dut):
    """The chained 24+16 receive works with the DPLL OFF: only the
    hand-over at the completion tick keeps the sample grid, so this fails
    if chaining does not hold."""
    dut._log.info("usb_rx chained (no DPLL) test")
    # clock: tb_engine.v is the single driver (see its comment)

    PID, PAYLOAD = 0x03, 0xFF
    model = await _run_usb_rx(dut, PID, PAYLOAD, corrupt_crc=False,
                              program="usb_rx_chain")

    assert model.rx_log == [PID, PAYLOAD], (
        f"engine received {[hex(b) for b in model.rx_log]}")
    assert not model.sticky_crcerr, "chained receive flagged a CRC error"
    assert not model.sticky_stuff, "chained receive flagged a stuff error"
    assert model.crc_ok, "chained receive did not verify the residue"
    assert model.running, "engine should re-arm after a good chained packet"


@cocotb.test()
async def test_usb_rx_corrupt_packet(dut):
    """A single flipped CRC bit must fail verify: sticky_crcerr set,
    engine halts on the bad path."""
    dut._log.info("usb_rx corrupt co-sim start")
    # clock: tb_engine.v is the single driver (see its comment)

    PID, PAYLOAD = 0x03, 0x5A
    model = await _run_usb_rx(dut, PID, PAYLOAD, corrupt_crc=True)

    assert model.rx_log == [PID, PAYLOAD], (
        f"engine received {[hex(b) for b in model.rx_log]}"
    )
    assert model.sticky_crcerr, "corrupt packet must set sticky_crcerr"
    assert not model.running, "corrupt packet must halt the engine"
    assert not model.crc_ok, "CRC_OK condition must be clear"
