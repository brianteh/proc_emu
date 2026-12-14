# SPDX-License-Identifier: Apache-2.0
"""
test_parity_cosim.py — UART parity (8E1/8O1) cycle-exact against golden.py.

`docs/UART_FRAMING.md` quotes cycle offsets, BIT_PERIOD floors and one
negative result. Before this file none of those numbers had an artifact in
the tree that produced them: the chip-level suite (`verif/top/
test_uart_parity.py`) asserts the grid only as a bounded offset at
BIT_PERIOD=521, and nothing at all ran the parity programs against the
golden model.

What is asserted here, and why each one can fail:

  1. The parity transmitter's bit grid, exactly: every level change on the
     pad is at `k * BIT_PERIOD + d(k)` with `d(k)` the per-slot instruction
     lateness (1 for a data bit, 4 for the first slot after a shift, 8 for
     the slot after an append + hold). No tolerance: a wrong construction
     moves these by whole instruction cycles. Measured at the shipped
     BIT_PERIOD=521 *and* at BP=64, so "the offset is a constant in cycles,
     not a fraction of a bit" is a measurement, not an assumption.
  2. The same grid for eight bytes in both parity modes, plus the hand
     parity bit in slot 9 (never the CRC's own answer).
  3. The BIT_PERIOD floor of the parity transmitter and of the parity
     receiver, from both sides: readable/received at the floor, broken one
     cycle below it.
  4. The negative result that makes the transmitter's hold delay
     load-bearing: with the append but WITHOUT the following no-side-set
     wait, the parity level is a 3-cycle pulse, and the frame stays 11
     slots — a centre-sampling peer reads parity=1 for *every* byte. For
     bytes whose parity bit already equals the previous level (0x01, 0xFE)
     the broken form is bit-identical on the wire, which is why the grid
     checks below always include a byte from each class.
  5. `sticky_crcerr` stays clear across a whole transmit run: the
     construction needs no `CRC_OP` verify, so it raises no error flag.
  6. Both parities at the *shipped* bit period, in both directions:
     `test_8o1_at_the_shipped_bit_period` repeats the exact TX grid and the
     RX accept/reject set for ODD parity at BIT_PERIOD=521. 8E1 had those
     witnesses at 521 and 8O1 only at 64, which is a coverage hole a
     rate-dependent bug could hide in: the per-slot instruction lateness is
     a constant in cycles and therefore a different fraction of a bit at
     the two rates, so the parity slot's margin at 521 is not implied by the
     measurement at 64.

Every test is two checks in one, per verif/engine/harness.py: (a) the RTL
and the golden model agree every cycle on drive bits, FIFO counts, PC,
state, ISR/OSR, CRC and sticky flags — strict, no field is masked out — and
(b) a wire-level peer that trusts neither implementation (a hand-built frame
decoded from the pad, or a frame this test drives from its own bit list).

The width-1 CRC is what makes (a) worth having: the RTL must mask the LFSR
to its declared width at *every* site (feed and append advance), or the
register keeps state above `crc_w - 1` and the append stops reading the
width-w top bit. tools/golden.py masks; harness.compare() compares the raw
`crc`, so an unmasked site fails here at the cycle it happens.
"""

import tempfile
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

from asm import assemble
from golden import EngineModel
from harness import (ROOT, CoSim, WireWorld, cfg_write, engine_start,
                     load_and_start)

BP_UART = 521            # the shipped value: 115200 baud at 60 MHz
BP_FAST = 64             # same framing, shorter in sim time

ENGINE_REGS = {"crc_ctrl": 0x6, "crc_resid": 0x8}
DATA_BYTES = [0x00, 0xFF, 0x55, 0xAA, 0x01, 0x7F, 0x80, 0xFE]

