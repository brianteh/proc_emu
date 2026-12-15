# SPDX-License-Identifier: Apache-2.0
"""
test_crc32.py — CRC-32/ISO-HDLC in reflected mode, with binascii as the oracle.

The program feeds "123456789" through the 32-bit right-shifting LFSR with
the reflected polynomial 0xEDB88320 and verifies the state against
crc32(msg) ^ 0xFFFFFFFF. Everything is also cycle-compared RTL vs golden by
CoSim, so the model and the RTL must agree on all 32 CRC bits every cycle.
"""

import binascii

import cocotb

from harness import (CoSim, WireWorld, cfg_write, engine_start, host_tx_push,
                     load_and_start)

MSG = b"123456789"
EXPECTED_STATE = binascii.crc32(MSG) ^ 0xFFFFFFFF      # 0x340BC6D9
REF_POLY = 0xEDB88320


def _run_cycles(model_bp=8):
    return len(MSG) * 8 * model_bp + 400


@cocotb.test()
async def test_crc32_reflected_matches_binascii(dut):
    assert EXPECTED_STATE == 0x340BC6D9, hex(EXPECTED_STATE)
    words, cfg, model = await load_and_start(dut, "crc32_probe", 8)
    assert model.crc_w == 32, model.crc_w
    assert model.cd_reflect == 1
    assert model.crc_poly == REF_POLY, hex(model.crc_poly)
    world = WireWorld(dut)
    world.set_maps(cfg)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(_run_cycles()):
        await sim.step()

    assert model.crc_ok, f"CRC-32 verify failed; state={model.crc:#010x}"
    assert not model.sticky_crcerr, "sticky_crcerr set on the good residue"
    assert model.crc == EXPECTED_STATE, hex(model.crc)


@cocotb.test()
async def test_crc32_append_zeroes_state(dut):
    """CRC_OP append shifts the 32-bit state out LSB-first; feeding a
    reflected LFSR its own state must zero it. This exercises the 32-bit
    append bit count and the reflected crc_top/crc_shift path."""
    words, cfg, model = await load_and_start(dut, "crc32_append", 8)
    assert model.crc_w == 32 and model.cd_reflect == 1
    assert cfg["crc_resid"] == 0

    world = WireWorld(dut)
    world.set_maps(cfg)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(_run_cycles() + 32 * 8 * 8):
        await sim.step()

    assert model.crc == 0, f"append did not zero the LFSR: {model.crc:#010x}"
    assert model.crc_ok, "CRC verify against residue 0 failed"
    assert not model.sticky_crcerr
    assert not model.running, "engine should have halted after GOOD"


@cocotb.test()
async def test_crc32_chained_append_zeroes_state(dut):
    """Same append-zeroes-state check with CODEC_CFG[9]=1: the final
    SHIFT_IMM chains into CRC_OP append (chained 32-bit bit count)."""
    words, cfg, model = await load_and_start(dut, "crc32_append_chain", 8)
    assert model.crc_w == 32 and model.cd_reflect == 1
    assert model.cd_chain == 1
    assert cfg["crc_resid"] == 0

    world = WireWorld(dut)
    world.set_maps(cfg)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(_run_cycles() + 32 * 8 * 8):
        await sim.step()

    assert model.crc == 0, f"chained append did not zero the LFSR: {model.crc:#010x}"
    assert model.crc_ok and not model.sticky_crcerr
    assert not model.running


@cocotb.test()
async def test_crc_shift_io_feeds_rx_only(dut):
    """Full-duplex SHIFT_IO with CRC feed enabled: the received bits are the
    single feed (RX wins over TX), matching RTL, golden and the serial model."""
    BP = 32
    RX_BYTE = 0xB3
    bits = [(RX_BYTE >> i) & 1 for i in range(8)]

    def crc16_serial(bs):
        c = 0xFFFF
        for b in bs:
            top = (c >> 15) & 1
            c = ((c << 1) & 0xFFFF) ^ (0x1021 if (top ^ b) else 0)
        return c

    expected = crc16_serial(bits)
    assert expected == 0xE911, hex(expected)

    words, cfg, model = await load_and_start(dut, "crc_io_probe", BP)
    await cfg_write(dut, 0x8, expected)
    model.crc_resid = expected
    await host_tx_push(dut, model, 0xA5)

    world = WireWorld(dut)
    world.set_maps(cfg)
    din_vp = cfg["map"]["DIN"]
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    stim = [0] * (4 * BP)
    for b in bits:
        stim += [b] * BP
    stim += [0] * (4 * BP)
    for lvl in stim:
        ext = (lvl << din_vp) if din_vp < 19 else 0
        await sim.step(ext=ext)
    for _ in range(20 * BP):
        await sim.step()

    assert model.crc_ok, f"verify failed; crc={model.crc:#06x}"
    assert not model.sticky_crcerr
    assert model.crc == expected, f"crc={model.crc:#06x} != {expected:#06x}"


@cocotb.test()
async def test_crc32_wrong_residue_reports_error(dut):
    words, cfg, model = await load_and_start(dut, "crc32_probe", 8)
    bad = EXPECTED_STATE ^ 0x80000000
    # override RESID after the file loaded it: low half at 0x8, high half at
    # 0x0 in {resid[31:16], poly[31:16]}
    await cfg_write(dut, 0x8, bad & 0xFFFF)
    await cfg_write(dut, 0x0,
                    (((bad >> 16) & 0xFFFF) << 16) | ((REF_POLY >> 16) & 0xFFFF))
    model.crc_resid = bad

    world = WireWorld(dut)
    world.set_maps(cfg)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(_run_cycles()):
        await sim.step()

    assert model.sticky_crcerr, "wrong residue did not set sticky_crcerr"
    assert not model.crc_ok
    assert not model.running, "engine should halt on a CRC error"
