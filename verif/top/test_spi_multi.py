# SPDX-License-Identifier: Apache-2.0
"""
test_spi_multi.py — MULTI-BYTE SPI frames: four bytes inside ONE CS window.

programs/spi_master_multi.asm is the mode-0 master with packet chaining
(CODEC_CFG[9]): four `SHIFT_IO 8` instructions where each successor is issued
on the previous byte's completion tick, so the half-bit grid runs straight
through the three byte boundaries and CS never rises inside the frame. The
target here is a bit-level register slave written from the bus spec alone — it
knows CPOL/CPHA and nothing about BIT_PERIOD, the engine, the shift count or
the chaining bit. It records every pin event, and every assertion below is
made on that record or on the host registers, so a wrong edge assignment or a
missing pause cannot pass by agreeing with the RTL.

Per mode the suite asserts, on the wire:
  * ONE CS-low window for the whole frame (no CS toggle between bytes);
  * exactly 16 SCLK edges per byte — 64 for the frame — alternating between
    the leading and trailing edge class;
  * the gap between consecutive SCLK edges is one half bit *everywhere*,
    including the byte boundaries: measured 8 cycles at BP=16 (HALF), which
    is what "the grid does not pause" means as a wire fact;
  * the sample sits on the sampling edge class, one BIT_PERIOD after the
    previous sample (16 cycles), including across the boundaries;
  * the four bytes arrive on MOSI in frame order, MSB first — they are not
    bit palindromes, so an LSB-first shift or a stale OSR byte changes them;
  * the three register bytes read back arrive on the host RX FIFO in frame
    order, behind the status byte the slave presents from the CS edge.

The negative case (`test_multi_unchained_pause`) loads the same image with
CODEC_CFG[9] cleared: still one CS window and still 64 edges, but every byte
boundary is the documented pause of HALF+3 cycles (measured 11 at BP=16; the
`S_FETCH -> S_FETCH2 -> S_EXEC` refetch), and bytes 1..3 leave as 0x00 because
nothing re-arms the OSR. That is the behaviour docs/ISA.md describes for a
non-chained shift, and it is what makes the chained number meaningful.

WHY MODES 0 AND 1 ONLY: the program parks SCLK at CPOL=0 before CS asserts,
which is the idle level of modes 0 and 1. Modes 2/3 idle high and would need a
park-high program of their own; their per-byte grid is covered by
verif/top/test_spi_modes.py. Both CPHA phases are run here because the
hand-over differs between them: CPHA=0 launches the successor's bit 0 on the
completion tick, CPHA=1 only enables the output buffer there and launches on
the following leading edge.
"""

import cocotb

from harness_top import bring_up, load_engine, spi_xfer, start_engine
# The edge classes, the bit-level register-slave peer, the window checker, the
# mode table and the bench bit period are shared with the engine bench:
# tools/spi_peer.py. `edge_classes` stays imported here as one of this
# module's public names, even though only the peer uses it.
from spi_peer import (BP, HALF, MODES, RELEASED, RegisterSlave, check_window,
                     edge_classes)  # noqa: F401

ENG0_BASE = 0x10
BYTES = 4                    # one command byte, then three read back

# RELEASED (tools/spi_peer.py) is this bus's idle level: verif/top/test_emu.py
# defaults EMU_EXT_IN to 0x1f and docs/EXTERNAL_CROSSCHECK.md calls the idle
# bus "released-high" (so an undriven wire reads 1 and is never None: "SCLK
# is parked at CPOL when CS falls" stays a wire fact).
PULL_UP = {"DATA": RELEASED, "CLK": RELEASED, "AUX": RELEASED}

CMD = 0x96
REGS = {CMD: [0xA5, 0x3C, 0xE1]}       # command -> the 3 bytes it reads back
STATUS = 0x5A                          # on MISO from the CS edge (mode 0/1)
SENT = [CMD, 0x11, 0x22, 0x33]         # four different, non-palindromic bytes
RECEIVED = [STATUS] + REGS[CMD]        # status, then the register, in order


