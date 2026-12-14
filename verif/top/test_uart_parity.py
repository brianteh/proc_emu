# SPDX-License-Identifier: Apache-2.0
"""
test_uart_parity.py — UART parity framing (8E1 / 8O1) as pure firmware.

Nothing in `src/` knows what parity is: the transmitter shifts its parity bit
out of a width-1 serial CRC (x+1 *is* the parity polynomial, so the register
holds XOR(data) ^ init) with `CRC_OP` append, and the receiver validates the
frame with the same primitive — nine samples fed to the LFSR, then a
`CRC_OP` verify against a programmed residue — plus a level sample of the
parity bit at its centre. The programs are
`programs/uart_parity_tx.asm` and `programs/uart_parity_rx.asm`; the
mechanism and the wire contract are `docs/UART_FRAMING.md`.

The checks below trust neither program:

* the parity bit is computed here by hand (`bin(byte).count("1")`), never by
  the CRC the firmware uses;
* the bit *grid* is measured on the pad and compared against the transitions
  the frame bits *must* produce — every expected level change at k*BIT_PERIOD
  and **no other change anywhere in the frame**, so a parity bit that is one
  clock wide instead of one bit period wide fails here, not just a wrong
  parity value;
* the same grid check is run on a second engine carrying the stock 8N1
  transmitter (`programs/uart_tx.asm`), so "one extra bit, same bit period"
  is a measurement of two pads at once and the oracle is checked against a
  program that is proven elsewhere;
* a frame whose parity bit is flipped but whose stop bit is fine must be
  dropped, a frame whose stop bit is low must be dropped, and a frame in the
  *other* parity mode must be dropped, so the receiver cannot pass by
  ignoring a check or by ignoring the mode register;
* an 8N1 frame (no parity slot at all) is *not* detectable as such: when the
  byte's even parity is 0 the stop bit lands where the parity bit should be
  and the frame is dropped, but an 8N1 frame carrying e.g. 0x01 puts a 1 in
  that slot, which is a legal 8E1 frame of 0x01 — and is accepted. Both sides
  are asserted below, so nobody reads this suite as "8N1 is detected".
"""

import cocotb
from cocotb.triggers import FallingEdge

from harness_top import (bring_up, eng_base, load_engine, rx_count_from,
                         spi_xfer, start_engine)

# Pin plan (docs/ISA.md, chip top): vpin 8 = uio[3], the UART TX of the demo
# programs; vpin 3 = ui_in[6], the receive pin those programs read.
TX_VPIN = 8
RX_VPIN = 3
REF_VPIN = 10            # stock 8N1 transmitter on engine 2 (uio[5])

BP_FAST = 64             # coverage runs: same framing, shorter in sim time
BP_UART = 521            # the shipped value: 115200 baud at 60 MHz

DATA_BYTES = [0x00, 0xFF, 0x55, 0xAA, 0x01, 0x7F, 0x80, 0xFE]

# engine register bases and the per-engine registers used here
ENG0, ENG1, ENG2 = 0x10, 0x20, 0x30
CRC_CTRL, CRC_RESID = 0x6, 0x8
TX_DATA, RX_DATA, RX_STATUS = 0x9, 0xA, 0xC

# Tolerance on the bit grid, in clock cycles: this bench's substitute for the
# exact numbers, because it compares against the stock 8N1 transmitter on a
# second pin rather than against a model. The data bits ride the stock 8N1
# instruction path and land 1 cycle past k*BIT_PERIOD; what follows the data
# bits costs instruction slots, and those are constants in cycles, not
# fractions of a bit: the appended parity bit lands 4 cycles late (8 for the
# stop bit), and the 9N1 ninth data bit — which needs a POP_TX plus a BR_BIT
# first — 10 (11 for the stop). This file stays tolerant on purpose: it is the
# cross-check on a different bench, so a shared bug has to move both.
#
# Both constants are used at whichever BIT_PERIOD the test loaded, and both
# are exercised at BP=521 and BP=64 by
# test_tx_grid_tolerance_holds_at_both_bit_periods: that test re-applies
# check_grid at each period (the data edges land at k*BP+1, the parity edge at
# 9*BP+4 and the stop edge at 10*BP+8 at *both* periods, because the offsets
# are instruction cycles and do not scale) and fails if a slot moves. The
# exact, tolerance-free numbers live in verif/engine/test_parity_cosim.py,
# which asserts those offsets cycle for cycle at both bit periods and for both
# parities.
TOL_DATA = 4
TOL_TAIL = 14


# ---------------------------------------------------------------- oracles
def popcount(byte):
    return bin(byte & 0xFF).count("1")


def parity_bit(byte, odd):
    """Hand parity: even framing sends XOR(data), odd framing its complement.
    No CRC, no table, nothing shared with the firmware."""
    p = popcount(byte) & 1
    return p ^ 1 if odd else p


def frame_bits(byte, odd, corrupt_parity=False, corrupt_stop=False):
    """The wire bits of one frame, in transmission order.

    `odd` selects the parity convention; `odd=None` means "no parity slot",
    i.e. the 10-bit 8N1 frame the reference transmitter sends."""
    bits = [0] + [(byte >> k) & 1 for k in range(8)]
    if odd is not None:
        p = parity_bit(byte, odd)
        if corrupt_parity:
            p ^= 1
        bits.append(p)
    elif corrupt_parity:
        raise AssertionError("corrupt_parity needs a parity slot (odd is not "
                             "None)")
    bits.append(0 if corrupt_stop else 1)
    return bits


def vpin_level(sim, vpin):
    """Level presented on a virtual pin, read from the pad registers."""
    if 5 <= vpin <= 12:                       # uio[0..7]
        i = vpin - 5
        return (sim.uio_out >> i) & 1 if (sim.uio_oe >> i) & 1 else 1
    if 13 <= vpin <= 18:                      # uo_out[2..7]
        return (sim.uo >> (vpin - 11)) & 1
    raise AssertionError(f"vpin {vpin} is not an output in this test")


class PinTap:
    """Per-cycle pad recorder.

    Installed as `TopSim.on_step` so it also sees the cycles inside a host
    SPI transfer: a frame starts two cycles after its byte is pushed, which
    is *during* the next transaction, and a capture that began afterwards
    would miss the start edge and mis-decode the frame."""

    def __init__(self, sim, vpins):
        self.vpins = vpins
        self.logs = {v: [] for v in vpins}
        self._prev = sim.on_step
        sim.on_step = self._hook

    def _hook(self, sim):
        for v in self.vpins:
            self.logs[v].append(vpin_level(sim, v))
        if self._prev is not None:
            self._prev(sim)

    def detach(self, sim):
        sim.on_step = self._prev


def find_starts(log, bp):
    """Falling edges preceded by >= 2 bit periods of idle high: UART start
    bits. Frames are 11 bits, so scanning resumes after each one."""
    starts, i = [], 0
    while i < len(log) - 1:
        if (log[i] == 1 and log[i + 1] == 0 and
                all(l == 1 for l in log[max(0, i + 1 - 2 * bp):i + 1])):
            starts.append(i + 1)
            i += 11 * bp
        i += 1
    return starts


