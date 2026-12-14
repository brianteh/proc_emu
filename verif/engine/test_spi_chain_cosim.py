# SPDX-License-Identifier: Apache-2.0
"""
test_spi_chain_cosim.py — auto-clock packet chaining (CODEC_CFG[9]) on the
engine bench: FOUR SPI bytes in ONE CS window, cycle-exact against
tools/golden.py.

The program is written for CPOL=0 (it parks SCLK low before CS, which is the
idle level of modes 0 and 1), so both CPHA phases are exercised by rewriting
CODEC_CFG[11]: mode 0 (sample on the leading edge) and mode 1 (sample on the
trailing one). Those are the two branches of the hand-over in the RTL --
CPHA=0 launches the successor's bit 0 on the completion tick, CPHA=1 only
enables the output buffer there and launches on the next leading edge -- so
both are co-simulated, not just the one the program's own config selects.

What is claimed, and how it can fail:

  (a) cycle-exact co-simulation. `harness.CoSim` compares the RTL and
      golden.py every cycle on every drive bit, FIFO count, PC, engine state,
      ISR/OSR, CRC and sticky flag. A hand-over that moves by one cycle — or
      a model that does not mirror it — breaks the comparison immediately.
      This is why the test exists: "the grid does not pause" is a cycle-level
      claim, and only a cycle-level reference can check it.
  (b) the wire carries ONE frame. A bit-level register slave, written
      from the bus spec alone (it knows CPOL/CPHA and nothing about
      BIT_PERIOD, the engine or the shift count), records every SCLK edge
      inside the CS window: 16 per byte, 64 for the frame, and the gaps
      between *all* consecutive edges are one half bit — including the three
      byte boundaries, which is exactly what a chained hand-over buys and
      what an un-chained one cannot give.
  (c) the negative case. The same assembled image with CODEC_CFG[9] cleared
      is loaded and measured: still one CS window and still 64 edges in four
      8-bit shifts, but every byte boundary shows the documented pause of
      HALF+3 cycles (`S_FETCH -> S_FETCH2 -> S_EXEC`, 3 cycles after the
      completion tick), and bytes 1..3 go out as 0x00 because nothing
      re-arms the OSR — the data side of the chain is gated with it.
  (d) the receive side. Four MISO bytes land in ISR lanes 3..0 (the MSB-first
      funnel shifts the whole 32-bit ISR, so four 8-bit shifts in a row
      accumulate exactly like one 32-bit shift) and the four PUSH_RX drain
      them in frame order.

Per shift the RTL's own half-bit timer is cross-checked against the wire it
produced: 16 ticks per 8-bit shift, one HALF apart, and the first tick of a
chained successor exactly HALF after the previous one's last tick.

Wiring: programs/spi_master_multi.asm — MOSI vpin 8, SCLK 9, CS 10 (all
driven by the engine), MISO vpin 3 (external stimulus). The three driven
wires are pulled up, the project's released-HIGH convention, so CS reads high
before the program asserts it.
"""

import cocotb

from harness import (CoSim, WireWorld, cfg_write, engine_start,
                     host_tx_push, load_and_start)
# The edge classes, the bit-level register-slave peer, the window checker, the
# mode table and the bench bit period are shared with the chip bench:
# tools/spi_peer.py, where the mode table and the two edge classes are written
# from the bus spec and not from the engine. `edge_classes` stays imported
# here as one of this module's public names, though only the peer uses it.
from spi_peer import (BP, HALF, MODES, RegisterSlave, check_window,
                      edge_classes)  # noqa: F401

ENGINE_S_SHIFT = 4        # localparam S_SHIFT in pe_engine.v

CMD = 0x96
REGS = {CMD: [0xA5, 0x3C, 0xE1]}       # command -> the 3 bytes it reads back
STATUS = 0x5A                          # on MISO from the CS edge (mode 0)
RECEIVED = [STATUS] + REGS[CMD]        # what the master clocks in, in order
SENT = [CMD, 0x11, 0x22, 0x33]         # ... and what it clocks out


def shift_pcs(words):
    """PCs of the shift-like instructions in the assembled image (opcodes
    3..6), so the test measures the program it actually loaded."""
    return [i for i, w in enumerate(words) if ((w >> 28) & 0xF) in (3, 4, 5, 6)]