def read_wire(sim, cfg):
    """The three SPI wires as the chip drives them (released = the pull-up)."""
    out = {}
    for key, slot in (("DATA", "mosi"), ("CLK", "sck"), ("AUX", "aux")):
        vp = cfg["map"][key]
        assert 5 <= vp <= 12, (
            f"vpin {vp} ({key}) is not a bidirectional uio pin, so the wire "
            f"cannot be observed")
        i = vp - 5
        if (sim.uio_oe >> i) & 1:
            out[slot] = (sim.uio_out >> i) & 1
        else:
            out[slot] = PULL_UP[key]
    out["cs"] = 0 if out["aux"] == 0 else 1
    return out


async def drive_until_frame_closes(sim, cfg, peer, max_cycles):
    """Tick the slave peer once per DUT clock until the CS window has closed.

    Bounded on purpose: a bench that waits for an event with no limit reports
    "no result" as "fine" when the DUT never produces it. Returns the number
    of cycles spent and asserts on the bound."""
    din = cfg["map"]["DIN"]
    for spent in range(1, max_cycles + 1):
        w = read_wire(sim, cfg)
        miso = peer.tick(sim.cycle, w["mosi"], w["sck"], w["cs"])
        await sim.step(ext_in=(0 if miso is None else miso << din))
        if peer.frames and peer.prev_cs == 1:
            return spent
    raise AssertionError(
        f"the CS window did not open and close within {max_cycles} cycles; "
        f"frames={len(peer.frames)}, edges="
        f"{len(peer.frames[0]['edges']) if peer.frames else 0} (the engine "
        f"never finished the frame, so no assertion below could be made)")


async def drain_host_rx(sim, n, max_cycles=6 * 16 * BP):
    """Pop n bytes out of the host RX FIFO (fed by the bridge).

    Bounded: the loop gives up after max_cycles of simulated time and the
    caller's assertion reports the shortfall, instead of hanging."""
    got = []
    spent = 0
    while len(got) < n and spent < max_cycles:
        c0 = sim.cycle
        st = await spi_xfer(sim, 0x06, read=True)
        while (st & 0x1F) and len(got) < n:
            got.append((await spi_xfer(sim, 0x04, read=True)) & 0xFF)
            st = await spi_xfer(sim, 0x06, read=True)
        if len(got) < n:
            for _ in range(4 * BP):
                await sim.step()
        spent += sim.cycle - c0
    assert len(got) == n, (
        f"the host RX FIFO delivered {len(got)} of {n} bytes within "
        f"{max_cycles} cycles; either the bridge route is wrong or the engine "
        f"did not PUSH_RX them")
    return got


async def one_frame(dut, mode, chain):
    """Run one four-byte frame with `mode` phasing and the chain bit on/off."""
    cpol, cpha = MODES[mode]
    assert cpol == 0, (
        "spi_master_multi.asm parks SCLK at CPOL=0; modes 2/3 need a park-high "
        "program (see the module docstring)")
    sim = await bring_up(dut)
    _, cfg = await load_engine(sim, 0, "spi_master_multi", bp=BP)
    codec = cfg["codec"]
    assert codec & 0x200, (
        "spi_master_multi must assemble with CODEC_CFG[9] set (`.chain 1`)")
    want = (codec & ~0xC00) | (cpha << 11) | (cpol << 10)
    if not chain:
        want &= ~0x200
    if want != codec:
        # the single difference from the assembled image
        await spi_xfer(sim, ENG0_BASE + 0x4, want)

    # engine 0 RX FIFO -> host RX, so the MISO half is observable
    await spi_xfer(sim, 0x08, 0x80 | 3)
    await spi_xfer(sim, 0x07, 0x01)
    # A chained frame takes all four bytes from the TX FIFO (one POP_TX and
    # three break-ins at the byte boundaries). The un-chained path only pops
    # the first one and sends zeros, so queueing one byte there is what the
    # program can consume: queue four and the loop-back starts a second frame
    # with the leftovers, which is a different claim from this one.
    queued = SENT if chain else SENT[:1]
    for b in queued:
        await spi_xfer(sim, ENG0_BASE + 0x9, b)
    await start_engine(sim, 0)

    peer = RegisterSlave(mode, REGS)
    spent = await drive_until_frame_closes(sim, cfg, peer,
                                           BYTES * 8 * BP + 10 * BP)

    dut._log.info(
        f"mode {mode} chain={int(chain)}: {len(peer.frames)} CS window(s) in "
        f"{spent} cycles, "
        f"{len(peer.frames[0]['edges']) if peer.frames else 0} SCLK edges, "
        f"MOSI {[hex(b) for b in peer.rx]}")
    return sim, cfg, peer, await drain_host_rx(sim, len(RECEIVED))


