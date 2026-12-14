# SPDX-License-Identifier: Apache-2.0
"""
test_stuff_thr.py — programmable stuffer threshold (CODEC_CFG[13:10]).

Independent Python stuffer oracles check the wire/TX bit streams; CoSim
compares RTL against golden every cycle. Threshold=0 keeps the legacy
mode defaults (USB 6, CAN 5) so existing programs are unchanged.
"""

import cocotb

from harness import CoSim, WireWorld, cfg_write, engine_start, load_and_start


def usb_stuff(bits, thr):
    """USB rule with a programmable ones-run threshold."""
    out, run = [], 0
    for b in bits:
        out.append(b)
        run = run + 1 if b else 0
        if run >= thr:
            out.append(0)
            run = 0
    return out


def can_stuff(bits, thr):
    """CAN rule with a programmable equal-run threshold: the inserted bit
    is the complement and starts a new run of its own value."""
    out, prev, run = [], 0, 0
    for b in bits:
        out.append(b)
        run = run + 1 if b == prev else 1
        prev = b
        if run >= thr:
            prev = 1 - prev
            out.append(prev)
            run = 1
    return out


async def _tx_wire(dut, stem, bp, expected):
    words, cfg, model = await load_and_start(dut, stem, bp)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 0
    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    for _ in range(30 * bp + 80):
        await sim.step()
    levels = [lvl for _, lvl in sim.tx_pin_log]
    start = next(i for i, v in enumerate(levels) if v == 1)
    actual = [levels[start + bp // 2 + k * bp] for k in range(len(expected))]
    return model, actual


@cocotb.test()
async def test_stuff_thr_tx_usb_override(dut):
    """USB threshold 4 over 0xFF: stuff after 4th and 8th one."""
    expected = usb_stuff([1] * 8, 4)
    assert expected == [1, 1, 1, 1, 0, 1, 1, 1, 1, 0]
    model, actual = await _tx_wire(dut, "stuff_thr_tx", 8, expected)
    assert model.stuff_thr == 4, model.stuff_thr
    assert actual == expected, f"wire {actual} != expected {expected}"
    assert not model.running


@cocotb.test()
async def test_stuff_thr_zero_keeps_usb_default(dut):
    """Threshold field 0 must fall back to the legacy USB threshold 6."""
    words, cfg, model = await load_and_start(dut, "stuff_thr_tx", 8)
    await cfg_write(dut, 0x4, 0x0004)     # threshold field 0, USB stuffer
    model.codec = 0x0004
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups = 0
    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    for _ in range(30 * 8 + 80):
        await sim.step()
    expected = usb_stuff([1] * 8, 6)
    assert expected == [1, 1, 1, 1, 1, 1, 0, 1, 1]
    levels = [lvl for _, lvl in sim.tx_pin_log]
    start = next(i for i, v in enumerate(levels) if v == 1)
    actual = [levels[start + 4 + k * 8] for k in range(len(expected))]
    assert model.stuff_thr == 6
    assert actual == expected, f"wire {actual} != expected {expected}"


@cocotb.test()
async def test_stuff_thr_tx_can_override(dut):
    """CAN threshold 4 over 0x0F: complement stuff after 4 equal bits."""
    bits = [(0x0F >> i) & 1 for i in range(8)]
    expected = can_stuff(bits, 4)
    assert expected == [1, 1, 1, 1, 0, 0, 0, 0, 1, 0]
    model, actual = await _tx_wire(dut, "stuff_thr_tx_can", 8, expected)
    assert model.stuff_thr == 4
    assert actual == expected, f"wire {actual} != expected {expected}"


async def _rx_bytes(dut, bp, wire, expect_err):
    words, cfg, model = await load_and_start(dut, "stuff_thr_rx", bp)
    assert model.stuff_thr == 4, model.stuff_thr
    world = WireWorld(dut)
    world.set_maps(cfg)
    din_vp = cfg["map"]["DIN"]
    await engine_start(dut, model)
    stim = [0] * (4 * bp)
    for b in wire:
        stim += [b] * bp
    stim += [0] * (6 * bp)
    sim = CoSim(dut, world, model)
    got = []
    for lvl in stim:
        ext = (lvl << din_vp) if din_vp < 19 else 0
        pop = (int(dut.rx_count.value) > 0) and (sim.cycle % 4 == 0)
        if pop:
            got.append(int(dut.rx_head.value))
        await sim.step(ext=ext, rx_pop=pop)
    while int(dut.rx_count.value) > 0:
        got.append(int(dut.rx_head.value))
        await sim.step(rx_pop=True)
    return model, got


@cocotb.test()
async def test_stuff_thr_rx_usb(dut):
    """RX with threshold 4: stuffed zeros after 4 ones are discarded."""
    wire = usb_stuff([1] * 8, 4)
    assert len(wire) == 10
    model, got = await _rx_bytes(dut, 32, wire, expect_err=False)
    assert model.rx_log == [0xFF], model.rx_log
    assert got == [0xFF], got
    assert not model.sticky_stuff
    assert int(dut.sticky_stuff.value) == 0


@cocotb.test()
async def test_stuff_thr_rx_usb_bad_stuff(dut):
    """A run of nine 1s (no stuffed 0 after the 4th one) must flag
    sticky_stuff; the remaining bits still assemble 0xFF."""
    wire = [1] * 9
    model, got = await _rx_bytes(dut, 32, wire, expect_err=True)
    assert model.sticky_stuff, "missing stuff bit was not flagged"
    assert model.rx_log == [0xFF], model.rx_log
    assert got == [0xFF], got
    assert int(dut.sticky_stuff.value) == 1