def slots(log, start, bp, n=11):
    """Level at the centre of each of the n bit slots of a frame."""
    return [log[start + k * bp + bp // 2] for k in range(n)]


def offsets(log, start, bp, n=11):
    """Cycle offsets (from the start edge) of the level changes in a frame."""
    return [t - start for t in range(start + 1, start + n * bp)
            if log[t] != log[t - 1]]


def want_offsets(bits, bp):
    """The level changes a frame *must* produce: k*BIT_PERIOD wherever two
    adjacent bits differ, and nowhere else."""
    return [k * bp for k in range(1, len(bits)) if bits[k] != bits[k - 1]]


def check_grid(log, start, bp, bits):
    """Compare the observed transitions with the ones the frame bits imply.

    Equal *counts* is the load-bearing part: it rejects an extra edge inside
    a bit slot (a one-clock-wide parity pulse), which a per-edge tolerance
    check alone would wave through. Returns the observed offsets."""
    want = want_offsets(bits, bp)
    got = offsets(log, start, bp, n=len(bits))
    assert len(got) == len(want), (
        f"the frame produced {len(got)} level changes at {got}; the bit "
        f"sequence {''.join(str(b) for b in bits)} implies {len(want)} at "
        f"{want} -- a slot is not exactly one BIT_PERIOD wide")
    for g, w in zip(got, want):
        k = w // bp
        tol = TOL_DATA if k <= 8 else TOL_TAIL
        assert abs(g - w) <= tol, (
            f"a level change at +{g} cycles is off the bit grid "
            f"({k} x {bp} = {w} +- {tol})")
    return got


def decode(slot_levels):
    return sum(slot_levels[1 + k] << k for k in range(8))


async def drive_frame(sim, bits, bp, tail_bits=3, lead_bits=2):
    """Hold a bit sequence on the receive pin: every bit exactly one bp long.
    `bits` may be one frame or several concatenated with no idle between
    them (back to back)."""
    idle = 1 << RX_VPIN
    for _ in range(lead_bits * bp):
        await sim.step(ext_in=idle)
    for bit in bits:
        for _ in range(bp):
            await sim.step(ext_in=(bit & 1) << RX_VPIN)
    for _ in range(tail_bits * bp):
        await sim.step(ext_in=idle)


async def rx_count(sim):
    """Engine 1's own RX FIFO depth (pe_top +0xC RX_STATUS is
    {head[7:0] at 15:8, 2'd0, count[5:1], full at bit 0}): the count is
    shifted by one, it is not the host layout. rx_count_from decodes it."""
    st = await spi_xfer(sim, eng_base(1) + RX_STATUS, read=True,
                        ext_in=1 << RX_VPIN)
    return rx_count_from(st)


async def rx_pop(sim):
    v = await spi_xfer(sim, ENG1 + RX_DATA, read=True, ext_in=1 << RX_VPIN)
    return v & 0xFF


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_tx_parity_bit_and_bit_grid(dut):
    """8E1 and 8O1 from one program: every frame carries the hand-computed
    parity bit for its data in the slot a receiver expects, and the data bits
    sit on the same grid as the stock 8N1 transmitter."""
    dut._log.info("UART parity TX: bit values and bit grid")
    sim = await bring_up(dut)

    # The reference: the shipped 8N1 transmitter, moved to its own pin so it
    # can run at the same time as the parity program.
    await load_engine(sim, 2, "uart_tx", maps={"DATA": REF_VPIN})
    # The parity transmitter at the shipped BIT_PERIOD, so the grid
    # comparison is against a real 115200-baud frame.
    await load_engine(sim, 0, "uart_parity_tx")
    await start_engine(sim, 2)
    await start_engine(sim, 0)

    seen_parity = {}
    for odd in (False, True):
        mode = "8O1" if odd else "8E1"
        # one program per mode: the mode is the CRC init bit (register +0x6),
        # rewritten while the engine is parked in POP_TX with the line idle
        await spi_xfer(sim, ENG0 + CRC_CTRL, 0x0081 | (0x40 if odd else 0))
        for byte in DATA_BYTES:
            # push and capture in one window: the frame starts before the
            # push transaction has finished
            tap = PinTap(sim, [TX_VPIN])
            await spi_xfer(sim, ENG0 + TX_DATA, byte)
            for _ in range(12 * BP_UART):
                await sim.step()
            tap.detach(sim)
            log = tap.logs[TX_VPIN]
            starts = find_starts(log, BP_UART)
            assert len(starts) == 1, (
                f"{mode} byte {byte:#04x}: {len(starts)} start edges in the "
                f"capture, want 1")
            s = slots(log, starts[0], BP_UART)
            got = decode(s)
            want_p = parity_bit(byte, odd)
            frame = frame_bits(byte, odd)
            edges = check_grid(log, starts[0], BP_UART, frame)
            dut._log.info("%s %02X -> data %02X parity %d stop %d edges %s",
                          mode, byte, got, s[9], s[10], edges)
            assert s[0] == 0, (
                f"{mode} byte {byte:#04x}: slot 0 is {s[0]}, want the start "
                f"bit low")
            assert got == byte, (
                f"{mode}: the data slots decode to {got:#04x}, sent "
                f"{byte:#04x}")
            assert s[9] == want_p, (
                f"{mode} byte {byte:#04x}: the parity slot is {s[9]}, hand "
                f"parity says {want_p} (popcount {popcount(byte)})")
            assert s[10] == 1, (
                f"{mode} byte {byte:#04x}: the slot after parity is {s[10]}, "
                f"want the stop bit high")
            seen_parity[(byte, odd)] = s[9]

    # The two modes must disagree on the wire for every byte in the list.
    for byte in DATA_BYTES:
        even, odd = seen_parity[(byte, False)], seen_parity[(byte, True)]
        assert even != odd, (
            f"byte {byte:#04x}: the parity slot is {even} in 8E1 and {odd} in "
            f"8O1; the init bit is not reaching the wire")

    # 8N1 versus 8E1 on the same byte: the data-bit edges are the same edges
    # (same start anchor, same bit period) and the frame is one bit longer.
    await spi_xfer(sim, ENG0 + CRC_CTRL, 0x0081)           # back to 8E1
    tap = PinTap(sim, [TX_VPIN, REF_VPIN])
    await spi_xfer(sim, ENG0 + TX_DATA, 0x55)
    await spi_xfer(sim, ENG2 + TX_DATA, 0x55)
    for _ in range(13 * BP_UART):
        await sim.step()
    tap.detach(sim)
    ref_log, par_log = tap.logs[REF_VPIN], tap.logs[TX_VPIN]
    r_starts = find_starts(ref_log, BP_UART)
    p_starts = find_starts(par_log, BP_UART)
    assert len(r_starts) == 1 and len(p_starts) == 1, (
        f"8N1 start edges {r_starts}, 8E1 start edges {p_starts}, want one "
        f"each")
    # The oracle is checked on the reference program too: an 8N1 frame of the
    # same byte must show exactly the transitions its 10 bits imply.
    r_off = check_grid(ref_log, r_starts[0], BP_UART, frame_bits(0x55, None))
    p_off = check_grid(par_log, p_starts[0], BP_UART, frame_bits(0x55, False))
    dut._log.info("8N1 edges %s / 8E1 edges %s", r_off, p_off)
    r_data = [o for o in r_off if o < 9 * BP_UART]
    p_data = [o for o in p_off if o < 9 * BP_UART]
    assert len(r_data) == len(p_data), (
        f"0x55 has {len(r_data)} data-bit edges in 8N1 ({r_data}) but "
        f"{len(p_data)} in 8E1 ({p_data})")
    for a, b in zip(r_data, p_data):
        assert abs(a - b) <= 2, (
            f"the 8E1 data-bit edges are not on the 8N1 grid: 8N1 {r_data}, "
            f"8E1 {p_data}")
    # The 8N1 stop edge is the last 8N1 edge; adding a parity slot must push
    # the stop edge out by about one bit period.
    r_stop, p_stop = r_off[-1], p_off[-1]
    assert abs(p_stop - (r_stop + BP_UART)) <= TOL_TAIL, (
        f"the 8E1 stop edge is at +{p_stop}, want one bit period "
        f"({BP_UART}) after the 8N1 stop edge at +{r_stop}: the parity slot "
        f"is not a bit period wide")


@cocotb.test()
async def test_tx_grid_tolerance_holds_at_both_bit_periods(dut):
    """TOL_DATA/TOL_TAIL are instruction-cycle constants, not fractions of a
    bit: the same frame produces the same edge offsets at BP=521 and BP=64.

    The engine suite asserts these offsets exactly with no margin; this is
    the chip-top cross-check, so it first runs the file's tolerant check_grid
    and then pins the exact offsets it measured at each period. If the offsets
    scaled with BIT_PERIOD, a slot would walk off the grid as BP shrank."""
    dut._log.info("UART parity TX: grid tolerance at BP=521 and BP=64")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "uart_parity_tx")
    await start_engine(sim, 0)

    byte = 0xAA          # parity 0, d7 1: an edge at the parity slot too
    frame = frame_bits(byte, False)

    for bp in (BP_UART, BP_FAST):
        # k*BP plus the instruction lateness of that slot's origin: data bits
        # 1, the appended parity bit 4, the stop bit 8. The same list is used
        # at both periods because those offsets are instruction cycles.
        want = [k * bp + (1 if k <= 8 else (4 if k == 9 else 8))
                for k in range(1, len(frame)) if frame[k] != frame[k - 1]]
        await spi_xfer(sim, ENG0 + 0x3, bp)      # BIT_PERIOD, while IDLE
        tap = PinTap(sim, [TX_VPIN])
        await spi_xfer(sim, ENG0 + TX_DATA, byte)
        for _ in range(12 * bp):
            await sim.step()
        tap.detach(sim)
        log = tap.logs[TX_VPIN]
        starts = find_starts(log, bp)
        assert len(starts) == 1, (
            f"BP={bp}: {len(starts)} start edges in the capture, want 1")
        edges = check_grid(log, starts[0], bp, frame)
        dut._log.info("BP=%d 0xAA 8E1 edges %s", bp, edges)
        assert edges == want, (
            f"BP={bp}: the 8E1 frame of 0xAA changed level at {edges}, want "
            f"{want} -- the offsets are instruction cycles, so they must not "
            f"scale with BIT_PERIOD")


@cocotb.test()
async def test_rx_accepts_valid_parity_and_drops_corrupt_frames(dut):
    """The receiver pushes exactly the bytes whose parity bit matches (and
    whose stop bit is high), in both modes, from one program."""
    dut._log.info("UART parity RX: accept valid, drop corrupt")
    sim = await bring_up(dut)

    await load_engine(sim, 1, "uart_parity_rx", bp=BP_FAST)
    await start_engine(sim, 1, ext_in=1 << RX_VPIN)

    for odd in (False, True):
        mode = "8O1" if odd else "8E1"
        # mode select: the width-1 residue the program verifies against
        await spi_xfer(sim, ENG1 + CRC_RESID, 1 if odd else 0,
                       ext_in=1 << RX_VPIN)
        assert await rx_count(sim) == 0, (
            f"{mode}: the RX FIFO is not empty before the first frame")

        for byte in DATA_BYTES:
            await drive_frame(sim, frame_bits(byte, odd), BP_FAST)
            n = await rx_count(sim)
            assert n == 1, (
                f"{mode} byte {byte:#04x}: RX count is {n} after a valid "
                f"frame, want 1")
            got = await rx_pop(sim)
            assert got == byte, (
                f"{mode}: received {got:#04x}, drove {byte:#04x}")

        # a frame with the parity bit flipped and a correct stop bit: only
        # the parity check can reject this one
        for byte in (0xA7, 0x3C):
            await drive_frame(sim, frame_bits(byte, odd, corrupt_parity=True),
                              BP_FAST)
            n = await rx_count(sim)
            assert n == 0, (
                f"{mode} byte {byte:#04x}: a frame with the parity bit "
                f"flipped reached the RX FIFO (count {n}) -- the parity bit "
                f"is not being checked")
            # and the program must be back at its idle state: a valid frame
            # straight afterwards is received normally
            await drive_frame(sim, frame_bits(byte, odd), BP_FAST)
            n = await rx_count(sim)
            assert n == 1, (
                f"{mode}: the receiver did not resync after a parity error "
                f"(count {n} after a valid frame)")
            assert await rx_pop(sim) == byte, (
                f"{mode}: the byte after a parity error is wrong")

        # the stop bit is still a stop bit: parity correct, stop low
        await drive_frame(sim, frame_bits(0x5A, odd, corrupt_stop=True),
                          BP_FAST)
        assert await rx_count(sim) == 0, (
            f"{mode}: a frame with a low stop bit was pushed -- the framing "
            f"check is gone")

        # the mode register is real: every byte framed with the *other*
        # convention carries the complemented parity bit, so all of them must
        # be dropped by this receiver. A receiver that hard-coded one
        # convention would pass every earlier check and fail only here.
        for byte in DATA_BYTES:
            await drive_frame(sim, frame_bits(byte, not odd), BP_FAST)
            n = await rx_count(sim)
            assert n == 0, (
                f"{mode} receiver accepted byte {byte:#04x} framed as "
                f"{'8O1' if not odd else '8E1'} (count {n}) -- the residue "
                f"register is not selecting the parity convention")
            assert parity_bit(byte, odd) != parity_bit(byte, not odd)
        # and the receiver is still healthy afterwards
        await drive_frame(sim, frame_bits(0x5A, odd), BP_FAST)
        assert await rx_pop(sim) == 0x5A, (
            f"{mode}: the receiver stopped working after a run of "
            f"wrong-convention frames")

    # an 8N1 frame (no parity slot, so the stop bit arrives where the parity
    # bit is expected) must not look like a valid parity frame *when the
    # byte's even parity is 0* — the stop bit (1) then contradicts the data
    await spi_xfer(sim, ENG1 + CRC_RESID, 0, ext_in=1 << RX_VPIN)
    bits = [0] + [(0x5A >> k) & 1 for k in range(8)] + [1]    # 8N1: 10 bits
    assert parity_bit(0x5A, False) == 0
    await drive_frame(sim, bits, BP_FAST, tail_bits=4)
    assert await rx_count(sim) == 0, (
        "an 8N1 frame (no parity slot) was pushed by the 8E1 receiver")
    await drive_frame(sim, frame_bits(0x5A, False), BP_FAST)
    assert await rx_pop(sim) == 0x5A, (
        "the receiver did not recover after rejecting an 8N1 frame")
    dut._log.info("8N1 frame rejected by the 8E1 receiver, parity frame "
                  "received after it")

    # ... and the aliasing case, which is the reason the claim above is
    # qualified: 0x01 has odd weight, so its even parity bit is 1, and an 8N1
    # frame of 0x01 puts that same 1 in the parity slot as its stop bit. The
    # 8E1 receiver accepts it, correctly — it cannot tell an 8N1 frame from
    # an 8E1 frame of the same byte, and neither can any UART.
    await spi_xfer(sim, ENG1 + CRC_RESID, 0, ext_in=1 << RX_VPIN)
    assert await rx_count(sim) == 0, (
        "the FIFO is not empty before the 8N1 aliasing case")
    assert parity_bit(0x01, False) == 1, (
        "the aliasing case needs a byte whose even parity bit is 1")
    aliased = [0] + [(0x01 >> k) & 1 for k in range(8)] + [1]  # 8N1 of 0x01
    await drive_frame(sim, aliased, BP_FAST, tail_bits=4)
    n = await rx_count(sim)
    assert n == 1, (
        f"an 8N1 frame carrying 0x01 is a legal 8E1 frame of 0x01 (parity "
        f"slot = stop bit = 1) and must be accepted, count {n} -- if this "
        f"ever fails, someone has started claiming 8N1 is detectable")
    assert await rx_pop(sim) == 0x01, "the aliased byte is wrong"
    dut._log.info("8N1 of 0x01 accepted as a legal 8E1 frame: 8N1 is not "
                  "detectable in general")


@cocotb.test()
async def test_9n1_ninth_bit_is_data(dut):
    """9N1: start + 9 data bits + stop, with the ninth bit taken from the LSB
    of a carrier byte the host queues behind the character.

    Nine data bits do not fit in an 8-bit FIFO word, so the framing costs two
    pushes per character; the carriers below deliberately set every *other*
    bit, so a program that tested the wrong bit of the carrier would fail."""
    dut._log.info("UART 9N1 TX: nine data bits, the last one from a carrier")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "uart_9n1")
    await start_engine(sim, 0)

    # (character, carrier): the ninth data bit is carrier[0], and the rest of
    # the carrier is 1s for a 0 and 1s for a 1 -- only bit 0 may matter.
    cases = [(0x55, 0xFF), (0x55, 0xFE), (0x00, 0xFF), (0xFF, 0xFE),
             (0xA5, 0xFF), (0x5A, 0xFE), (0x01, 0xFE), (0x80, 0xFF)]

    for data, carrier in cases:
        ninth = carrier & 1
        tap = PinTap(sim, [TX_VPIN])
        await spi_xfer(sim, ENG0 + TX_DATA, data)
        await spi_xfer(sim, ENG0 + TX_DATA, carrier)
        for _ in range(12 * BP_UART):
            await sim.step()
        tap.detach(sim)
        log = tap.logs[TX_VPIN]
        starts = find_starts(log, BP_UART)
        assert len(starts) == 1, (
            f"9N1 {data:#04x}/{ninth}: {len(starts)} start edges in the "
            f"capture, want 1")
        s = slots(log, starts[0], BP_UART)
        bits = [0] + [(data >> k) & 1 for k in range(8)] + [ninth, 1]
        edges = check_grid(log, starts[0], BP_UART, bits)
        dut._log.info("9N1 %02X ninth=%d -> slots %s edges %s",
                      data, ninth, s, edges)
        assert s[0] == 0, f"9N1 {data:#04x}: the start bit is {s[0]}"
        assert decode(s) == data, (
            f"9N1: the eight data slots decode to {decode(s):#04x}, sent "
            f"{data:#04x}")
        assert s[9] == ninth, (
            f"9N1 {data:#04x} carrier {carrier:#04x}: the ninth slot is "
            f"{s[9]}, the carrier's bit 0 says {ninth} -- the ninth data bit "
            f"is not coming from OSR[0]")
        assert s[10] == 1, (
            f"9N1 {data:#04x}: the slot after the ninth data bit is {s[10]}, "
            f"want the stop bit high")

    # 9E1 and 8E1 are both 11 bit times; the difference is what slot 9 means.
    # The 9N1 frame with carrier 0xFF puts a 1 there for 0x55 -- byte 0x55 has
    # even weight, so an 8E1 frame would put 0. Assert the two programs really
    # do disagree on the wire for the same character.
    await load_engine(sim, 2, "uart_parity_tx", maps={"DATA": REF_VPIN})
    await start_engine(sim, 2)
    tap = PinTap(sim, [TX_VPIN, REF_VPIN])
    await spi_xfer(sim, ENG0 + TX_DATA, 0x55)
    await spi_xfer(sim, ENG0 + TX_DATA, 0xFF)
    await spi_xfer(sim, ENG2 + TX_DATA, 0x55)
    for _ in range(12 * BP_UART):
        await sim.step()
    tap.detach(sim)
    n9 = slots(tap.logs[TX_VPIN], find_starts(tap.logs[TX_VPIN],
                                              BP_UART)[0], BP_UART)
    e1 = slots(tap.logs[REF_VPIN], find_starts(tap.logs[REF_VPIN],
                                               BP_UART)[0], BP_UART)
    dut._log.info("same byte 0x55: 9N1 slots %s / 8E1 slots %s", n9, e1)
    assert n9[:9] == e1[:9], (
        f"9N1 and 8E1 disagree before the tenth bit: {n9[:9]} versus "
        f"{e1[:9]}")
    assert n9[9] != e1[9], (
        f"the tenth bit is {n9[9]} in both frames (9N1 carrier 0xFF and 8E1 "
        f"of 0x55): the two framings are not distinguishable on the wire")
    assert n9[10] == e1[10] == 1, "both frames must end with a high stop bit"


