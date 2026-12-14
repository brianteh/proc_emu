# SPDX-License-Identifier: Apache-2.0
"""
test_ir_nec.py — NEC infrared framing, envelope only: the 38 kHz carrier is
out of scope by design (the chip has no analog pad).

Both programs speak the *demodulated envelope*: idle HIGH, mark (carrier
burst) LOW, which is the output polarity of a TSOP-style receiver module.
`programs/ir_nec_tx.asm` emits a leader (9 ms mark, 4.5 ms space) and 32
slots (562 us mark, then a 562 us space for a 0 or a 1687 us space for a 1)
for {address, ~address, command, ~command}, each byte LSB first;
`programs/ir_nec_rx.asm` measures the same edges back.

NEC's whole payload is *edge spacing*, so this suite is a timing measurement
first and a framing test second. Nothing here is compared against the
programs' own arithmetic:

* the transmitter's frame is measured on the pad, edge to edge, in cycles of
  the engine's clock, and decoded by an independent receiver (this file): a
  space is a 0 if it is nearer to 562 us than to 1687 us, and every segment is
  then checked against the NEC nominal from the protocol table — leader mark
  and leader space to +/-5%, every mark and every space to +/-5%;
* the bit order is read back off the pad and checked against non-palindromic
  bytes (0x34 and 0x1D, whose bit reversals are 0x2C and 0xB8), so an
  MSB-first transmitter cannot pass, and both complement bytes are checked
  against hand-written values;
* the receiver is fed the frame twice from outside: once over a wire from the
  transmitter's pad, and once from a peer transmitter in this file that builds
  the envelope from the NEC timing table alone (so the receiver is proven
  against a stimulus that shares no constant with it);
* the refusals: a frame whose ~command is corrupted must be flagged (host
  IRQ) rather than trusted, and a frame with a valid complement pair whose
  payload the program's CRC residue does not name must be flagged too (that
  is the arithmetic limit docs/IR_NEC.md §6 states). Timing refusals are
  driven for TWO of the bounds the receiver computes: one leader bound and
  one slot bound. (a) A 4.5 ms pulse of leader-SPACE length where a leader
  MARK belongs — too short for the 7.59 ms floor and far too long for an
  843 us data mark — must be refused as a leader. (b) A 200 us slot mark,
  under the 421.5 us floor of the slot's mark window, must be refused as a
  slot. Each refusal must push nothing and raise no IRQ, and a good frame
  straight afterwards must still be received, which is what proves the drop
  was a resync and not a hang. Bounds the program computes that no stimulus
  here drives: leader mark > 10.54 ms, leader space < 3.37 ms or > 5.48 ms,
  slot mark > 843 us, slot space < 421.5 us. docs/IR_NEC.md's limits table
  records that cut, and a green run here claims nothing about them;
* EVERY wait is bounded, and hitting a bound is an assertion: a wait cap is a
  failure message that names the segment, never a pass by timeout.

Durations are stated twice, deliberately. The microcode's arithmetic is
60 MHz, so 1 us of "NEC time" is 60 clock cycles of the design and a 9000 us
leader mark is 540 000 cycles. The bench clocks the chip at 100 MHz, so a
540 000-cycle leader is 5.4 ms of *simulator* time; nothing here is compared
in wall-clock units.
"""

import cocotb
from cocotb.triggers import (ClockCycles, FallingEdge, SimTimeoutError,
                             ValueChange, with_timeout)
from cocotb.utils import get_sim_time

from harness_top import (bring_up, eng_base, load_engine, rx_count_from,
                         spi_xfer, start_engine)

# ---------------------------------------------------------------- the bench
BENCH_CLK_NS = 10        # harness_top clocks the chip at 100 MHz
TARGET_CYC_PER_US = 60   # the microcode's arithmetic is at 60 MHz

TX_VPIN = 8              # uio[3]: the transmitter's envelope pin
RX_VPIN = 3              # ui_in[6]: the receiver's envelope pin
TX_BIT = TX_VPIN - 5     # the uio_out/uio_oe bit of the envelope pin
RX_EXT = 1 << RX_VPIN    # the same pin on the *input* side of the harness