async def chained(dut, mode):
    sim, cfg, peer, got = await one_frame(dut, mode, chain=True)
    where = f"mode {mode} chained "

    assert len(peer.frames) == 1, (
        f"{where}: {len(peer.frames)} CS windows for one four-byte frame; CS "
        f"must stay low between bytes")
    f = peer.frames[0]
    check_window(f, mode, BYTES, HALF, where)
    gaps = [f["edges"][i + 1][0] - f["edges"][i][0]
            for i in range(len(f["edges"]) - 1)]
    dut._log.info(
        f"{where}measured: {len(f['edges'])} SCLK edges, gaps "
        f"{sorted(set(gaps))} (all {HALF} = HALF), byte boundaries "
        f"{[gaps[k] for k in range(len(gaps)) if (k + 1) % 16 == 0]}, "
        f"sample spacing "
        f"{sorted({f['samples'][k + 1][0] - f['samples'][k][0] for k in range(len(f['samples']) - 1)})}"
        f", BP={BP}")

    assert peer.rx == SENT, (
        f"{where}: the slave decoded {[hex(b) for b in peer.rx]} on MOSI, "
        f"expected {[hex(b) for b in SENT]} in frame order")
    assert got == RECEIVED, (
        f"{where}: the host RX FIFO holds {[hex(b) for b in got]}, expected "
        f"{[hex(b) for b in RECEIVED]} (status, then the three register bytes "
        f"in frame order)")
    assert set(peer.idle_sck) <= {MODES[mode][0]}, (
        f"{where}: SCLK rests at {sorted(set(peer.idle_sck))} while CS is "
        f"high, expected CPOL={MODES[mode][0]}")
    assert int(dut.dut.u_top.st_cf0.value) == 0
    assert int(dut.dut.u_top.st_ro0.value) == 0


@cocotb.test()
async def test_multi_chained_mode0(dut):
    """Mode 0: four bytes, one CS window, 64 edges, gaps all HALF."""
    await chained(dut, 0)


@cocotb.test()
async def test_multi_chained_mode1(dut):
    """Mode 1: the same frame with the sample and change classes swapped.

    CPHA=1 changes the hand-over as well as the phasing: the successor's bit 0
    must NOT appear on the completion tick but on the following leading edge,
    half a bit later. The grid and the edge count are unchanged.
    """
    await chained(dut, 1)


@cocotb.test()
async def test_multi_unchained_pause(dut):
    """**The negative case**: the same image with CODEC_CFG[9] cleared.

    One CS window and 64 edges still (that is the program), but every byte
    boundary pauses HALF+3 cycles — the documented `S_FETCH -> S_FETCH2 ->
    S_EXEC` refetch — and bytes 1..3 leave as 0x00 because nothing re-arms the
    OSR. The chained test above cannot pass by accident if this one fails.
    """
    sim, cfg, peer, got = await one_frame(dut, 0, chain=False)
    where = "mode 0 un-chained "

    assert len(peer.frames) == 1, (
        f"{where}: {len(peer.frames)} CS windows; the program holds CS low "
        f"for the whole frame either way")
    f = peer.frames[0]
    check_window(f, 0, BYTES, HALF + 3, where)
    gaps = [f["edges"][i + 1][0] - f["edges"][i][0]
            for i in range(len(f["edges"]) - 1)]
    dut._log.info(
        f"{where}measured: {len(f['edges'])} SCLK edges, gaps inside a byte "
        f"{sorted({g for k, g in enumerate(gaps) if (k + 1) % 16 != 0})}, byte "
        f"boundaries {[gaps[k] for k in range(len(gaps)) if (k + 1) % 16 == 0]}"
        f" (HALF+3={HALF + 3}), BP={BP}")

    assert peer.rx == [SENT[0], 0x00, 0x00, 0x00], (
        f"{where}: the slave decoded {[hex(b) for b in peer.rx]}; with the "
        f"chain off the OSR is not re-armed, so bytes 1..3 are 0x00")
    assert got == RECEIVED, (
        f"{where}: the host RX FIFO holds {[hex(b) for b in got]}, expected "
        f"{[hex(b) for b in RECEIVED]}")