# ------------------------------------------- waveforms one bit period cannot
# express
#
# `drive_frame` above puts every bit boundary on a multiple of one
# BIT_PERIOD, so it can only describe an ideal peer. A *tolerance* is
# meaningless against an ideal peer: docs/UART_FRAMING.md §4 quoted
# "+-4.76% for 11 bits" as arithmetic about a receiver that samples bit
# centres, with nothing in the tree that displaced a boundary by a fraction
# of a bit. The four tests below do exactly that — a skewed bit period
# (accumulating), independent per-boundary jitter (not accumulating), a start
# edge that arrives early (the tail of the previous frame), and a line held
# low, which no bit-period driver can express either. Every number they assert
# is in docs/UART_FRAMING.md §4.3/§5, measured at BIT_PERIOD=521 and 64 on this
# receiver. Both sides of each breakpoint are asserted, so none of these is a
# one-sided guess.

async def drive_segments(sim, segs):
    """Drive an exact waveform on the receive pin: a list of (level, cycles).

    Nothing else in this file can express a bit boundary that is not at
    k*BIT_PERIOD, which is the whole point of a jitter test. A zero-cycle
    segment is rejected rather than silently dropped: it means the caller
    computed a bit shorter than the clock it lives on (omit the segment
    instead)."""
    for level, cycles in segs:
        assert cycles >= 1, f"a segment of {cycles} cycles is not driven"
        for _ in range(cycles):
            await sim.step(ext_in=(level & 1) << RX_VPIN)