# The parity transmitter's tail, in clock cycles past k*BIT_PERIOD: a data
# bit leaves one cycle after its slot boundary (the SHIFT_OUT pipeline
# slot), the slot driven by the instruction that follows the shift starts 4
# cycles in, and the stop bit after the append + hold starts 8 cycles in.
# These are instruction-cycle constants, so they do not scale with
# BIT_PERIOD (measured at BP=64 and BP=521 below).
LATE_DATA = 1
LATE_AFTER_SHIFT = 4
LATE_AFTER_APPEND = 8


# ---------------------------------------------------------------- oracles
def popcount(byte):
    return bin(byte & 0xFF).count("1")


def parity_bit(byte, odd):
    """Hand parity: even framing sends XOR(data), odd framing its complement.
    No CRC, no table, nothing shared with the firmware."""
    p = popcount(byte) & 1
    return p ^ 1 if odd else p


def frame_bits(byte, odd, corrupt_parity=False, corrupt_stop=False):
    """The wire bits of one frame, in transmission order. `odd=None` means
    "no parity slot": the 10-bit 8N1 frame."""
    bits = [0] + [(byte >> k) & 1 for k in range(8)]
    if odd is not None:
        p = parity_bit(byte, odd)
        bits.append(p ^ 1 if corrupt_parity else p)
    elif corrupt_parity:
        raise AssertionError("corrupt_parity needs a parity slot")
    bits.append(0 if corrupt_stop else 1)
    return bits


def want_offsets(bits, bp, parity_frame=True):
    """Where the level changes of a frame *must* be, exactly: at
    k*BIT_PERIOD for every adjacent-bit change, plus the instruction
    lateness of that slot's origin.

    An 8N1 frame ends at slot 9 (its stop bit is driven by the instruction
    after SHIFT_OUT, hence 4 cycles late). A parity frame has the append
    at 9 (4 late) and its stop bit at 10, which the hold delay pushes to
    8 late."""
    out = []
    for k in range(1, len(bits)):
        if bits[k] == bits[k - 1]:
            continue
        if k <= 8:
            late = LATE_DATA
        elif k == 9:
            late = LATE_AFTER_SHIFT
        else:
            late = LATE_AFTER_APPEND if parity_frame else LATE_AFTER_SHIFT
        out.append(k * bp + late)
    return out


def frame_starts(log, bp, idle_bits=2):
    """Falling edges preceded by >= idle_bits bit times of idle high."""
    starts, i = [], 0
    while i < len(log) - 1:
        if (log[i] == 1 and log[i + 1] == 0 and
                all(l == 1 for l in log[max(0, i + 1 - idle_bits * bp):i + 1])):
            starts.append(i + 1)
            i += 11 * bp
        i += 1
    return starts