async def run_window(dut, chain, mode=0):
    """Load spi_master_multi (optionally with CODEC_CFG[9] cleared, and with
    CODEC_CFG[11:10] set to `mode`), push four bytes and run one CS window."""
    words, cfg, model = await load_and_start(dut, "spi_master_multi", BP)
    assert cfg["codec"] & 0x200, (
        "spi_master_multi must assemble with CODEC_CFG[9] set; the program's "
        "`.chain 1` directive is what this test measures")
    cpol, cpha = MODES[mode]
    assert cpol == 0, (
        "the program parks SCLK low before CS, which is the idle level of "
        "modes 0 and 1 only; a CPOL=1 case needs its own park and is not "
        "overridden here")
    codec = (cfg["codec"] & ~0xC00) | (cpha << 11) | (cpol << 10)
    if not chain:
        codec &= ~0x200
    if codec != cfg["codec"]:
        # the only change from the assembled image: the chaining bit and/or
        # the clock phasing
        await cfg_write(dut, 0x4, codec)
        model.codec = codec

    world = WireWorld(dut)
    world.set_maps(cfg)
    for key in ("DATA", "CLK", "AUX"):
        vp = cfg["map"][key]
        if vp < 19:
            world.pull_ups |= 1 << vp       # released = HIGH on this bus
    din = cfg["map"]["DIN"]
    clk_vp = cfg["map"]["CLK"]

    # A chained frame consumes all four bytes (one POP_TX, three break-ins);
    # the un-chained path pops one and sends zeros, so one byte is all it can
    # take — four would start a second frame with the leftovers.
    for b in (SENT if chain else SENT[:1]):
        await host_tx_push(dut, model, b)
    await engine_start(dut, model)

    peer = RegisterSlave(mode, REGS)
    sim = CoSim(dut, world, model)
    ticks = {}          # pc -> [cycle of every half-bit tick of that shift]
    # bounded run: the frame is 4 x 8 x BP cycles; the bound is the assertion
    limit = len(SENT) * 8 * BP + 6 * BP
    while sim.cycle < limit:
        raw = world.compute_raw()
        wire = ((raw >> cfg["map"]["DATA"]) & 1,
                (raw >> clk_vp) & 1,
                (raw >> cfg["map"]["AUX"]) & 1)
        if (int(dut.dut.state.value) == ENGINE_S_SHIFT
                and int(dut.dut.bit_dly.value) == 1):
            ticks.setdefault(int(dut.dut.pc.value), []).append(sim.cycle)
        miso = peer.tick(sim.cycle, *wire)
        await sim.step(ext=(miso << din) if din < 19 else 0)
    assert peer.frames and peer.prev_cs == 1, (
        f"the CS window did not open and close within {limit} cycles "
        f"(frames={len(peer.frames)}, prev_cs={peer.prev_cs}); the frame "
        f"never finished, so the checks below would be vacuous")
    return words, model, peer, ticks


def check_grid(f, where, nbytes, boundary_gap, mode):
    """This bench's window contract: tools/spi_peer.check_window with the two
    assertions this file does not make switched off.

    `chained_window` asserts the park at CS itself, and the un-chained window
    was never checked for it; the MOSI-change attribution is not made on this
    bench either. Both stay off, so the assertion set here is exactly what it
    was before the checker moved - what moved is the shared code.
    """
    check_window(f, mode, nbytes, boundary_gap, where, park=False,
                 changes=False)


def check_shift_timer(words, ticks, where, boundary_gap):
    """The RTL's own half-bit timer, against the shifts the wire shows."""
    pcs = shift_pcs(words)
    assert len(pcs) == len(SENT), (
        f"{where}: the image holds {len(pcs)} shift-like instructions, "
        f"expected {len(SENT)}")
    assert sorted(ticks) == sorted(pcs), (
        f"{where}: shifts executed at PCs {sorted(ticks)}, expected {pcs}; a "
        f"different split (one 32-bit shift, or a skipped byte) changes this")
    for p in pcs:
        t = ticks[p]
        assert len(t) == 16, (
            f"{where}: the shift at PC {p} produced {len(t)} half-bit ticks, "
            f"expected 16 (8 bits x 2 edge classes)")
        assert {b - a for a, b in zip(t, t[1:])} == {HALF}, (
            f"{where}: the shift at PC {p} has tick gaps "
            f"{sorted({b - a for a, b in zip(t, t[1:])})}, expected {HALF}")
    boundaries = [ticks[pcs[k + 1]][0] - ticks[pcs[k]][-1]
                  for k in range(len(pcs) - 1)]
    assert set(boundaries) == {boundary_gap}, (
        f"{where}: the RTL issued the next shift {boundaries} cycles after the "
        f"previous completion tick, expected {boundary_gap} "
        f"({HALF} = on the completion tick, i.e. chained)")


def gaps_seen(f):
    """(distinct gaps inside a byte, distinct gaps at the byte boundaries)."""
    edges = f["edges"]
    g = [edges[i + 1][0] - edges[i][0] for i in range(len(edges) - 1)]
    return (sorted({x for k, x in enumerate(g) if (k + 1) % 16 != 0}),
            sorted({x for k, x in enumerate(g) if (k + 1) % 16 == 0}))