def bit_segments(bits, cycles):
    """(level, cycles) for every bit; `cycles` is one int or one per bit."""
    if isinstance(cycles, int):
        cycles = [cycles] * len(bits)
    return [(b, n) for b, n in zip(bits, cycles)]


def jitter_segments(bits, bp, j):
    """(level, cycles) with every internal bit boundary displaced by j.

    Boundary k (the start of bit k) sits at k*bp + (+j for odd k, -j for even
    k), so the frame starts and ends on the nominal grid while each internal
    edge wobbles by j cycles — never accumulating, the boundary of bit k is
    always within j of k*bp. `j` must leave every segment >= 1 cycle, i.e.
    j <= (bp - 1) // 2; the tested values do."""
    n = len(bits)
    disp = [0] * (n + 1)
    for k in range(1, n):
        disp[k] = j if k % 2 else -j
    return [(bits[k], bp + disp[k + 1] - disp[k]) for k in range(n)]


async def rx_drain(sim):
    """Pop every byte the receiver queued, in order (RX FIFO is 8 deep at
    the chip top, src/pe_top.v FIFO_DEPTH).

    Driving a whole scenario before reading keeps the receive pin unperturbed:
    `spi_xfer` holds `ext_in` for ~320 cycles, which is most of a bit at
    BP=64, so a status poll in the middle of a frame would be measuring the
    poll."""
    n = await rx_count(sim)
    return [await rx_pop(sim) for _ in range(n)]


