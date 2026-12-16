# SPDX-License-Identifier: Apache-2.0
"""
test_usb.py — USB-style NRZI / bit-stuffing / DPLL / CRC suites (2b).

The wire checks here are deliberately independent of both the RTL and the
golden model: the CRC oracle is binascii.crc_hqx (a third implementation),
the NRZI codec and the stuffer are written from the USB spec, and the
residue the engine verifies against is derived from a serial-LFSR
reference. Per the F9 rule, a green co-sim plus these checks is the only
state that counts.
"""

import binascii

import cocotb
from cocotb.clock import Clock

from harness import CoSim, WireWorld, cfg_write, engine_start, \
    host_tx_push, load_and_start


# ------------------------------------------------------- independent models
def crc16_ccitt(data, init=0xFFFF):
    """binascii's MSB-first non-reflected CRC-16 — the independent oracle."""
    return binascii.crc_hqx(bytes(data), init)


def serial_crc_residue(bits, poly=0x1021, width=16, init=0xFFFF):
    """LFSR state after feeding data AND its received CRC bits — the
    magic residue the engine's CRC_OP verify compares against."""
    mask = (1 << width) - 1
    crc = init
    for b in bits:
        fb = ((crc >> (width - 1)) & 1) ^ b
        crc = ((crc << 1) & mask) ^ (poly if fb else 0)
    return crc


def bits_of(byte, msb=True):
    return [(byte >> (7 - i)) & 1 for i in range(8)] if msb \
        else [(byte >> i) & 1 for i in range(8)]


def stuff_stream(bits):
    """USB rule: after six consecutive 1s insert a 0."""
    out = []
    run = 0
    for b in bits:
        out.append(b)
        run = run + 1 if b else 0
        if run == 6:
            out.append(0)
            run = 0
    return out


def destuff_stream(bits):
    """USB rule: the bit after six 1s is discarded (must be 0)."""
    out = []
    run = 0
    i = 0
    while i < len(bits):
        b = bits[i]
        if run == 6:
            if b != 0:
                raise ValueError("stuff error in stream")
            run = 0
            i += 1
            continue
        out.append(b)
        run = run + 1 if b else 0
        i += 1
    return out


def nrzi_encode(bits, start_level=1):
    """0 = transition, 1 = hold. Per-bit line levels (caller stretches)."""
    lvl = start_level
    line = []
    for b in bits:
        if not b:
            lvl ^= 1
        line.append(lvl)
    return line


