# SPDX-License-Identifier: Apache-2.0
"""test_misc.py — coverage for LOAD_CNT / DEC_JNZ / FLAG_SYNC.

These opcodes had RTL and golden implementations but no program/test use.
The probe runs a three-iteration loop, then set/wait/clear/wait-clear on a
software flag before halting; CoSim compares PC/state every cycle.
"""

import cocotb

from harness import CoSim, WireWorld, engine_start, load_and_start


@cocotb.test()
async def test_loop_and_flag_opcodes(dut):
    words, cfg, model = await load_and_start(dut, "misc_probe", 8)
    world = WireWorld(dut)
    world.set_maps(cfg)
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(300):
        await sim.step()

    assert not model.running, "probe did not halt"
    assert not model.sticky_timeout, "flag wait timed out"
    assert model.loop_cnt == 0, f"loop ended with count {model.loop_cnt}"
    assert not any(model.flags), f"flag state not clear: {model.flags}"