def slots(log, start, bp, n=11):
    """The level a receiver that samples every bit centre would read."""
    return [log[start + k * bp + bp // 2] for k in range(n)]


def offsets(log, start, bp, n=11):
    return [t - start for t in range(start + 1, start + n * bp)
            if log[t] != log[t - 1]]


def decode(slot_levels):
    return sum(slot_levels[1 + k] << k for k in range(8))


# -------------------------------------------------------------- loaders
async def load_words(dut, words, cfg, bp, crc_ctrl=None):
    """`load_and_start` with an explicit word list: same reset, same program
    write, same config writes in the same order (verif/engine/harness.py), so
    the golden model is built identically. Needed only because the harness
    loader takes a *stem* from build/ and the "no hold" variant is a program
    this tree deliberately does not ship."""
    dut.rst_n.value = 0
    for _ in range(5):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    for i, w in enumerate(words):
        await FallingEdge(dut.clk)
        dut.prog_wr.value = 1
        dut.prog_waddr.value = i
        dut.prog_wdata.value = w
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.prog_wr.value = 0
    await RisingEdge(dut.clk)

    in_map = ((cfg["map"]["AIN"] & 0x1F) << 10) | \
             ((cfg["map"]["CIN"] & 0x1F) << 5) | (cfg["map"]["DIN"] & 0x1F)
    ctrl = cfg.get("crc_ctrl", 0) if crc_ctrl is None else crc_ctrl
    await cfg_write(dut, 0x1, in_map)
    await cfg_write(dut, 0x4, cfg.get("codec", 0))
    await cfg_write(dut, 0x5, cfg.get("crc_poly", 0))
    await cfg_write(dut, 0x6, ctrl)
    await cfg_write(dut, 0x8, cfg.get("crc_resid", 0))
    await cfg_write(dut, 0x3, bp)
    model = EngineModel(
        prog=words, bit_period=bp,
        in_map={"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                "AIN": cfg["map"]["AIN"]},
        prog_depth=len(words), codec=cfg.get("codec", 0),
        crc_poly=cfg.get("crc_poly", 0), crc_ctrl=ctrl,
        crc_resid=cfg.get("crc_resid", 0))
    return cfg, model


async def tx_capture(dut, stem, bp, byte, crc_ctrl=None, crc_resid=None,
                     words=None, cfg=None):
    """Load a transmitter, push exactly one byte, return the DATA-vpin log
    (one level per cycle), the model and the bench's sticky flags.

    The byte is pushed *after* three idle bit times, so exactly one start
    edge is in the capture and the idle-high run is unambiguous."""
    if words is None:
        _, cfg, model = await load_and_start(dut, stem, bp)
    else:
        cfg, model = await load_words(dut, words, cfg, bp, crc_ctrl=crc_ctrl)
    if crc_ctrl is not None:
        # the parity mode is CRC_CTRL[6]; write it while the engine is parked
        # on its first POP_TX (idle line), so the RTL register and the
        # model's copy cannot disagree for a cycle
        model.crc_ctrl = crc_ctrl
        await cfg_write(dut, ENGINE_REGS["crc_ctrl"], crc_ctrl)
    if crc_resid is not None:
        # this program has no CRC_OP verify: the residue is not read, and the
        # test proves it by writing one that would invert a verify
        model.crc_resid = crc_resid
        await cfg_write(dut, ENGINE_REGS["crc_resid"], crc_resid)
    world = WireWorld(dut)
    world.set_maps(cfg)
    world.pull_ups |= 1 << cfg["map"]["DATA"]
    await engine_start(dut, model)

    sim = CoSim(dut, world, model)
    for _ in range(3 * bp):
        await sim.step()
    await sim.step(tx_push=True, tx_byte=byte)
    for _ in range(len(frame_bits(byte, False)) * bp + 60):
        await sim.step()
    return [lvl for _, lvl in sim.tx_pin_log], model, dut


async def rx_capture(dut, stem, bp, bits, crc_resid=0, lead_bits=3,
                     tail_bits=3):
    """Load the parity receiver, drive one frame from the test's own bit
    list, return what the engine pushed."""
    _, cfg, model = await load_and_start(dut, stem, bp)
    if crc_resid:
        model.crc_resid = crc_resid
        await cfg_write(dut, ENGINE_REGS["crc_resid"], crc_resid)
    world = WireWorld(dut)
    world.set_maps(cfg)
    din = cfg["map"]["DIN"]
    await engine_start(dut, model)
    sim = CoSim(dut, world, model)
    wave = ([1] * (lead_bits * bp) + [b for b in bits for _ in range(bp)] +
            [1] * (tail_bits * bp))
    for lvl in wave:
        await sim.step(ext=(lvl & 1) << din)
    return list(model.rx)


@cocotb.test()
async def test_the_residue_is_not_a_mode_selector(dut):
    """The transmitter's mode is `CRC_CTRL[6]` and nothing else.

    The two-register route ("set the init bit, and set the residue") only
    exists in the verify+branch alternative of the doc: there init and
    residue together decide the polarity, so setting *both* inverts the bit
    the branch drives. The shipped program contains no `CRC_OP` verify, so a
    host that writes a residue changes nothing — asserted here, because a
    comment that advertises two selectors is how a host silently ends up in
    the wrong convention."""
    BP = BP_FAST
    reference = frame_bits(0xAA, False)
    for resid in (0, 1):
        log, model, _ = await tx_capture(dut, "uart_parity_tx", BP, 0xAA,
                                         crc_ctrl=0x0081, crc_resid=resid)
        s = frame_starts(log, BP)[0]
        assert slots(log, s, BP) == reference, (
            f"CRC_RESID={resid} changed the frame to {slots(log, s, BP)}; "
            f"the residue is not a mode selector and writing one must do "
            f"nothing (want {reference})")
        assert model.crc_resid == resid, "the write did not reach the model"
    dut._log.info("CRC_RESID=0 and 1 both send the same 8E1 frame")


@cocotb.test()
async def test_back_to_back_frames_need_idle(dut):
    """Two 8E1 frames with **zero** idle between them: the receiver arms its
    `WAIT_COND` a few cycles after the stop bit's centre, so a start edge that
    arrives on the arming cycle is not seen and the second byte is silently
    lost. Swept, so the boundary in the doc is a measurement."""
    first, second = 0xC3, 0x3C
    both = frame_bits(first, False) + frame_bits(second, False)
    seen = {}
    for bp in (62, 64, 65, 66, 67, 68, 70):
        got = await rx_capture(dut, "uart_parity_rx", bp, both)
        seen[bp] = got
        dut._log.info("no-idle pair at BP=%d: %s", bp, got)
    assert seen[64] == [first], (
        f"at BP=64 the second of two back-to-back frames should be dropped "
        f"(measured), got {seen[64]}")
    assert seen[65] == [first, second], (
        f"at BP=65 both back-to-back frames should arrive (measured), got "
        f"{seen[65]}")
    for bp in (66, 67, 68, 70):
        assert seen[bp] == [first, second], (
            f"BP={bp} is above the measured boundary and lost a byte: "
            f"{seen[bp]}")


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_parity_tx_grid_at_the_shipped_bit_period(dut):
    """The numbers docs/UART_FRAMING.md quotes for BIT_PERIOD=521, exactly:
    the 8E1 frame of 0xAA (parity edge 9*BP+4, stop edge 10*BP+8), the 8E1
    frame of 0x55 on the same grid, and the stock 8N1 transmitter's own
    frame as the reference — measured on two programs, not one."""
    BP = BP_UART
    log, _, bench = await tx_capture(dut, "uart_parity_tx", BP, 0xAA)
    s = frame_starts(log, BP)[0]
    got = offsets(log, s, BP)
    assert got == [1043, 1564, 2085, 2606, 3127, 3648, 4169,
                   9 * BP + 4, 10 * BP + 8], (
        f"8E1 frame of 0xAA at BP={BP}: level changes at {got}, want "
        f"[1043, 1564, 2085, 2606, 3127, 3648, 4169, {9 * BP + 4}, "
        f"{10 * BP + 8}]")
    assert slots(log, s, BP) == frame_bits(0xAA, False), (
        f"slots {slots(log, s, BP)} are not the hand frame of 0xAA")
    dut._log.info("BP=521 0xAA 8E1: slots %s offsets %s",
                  slots(log, s, BP), got)

    # the same program, a byte whose parity bit is 0 like its d7: no edge at
    # 9*BP at all, so this pins the grid without the parity edge
    log, _, _ = await tx_capture(dut, "uart_parity_tx", BP, 0x55)
    s = frame_starts(log, BP)[0]
    assert offsets(log, s, BP) == [522, 1043, 1564, 2085, 2606, 3127, 3648,
                                  4169, 10 * BP + 8], (
        f"8E1 frame of 0x55: {offsets(log, s, BP)}")
    assert slots(log, s, BP) == frame_bits(0x55, False)

    # the stock 8N1 transmitter on the same grid: its stop edge is 9*BP+4, so
    # "one extra bit period" is the only difference between the framings
    log, _, _ = await tx_capture(dut, "uart_tx", BP, 0x55)
    s = frame_starts(log, BP)[0]
    got = offsets(log, s, BP)
    assert got == [522, 1043, 1564, 2085, 2606, 3127, 3648, 4169, 9 * BP + 4], (
        f"8N1 frame of 0x55 at BP={BP}: {got}")
    assert slots(log, s, BP, 10) == frame_bits(0x55, None)

    # no CRC_OP verify anywhere in the transmit path, so the sticky error the
    # verify would raise must still be clear after three whole frames
    assert int(bench.sticky_crcerr.value) == 0, (
        "sticky_crcerr is set after transmit-only frames; the append path is "
        "raising the flag the verify path owns")
    assert int(bench.sticky_config.value) == 0
    dut._log.info("sticky_crcerr clear after 3 frames")


@cocotb.test()
async def test_8o1_at_the_shipped_bit_period(dut):
    """ODD parity at BIT_PERIOD=521, both directions.

    The shipped-BP witnesses were 8E1-only: the exact TX grid at 521
    (`…::test_parity_tx_grid_at_the_shipped_bit_period`) and the RX
    accept/reject set at 521 (only in the chip-level suite). 8O1 was measured
    at BP=64 and nowhere else, and the per-slot instruction lateness is a
    constant in *cycles*: at BP=521 it is 0.8% of a bit, at BP=64 it is 6%.
    A mode-dependent timing difference would therefore sit in the one place
    the existing measurements do not look, so this repeats both directions
    for `CRC_CTRL[6]=1` / `CRC_RESID=1` at the shipped rate.

    TX: eight bytes on the exact grid, no tolerance, the hand parity bit in
    slot 9 — 8O1's parity bit is the complement of 8E1's, so the frames
    differ from the 8E1 ones this file already asserts byte for byte.
    RX: a valid 8O1 frame is pushed, its parity-flipped twin, a low stop bit
    and the same byte framed as 8E1 are all dropped, and a good frame
    straight afterwards is still received."""
    BP = BP_UART
    mode = "8O1"
    for byte in DATA_BYTES:
        log, model, _ = await tx_capture(dut, "uart_parity_tx", BP, byte,
                                         crc_ctrl=0x0081 | 0x40)
        starts = frame_starts(log, BP)
        assert len(starts) == 1, (
            f"{mode} {byte:#04x} at BP={BP}: {len(starts)} start edges in the "
            f"capture")
        s = starts[0]
        want = frame_bits(byte, True)
        got_slots = slots(log, s, BP)
        assert got_slots == want, (
            f"{mode} {byte:#04x} at BP={BP}: slots {got_slots}, want {want}")
        assert got_slots[9] == parity_bit(byte, True), (
            f"{mode} {byte:#04x} at BP={BP}: parity slot {got_slots[9]}, hand "
            f"parity {parity_bit(byte, True)} (popcount {popcount(byte)})")
        got_off = offsets(log, s, BP)
        assert got_off == want_offsets(want, BP), (
            f"{mode} {byte:#04x} at BP={BP}: level changes at {got_off}, want "
            f"{want_offsets(want, BP)} (the same k*BP + instruction lateness "
            f"as at BP=64)")
        assert model.sticky_crcerr == 0, (
            f"{mode} {byte:#04x}: the model latched sticky_crcerr")
    dut._log.info("BP=521 8O1: 8 bytes on the exact grid %s",
                  want_offsets(frame_bits(0xAA, True), BP))

    for byte in (0x5A, 0xC3):
        assert await rx_capture(dut, "uart_parity_rx", BP,
                                frame_bits(byte, True),
                                crc_resid=1) == [byte], (
            f"{mode} at BP={BP}: a valid frame of {byte:#04x} was not "
            f"received")
        assert await rx_capture(dut, "uart_parity_rx", BP,
                                frame_bits(byte, True, corrupt_parity=True),
                                crc_resid=1) == [], (
            f"{mode} at BP={BP}: a parity-flipped frame of {byte:#04x} was "
            f"pushed")
        assert await rx_capture(dut, "uart_parity_rx", BP,
                                frame_bits(byte, True, corrupt_stop=True),
                                crc_resid=1) == [], (
            f"{mode} at BP={BP}: a frame of {byte:#04x} with a low stop "
            f"bit was pushed")
        assert await rx_capture(dut, "uart_parity_rx", BP,
                                frame_bits(byte, False),
                                crc_resid=1) == [], (
            f"{mode} at BP={BP}: a frame of {byte:#04x} framed as 8E1 was "
            f"pushed")
        assert await rx_capture(dut, "uart_parity_rx", BP,
                                frame_bits(byte, True),
                                crc_resid=1) == [byte], (
            f"{mode} at BP={BP}: the receiver did not resync after the "
            f"rejections")
    dut._log.info("BP=521 8O1: accept/reject/resync")


@cocotb.test()
async def test_parity_tx_grid_all_bytes_both_modes(dut):
    """Eight bytes in both parity modes at BP=64: the parity slot always
    carries the hand parity bit, the data slots decode to the byte, and every
    level change is on the exact grid (a one-instruction pulse would move
    one)."""
    BP = BP_FAST
    for odd in (False, True):
        mode = "8O1" if odd else "8E1"
        for byte in DATA_BYTES:
            log, model, _ = await tx_capture(
                dut, "uart_parity_tx", BP, byte,
                crc_ctrl=0x0081 | (0x40 if odd else 0))
            starts = frame_starts(log, BP)
            assert len(starts) == 1, (
                f"{mode} {byte:#04x}: {len(starts)} start edges in the "
                f"capture")
            s = starts[0]
            want = frame_bits(byte, odd)
            got_slots = slots(log, s, BP)
            got_off = offsets(log, s, BP)
            assert got_slots == want, (
                f"{mode} {byte:#04x}: slots {got_slots}, want {want}")
            assert got_off == want_offsets(want, BP), (
                f"{mode} {byte:#04x}: level changes at {got_off}, want "
                f"{want_offsets(want, BP)} (k*{BP} + instruction lateness)")
            assert decode(got_slots) == byte
            assert got_slots[9] == parity_bit(byte, odd), (
                f"{mode} {byte:#04x}: parity slot {got_slots[9]}, hand "
                f"parity {parity_bit(byte, odd)} (popcount "
                f"{popcount(byte)})")
            assert model.sticky_crcerr == 0, (
                f"{mode} {byte:#04x}: the model latched sticky_crcerr on a "
                f"transmit-only frame")
    dut._log.info("BP=64: 8 bytes x 2 modes on the exact grid")


@cocotb.test()
async def test_parity_tx_bit_period_floor(dut):
    """The parity transmitter needs BP >= 16: at 16 a centre-sampling peer
    reads every byte correctly, at 15 it does not. Both sides asserted, so
    the floor is not a guess on either side."""
    for bp, clean in ((16, True), (15, False)):
        bad = []
        for byte in DATA_BYTES:
            log, _, _ = await tx_capture(dut, "uart_parity_tx", bp, byte)
            starts = frame_starts(log, bp)
            assert len(starts) == 1, f"bp={bp} {byte:#04x}: {starts}"
            s = starts[0]
            want = frame_bits(byte, False)
            got = slots(log, s, bp)
            if got != want:
                bad.append((byte, got, want, offsets(log, s, bp)))
        if clean:
            assert not bad, (
                f"BP={bp} is the measured floor, but these bytes misread "
                f"there: {bad}")
        else:
            assert bad, (
                f"BP={bp} was measured to break the grid, but every byte "
                f"read correctly")
        dut._log.info("BP=%d: %d/8 bytes off the grid %s", bp, len(bad),
                      [(hex(b), o) for b, _, _, o in bad])


@cocotb.test()
async def test_parity_rx_cosim(dut):
    """The receiver, cycle-exact, in both modes: a valid frame is pushed, a
    parity-flipped frame and a low stop bit are not, a frame in the other
    convention is not, and a good frame straight after a rejection is."""
    BP = BP_FAST
    for odd in (False, True):
        mode = "8O1" if odd else "8E1"
        resid = 1 if odd else 0
        for byte in (0x5A, 0xC3):
            assert await rx_capture(dut, "uart_parity_rx", BP,
                                    frame_bits(byte, odd),
                                    crc_resid=resid) == [byte], (
                f"{mode}: a valid frame of {byte:#04x} was not received")
            assert await rx_capture(dut, "uart_parity_rx", BP,
                                    frame_bits(byte, odd,
                                               corrupt_parity=True),
                                    crc_resid=resid) == [], (
                f"{mode}: a parity-flipped frame of {byte:#04x} was pushed")
            assert await rx_capture(dut, "uart_parity_rx", BP,
                                    frame_bits(byte, odd, corrupt_stop=True),
                                    crc_resid=resid) == [], (
                f"{mode}: a frame of {byte:#04x} with a low stop bit was "
                f"pushed")
            assert await rx_capture(dut, "uart_parity_rx", BP,
                                    frame_bits(byte, not odd),
                                    crc_resid=resid) == [], (
                f"{mode}: a frame of {byte:#04x} framed as the other "
                f"convention was pushed")
            assert await rx_capture(dut, "uart_parity_rx", BP,
                                    frame_bits(byte, odd),
                                    crc_resid=resid) == [byte], (
                f"{mode}: the receiver did not resync after three rejected "
                f"frames")
    dut._log.info("BP=64: accept/reject/resync in both modes")


@cocotb.test()
async def test_parity_rx_bit_period_floors(dut):
    """Both measured floors, from both sides.

    The parity receiver accepts a good frame from BP=39; at BP=38 the answer
    depends on the parity bit (a byte whose parity bit is 1 arrives, one
    whose parity bit is 0 does not). It rejects a low stop bit only from
    BP=47 — one cycle below that, the frame's stop-bit check lands past the
    bit and reads the idle level, so a corrupt frame is pushed. The stock
    8N1 receiver has the same shape at 17/23."""
    ok = await rx_capture(dut, "uart_parity_rx", 39, frame_bits(0x5A, False))
    assert ok == [0x5A], f"a valid 8E1 frame at BP=39 gave {ok}"
    ok = await rx_capture(dut, "uart_parity_rx", 39, frame_bits(0xC3, False))
    assert ok == [0xC3], f"a valid 8E1 frame at BP=39 gave {ok}"

    low = await rx_capture(dut, "uart_parity_rx", 38, frame_bits(0x5A, False))
    assert low == [], f"parity-0 byte 0x5A arrived at BP=38: {low}"
    high = await rx_capture(dut, "uart_parity_rx", 38, frame_bits(0x01, False))
    assert high == [0x01], (
        f"at BP=38 a parity-1 byte is expected to arrive (the measured "
        f"failure is level-dependent), got {high}")

    for bp, want in ((47, []), (46, [0xC3])):
        got = await rx_capture(dut, "uart_parity_rx", bp,
                               frame_bits(0xC3, False, corrupt_stop=True))
        assert got == want, (
            f"low stop bit at BP={bp}: pushed {got}, want {want} -- the "
            f"measured reject floor is 47")

    ok = await rx_capture(dut, "uart_rx", 17, frame_bits(0xC3, None))
    assert ok == [0xC3], f"a valid 8N1 frame at BP=17 gave {ok}"
    got = await rx_capture(dut, "uart_rx", 16, frame_bits(0xC3, None))
    assert 0xC3 not in got, (
        f"at BP=16 the stock receiver delivered the byte intact ({got}); "
        f"the measured valid floor is 17")
    for bp, want in ((23, []), (22, [0xC3])):
        got = await rx_capture(dut, "uart_rx", bp,
                               frame_bits(0xC3, None, corrupt_stop=True))
        assert got == want, (
            f"8N1 low stop bit at BP={bp}: pushed {got}, want {want} -- the "
            f"measured reject floor is 23")
    dut._log.info("floors: parity rx 39/47, stock 8N1 rx 17/23")


@cocotb.test()
async def test_append_needs_the_hold(dut):
    """The construction the transmitter uses, measured against the one it
    does not: dropping the no-side-set wait turns the parity slot into a
    3-cycle pulse while the frame stays 11 slots, so a centre-sampling peer
    reads parity=1 for every byte. Also the case where the broken form is
    invisible on the wire, which is why the byte classes below matter."""
    BP = BP_FAST
    src = (ROOT / "programs/uart_parity_tx.asm").read_text().splitlines()
    hold = [ln for ln in src
            if ln.split(";")[0].split() == ["NOP_DLY", ".,", "2,",
                                            "TIMER_EXPIRED"]]
    assert len(hold) == 1, (
        f"the hold line moved or changed shape; this test deletes exactly "
        f"one line and found {hold}")
    tmp = Path(tempfile.mkdtemp()) / "uart_parity_tx_nohold.asm"
    tmp.write_text("\n".join(ln for ln in src if ln not in hold) + "\n")
    prog = assemble(tmp)
    assert len(prog.words) == 7, (
        f"the shipped transmitter is 8 words; without the hold it must be 7, "
        f"got {len(prog.words)}")

    # 0xAA: parity 0, d7 1 -- the append drives a *level change*, so the
    # pulse is visible
    log_n, _, _ = await tx_capture(dut, None, BP, 0xAA, words=prog.words,
                                   cfg=prog.cfg)
    s = frame_starts(log_n, BP)[0]
    off_n = offsets(log_n, s, BP)
    assert off_n[-2:] == [9 * BP + 4, 9 * BP + 7], (
        f"append without the hold: level changes {off_n}, want the parity "
        f"level to be driven at {9 * BP + 4} and undone at {9 * BP + 7} "
        f"(a 3-cycle pulse)")
    assert not any(abs(o - 10 * BP) <= 2 for o in off_n), (
        f"append without the hold still has an edge at 10*BP: {off_n}")
    assert slots(log_n, s, BP)[9] == 1, (
        f"append without the hold: a centre sampler reads parity slot "
        f"{slots(log_n, s, BP)[9]}, and the whole point is that it reads 1")
    assert slots(log_n, s, BP)[10] == 1, "the stop bit is still high"

    log_h, _, _ = await tx_capture(dut, "uart_parity_tx", BP, 0xAA)
    s = frame_starts(log_h, BP)[0]
    assert offsets(log_h, s, BP) == want_offsets(frame_bits(0xAA, False), BP), (
        f"with the hold: {offsets(log_h, s, BP)}")
    assert slots(log_h, s, BP) == frame_bits(0xAA, False)

    # 0x01 and 0xFE: the parity bit equals d7, so the broken form puts the
    # same levels on the wire as the shipped one. A test that only checked
    # these bytes would pass on the construction that corrupts every other
    # byte, so the equality is asserted rather than assumed.
    for byte in (0x01, 0xFE):
        log_n, _, _ = await tx_capture(dut, None, BP, byte, words=prog.words,
                                       cfg=prog.cfg)
        log_h, _, _ = await tx_capture(dut, "uart_parity_tx", BP, byte)
        sn = frame_starts(log_n, BP)[0]
        sh = frame_starts(log_h, BP)[0]
        assert slots(log_n, sn, BP) == slots(log_h, sh, BP) == \
            frame_bits(byte, False), (
            f"{byte:#04x}: the two constructions should agree on the wire")
    dut._log.info("hold: parity slot a bit wide; without it, a 3-cycle pulse")