async def arm_receiver(sim, bp, resid=0):
    """(Re)load the parity receiver at a bit period and residue, FIFO empty."""
    await rx_drain(sim)
    await load_engine(sim, 1, "uart_parity_rx", bp=bp)
    await start_engine(sim, 1, ext_in=1 << RX_VPIN)
    if resid:
        await spi_xfer(sim, ENG1 + CRC_RESID, resid, ext_in=1 << RX_VPIN)


async def try_jitter_frame(sim, bits, bp, j, lead=1, tail=1):
    """One frame whose internal boundaries are +-j off the grid, drained."""
    await drive_segments(sim, [(1, lead * bp)] + jitter_segments(bits, bp, j) +
                         [(1, tail * bp)])
    return await rx_drain(sim)


# --------------------------------------------------------------- GAP 1: 8O1
async def check_shipped_bp(sim, odd):
    """8O1 (and 8E1) accept/reject at BIT_PERIOD=521, one program."""
    mode = "8O1" if odd else "8E1"
    await arm_receiver(sim, BP_UART, 1 if odd else 0)

    await drive_frame(sim, frame_bits(0xC3, odd), BP_UART)
    assert await rx_count(sim) == 1, (
        f"{mode}: a valid frame at BIT_PERIOD={BP_UART} was not received")
    assert await rx_pop(sim) == 0xC3, (
        f"{mode}: the byte received at BIT_PERIOD={BP_UART} is wrong")

    await drive_frame(sim, frame_bits(0xC3, odd, corrupt_parity=True), BP_UART)
    assert await rx_count(sim) == 0, (
        f"{mode}: a parity-flipped frame at BIT_PERIOD={BP_UART} was pushed "
        f"-- the parity check is not working at the shipped bit period")

    # two frames with no idle gap at all: the stop/parity decisions must fit
    # inside the stop bit, otherwise the receiver misses the next start edge
    await drive_frame(sim, frame_bits(0xC3, odd) + frame_bits(0x3C, odd),
                      BP_UART)
    assert await rx_count(sim) == 2, (
        f"{mode} back-to-back frames at BIT_PERIOD={BP_UART}: only "
        f"{await rx_count(sim)} of 2 bytes arrived -- the receiver is still "
        f"inside the stop bit when the next start edge arrives")
    assert [await rx_pop(sim), await rx_pop(sim)] == [0xC3, 0x3C], (
        f"{mode}: the back-to-back frames were received out of order")


@cocotb.test()
async def test_parity_rx_at_shipped_bp_both_modes(dut):
    """8E1 and 8O1 at BIT_PERIOD=521 (115200 baud at 60 MHz), not just 64.

    Odd parity was proven at BP=64 and at the engine level, but not on this
    bench at the rate the programs ship; this runs the same
    accept/reject/recover sequence for both residues. Each mode is armed
    separately, so the residue lookup is not carried over from the other
    mode."""
    dut._log.info("UART parity RX at BIT_PERIOD=521: 8E1 and 8O1")
    sim = await bring_up(dut)
    for odd in (False, True):
        await check_shipped_bp(sim, odd)
        dut._log.info("%s at BIT_PERIOD=%d: valid accepted, corrupt dropped, "
                      "two frames back to back received",
                      "8O1" if odd else "8E1", BP_UART)