async def chained_window(dut, mode):
    words, model, peer, ticks = await run_window(dut, chain=True, mode=mode)
    where = f"mode {mode} chained frame"
    assert len(peer.frames) == 1, (
        f"{where}: {len(peer.frames)} CS windows for one frame; CS must stay "
        f"low across all four bytes")
    f = peer.frames[0]
    cpol = MODES[mode][0]
    assert f["sck_at_assert"] == cpol, (
        f"{where}: SCLK read {f['sck_at_assert']} on the cycle CS asserted, "
        f"expected CPOL={cpol}: the clock is parked before the window opens")
    check_grid(f, where, len(SENT), HALF, mode)
    check_shift_timer(words, ticks, where, HALF)
    inside, boundary = gaps_seen(f)
    dut._log.info(f"{where}: 1 CS window, {len(f['edges'])} SCLK edges, "
                  f"edge gaps inside a byte {inside}, at the byte boundaries "
                  f"{boundary} (HALF={HALF}, BP={BP}); sample spacing "
                  f"{sorted({f['samples'][k + 1][0] - f['samples'][k][0] for k in range(len(f['samples']) - 1)})}")

    assert peer.rx == SENT, (
        f"{where}: the slave decoded {[hex(b) for b in peer.rx]} on MOSI, "
        f"expected {[hex(b) for b in SENT]} in frame order (four different "
        f"bytes: a wrong byte, a stale OSR byte or an LSB-first shift changes "
        f"them)")

    # the receive half: status + the three register bytes, in frame order,
    # accumulated in ISR lanes 3..0 and drained by the four PUSH_RX
    assert model.rx_log == RECEIVED, (
        f"{where}: the engine queued {[hex(b) for b in model.rx_log]}, "
        f"expected {[hex(b) for b in RECEIVED]} (status then the register)")
    assert int(dut.rx_count.value) == len(RECEIVED), (
        f"{where}: RX FIFO holds {int(dut.rx_count.value)} bytes, expected "
        f"{len(RECEIVED)}")
    assert int(dut.sticky_config.value) == 0
    assert int(dut.sticky_rxovr.value) == 0


@cocotb.test()
async def test_multi_chained_one_window(dut):
    """Mode 0, four bytes, one CS window, no pause at the byte boundary.

    The claim is measured on the wire: 64 SCLK edges whose gaps are ALL one
    half bit, including the three byte boundaries. A hand-over that slipped by
    even one cycle would show up as a gap of HALF+1.
    """
    await chained_window(dut, 0)


@cocotb.test()
async def test_multi_chained_one_window_cpha1(dut):
    """Mode 1: the other hand-over branch.

    With CPHA=1 the successor's bit 0 must NOT change on the completion tick
    (the leading edge launches it, half a bit later), so the hand-over only
    enables the output buffer and loads the OSR. Both the cycle-exact co-sim
    and the wire grid have to hold with the sample and change classes swapped.
    """
    await chained_window(dut, 1)


@cocotb.test()
async def test_multi_unchained_pause(dut):
    """**The negative case.** The same image with CODEC_CFG[9] cleared.

    CS still stays low for four bytes (that is the program, not the chain),
    but every byte boundary is the documented 3-cycle fetch pause and the OSR
    is not re-armed, so bytes 1..3 go out as 0x00. If the chained test passed
    for the wrong reason — e.g. because chaining was effectively always on —
    this test fails, and vice versa.
    """
    words, model, peer, ticks = await run_window(dut, chain=False)
    where = "mode 0 un-chained frame"

    assert len(peer.frames) == 1, (
        f"{where}: {len(peer.frames)} CS windows; the program holds CS low "
        f"for the whole frame whether or not the chain is on")
    f = peer.frames[0]
    check_grid(f, where, len(SENT), HALF + 3, 0)
    check_shift_timer(words, ticks, where, HALF + 3)
    inside, boundary = gaps_seen(f)
    dut._log.info(f"{where}: 1 CS window, {len(f['edges'])} SCLK edges, "
                  f"edge gaps inside a byte {inside}, at the byte boundaries "
                  f"{boundary} (HALF={HALF}, BP={BP})")

    assert peer.rx == [SENT[0], 0x00, 0x00, 0x00], (
        f"{where}: the slave decoded {[hex(b) for b in peer.rx]}; with the "
        f"chain off nothing re-arms the OSR, so bytes 1..3 are 0x00. If they "
        f"carry the pushed bytes, the FIFO auto-load is not behind "
        f"CODEC_CFG[9]")
    assert model.rx_log == RECEIVED, (
        f"{where}: the engine queued {[hex(b) for b in model.rx_log]}, "
        f"expected {[hex(b) for b in RECEIVED]}")