ENG0, ENG1 = 0x10, 0x20
ENG_CTRL, TX_DATA, RX_DATA, RX_STATUS = 0x7, 0x9, 0xA, 0xC
HOST_STATUS, IRQ_CLEAR = 0x01, 0x02

# --------------------------------------------------------- the frame, by hand
ADDR, NADDR = 0x34, 0xCB         # ~0x34; bit reversal 0x2C, so LSB-first shows
CMD, NCMD = 0x1D, 0xE2           # ~0x1D; bit reversal 0xB8, likewise
BAD_NCMD = 0xE3                 # one bit of the complement byte changed
OTHER_ADDR, OTHER_CMD = 0x12, 0x45   # a valid complement pair the CRC residue
                                     # in ir_nec_rx.asm does not name

# ------------------------------------------- the NEC table, in clock cycles
# The protocol's nominal durations in microseconds (NEC, 38 kHz carrier
# absent). A cycle of the engine's clock is 1/60 us at the 60 MHz target.
NEC_LEAD_MARK_US = 9000
NEC_LEAD_SPACE_US = 4500
NEC_BIT_MARK_US = 562
NEC_SPACE0_US = 562
NEC_SPACE1_US = 1687


def cyc(us):
    """NEC microseconds -> cycles of the engine's clock."""
    return int(round(us * TARGET_CYC_PER_US))


def us_of(cycles):
    return cycles / TARGET_CYC_PER_US


def ms_of(cycles):
    return cycles / (TARGET_CYC_PER_US * 1000.0)


LEAD_MARK_CYC = cyc(NEC_LEAD_MARK_US)
LEAD_SPACE_CYC = cyc(NEC_LEAD_SPACE_US)
BIT_MARK_CYC = cyc(NEC_BIT_MARK_US)
SPACE0_CYC = cyc(NEC_SPACE0_US)
SPACE1_CYC = cyc(NEC_SPACE1_US)

# NEC receivers accept about +/-10%; the transmitter quantises to the engine's
# half-cell, so 5% is a real assertion about the microcode rather than a
# restatement of what it happened to do.
TOL = 0.05

# Per-edge wait cap: more than the longest segment a NEC frame may contain
# (the 540 000-cycle leader mark) and far less than any hang.
EDGE_CAP_CYC = 620_000
# A gap of one NEC bit cell (562 us) for the peer's quiet tail on a good
# frame, and 3.5 ms (210 000 cycles) where the receiver's own end-of-frame
# windows have to run out (the bad-frame paths).
QUIET_GOOD_CYC = cyc(600)
QUIET_BAD_CYC = cyc(3500)

# A slot mark well under the receiver's 1-unit (421.5 us) lower bound on a
# slot mark. 200 us is less than half the bound, so the refusal is a branch
# taken with ~221 us of margin and cannot be a threshold accident.
SLOT_BAD_MARK_CYC = cyc(200)


# -------------------------------------------------------------- observables
def pad_level(dut):
    """The envelope pin as a wire would see it: driven level, else pulled up."""
    oe = int(dut.uio_oe.value)
    out = int(dut.uio_out.value)
    if (oe >> TX_BIT) & 1:
        return (out >> TX_BIT) & 1
    return 1


async def wait_edge(dut, cap_cycles, what):
    """Wait for one change of the envelope pin, with a cap that is checked.

    The cap is an assertion, not a timeout: a wait that runs out is a failure
    that names what we were waiting for."""
    end = int(get_sim_time("ns")) + int(cap_cycles) * BENCH_CLK_NS
    try:
        await with_timeout(ValueChange(dut.uio_out), end, "ns")
    except SimTimeoutError:
        raise AssertionError(
            f"the envelope pin did not change within {cap_cycles} cycles "
            f"({ms_of(cap_cycles):.3f} ms of NEC time) while waiting for "
            f"{what}: the wait cap was hit")
    return int(get_sim_time("ns"))


