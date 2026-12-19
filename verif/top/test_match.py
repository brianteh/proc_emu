# SPDX-License-Identifier: Apache-2.0
"""
test_match.py — the MATCH primitive (opcode 0xA, replacing LINE_SPEC).

MATCH compares an 8-bit byte against `{mask[15:8], pattern[7:0]}` in the
engine's config register +0x2, and branches on the result:

    (byte & mask) == (pattern & mask)  ->  TARGET, else PC+1

`byte` is ISR[7:0] (the received byte) or OSR[7:0] (the byte being sent),
selected by imm[0].  With mask = 0xFF it is an exact byte compare; with a
partial mask it matches a *field*, which is what an address filter or a sync
word in an undescribed protocol needs.

The probe program (`programs/match_probe.asm`) receives one 8N1-style frame
self-timed, applies MATCH, and drives the verdict on uo_out[2].
"""

import cocotb

from harness_top import bring_up, load_engine, spi_xfer, start_engine, uart_wave

PROBE_IN = 3          # vpin 3 = ui_in[6], the byte being probed
VERDICT = 13          # vpin 13 = uo_out[2]
BP = 64               # the probe program's BIT_PERIOD


def verdict(sim):
    """uo_out_r[vp-11]: vpin 13 is uo_out[2]."""
    return (sim.uo >> (VERDICT - 11)) & 1


async def send_frame(sim, byte, bp=BP):
    for lvl in [1] * (2 * bp) + uart_wave(byte, bp) + [1] * (2 * bp):
        await sim.step(ext_in=(lvl << PROBE_IN))
    for _ in range(24):          # let the program reach its next IDLE
        await sim.step(ext_in=0)


async def probe(sim, byte, mask, pattern):
    """Program one MATCH configuration, send one byte, return the verdict."""
    await spi_xfer(sim, 0x12, ((mask & 0xFF) << 8) | (pattern & 0xFF))
    await send_frame(sim, byte)
    return verdict(sim)


@cocotb.test()
async def test_match_exact_and_masked(dut):
    """Three cases on one program: exact match, exact miss, and a field match
    where only the high nibble is compared."""
    dut._log.info("MATCH: exact and masked compare")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "match_probe")
    await start_engine(sim, 0)

    got = {}

    # 1. exact match: mask 0xFF, pattern 0xA5, byte 0xA5 -> high
    got["exact hit"] = await probe(sim, 0xA5, 0xFF, 0xA5)
    # 2. exact miss: same pattern, byte 0x5A -> low
    got["exact miss"] = await probe(sim, 0x5A, 0xFF, 0xA5)
    # 3. field match: high nibble only, byte 0xA9 -> high
    got["field hit"] = await probe(sim, 0xA9, 0xF0, 0xA0)
    # 4. field miss: high nibble differs -> low
    got["field miss"] = await probe(sim, 0xB9, 0xF0, 0xA0)

    dut._log.info("verdicts %s", got)
    assert got["exact hit"] == 1, "an exact match did not branch to HIT"
    assert got["exact miss"] == 0, "a mismatch branched to HIT"
    assert got["field hit"] == 1, (
        "a masked match on the high nibble did not branch: the don't-care bits "
        "are being compared")
    assert got["field miss"] == 0, "a differing high nibble still matched"


@cocotb.test()
async def test_match_any_byte_lane(dut):
    """MATCH selects any ISR/OSR byte lane with IMM[2:1] and source with
    IMM[0]; verify lane 1 of ISR (the previous received byte) here."""
    dut._log.info("MATCH: byte-lane compare")
    sim = await bring_up(dut)
    await load_engine(sim, 0, "match_lane_probe")
    await start_engine(sim, 0)

    # First frame A5 -> ISR[7:0]; second frame 5A shifts A5 to ISR[15:8].
    await spi_xfer(sim, 0x12, 0xFFA5)       # mask FF, pattern A5
    await send_frame(sim, 0xA5)
    await send_frame(sim, 0x5A)
    assert verdict(sim) == 1, "MATCH did not hit ISR lane 1 (0xA5)"

    # New pair: first frame 11 lands in lane 1 after the second frame 22;
    # pattern AA must miss.
    await spi_xfer(sim, 0x12, 0xFFAA)
    await send_frame(sim, 0x11)
    await send_frame(sim, 0x22)
    assert verdict(sim) == 0, "MATCH lane 1 ignored the pattern mismatch"