def nrzi_decode_levels(levels, bp, start_level=1):
    """Decode per-cycle NRZI levels into logical bits, sampling each bit
    period at its center (for gap-free wire segments)."""
    bits = []
    prev = start_level
    nbits = len(levels) // bp
    for k in range(nbits):
        lvl = levels[k * bp + bp // 2]
        bits.append(1 if lvl == prev else 0)
        prev = lvl
    return bits


def nrzi_decode_dpll(levels, bp, start_level=1, max_bits=64):
    """Segment-anchored NRZI decode — how a transition-tolerant receiver
    sees the wire: every level change is a 0 bit; between transitions, a
    held segment of length L carries (L - bp) // bp ones. Absorbs the
    2-4 cycle bit-period stretch the engine's inter-instruction gaps add
    (a real receiver would need the USB-week chaining mode; recorded in
    docs/W2_PROGRESS.md)."""
    bits = []
    prev = start_level
    seg_start = 0
    n = len(levels)
    k = 0
    while k < n and len(bits) < max_bits:
        if levels[k] != prev:
            ones = max(0, (k - seg_start - bp) // bp)
            bits += [1] * int(ones)
            bits.append(0)
            prev = levels[k]
            seg_start = k
        k += 1
    if len(bits) < max_bits and n > seg_start:
        # final held segment
        ones = max(0, (n - seg_start - bp) // bp)
        bits += [1] * int(ones)
    return bits[:max_bits]


def nrzi_decode_grid(levels, start, bp, nbits, start_level=1):
    """Fixed-grid NRZI decode: sample at start + k*bp + bp//2. This is the
    receiver model that would FAIL if packet chaining left any 2-4 cycle
    inter-instruction stretch (the F19 finding)."""
    bits = []
    prev = start_level
    for k in range(nbits):
        idx = start + k * bp + bp // 2
        assert idx < len(levels), "packet truncated"
        lvl = levels[idx]
        bits.append(1 if lvl == prev else 0)
        prev = lvl
    return bits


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
    # segment-anchored decode (see nrzi_decode_dpll): tolerates the
    # engine's inter-instruction gap stretch, catches the stuffed bits
    bits = nrzi_decode_dpll(pkt_levels, BP, start_level=1, max_bits=44)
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

# ------------------------------------------------------ USB LS pair mode
@cocotb.test()
async def test_usb_tx_pair_levels_and_eop(dut):
    """Pair mode: D- = ~D+ for every shifted/stuffed bit, idle J = (0,1),
    EOP SE0 = (0,0) for >= 2 bit periods, then J for >= 1 bit period."""
    dut._log.info("usb_tx_pair co-sim start")
    BP = 8
    PID, PAYLOAD = 0x03, 0xFF

    words, cfg, model = await load_and_start(dut, "usb_tx_pair", BP)
    assert cfg["codec"] == 0x4215, (
        f"usb_tx_pair codec cfg {cfg['codec']:#06x}, expected 0x4215")
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 0

    await host_tx_push(dut, model, PAYLOAD)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    target = 5 * 11 * BP + 500
    while sim.cycle < target:
        await sim.step()

    assert len(sim.tx_pin_log) == len(sim.clk_pin_log) and sim.tx_pin_log
    dp = [lvl for _, lvl in sim.tx_pin_log]
    dm = [lvl for _, lvl in sim.clk_pin_log]
    pair = list(zip(dp, dm))

    # SET_PINS drives idle J (D+=0, D-=1) before the first payload bit.
    j0 = next((i for i, v in enumerate(pair) if v == (0, 1)), None)
    assert j0 is not None, "pair never reached idle J (0,1)"
    start = next((i for i in range(j0, len(pair)) if pair[i] != (0, 1)), None)
    assert start is not None, "pair never left idle J"
    assert start - j0 >= BP, (
        f"idle J held only {start - j0} cycles (< {BP}-cycle bit period)")
    assert pair[start] == (1, 0), (
        f"first SYNC 0 should toggle J->K, got {pair[start]}")

    crc = crc16_ccitt([0x01, PID, PAYLOAD])
    logical = (bits_of(0x01) + bits_of(PID) + bits_of(PAYLOAD) +
               bits_of(crc >> 8) + bits_of(crc & 0xFF))
    stuffed = stuff_stream(logical)
    assert len(stuffed) > 40, "0xFF payload must insert USB stuff bits"
    n = len(stuffed)
    pkt_end = start + n * BP
    assert pkt_end <= len(pair), "simulation ended inside the packet"

    for i in range(start, pkt_end):
        a, b = pair[i]
        assert (a, b) in ((0, 1), (1, 0)), (
            f"packet cycle {i}: pair ({a},{b}) is not J/K")
        assert b == 1 - a, f"pair not complementary at cycle {i}"
    bits = nrzi_decode_grid(dp, start, BP, n, start_level=0)
    if bits != stuffed:
        dut._log.info(f"dp start={dp[start:start + 24]}")
        dut._log.info(f"stuffed={''.join(map(str, stuffed[:24]))}")
        dut._log.info(f"bits   ={''.join(map(str, bits[:24]))}")
    assert bits == stuffed, "fixed-grid pair decode != stuffed stream"
    assert destuff_stream(bits) == logical

    for i in range(start, len(pair)):
        assert pair[i] != (1, 1), f"SE1 is not used at cycle {i}"

    eop_start = next((i for i in range(pkt_end, len(pair))
                      if pair[i] == (0, 0)), None)
    assert eop_start is not None, "no EOP SE0 after the packet"
    eop_end = eop_start
    while eop_end < len(pair) and pair[eop_end] == (0, 0):
        eop_end += 1
    assert eop_end - eop_start >= 2 * BP, (
        f"EOP SE0 lasted {eop_end - eop_start} cycles, need >= {2 * BP}")
    assert eop_end < len(pair) and pair[eop_end] == (0, 1), (
        f"EOP did not return to idle J: {pair[eop_end:eop_end + 4]}")
    tail = pair[eop_end:]
    assert len(tail) >= BP, (
        f"idle J after EOP only {len(tail)} cycles (< {BP})")
    assert all(v == (0, 1) for v in tail), "line did not remain idle J after EOP"
    dut._log.info(
        f"pair ok: {n} wire bits ({n - 40} stuffed), EOP SE0="
        f"{eop_end - eop_start} cycles, J tail={len(tail)} cycles")


@cocotb.test()
async def test_usb_pair_auto_clock_ignored(dut):
    """PAIR_EN with auto-clock is ignored: CLK remains the SPI clock and the
    peer still decodes a normal mode-0 frame."""
    from test_spi_modes import SpiModePeer
    dut._log.info("pair + auto-clock ignored test")
    BP = 16
    words, cfg, model = await load_and_start(
        dut, "spi_master_mode0", BP, codec_override=0x4050)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups |= 1 << cfg["map"]["AUX"]
    din_vp = cfg["map"]["DIN"]
    peer = SpiModePeer(0, 0, [0xC3])

    await host_tx_push(dut, model, 0xA5)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    guard = 80 * 8 * BP + 1200
    while sim.cycle < guard:
        raw = world.compute_raw()
        wire = (
            (raw >> cfg["map"]["DATA"]) & 1,
            (raw >> cfg["map"]["CLK"]) & 1,
            (raw >> cfg["map"]["AUX"]) & 1,
        )
        peer.tick(wire)
        ext = (peer.miso_bit << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)
        if len(peer.rx) == 1 and len(model.rx_log) == 1:
            break
    assert peer.frames == 1 and peer.rx == [0xA5], (
        f"pair+auto-clock broke SPI mode 0: frames={peer.frames} "
        f"rx={[hex(b) for b in peer.rx]}")
    assert model.rx_log == [0xC3]


@cocotb.test()
async def test_usb_pair_manchester_mid_tick(dut):
    """Manchester TX + pair mode: the mid-bit tick updates both pins, so the
    pair stays complementary across both halves of every bit."""
    dut._log.info("pair + Manchester mid-tick test")
    BP = 8
    words, cfg, model = await load_and_start(dut, "manchester_pair", BP)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 0

    await host_tx_push(dut, model, 0xA5)
    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    while sim.cycle < 8 * 11 * BP + 80:
        await sim.step()

    dp = [lvl for _, lvl in sim.tx_pin_log]
    dm = [lvl for _, lvl in sim.clk_pin_log]
    pair = list(zip(dp, dm))
    first = next((i for i, v in enumerate(pair) if v in ((0, 1), (1, 0))), None)
    assert first is not None, "Manchester pair never left reset (0,0)"
    for i in range(first, len(pair)):
        a, b = pair[i]
        assert b == 1 - a, (
            f"Manchester pair not complementary at cycle {i}: ({a},{b})")
    # A mid-bit change is present in DATA at the half-bit tick.
    assert any(dp[i] != dp[i - 1] for i in range(first + 1, len(dp)))