async def capture_segments(dut, n_segments, cap_cycles, what):
    """Measure `n_segments` pad segments as (level, cycles).

    Times come from the pad's changes, so the numbers are the wire's, not the
    microcode's: `cycles` is whole cycles of the engine clock."""
    segs = []
    prev_t = int(get_sim_time("ns"))
    lvl = pad_level(dut)
    for k in range(n_segments):
        t = await wait_edge(dut, cap_cycles, f"{what}, segment {k + 1}")
        span = t - prev_t
        assert span % BENCH_CLK_NS == 0, (
            f"segment {k + 1} of {what} is {span} ns, which is not a whole "
            f"number of {BENCH_CLK_NS} ns clock cycles")
        segs.append((lvl, span // BENCH_CLK_NS))
        prev_t, lvl = t, pad_level(dut)
    return segs


async def assert_idle(dut, cycles, what):
    """The envelope must stay released (HIGH) for `cycles`."""
    end = int(get_sim_time("ns")) + int(cycles) * BENCH_CLK_NS
    try:
        await with_timeout(ValueChange(dut.uio_out), end, "ns")
    except SimTimeoutError:
        assert pad_level(dut) == 1, f"the envelope is not idle HIGH after {what}"
        return
    raise AssertionError(
        f"the envelope changed within {cycles} cycles after {what}: the "
        f"transmitter is not idling between frames")


async def settle(dut, cycles):
    await ClockCycles(dut.clk, int(cycles))


# ------------------------------------------------------------- the peer side
def frame_bits(addr=ADDR, naddr=NADDR, cmd=CMD, ncmd=NCMD):
    """The 32 wire bits of a NEC frame, LSB first per byte."""
    return [(b >> k) & 1 for b in (addr, naddr, cmd, ncmd) for k in range(8)]


def classify_space(cycles):
    """A receiver's decision, from the space length alone: nearer 562 or 1687."""
    return 1 if cycles > (SPACE0_CYC + SPACE1_CYC) // 2 else 0


def nec_segments(addr=ADDR, cmd=CMD, ncmd=None, lead_mark=LEAD_MARK_CYC,
                 lead_space=LEAD_SPACE_CYC, quiet=QUIET_GOOD_CYC):
    """A NEC frame as (level, cycles), built from the protocol table only.

    This is the peer transmitter: it shares no constant with the programs,
    which is the point — the receiver under test must decode *this*, not its
    own arithmetic. The complement bytes are computed here, from the protocol,
    unless `ncmd` is given a deliberately wrong value (the corrupted-complement
    case)."""
    naddr = addr ^ 0xFF
    if ncmd is None:
        ncmd = cmd ^ 0xFF
    segs = [(0, lead_mark), (1, lead_space)]
    for b in frame_bits(addr, naddr, cmd, ncmd):
        segs += [(0, BIT_MARK_CYC), (1, SPACE1_CYC if b else SPACE0_CYC)]
    segs += [(0, BIT_MARK_CYC), (1, quiet)]
    return segs


async def drive_envelope(dut, sim, segs):
    """Hold the envelope on the receiver's pin, one segment at a time.

    Durations are whole engine-clock cycles of the 60 MHz target, so a 562 us
    space is 33 720 cycles here; the engine cannot tell the bench's clock rate
    from the chip's."""
    for level, cycles in segs:
        await FallingEdge(dut.clk)
        dut.ui_in.value = sim.host.ui(RX_EXT if level else 0)
        await ClockCycles(dut.clk, int(cycles))


async def wire_frame(dut, sim, n_edges, cap_cycles):
    """Carry the transmitter's pad to the receiver's pin, edge by edge.

    Every input write happens after a FallingEdge: `wait_edge` returns in the
    ReadOnly phase, and a write there is a simulator error, not a hang. The
    half-cycle delay is irrelevant to NEC (the smallest slot is 562 us), and
    reading the pad at the falling edge returns the level the last rising edge
    settled on.

    `uio_out` makes MORE changes than the envelope has transitions: the
    register settles in two steps inside one slot, so a naive edge count
    consumes the whole budget in half a frame (68 counted changes landed in
    31.8 ms of a 68 ms frame, and the receiver then truncated at 2 of 4
    bytes). The smallest NEC slot is 562 us = 33720 cycles, so ignoring a
    change that arrives within 100 us of the previous one collapses the
    doubled transitions and cannot merge two real slots. `n_edges` then
    counts envelope transitions, which is what the caller asserts.

    Returns the number of envelope transitions carried, so the caller can
    assert the wire really saw the whole frame instead of trusting the count
    it asked for.
    """
    debounce_ns = 100_000                      # 100 us << 562 us smallest slot
    n = 0
    last = int(get_sim_time("ns")) - debounce_ns
    await FallingEdge(dut.clk)
    dut.ui_in.value = sim.host.ui(RX_EXT if pad_level(dut) else 0)
    while n < n_edges:
        end = int(get_sim_time("ns")) + int(cap_cycles) * BENCH_CLK_NS
        try:
            await with_timeout(ValueChange(dut.uio_out), end, "ns")
        except SimTimeoutError:
            raise AssertionError(
                f"the envelope pin did not change within {cap_cycles} cycles "
                f"while carrying wire edge {n + 1}/{n_edges}: the wait cap was "
                f"hit (the frame ended early)")
        now = int(get_sim_time("ns"))
        if now - last < debounce_ns:
            continue                           # the second half of a settle
        last = now
        n += 1
        await FallingEdge(dut.clk)
        dut.ui_in.value = sim.host.ui(RX_EXT if pad_level(dut) else 0)
    return n


# ------------------------------------------------------------- the host view
async def rx_count(sim):
    """Engine 1's own RX FIFO depth (pe_top +0xC RX_STATUS: head[7:0] at
    [15:8], count at [5:1], full at [0]), read without popping. rx_count_from
    owns the decode, so the shift lives in one place."""
    st = await spi_xfer(sim, eng_base(1) + RX_STATUS, read=True, ext_in=RX_EXT)
    return rx_count_from(st)


async def rx_bytes(sim):
    out = []
    for _ in range(await rx_count(sim)):
        out.append((await spi_xfer(sim, ENG1 + RX_DATA, read=True,
                                   ext_in=RX_EXT)) & 0xFF)
    return out


async def host_irq(sim):
    return (await spi_xfer(sim, HOST_STATUS, read=True, ext_in=RX_EXT)) & 1


async def clear_irq(sim):
    await spi_xfer(sim, IRQ_CLEAR, 0, ext_in=RX_EXT)


async def wait_irq(sim, dut, cap_cycles, what):
    """Poll the host IRQ inside a cap. A cap that runs out is a failure."""
    spent = 0
    while spent < cap_cycles:
        if await host_irq(sim):
            return 1
        await settle(dut, 2_000)
        spent += 2_000
    raise AssertionError(
        f"the host IRQ did not rise within {cap_cycles} cycles "
        f"({ms_of(cap_cycles):.3f} ms of NEC time) after {what}: the receiver "
        f"did not flag that frame")


async def assert_no_irq(sim, dut, cycles, what):
    """The host IRQ must still be clear after `cycles` of quarantine."""
    await settle(dut, int(cycles))
    assert await host_irq(sim) == 0, (
        f"the host IRQ rose for {what}: that stimulus is not a NEC frame")


async def start_rx(sim, dut):
    """Load and start the receiver, then let it arm on an idle line."""
    await load_engine(sim, 1, "ir_nec_rx")
    await start_engine(sim, 1, ext_in=RX_EXT)
    # 60 000 cycles = 1 ms of NEC time: the program's idle wait is a bounded
    # 421.5 us re-arm loop, so it is listening well inside this window
    await settle(dut, 60_000)
    await clear_irq(sim)
    assert await rx_count(sim) == 0, "the RX FIFO is not empty at start"


# -------------------------------------------------------------------- tests
@cocotb.test()
async def test_tx_frame_timing(dut):
    """Group 1: one transmitted frame, every edge measured on the pad.

    The capture is 68 segments: the leading idle, the leader mark and space,
    the 32 slots (a mark and a space each) and the closing mark. The numbers
    asserted here are the NEC table's, not the microcode's: 540 000 cycles is
    asserted to be within 5% of 9.000 ms, not asserted to be 540 000."""
    dut._log.info("NEC TX: envelope timing and payload, measured on the pad")
    sim = await bring_up(dut)
    await load_engine(sim, 0, "ir_nec_tx")
    for b in (ADDR, NADDR, CMD, NCMD):
        await spi_xfer(sim, ENG0 + TX_DATA, b)
    await start_engine(sim, 0)
    segs = await capture_segments(dut, 68, EDGE_CAP_CYC, "the transmitted frame")
    dut._log.info("capture finished at %s ns", get_sim_time("ns"))

    starts = [k for k, (lvl, n) in enumerate(segs) if lvl == 0 and n > cyc(1000)]
    assert len(starts) == 1, (
        f"{len(starts)} leader marks in the capture; the segments were "
        f"{[(lvl, n) for lvl, n in segs][:8]}")
    i0 = starts[0]
    assert i0 == 1, (
        f"the leader mark starts {i0} segments into the capture: the frame "
        f"does not open with the leader")
    frame = segs[i0:i0 + 67]
    assert len(frame) == 67, (
        f"the frame is {len(frame)} segments; a NEC frame is the leader, "
        f"32 marks, 32 spaces and the closing mark = 67")

    lead_mark, lead_space = frame[0], frame[1]
    assert lead_mark[0] == 0 and lead_space[0] == 1, (
        "the leader must be a LOW mark followed by a HIGH space")
    dut._log.info("leader mark  %6d cycles = %8.3f ms  (NEC %.3f ms)",
                  lead_mark[1], ms_of(lead_mark[1]), NEC_LEAD_MARK_US / 1000)
    dut._log.info("leader space %6d cycles = %8.3f ms  (NEC %.3f ms)",
                  lead_space[1], ms_of(lead_space[1]), NEC_LEAD_SPACE_US / 1000)
    assert abs(lead_mark[1] - LEAD_MARK_CYC) <= TOL * LEAD_MARK_CYC, (
        f"leader mark {lead_mark[1]} cycles = {ms_of(lead_mark[1]):.3f} ms; "
        f"NEC is {NEC_LEAD_MARK_US} us +/-{TOL:.0%}")
    assert abs(lead_space[1] - LEAD_SPACE_CYC) <= TOL * LEAD_SPACE_CYC, (
        f"leader space {lead_space[1]} cycles = {ms_of(lead_space[1]):.3f} "
        f"ms; NEC is {NEC_LEAD_SPACE_US} us +/-{TOL:.0%}")

    bits = []
    for k in range(32):
        mark, space = frame[2 + 2 * k], frame[3 + 2 * k]
        assert mark[0] == 0, f"slot {k} does not start with a mark"
        assert space[0] == 1, f"slot {k} mark is not followed by a space"
        assert abs(mark[1] - BIT_MARK_CYC) <= TOL * BIT_MARK_CYC, (
            f"slot {k} mark is {us_of(mark[1]):.2f} us; NEC is "
            f"{NEC_BIT_MARK_US} us +/-{TOL:.0%}")
        bit = classify_space(space[1])
        nominal = SPACE1_CYC if bit else SPACE0_CYC
        dut._log.info("slot %2d  mark %5d cycles = %6.2f us | "
                      "space %6d cycles = %7.2f us -> %d",
                      k, mark[1], us_of(mark[1]), space[1], us_of(space[1]),
                      bit)
        assert abs(space[1] - nominal) <= TOL * nominal, (
            f"slot {k} space is {us_of(space[1]):.2f} us, classified {bit}; "
            f"NEC is {us_of(nominal):.2f} us +/-{TOL:.0%}")
        bits.append(bit)

    closing = frame[66]
    assert closing[0] == 0, "the frame does not end on the closing mark"
    assert abs(closing[1] - BIT_MARK_CYC) <= TOL * BIT_MARK_CYC, (
        f"the closing mark is {us_of(closing[1]):.2f} us; NEC is "
        f"{NEC_BIT_MARK_US} us +/-{TOL:.0%}")

    got = [sum(bits[8 * n + k] << k for k in range(8)) for n in range(4)]
    dut._log.info("bytes decoded off the pad: %s", [hex(b) for b in got])
    assert got == [ADDR, NADDR, CMD, NCMD], (
        f"the wire carries {[hex(b) for b in got]}; the transmitter was given "
        f"{[hex(b) for b in (ADDR, NADDR, CMD, NCMD)]}")
    assert got[1] == got[0] ^ 0xFF and got[3] == got[2] ^ 0xFF, (
        f"the complement bytes on the wire are {got[1]:#04x} and "
        f"{got[3]:#04x}, not the complements of {got[0]:#04x} and "
        f"{got[2]:#04x}")
    for value, name in ((ADDR, "address"), (CMD, "command")):
        reversed_bits = int(f"{value:08b}"[::-1], 2)
        assert reversed_bits != value, (
            f"{name} {value:#04x} is palindromic in binary: it cannot prove "
            f"the bit order")

    total = sum(n for _, n in frame)
    dut._log.info("frame: %d cycles = %.3f ms of NEC time (leader 13.5 ms + "
                  "32 slots + the closing mark)", total, ms_of(total))
    # the envelope must go back to idle and stay there: the transmitter stalls
    # in POP_TX until the host queues another four bytes
    await assert_idle(dut, 200_000, "the closing mark")
    dut._log.info("idle check finished at %s ns", get_sim_time("ns"))


@cocotb.test()
async def test_tx_wire_decodes_in_receiver(dut):
    """Group 2: the transmitter's pad carried to the receiver's pin.

    The two programs share no constant: the wire between them is a pin. The
    receiver must push the four bytes the transmitter was given, and must not
    raise the host IRQ for them."""
    dut._log.info("NEC TX -> RX over a wire")
    sim = await bring_up(dut)
    await start_rx(sim, dut)
    await load_engine(sim, 0, "ir_nec_tx", ext_in=RX_EXT)
    for b in (ADDR, NADDR, CMD, NCMD):
        await spi_xfer(sim, ENG0 + TX_DATA, b, ext_in=RX_EXT)
    await start_engine(sim, 0, ext_in=RX_EXT)
    carried = await wire_frame(dut, sim, 68, EDGE_CAP_CYC)
    assert carried == 68, (
        f"the wire saw {carried} edges, not 68 (leader rise+fall, 32 bits x 2, "
        f"and the closing mark's rise and fall): the frame ended early")
    await settle(dut, cyc(200))          # 200 us of NEC time for the last push
    got = await rx_bytes(sim)
    dut._log.info("receiver pushed %s", [hex(b) for b in got])
    assert got == [ADDR, NADDR, CMD, NCMD], (
        f"the receiver pushed {[hex(b) for b in got]}; the transmitter put "
        f"{[hex(b) for b in (ADDR, NADDR, CMD, NCMD)]} on the wire")
    assert await host_irq(sim) == 0, (
        "the receiver raised the host IRQ for the frame it just accepted")


@cocotb.test()
async def test_rx_decodes_peer_frame(dut):
    """Group 3: a peer transmitter built from the NEC timing table.

    The peer in this file emits the envelope from the protocol constants
    alone, so this is the receiver decoding a stimulus that shares nothing
    with its own windows."""
    dut._log.info("NEC RX: peer frame from the timing table")
    sim = await bring_up(dut)
    await start_rx(sim, dut)
    await drive_envelope(dut, sim, nec_segments())
    await settle(dut, cyc(200))
    got = await rx_bytes(sim)
    dut._log.info("receiver pushed %s", [hex(b) for b in got])
    assert got == [ADDR, NADDR, CMD, NCMD], (
        f"the receiver pushed {[hex(b) for b in got]} for a peer frame "
        f"carrying {[hex(b) for b in (ADDR, NADDR, CMD, NCMD)]}")
    assert await host_irq(sim) == 0, (
        "a peer frame with correct complements was flagged as bad")


@cocotb.test()
async def test_rx_rejects_bad_complement(dut):
    """Group 4: both ways a frame can be internally inconsistent.

    (a) one bit of the ~command byte is flipped: the frame's timing is
        perfect, so only the frame's residue can catch it;
    (b) a frame with a *valid* complement pair whose address and command are
        not the pair the receiver's residue names: this ISA has no ALU, so the
        check ir_nec_rx.asm performs is a whole-frame CRC against a constant.
        Both must be flagged through the host IRQ instead of trusted."""
    dut._log.info("NEC RX: complement and residue refusals")
    sim = await bring_up(dut)
    await start_rx(sim, dut)

    await drive_envelope(dut, sim,
                         nec_segments(ncmd=BAD_NCMD, quiet=QUIET_BAD_CYC))
    got = await rx_bytes(sim)
    dut._log.info("(a) ~command corrupted: pushed %s", [hex(b) for b in got])
    assert got == [ADDR, NADDR, CMD, BAD_NCMD], (
        f"the receiver pushed {[hex(b) for b in got]} for a frame whose "
        f"~command is {BAD_NCMD:#04x}; the bytes on the wire are "
        f"{[hex(b) for b in (ADDR, NADDR, CMD, BAD_NCMD)]}")
    assert got[3] != got[2] ^ 0xFF, (
        f"{got[3]:#04x} is the complement of {got[2]:#04x}: the stimulus is "
        f"not the corrupted frame this case is about")
    assert await wait_irq(sim, dut, cyc(1500), "a corrupted ~command") == 1, (
        "a frame whose complement byte is wrong was not flagged")

    await clear_irq(sim)
    naddr, ncmd = OTHER_ADDR ^ 0xFF, OTHER_CMD ^ 0xFF
    await drive_envelope(dut, sim,
                         nec_segments(addr=OTHER_ADDR, cmd=OTHER_CMD,
                                      quiet=QUIET_BAD_CYC))
    got = await rx_bytes(sim)
    dut._log.info("(b) foreign payload: pushed %s", [hex(b) for b in got])
    assert got == [OTHER_ADDR, naddr, OTHER_CMD, ncmd], (
        f"the receiver pushed {[hex(b) for b in got]} for a frame carrying "
        f"{[hex(b) for b in (OTHER_ADDR, naddr, OTHER_CMD, ncmd)]}")
    assert got[1] == got[0] ^ 0xFF and got[3] == got[2] ^ 0xFF, (
        f"the stimulus's complements are wrong: "
        f"{[hex(b) for b in got]}")
    assert await wait_irq(sim, dut, cyc(1500), "a foreign payload with valid "
                            "complements") == 1, (
        "a frame whose complements are valid but whose payload the receiver's "
        "residue does not name was trusted: docs/IR_NEC.md §6 says it must be "
        "flagged")


@cocotb.test()
async def test_rx_rejects_wrong_leader(dut):
    """Group 5: framing refusals — ONE leader bound and ONE slot bound.

    The leader is the frame's only framing signal, and programs/ir_nec_rx.asm
    puts FOUR bounds on it (the window table in that file's header): leader
    mark at least 18 units = 7.59 ms, at most 25 units = 10.54 ms, leader
    space at least 8 units = 3.37 ms, at most 13 units = 5.48 ms. Exactly ONE
    of the four is exercised here, the mark's lower bound, and the case is
    deliberate in its shape: a 4.5 ms pulse — a pulse of leader-SPACE length
    where a leader MARK belongs, i.e. too short to be a leader and far too
    long to be an 843 us data mark. The other three (mark > 10.54 ms,
    space < 3.37 ms, space > 5.48 ms) are computed by the program and are not
    driven by any stimulus in this file; docs/IR_NEC.md's limits table ("leader
    bounds beyond the short-mark case") records why, and a green line from
    this test says nothing about them.

    The slot loop has THREE bounds of its own and they all live on the BAD
    branch of that program: a slot mark under 1 unit = 421.5 us, a slot mark
    over 2 units = 843 us, and a slot space under 1 unit = 421.5 us. ONE of
    them is exercised — a 200 us slot mark under the 421.5 us floor (second
    half of the body). The other two are unexercised, same pointer.

    Every refusal must push nothing and raise no IRQ, and the good frame at
    the end must still be received: that is the only evidence a refusal was a
    resync and not a hang. One good frame pays for both refusals on purpose —
    it is ~68 ms of simulated NEC time on its own."""
    dut._log.info("NEC RX: leader and slot refusals")
    sim = await bring_up(dut)
    await start_rx(sim, dut)
    # ONE leader case, and cost is the reason. Each case drives a WHOLE frame
    # envelope (68 ms of simulated NEC time) rather than just a leader, because
    # the 32 slots behind the bad leader are what make the case bite: a
    # receiver whose 7.59 ms floor were lowered past 4.5 ms accepts the pulse
    # and decodes those slots as a frame (tools/w3_mutants.sh plants exactly
    # that defect), so a leader-only stimulus would assert an absence that its
    # own absence of a frame could not falsify. Measured on Verilator, lane
    # ir4: this test with the single case and its shared resync frame is
    # 100.3 s of wall clock for 84.8 ms of simulated time (~1.2 s of wall
    # clock per ms of NEC time), so adding the three other leader frames would
    # make it ~340 s on its own. They are named, not driven.
    cases = [
        (cyc(4500), LEAD_SPACE_CYC,
         "a 4.5 ms pulse of leader-space length where a leader mark belongs"),
    ]
    for lead_mark, lead_space, why in cases:
        await clear_irq(sim)
        await drive_envelope(dut, sim,
                             nec_segments(lead_mark=lead_mark,
                                          lead_space=lead_space))
        got = await rx_bytes(sim)
        assert got == [], (
            f"{why} ({ms_of(lead_mark):.3f} ms mark, "
            f"{ms_of(lead_space):.3f} ms space) was decoded as a frame: "
            f"programs/ir_nec_rx.asm's leader-mark lower bound "
            f"(18 units = 7.59 ms) and its 10.54 ms upper bound did not "
            f"refuse it ({[hex(b) for b in got]})")
        await assert_no_irq(sim, dut, cyc(1000),
                            f"{why} ({ms_of(lead_mark):.3f} ms mark, "
                            f"{ms_of(lead_space):.3f} ms space)")
    # -------------------- the second refusal: ONE slot bound, and cheap ----
    # A valid leader (the protocol table's 9.000 ms mark and 4.500 ms space)
    # puts the receiver on its first slot; that slot's mark is then 200 us,
    # under the 1-unit = 421.5 us floor BITW's first WAIT_COND enforces
    # (programs/ir_nec_rx.asm, the `WAIT_COND MW2, 3, DATA_IN_1` at BITW).
    # This is one slot, not a frame: a 13.5 ms leader plus a ~5 ms tail
    # measured +12.0 ms of simulated time and +38 s of wall clock on this test
    # (100.3 s -> 138.4 s under Verilator on lane ir4), against ~68 ms of
    # simulated time for another whole frame.
    #
    # The 1687 us space behind the short mark is what makes the case bite
    # instead of merely asserting an absence. If that floor were missing the
    # flow falls through to MW2, reads the still-HIGH line as a long space
    # (SW's wait for the next mark times out and jumps to the "1" branch),
    # and the A2/A3 chain then runs out on the idle line and reaches
    # END -> HALT_IRQ. So a receiver that lost the floor raises the host IRQ
    # and the assertion below sees it, while a receiver that has it refuses
    # at 200 us and stays silent and empty.
    await clear_irq(sim)
    await drive_envelope(dut, sim,
                         [(0, LEAD_MARK_CYC), (1, LEAD_SPACE_CYC),
                          (0, SLOT_BAD_MARK_CYC),
                          (1, SPACE1_CYC + QUIET_BAD_CYC)])
    got = await rx_bytes(sim)
    dut._log.info("a %d us slot mark under the 421.5 us floor: pushed %s",
                  int(us_of(SLOT_BAD_MARK_CYC)), [hex(b) for b in got])
    assert got == [], (
        f"a slot mark of {us_of(SLOT_BAD_MARK_CYC):.0f} us was accepted as a "
        f"slot mark: programs/ir_nec_rx.asm's 421.5 us lower bound on a slot "
        f"mark is not being checked ({[hex(b) for b in got]})")
    await assert_no_irq(sim, dut, cyc(1000),
                        f"a {us_of(SLOT_BAD_MARK_CYC):.0f} us slot mark under "
                        f"the 421.5 us floor")
    # The gap: one real NEC inter-frame gap (6 ms) after the last refusal, so
    # the resync frame below does not start on top of a refusal's own tail.
    await settle(dut, cyc(6000))
    await clear_irq(sim)
    await drive_envelope(dut, sim, nec_segments())
    await settle(dut, cyc(200))
    got = await rx_bytes(sim)
    dut._log.info("after the two refused frames: %s", [hex(b) for b in got])
    assert got == [ADDR, NADDR, CMD, NCMD], (
        f"after the two refused frames (one leader bound, one slot bound) the "
        f"receiver pushed {[hex(b) for b in got]} for a good frame: it did "
        f"not resync")
    assert await host_irq(sim) == 0, (
        "the good frame after the refusals was flagged as bad")