# -------------------------------------------------- GAP 2a/2b: the tolerance
@cocotb.test()
async def test_skew_tolerance_curve(dut):
    """How far a peer's *bit period* may be off, measured cycle for cycle.

    Every bit of the frame is `BP + d` cycles instead of `BP`: that is the
    classic accumulated baud error, the one docs/UART_FRAMING.md §4 could
    only describe as arithmetic (`+-0.5/(N-0.5)` = +-4.76% for 11 bits) since
    nothing in the tree displaced a boundary. Both sides of every boundary are
    asserted here, so the doc's numbers are measurements: the frame arrives
    intact at `d` and does not arrive intact at `d + 1` (in the direction the
    window closes).

    The measured windows are *not* symmetric: a slow peer (positive `d`) is
    allowed more than a fast one, because the receiver's sampling grid sits a
    few instruction cycles later than the nominal bit centres and the last
    decision of the frame is the stop bit at 10.5 bit times. At BP=64 the
    fast direction is only a few cycles wide — the constant instruction
    lateness is a much larger fraction of a bit — which is why the same
    receiver tolerates -4.6%..+5.4% (8E1) at the shipped rate but only
    -1.6%..+7.8% there (8O1: -5.2%..+6.0% and -3.1%..+7.8%). At BP=47 (the
    reject floor, §4.2) the fast direction is nearly gone: one cycle fast and
    the byte is lost.
    """
    sim = await bring_up(dut)
    byte = 0x55          # alternating: any sample shift corrupts the data
    # (bp, odd, d -> intact?). Every entry is asserted; the boundary entries
    # are the measurement and the interior ones would catch a hole.
    cases = {
        (BP_UART, False): {-25: False, -24: True, -20: True, -10: True,
                           0: True, 10: True, 20: True, 27: True, 28: True,
                           29: False},
        (BP_UART, True): {-28: False, -27: True, -26: True, 0: True,
                          30: True, 31: True, 32: False},
        (BP_FAST, False): {-2: False, -1: True, 0: True, 4: True, 5: True,
                           6: False},
        (BP_FAST, True): {-3: False, -2: True, 0: True, 4: True, 5: True,
                          6: False},
        (47, False): {-1: False, 0: True, 4: True, 5: False},
        (47, True): {-2: False, -1: True, 0: True, 4: True, 5: False},
    }
    for (bp, odd), probes in cases.items():
        await arm_receiver(sim, bp, 1 if odd else 0)
        bits = frame_bits(byte, odd)
        for d, want in probes.items():
            # every bit is BP+d, i.e. the error accumulates: drive the
            # bit-length waveform directly, not the boundary-offset one.
            await drive_segments(sim, [(1, bp)] +
                                 bit_segments(bits, bp + d) + [(1, bp)])
            got = await rx_drain(sim)
            accepted = got == [byte]
            assert accepted == want, (
                f"{'8O1' if odd else '8E1'} at BP={bp}, every bit "
                f"{bp + d} cycles ({100.0 * d / bp:+.2f}% of a bit): "
                f"received {got}, want {'the byte intact' if want else 'no '
                'intact byte'} -- this is the measured edge of the skew "
                f"window")
        lo, hi = min(probes), max(probes)
        dut._log.info("skew BP=%d %s: probes %+d..%+d cycles = "
                      "%+.2f%%..%+.2f%%", bp, "8O1" if odd else "8E1",
                      lo, hi, 100.0 * lo / bp, 100.0 * hi / bp)


