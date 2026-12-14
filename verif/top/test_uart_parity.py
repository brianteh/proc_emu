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

from harness_top import bring_up, load_engine, spi_xfer, start_engine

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
# first — 10 (11 for the stop). That they do not grow as BIT_PERIOD shrinks
# is *measured*, at BP=521 and BP=64, in verif/engine/test_parity_cosim.py
# (test_parity_tx_grid_at_the_shipped_bit_period and
# test_parity_tx_grid_all_bytes_both_modes), which asserts those offsets
# exactly with no tolerance. This file stays tolerant on purpose: it is the
# cross-check on a different bench, so a shared bug has to move both.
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
    """pe_top +0xC RX_STATUS is {head[7:0] at 15:8, 2'd0, count[5:1],
    full at bit 0} -- the count is shifted by one, it is not the host layout."""
    st = await spi_xfer(sim, ENG1 + RX_STATUS, read=True, ext_in=1 << RX_VPIN)
    return (st >> 1) & 0x1F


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
async def test_parity_at_the_shipped_bit_period(dut):
    """The same receive path at BIT_PERIOD=521 (115200 baud at 60 MHz): a
    real-duration 8E1 frame is accepted and its parity-flipped twin is not."""
    dut._log.info("UART parity RX at BIT_PERIOD=521")
    sim = await bring_up(dut)

    await load_engine(sim, 1, "uart_parity_rx", bp=BP_UART)
    await start_engine(sim, 1, ext_in=1 << RX_VPIN)

    await drive_frame(sim, frame_bits(0xC3, False), BP_UART)
    assert await rx_count(sim) == 1, (
        "a valid 8E1 frame at BIT_PERIOD=521 was not received")
    assert await rx_pop(sim) == 0xC3, "the byte at BIT_PERIOD=521 is wrong"

    await drive_frame(sim, frame_bits(0xC3, False, corrupt_parity=True),
                      BP_UART)
    assert await rx_count(sim) == 0, (
        "a parity-flipped frame at BIT_PERIOD=521 was pushed")

    # two frames with no idle gap at all: the receiver's stop/parity decisions
    # must fit inside the stop bit, otherwise it misses the next start edge
    await drive_frame(sim, frame_bits(0xC3, False) + frame_bits(0x3C, False),
                      BP_UART)
    assert await rx_count(sim) == 2, (
        "back-to-back 8E1 frames at BIT_PERIOD=521: only "
        f"{await rx_count(sim)} of 2 bytes arrived -- the receiver is still "
        f"inside the stop bit when the next start edge arrives")
    assert [await rx_pop(sim), await rx_pop(sim)] == [0xC3, 0x3C], (
        "the back-to-back frames were received out of order")
    dut._log.info("BIT_PERIOD=521: valid accepted, corrupt dropped, two "
                  "frames back to back received")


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