@cocotb.test()
async def test_per_boundary_jitter_is_not_cumulative(dut):
    """Independent per-boundary jitter is tolerated far better than skew.

    Every internal boundary is displaced: bit k starts at k*BP + (+j for odd
    k, -j for even k), so each *edge* is off by j cycles but the error never
    accumulates — bit k always starts within j of k*BP, and the frame is still
    11 bit times long. This is the other half of the tolerance story: a
    displaced edge is not what kills a UART frame, an accumulating period
    error is.

    Measured on this receiver, both sides of every number asserted:

    | BIT_PERIOD | 8E1 | 8O1 |
    |---|---|---|
    | 521 | +-241 cycles (46.2%) pass, +-242 fail | +-250 (48.0%) pass, +-251 fail |
    | 64 | +-12 (18.8%) pass, +-13 fail | +-21 (32.8%) pass, +-22 fail |

    Against the same receiver's uniform-skew intact windows (-24..+28 and
    -27..+31 at BP=521; -1..+5 and -2..+5 at BP=64), the non-accumulating
    budget is about eight times larger at the shipped rate and several times
    larger at BP=64. The parity modes differ because the decision chains
    reach the stop-bit sample through different branch slots, so the effective
    sample point differs by a cycle; the early direction is the one that
    closes first, which is why both signs are driven.
    """
    sim = await bring_up(dut)
    byte = 0x55
    # (bp, odd) -> largest j that still delivers the byte; j+1 does not.
    cases = {(BP_UART, False): 241, (BP_UART, True): 250,
             (BP_FAST, False): 12, (BP_FAST, True): 21}
    for (bp, odd), jmax in sorted(cases.items()):
        await arm_receiver(sim, bp, 1 if odd else 0)
        bits = frame_bits(byte, odd)
        for j, want in ((0, True), (jmax // 2, True), (jmax, True),
                        (jmax + 1, False)):
            got = await try_jitter_frame(sim, bits, bp, j)
            assert (got == [byte]) == want, (
                f"{'8O1' if odd else '8E1'} at BP={bp}, per-boundary "
                f"jitter +-{j} cycles ({100.0 * j / bp:+.1f}% of a bit) "
                f"alternating: received {got}, want "
                f"{'the byte intact' if want else 'no intact byte'} -- this "
                f"is the measured edge of the jitter window, not the "
                f"accumulating-skew edge")
        dut._log.info("jitter BP=%d %s: +-%d cycles (%.1f%% of a bit) "
                      "tolerated, +-%d not", bp,
                      "8O1" if odd else "8E1", jmax, 100.0 * jmax / bp,
                      jmax + 1)


@cocotb.test()
async def test_start_edge_may_arrive_early(dut):
    """The asymmetric case: the next start edge arrives early.

    Two frames with the *previous* stop bit shortened by `g` cycles, so the
    start edge of the second frame arrives g cycles before the nominal end of
    the first. This is the tail margin a real peer runs on, and it is the one
    direction that is not symmetric with a late edge (any amount of idle is
    fine). Measured at BP=521 (8E1): the start edge may arrive **228 cycles
    (43.8% of a bit) early** — the first frame's stop sample lands at 10.5 bit
    times, and everything after it until the next start edge is idle — and
    229 kills at least one of the two bytes. At BP=64 the same construction
    needs the edge **one cycle late**: the arming of `WAIT_COND`
    (docs/UART_FRAMING.md §5) dominates, so even the nominal boundary (gap 0)
    is too early, and gap 1 passes. That is the same limit as the zero-idle
    boundary at BP=65, not a tail-sampling limit.

    Both frames are checked at once: the assertion is that *both* bytes
    arrive, so an early edge that corrupts the preceding stop bit fails here
    as well as an early edge that lands inside the next start bit.
    """
    sim = await bring_up(dut)
    a, b = 0x5A, 0xC3

    async def two_frames(gap):
        segs = [(1, bp)] + [(bit, bp) for bit in frame_bits(a, False)[:-1]]
        segs += [(1, bp + gap)]              # the stop bit, +/- the gap
        segs += [(bit, bp) for bit in frame_bits(b, False)]
        segs += [(1, bp)]
        await drive_segments(sim, segs)
        return await rx_drain(sim)

    for bp, gaps in ((BP_UART, {-229: False, -228: True, 0: True,
                                1042: True}),
                     (BP_FAST, {-1: False, 0: False, 1: True, 64: True})):
        await arm_receiver(sim, bp, 0)
        for gap, want in gaps.items():
            got = await two_frames(gap)
            assert (got == [a, b]) == want, (
                f"BP={bp}, start edge {gap:+d} cycles around the nominal "
                f"frame boundary ({100.0 * gap / bp:+.1f}% of a bit): "
                f"received {[hex(v) for v in got]}, want "
                f"{'both bytes' if want else 'not both bytes'}")
        dut._log.info("tail BP=%d: %s", bp, sorted(gaps.items()))


# ------------------------------------------------- GAP 3: a line held low
#
# A break is a line held low, and this receiver has no way to report one:
# its only start condition is `WAIT_COND ..., 0, DATA_FALL`
# (`programs/uart_parity_rx.asm`, WAIT_S), and `fall` is `~q1 & q2` out of
# the two-flop synchroniser in `src/pe_sync.v`. A low is attended only if the
# synchroniser sampled a high in the two clocks before it. Everything below
# follows from that one sentence, in both directions:
#
#   * a low with no sampled high in front of it is not attended at all -- no
#     start edge exists, so the engine stays in WAIT_S and nothing is pushed.
#     `arm_receiver_on_low_pin` constructs it; the test's first half asserts
#     it at BP=521 and 64, both parity modes, 10..60 bit times of low.
#   * a low with a falling edge in front of it, followed by a real frame, is
#     attended twice: at the low's own leading edge (which starts a frame
#     that is decoded from the low's level and thrown away, or pushed as a
#     0x00 if the low ends in the 9.5..10.5 bit window), and then again at
#     the next rise-to-fall inside the following frame, which decodes to a
#     byte taken from the middle of that frame. The test's second half and
#     the table assert both.
#
# The table below is the one place where the low has an edge in front of it:
# every row starts with 2 bit periods of idle high, so the drop into the low
# is a falling edge and the receiver is certainly waiting by then -- every row
# measures the *attended* low. The first loop of the test below drives the
# same low with no high in front of it at all (the arming is low itself),
# which is the construction with no edge; that is why the two are separate
# loops and not two more table rows.


async def arm_receiver_on_low_pin(sim, bp, resid=0):
    """Arm the parity receiver with the receive pin held LOW from reset on.

    This is the only construction of a low that has no falling edge in front
    of it: `fall = ~q1 & q2` (`src/pe_sync.v`) needs the synchroniser to have
    sampled a high in the previous two clocks, so to present a low that never
    strobes it, the low has to precede the first level the synchroniser
    samples. The DUT is therefore reset with ui_in[6] (vpin 3) low --
    `bring_up` resets the same way -- and every host transaction from the
    reset edge through the program load and the engine start passes
    `ext_in=0`, so the pin does not rise for a single cycle in that window.
    `harness_top` needs no change for this: `spi_xfer`, `load_engine` and
    `start_engine` all take `ext_in`.

    `rst_n` is toggled here rather than `bring_up` called again because a
    second `Clock(dut.clk)` in one testbench would be the extra clock driver
    the bench discipline forbids. This resets the same state `bring_up`
    resets, which makes the construction available more than once in a test
    (after the first half has raised the pin, the synchroniser has a history
    of high and the same low would have an edge)."""
    d = sim.dut
    await FallingEdge(d.clk)          # out of ReadOnly, like bring_up
    d.rst_n.value = 0
    for _ in range(6):
        await sim.step(ext_in=0)
    await FallingEdge(d.clk)          # out of ReadOnly again
    d.rst_n.value = 1
    for _ in range(4):
        await sim.step(ext_in=0)
    await load_engine(sim, 1, "uart_parity_rx", bp=bp, ext_in=0)
    await start_engine(sim, 1, ext_in=0)
    if resid:
        await spi_xfer(sim, ENG1 + CRC_RESID, resid, ext_in=0)


@cocotb.test()
async def test_low_line_is_attended_only_from_a_falling_edge(dut):
    """A break (a line held low) is never reported, and what the host sees
    depends only on whether the low has a falling edge in front of it.

    The start detector is a falling-edge *strobe*: the program waits in
    `WAIT_COND ..., 0, DATA_FALL` (`programs/uart_parity_rx.asm`, WAIT_S) and
    `DATA_FALL` is `fall` out of the two-flop synchroniser, `src/pe_sync.v`:
    `fall = ~q1 & q2`. The pin must have sampled high in the two clocks
    before it samples low, so a low is attended only when it has a falling
    edge -- and whether it has one in front of it is the whole difference
    between the two halves below. Both drive the same receiver program.

    * A low with no sampled high in front of it offers no start edge at all.
      The only construction that produces one is to arm the receiver with the
      pin already low (`arm_receiver_on_low_pin`: the pin is low from the
      reset edge on and every host transaction up to the engine start passes
      `ext_in=0`, so the pin is never high for a cycle in that window, and
      `fall` can never strobe). Held low for 10..60 bit times, in both parity
      modes at BIT_PERIOD 521 and 64, the host receives exactly the one 0x5A
      of the frame that follows **one bit period** of idle -- nothing
      fabricated out of the low, and no lost start edge, so the receiver was
      still in its wait and had not spent 11 bit times building a frame off
      the low. The 10-bit case is the sharp one: it is the same length as the
      table's 10-bit row, which *does* push a fabricated 0x00, because there
      the low has a leading edge in front of it.
    * A low that *is* attended. Any real frame put on the line after a low
      contains a rise and then a fall, and that rise-to-fall is a start edge
      to the receiver. An 8E1 0x5A frame during the low is resynchronised at
      its third data bit and what lands in the FIFO is the **fabricated
      0xCB** (0xEB in 8O1) -- measured at both bit periods and stable across
      a ~2 kcycle sweep of the host-transaction sample phase. 0x5A itself is
      never delivered. That is the documented limitation
      (docs/UART_FRAMING.md §5.1): a byte that follows a break is replaced by
      a decode of the middle of the frame, with no indication to the host.

    The first half is what this test claimed before with a stimulus that
    could not support it: earlier versions drove 2 bit periods of idle high
    before the low, so the low *did* begin with a falling edge (`pe_sync`'s
    `fall = ~q1 & q2` sees it), the receiver attended it, built a 0x00 out of
    the low's level and dropped it at its 10.5-bit stop sample (FRERR), and
    the "no falling edge" frame that followed was only a low whose later bits
    produce no further edge. The table for the attended path is below; the
    separate loop drives the construction that has no edge at all.

    So a break reaches the host as *nothing* (no edge, so no frame) or as a
    byte decoded from the middle of the next frame (an edge, so a frame) --
    never as a break indication, because the design has none.

    What that does and does not discriminate: a receiver whose start
    condition were the low *level* (`DATA_IN_0`) instead of the edge would
    differ only in the first construction. Armed with the line already low it
    starts a fabricated frame immediately -- at 10 bit times that frame's
    stop sample reads high and its 0x00 is pushed, and at any length it is
    still inside a fabricated frame when the real start edge arrives one bit
    period after the low ends, so 0x5A is missed -- while this receiver
    delivers exactly 0x5A in every one of those cases. What does *not*
    discriminate is the fabrication itself: this edge-triggered receiver
    fabricates the same 0x00 as soon as a high precedes the low, and only the
    stop-bit sample decides whether that fabricated frame is dropped (a low
    that outlasts 10.5 bit times) or pushed (the 9.5..10.5 window).

    Two more properties of the sub-frame window are measured in the table:
    a low that ends between the fabricated frame's parity sample (9.5 bit
    times) and its stop sample (10.5) is pushed as a **0x00 byte** — a legal
    8E1 frame of 0x00 (start, eight zeros, parity 0, high stop) that no
    receiver without break detection can tell from a break; in 8O1 the parity
    of 0x00 is 1, so the same low is dropped by the parity rule instead. One
    bit of idle after a low of 12 bit times or more recovers both following
    frames, and at BP=64 the byte back to back with the break is lost — the
    zero-idle limit of §5 (BIT_PERIOD >= 65), not the break.

    Why there is no program-level fix: re-arming needs an *edge*, and a
    timeout on the wait can only (a) halt the engine, (b) push a fabricated
    byte into the data path, or (c) pulse a pin this receiver deliberately
    does not drive (`SET_PINS ..., 0x00`). (b) is the failure above; (a) and
    (c) change the host contract.
    """
    sim = await bring_up(dut)
    a, b = 0x5A, 0xC3
    # (bp, odd, break bits, gap bits) -> the bytes the host should see, all
    # measured. Every row has one idle bit after the low: with zero idle the
    # outcome depends on where the fabricated frame's samples land relative to
    # the following frame, so the two zero-idle cases are asserted as their
    # own constructions below rather than as rows of this table.
    table = {
        (BP_UART, False, 8, 1): [],                   # parity catches it, so
        #                                               nothing is pushed;
        #                                               the next frame is
        #                                               still lost
        (BP_UART, False, 10, 1): [0x00, a, b],        # the 0x00 window
        (BP_UART, False, 12, 1): [a, b],              # one bit of idle
        (BP_UART, False, 30, 1): [a, b],
        (BP_UART, True, 10, 1): [a, b],               # 8O1: parity of 0x00
        #                                               is 1, so the fake
        #                                               frame is not pushed
        (BP_UART, True, 30, 1): [a, b],
        (BP_FAST, False, 10, 1): [0x00],              # 0x00, then the byte
        #                                               back to back with it
        #                                               is lost (BP>=65 limit)
        (BP_FAST, False, 30, 1): [a],
        (BP_FAST, True, 30, 1): [a],
    }
    for (bp, odd, brk, gap), want in table.items():
        await arm_receiver(sim, bp, 1 if odd else 0)
        # The 2-bit lead of idle high is load-bearing: it puts the low's
        # falling edge -- which is what starts the fabricated frame -- on an
        # engine that is certainly already in WAIT_S. (The arming ends with the
        # pin high, so even a shorter lead would give the drop an edge; the
        # lead removes the race with the engine reaching its wait.) The
        # separate loop further down drives the same low with no high in
        # front of it at all, which is the construction that has no edge.
        segs = [(1, 2 * bp), (0, brk * bp)]
        if gap:
            segs += [(1, gap * bp)]
        segs += bit_segments(frame_bits(a, odd), bp)
        segs += bit_segments(frame_bits(b, odd), bp)
        segs += [(1, 2 * bp)]
        await drive_segments(sim, segs)
        got = await rx_drain(sim)
        dut._log.info("break BP=%d %s: %2d bits low, %d bit idle -> %s", bp,
                      "8O1" if odd else "8E1", brk, gap,
                      [hex(v) for v in got])
        assert got == want, (
            f"BP={bp} {'8O1' if odd else '8E1'}: a {brk}-bit low followed by "
            f"{gap} bit(s) of idle then two valid frames produced "
            f"{[hex(v) for v in got]}, want {[hex(v) for v in want]} -- this "
            f"is the measured break behaviour (docs/UART_FRAMING.md §5.1)")

    # Half 1 -- the low this receiver cannot see: armed with the pin already
    # low, so no `fall` strobe can exist in front of it. From the arming edge
    # the pin is driven low for `brk` bit times and then raised -- nothing
    # else touches it, not even a status poll, because a host transaction
    # holds the pin for ~330 cycles and would move the end of the low by up
    # to 5 bit times at BP=64. What follows is one bit period of idle and a
    # valid 0x5A frame, and the host must receive exactly that one byte: no
    # 0x00 fabricated out of the low (the 10-bit case is the sharp one -- it
    # is the same length as the table's 10-bit row, which pushes 0x00 because
    # there the low has a leading edge), and no missing start edge after it (a
    # receiver that had been inside a fabricated frame would still be there
    # when that edge lands).
    for bp in (BP_UART, BP_FAST):
        for odd in (False, True):
            for brk in ((10, 12, 30, 60) if bp == BP_UART else (10, 12, 30)):
                await arm_receiver_on_low_pin(sim, bp, 1 if odd else 0)
                await drive_segments(sim, [(0, brk * bp), (1, bp)] +
                                     bit_segments(frame_bits(a, odd), bp) +
                                     [(1, 2 * bp)])
                got = await rx_drain(sim)
                dut._log.info("low-line arm BP=%d %s: %2d bits low, 1 bit "
                              "idle -> %s", bp, "8O1" if odd else "8E1",
                              brk, [hex(v) for v in got])
                assert got == [a], (
                    f"BP={bp} {'8O1' if odd else '8E1'}: the receiver was "
                    f"armed with the receive pin already low, held there for "
                    f"{brk} bit times with no falling edge in front of it, "
                    f"then given one bit of idle and a valid 0x{a:02x} "
                    f"frame; the host sees {[hex(v) for v in got]}, want "
                    f"[0x{a:02x}] -- either the bare low was taken as a start "
                    f"condition (a level start condition would push the "
                    f"fabricated 0x00 at 10 bit times, as the table shows the "
                    f"same low does when it has an edge), or the receiver was "
                    f"still inside a fabricated frame when the real start "
                    f"edge arrived")

    # The half that is not deaf: a real frame after the low has a rise and a
    # fall, and the receiver starts a frame at that fall -- inside the frame.
    #
    # The tail is load-bearing, not decoration: the fabricated frame's stop
    # sample lands *after* the 0x5A frame has ended, so the byte is pushed only
    # because the line is left idle afterwards. Measured on this bench at
    # BP=521 8E1 with 30 bit times of low: 1 bit of tail -> nothing arrives,
    # 2 bits -> 0xCB, and this loop drives 4 for margin. Cut the tail to 1 and
    # the expected byte becomes [], not 0xCB/0xEB.
    for bp in (BP_UART, BP_FAST):
        for odd in (False, True):
            for brk in (12, 30):
                await arm_receiver(sim, bp, 1 if odd else 0)
                segs = [(1, 2 * bp), (0, brk * bp)]
                segs += bit_segments(frame_bits(a, odd), bp)
                segs += [(1, 4 * bp)]
                await drive_segments(sim, segs)
                got = await rx_drain(sim)
                want = [0xEB if odd else 0xCB]
                dut._log.info("internal fall BP=%d %s: %2d bits low -> %s",
                              bp, "8O1" if odd else "8E1", brk,
                              [hex(v) for v in got])
                assert got == want, (
                    f"BP={bp} {'8O1' if odd else '8E1'}: a {brk}-bit low "
                    f"followed by an 8E1 0x5A frame produced "
                    f"{[hex(v) for v in got]}, want {[hex(v) for v in want]} "
                    f" (the byte decoded from the frame's third data bit); "
                    f"0x5A must never arrive -- the receiver has no break "
                    f"detection and resynchronises on the frame's own "
                    f"rise-to-fall")
