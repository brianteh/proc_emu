# SPDX-License-Identifier: Apache-2.0
"""
test_midi.py — MIDI 1.0 serial framing (31250 baud, 8N1) as pure firmware.

MIDI is not a new wire format: every message is a stream of 8N1 characters
(start low, eight data bits LSB first, stop high, no parity) at 31250 baud.
`programs/midi_tx.asm` and `programs/midi_rx.asm` are the byte-level lane;
the message layer (status byte 0x80..0xFF followed by 0..2 data bytes
0x00..0x7F) is the host's job and is documented in docs/MIDI.md.

The bench runs at 100 MHz while the programs carry the 60 MHz target's
BIT_PERIOD = 1920 (60e6 / 31250 = 1920 exactly). Every timing assertion here
is in *clock cycles*, never wall-clock nanoseconds: 1920 cycles per bit is
the contract, and the same number is 31250 baud at the ASIC's 60 MHz.

What the checks trust:
  * TX: an independent peer logs the pad every cycle, delimits each character
    from its falling edge and hands that one character to
    `tools/linecode.decode_uart` -- the suites' shared 8N1 decoder, which
    samples LSB-first at the slot centres and gates the frame on the stop bit
    at `start + 9*bp + bp//2 + 2` -- then compares the decoded byte against
    the bytes the host actually queued. It also asserts the
    level changes land within MIDI 1.0's transmitter tolerance of the
    k*BIT_PERIOD grid (+-1% = 19 cycles at 1920, `MIDI_TOL`), so a frame that
    is a whole bit off, or whose stop edge moved, fails here. The bound is the
    standard's, not one the design happens to meet: the measured slot widths
    are 1921 for start->d0, 1920 for the seven d0->d7 slots and 1923 for
    d7->stop (the stock `uart_tx` stop instruction's fetch gap), i.e. +1, 0
    and +3 cycles -- 0.05% and 0.16%, both well inside 19.
  * RX: the same peer drives the line at exactly 1920 cycles per bit with
    characters back to back (exactly one stop bit, no idle fill — what MIDI
    actually sends) and the host reads back the bytes from the engine RX
    FIFO. A drop path is separately proven: a frame whose stop bit is held
    low must push nothing, and a valid frame straight afterwards must be
    received (resynchronisation).
  * The rate-error checks are split by the fact that decides them:
    `test_rx_five_percent_rate_error_with_one_idle_bit` is +-5% with one idle
    bit after each stop, and `test_rx_contiguous_rate_window` measures what
    *contiguous* characters do. They are not the same capability, and this
    file does not let one stand in for the other: the receiver's stop check
    sits at 9.5 nominal bit periods, which at -5% is exactly where the next
    character's start bit begins (see docs/MIDI.md).
  * A wrong-baud stream (28800 baud = 2083 cycles/bit) is measured byte by
    byte: the outcome is content-dependent (an all-ones byte survives, a
    data byte comes back as garbage, another refuses), so the test asserts
    that table instead of one friendly byte.
"""

import cocotb

from harness_top import (bring_up, eng_base, load_engine, rx_count_from,
                         spi_xfer, start_engine)
from linecode import decode_uart

# Pin plan (docs/ISA.md, chip top): vpin 8 = uio[3] is the MIDI TX line;
# vpin 3 = ui_in[6] is the MIDI RX line (the same pins stock uart_tx/rx use).
TX_VPIN = 8
RX_VPIN = 3
RX_IDLE = 1 << RX_VPIN

ENG0, ENG1 = 0x10, 0x20
TX_DATA, RX_DATA, RX_STATUS = 0x9, 0xA, 0xC

# 60 MHz / 31250 baud = 1920 exactly. This is the documented BIT_PERIOD the
# programs declare; the test asserts the wire matches it cycle for cycle.
BP = 1920

# MIDI 1.0's transmitter bit-clock tolerance is +-1%, i.e. 19.2 cycles at
# BIT_PERIOD = 1920. The wire checks use the standard's bound (19), not a
# bound tightened to what this design happens to do: the measured slot widths
# are 1921 (start->d0), 1920 (d0->d7) and 1923 (d7->stop), and those +1 and
# +3 cycle deviations are inside 19 for the same reason a real MIDI receiver
# accepts them.
MIDI_TOL = BP // 100

# MIDI messages: a status byte in 0x80..0xFF followed by 0..2 data bytes in
# 0x00..0x7F. The middle byte of the last message is 0x55 so the peer can
# measure a level change at every one of the ten slot boundaries.
MESSAGES = [
    ("Note On", [0x90, 0x3C, 0x64]),
    ("Note Off", [0x80, 0x3C, 0x40]),
    ("Control Change", [0xB0, 0x07, 0x7F]),
    ("Program Change", [0xC0, 0x05]),
    ("Timing Clock", [0xF8]),
    ("Note On (alternating data)", [0x90, 0x55, 0x55]),
]
MESSAGE_BYTES = [b for _, m in MESSAGES for b in m]

# The frame the bit-period measurement uses: status 0x90, then 0x55 twice.
# 0x55 = 01010101 LSB-first, so start(0) -> d0(1) -> d1(0) -> ... is a level
# change at every slot boundary: nine observable edges inside one frame.
GRID_FRAME_INDEX = len(MESSAGE_BYTES) - 2

# A byte set that covers the level patterns a framing defect hides behind:
# alternating (an edge at every slot), all ones, all zeros, and two MIDI
# status bytes. The rate-error checks drive these, not one hand-picked byte.
RATE_BYTES = [0x5A, 0x90, 0xFF, 0x00, 0x55, 0x3C]


def vpin_level(sim, vpin):
    """Level presented on a virtual pin, read from the pad registers."""
    if 5 <= vpin <= 12:                       # uio[0..7]
        i = vpin - 5
        return (sim.uio_out >> i) & 1 if (sim.uio_oe >> i) & 1 else 1
    if 13 <= vpin <= 18:                      # uo_out[2..7]
        return (sim.uo >> (vpin - 11)) & 1
    raise AssertionError(f"vpin {vpin} is not an output in this test")


class MidiPeer:
    """Independent MIDI receiver on the TX pad.

    It knows only the framing (ten slots of BP cycles, start low, eight data
    bits LSB first, stop high) and the observed falling edge; it reads no
    program state, no FIFO status and no configuration register. It logs the
    pad every cycle so the same capture can also be used for a transition
    count against the expected bit grid.

    The byte itself is NOT decoded here: `_decode_frame` hands the samples of
    the one character this peer has delimited to `tools/linecode.decode_uart`,
    the suites' shared 8N1 centre-sampling decoder, so the sampling loop has
    exactly one implementation. What stays local is the MIDI-specific glue:
    a falling edge only counts as a start bit after the line has been idle
    high for `bp//4` cycles (stricter than `decode_uart`, which treats any
    high-to-low edge as a start), and the window passed to the decoder is
    exactly this character's ten slots, so a frame whose stop bit is not high
    is *dropped* by `decode_uart` (recorded in `rejects`) instead of being
    decoded or mis-attributed to the next start edge.
    """

    def __init__(self, sim, bp=BP, vpin=TX_VPIN):
        self.bp = bp
        self.vpin = vpin
        self.log = []
        self.starts = []
        self.frames = []
        self.rejects = []
        self._active = None
        self._prev = sim.on_step
        sim.on_step = self._hook

    def _hook(self, sim):
        lvl = vpin_level(sim, self.vpin)
        self.log.append(lvl)
        i = len(self.log) - 1
        if self._active is None:
            # A start edge: high immediately before, and a quiet high run
            # before that. After a completed frame the line is in its stop
            # bit, so the next falling edge is the next start, not data.
            if lvl == 0 and i > 0 and self.log[i - 1] == 1:
                lo = max(0, i - self.bp // 4)
                if all(x == 1 for x in self.log[lo:i]):
                    self._active = i
        elif i >= self._active + 9 * self.bp + self.bp // 2 + 2:
            # `decode_uart` checks the stop bit two cycles after the last
            # slot centre (the ISA's `uart_tx` stop timing), so the whole
            # character, stop gate included, is in the log before we decode.
            s = self._active
            self._active = None
            byte = self._decode_frame(s)
            if byte is None:
                self.rejects.append(s)
            else:
                self.starts.append(s)
                self.frames.append(byte)
        if self._prev is not None:
            self._prev(sim)

    def _decode_frame(self, s):
        """Decode the character whose start edge is log index `s`.

        The window runs from the high sample before the start edge to ten bit
        periods after it -- exactly one character, nothing else. `decode_uart`
        resumes inside a frame's stop bit and would decode a *later* frame
        from a longer log, so the window is truncated on purpose: a start
        edge one or more bit periods in cannot complete its eight data
        samples plus the stop gate before the window ends, and is dropped by
        the decoder's own bounds check. Hence `got` is either this
        character's byte or nothing (a bad stop bit means nothing), never
        someone else's.
        """
        window = self.log[s - 1:s + 10 * self.bp]
        # `decode_uart` takes (cycle, level) tuples and ignores the cycle, so
        # the window's own indices are just as good a log as the capture.
        got = decode_uart(list(enumerate(window)), self.bp)
        assert len(got) <= 1, (
            f"the one-character window at {s} decoded {[hex(b) for b in got]}")
        return got[0] if got else None

    def detach(self, sim):
        sim.on_step = self._prev


def frame_bits(byte):
    """The ten wire bits of one 8N1 MIDI character, transmission order."""
    return [0] + [(byte >> k) & 1 for k in range(8)] + [1]


def check_grid(peer, index):
    """The observed level changes of a captured frame against its bit grid.

    Equal *counts* is load-bearing: an extra edge inside a slot (or a missing
    edge where two adjacent bits differ) fails even if every edge that did
    occur is near the grid. The position bound is MIDI 1.0's +-1% of the
    transmitter bit clock (19 cycles at BP=1920), so a frame that is one bit
    short or long, or whose stop edge moved, fails; it is not tightened to
    the 0-3 cycles this framing actually costs.
    """
    s = peer.starts[index]
    byte = peer.frames[index]
    bits = frame_bits(byte)
    want = [k * peer.bp for k in range(1, 10) if bits[k] != bits[k - 1]]
    end = s + 9 * peer.bp + peer.bp // 2     # includes the stop-bit edge
    got = [t - s for t in range(s + 1, end + 1)
           if peer.log[t] != peer.log[t - 1]]
    assert len(got) == len(want), (
        f"frame {index} ({byte:#04x}) produced {len(got)} level changes "
        f"{got}; the ten bits {bits} imply {len(want)} at {want} -- a slot "
        f"is not exactly one BIT_PERIOD wide")
    for g, w in zip(got, want):
        assert abs(g - w) <= MIDI_TOL, (
            f"frame {index} ({byte:#04x}): a level change at +{g} cycles is "
            f"off the bit grid ({w} +- {MIDI_TOL}, MIDI 1.0's +-1% at "
            f"BIT_PERIOD {peer.bp})")
    return got


async def wait_for_frames(sim, peer, want, max_cycles):
    """Step until the peer has decoded `want` frames, or fail at the cap."""
    cap = max_cycles
    while len(peer.frames) < want:
        if cap <= 0:
            dropped = (f"; {len(peer.rejects)} character(s) at starts "
                       f"{peer.rejects} had no high stop bit where "
                       f"decode_uart samples it" if peer.rejects else "")
            raise AssertionError(
                f"capture cap of {max_cycles} cycles hit with only "
                f"{len(peer.frames)}/{want} frames decoded "
                f"({[hex(b) for b in peer.frames]}){dropped}")
        await sim.step()
        cap -= 1
    return peer.frames


async def push_batch(sim, peer, bytes_, want_total):
    """Queue up to the top FIFO's 8 bytes, then wait for them to go out."""
    for b in bytes_:
        await spi_xfer(sim, ENG0 + TX_DATA, b)
    max_cycles = (want_total - len(peer.frames) + 1) * 11 * BP
    await wait_for_frames(sim, peer, want_total, max_cycles)


async def rx_count(sim):
    """Engine 1's own RX FIFO depth (pe_top +0xC RX_STATUS: head[7:0] at
    [15:8], count at [5:1], full at [0]), read without popping. The decode
    is rx_count_from's, so the one-place shift lives in one place."""
    st = await spi_xfer(sim, eng_base(1) + RX_STATUS, read=True,
                        ext_in=RX_IDLE)
    return rx_count_from(st)


async def rx_pop(sim):
    v = await spi_xfer(sim, ENG1 + RX_DATA, read=True, ext_in=RX_IDLE)
    return v & 0xFF


async def rx_drain(sim):
    n = await rx_count(sim)
    return [await rx_pop(sim) for _ in range(n)]


async def drive_bits(sim, bits, bp, gap_bits=0):
    """Drive one byte's ten bits at exactly `bp` cycles each, then idle."""
    for bit in bits:
        for _ in range(bp):
            await sim.step(ext_in=(bit & 1) << RX_VPIN)
    for _ in range(gap_bits * bp):
        await sim.step(ext_in=RX_IDLE)


async def drive_frames(sim, bytes_, bp, lead_bits=2, gap_bits=0,
                       tail_bits=2):
    """A MIDI byte stream on the receive pin, one 8N1 frame per byte.

    `gap_bits=0` is the default on purpose: MIDI sends characters back to
    back with exactly one stop bit between them, so a test that needs an
    idle bit after every stop has to ask for it (and say why).
    """
    for _ in range(lead_bits * bp):
        await sim.step(ext_in=RX_IDLE)
    for b in bytes_:
        await drive_bits(sim, frame_bits(b), bp, gap_bits)
    for _ in range(tail_bits * bp):
        await sim.step(ext_in=RX_IDLE)


async def drain_after_idle(sim, cycles=4 * BP):
    """Bounded idle, then whatever the receiver put in the FIFO."""
    for _ in range(cycles):
        await sim.step(ext_in=RX_IDLE)
    return await rx_drain(sim)


async def settle(sim, cycles):
    """A bounded idle wait (never an open-ended poll)."""
    for _ in range(cycles):
        await sim.step(ext_in=RX_IDLE)


async def start_rx(dut):
    """bring_up + load/start engine 1, with an empty FIFO asserted."""
    sim = await bring_up(dut)
    await load_engine(sim, 1, "midi_rx")
    await start_engine(sim, 1, ext_in=RX_IDLE)
    await settle(sim, 8)
    assert await rx_count(sim) == 0, "the RX FIFO is not empty at start"
    return sim


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_tx_midi_messages_on_the_wire(dut):
    """Queue MIDI messages; decode every byte from the pad at 1920 cycles/bit.

    Also measures the bit period against the observed edges: on a frame of
    0x55 every slot boundary changes level, so the nine edges between the
    start bit and the stop bit give nine measured slot widths and the tenth
    slot's leading edge. They must all be inside MIDI 1.0's +-1% (19 cycles
    at BP=1920); the measured widths are logged, and the stock `uart_tx`
    stop instruction is expected to put the start->d0 slot at 1921 and the
    d7 slot at 1923 (the table in docs/MIDI.md).
    """
    dut._log.info("MIDI TX: message bytes and the 1920-cycle bit grid")
    sim = await bring_up(dut)

    await load_engine(sim, 0, "midi_tx")
    await start_engine(sim, 0)
    for _ in range(8):
        await sim.step()

    peer = MidiPeer(sim)
    try:
        # The top FIFO is 8 deep; two batches never overrun it.
        await push_batch(sim, peer, MESSAGE_BYTES[:8], 8)
        await push_batch(sim, peer, MESSAGE_BYTES[8:], len(MESSAGE_BYTES))

        # A little idle after the last frame, so the capture includes the
        # line high after the stop bit (bounded, not a poll).
        for _ in range(2 * BP):
            await sim.step()

        assert peer.frames == MESSAGE_BYTES, (
            f"the peer decoded {[hex(b) for b in peer.frames]}, the host "
            f"queued {[hex(b) for b in MESSAGE_BYTES]}")

        # Start low, stop high, and the data slots are LSB-first. The peer's
        # decode above used exactly those rules; assert the two framing bits
        # explicitly as well.
        for i, (name, msg) in enumerate(MESSAGES):
            assert msg[0] & 0x80, f"{name}: status byte is not 0x80..0xFF"
            for b in msg[1:]:
                assert b & 0x80 == 0, (
                    f"{name}: data byte {b:#04x} has bit 7 set")
        for i in range(len(peer.frames)):
            s = peer.starts[i]
            assert peer.log[s] == 0, (
                f"frame {i}: the start bit is {peer.log[s]}, want 0")
            # The stop SLOT centre, checked frame-relative and independently
            # of the decoder: `decode_uart` gates on the same slot two cycles
            # later, so this asserts the level of the slot itself.
            stop = peer.log[s + 9 * BP + BP // 2]
            assert stop == 1, (
                f"frame {i}: the stop slot is {stop}, want 1")
            check_grid(peer, i)

        # The alternating frame: every one of the ten slot boundaries is a
        # level change, so all nine inter-edge intervals are measurable.
        g = GRID_FRAME_INDEX
        assert peer.frames[g] == 0x55
        s = peer.starts[g]
        got = check_grid(peer, g)
        assert len(got) == 9, (
            f"0x55 frame produced {len(got)} edges at {got}, want 9 (one at "
            f"every slot boundary)")
        periods, prev = [], 0
        for edge in got:
            periods.append(edge - prev)
            prev = edge
        dut._log.info("0x55 edge offsets %s, measured slot widths %s "
                      "(nominal %d, MIDI 1.0 tolerance +-%d)", got, periods,
                      BP, MIDI_TOL)
        assert all(abs(p - BP) <= MIDI_TOL for p in periods), (
            f"measured bit period is not 1920 +- {MIDI_TOL} cycles "
            f"(MIDI 1.0's +-1%): {periods}")

        # The stop bit is a whole bit before the next frame may start; the
        # program is free to idle longer (MIDI messages need not be packed).
        for i in range(len(peer.starts) - 1):
            gap = peer.starts[i + 1] - peer.starts[i]
            assert gap >= 10 * BP, (
                f"frames {i} and {i + 1} are only {gap} cycles apart; the "
                f"stop bit is shorter than one 1920-cycle bit")
        dut._log.info("decoded %d MIDI characters: %s", len(peer.frames),
                      [hex(b) for b in peer.frames])
    finally:
        peer.detach(sim)


@cocotb.test()
async def test_rx_midi_messages_into_the_fifo(dut):
    """Drive the MIDI messages on the RX pad at 1920 cycles/bit, contiguous
    (exactly one stop bit between characters, no idle bit — the way a MIDI
    transmitter sends a message), and read them back from the engine RX FIFO
    byte for byte, in order."""
    dut._log.info("MIDI RX: contiguous message bytes into the RX FIFO")
    sim = await start_rx(dut)

    # The top instantiates the engines with FIFO_DEPTH=8, so keep each batch
    # within eight characters: a ninth push is dropped silently (there is no
    # sticky overflow flag in the host-visible count).
    await drive_frames(sim, MESSAGE_BYTES[:8], BP, gap_bits=0)
    got = await rx_drain(sim)
    assert got == MESSAGE_BYTES[:8], (
        f"received {[hex(b) for b in got]}, drove "
        f"{[hex(b) for b in MESSAGE_BYTES[:8]]} contiguously at {BP} "
        f"cycles/bit")
    dut._log.info("RX batch 1 (contiguous): %s", [hex(b) for b in got])

    await drive_frames(sim, MESSAGE_BYTES[8:], BP, gap_bits=0)
    got = await rx_drain(sim)
    assert got == MESSAGE_BYTES[8:], (
        f"received {[hex(b) for b in got]}, drove "
        f"{[hex(b) for b in MESSAGE_BYTES[8:]]} contiguously at {BP} "
        f"cycles/bit")
    dut._log.info("RX batch 2 (contiguous): %s", [hex(b) for b in got])

    # A status byte plus its data bytes is just three characters; the lane
    # does not reorder or merge them, so the host can reconstruct the message.
    await drive_frames(sim, [0x90, 0x3C, 0x64], BP, gap_bits=0)
    got = await rx_drain(sim)
    assert got == [0x90, 0x3C, 0x64], (
        f"a contiguous Note On arrived as {[hex(b) for b in got]}")


@cocotb.test()
async def test_rx_refuses_missing_stop_bit(dut):
    """A frame with the stop bit held low pushes nothing; the next valid
    frame is received, so the receiver resynchronised instead of wedging.

    This is the refusal path that can fail: stock uart_rx checks the stop
    level one instruction after the last data sample. If that check were
    dropped (or moved past the stop bit), the low slot would be pushed as a
    garbage byte and this test fails on the count. `make mutants` plants
    exactly that (`DATA_IN_0` -> `DATA_IN_1` in programs/midi_rx.asm) and
    requires this module to go red.
    """
    dut._log.info("MIDI RX: a low stop bit is a framing error, not a byte")
    sim = await start_rx(dut)

    # start + 8 data bits + a LOW stop slot (held for another half bit so
    # the receiver's stop sample cannot see the following idle high), then
    # idle. 0xA7 is chosen because it is not a valid MIDI data byte either:
    # a program that pushed it would be pushing garbage.
    # Drive the start + eight data bits with no gap, then hold the stop slot
    # low for one and a half bit periods *continuously* (no high pulse inside
    # the low, or the receiver would see a new start edge in it).
    byte = 0xA7
    await drive_bits(sim, frame_bits(byte)[:-1], BP, gap_bits=0)
    await drive_bits(sim, [0], BP, gap_bits=0)      # stop slot, low
    await drive_bits(sim, [0], BP // 2, gap_bits=0)  # hold it down
    await settle(sim, 3 * BP)
    n = await rx_count(sim)
    assert n == 0, (
        f"a frame with the stop bit held low pushed {n} byte(s) "
        f"(host read {[hex(await rx_pop(sim)) for _ in range(n)]}) -- the "
        f"stop check is gone")

    # ... and the program is back at WAIT_S: a valid frame is received.
    await drive_frames(sim, [0x3C], BP, gap_bits=0)
    n = await rx_count(sim)
    assert n == 1, f"the receiver did not recover (count {n})"
    assert await rx_pop(sim) == 0x3C, "the byte after a framing error is wrong"
    dut._log.info("low stop bit dropped; valid 0x3C received afterwards")


@cocotb.test()
async def test_rx_five_percent_rate_error_with_one_idle_bit(dut):
    """A peer +-5% off 31250 baud decodes, *when it leaves an idle bit*.

    The receiver's sampling grid is fixed at 1920 cycles; the arithmetic
    limit for a centre-sampling 10-bit frame is +-0.5/(10-0.5) = +-5.26%,
    and the last data sample (d7, 8.5 bit times from the start edge) has
    ~96 cycles of margin at -5%. What does not fit in that budget is the
    stop check itself: it lands 9.5 nominal bit periods after the start
    edge, and a -5% peer's stop bit ends there, so its *next start bit*
    begins exactly at the check. One idle bit per character moves that
    start bit out of the way, which is why this case asks `drive_frames`
    for `gap_bits=1` and why the name says so. Contiguous characters are
    measured separately in `test_rx_contiguous_rate_window`.
    """
    dut._log.info("MIDI RX: +-5% bit-rate tolerance with one idle bit")
    sim = await start_rx(dut)

    for bp, label in ((1824, "-5%"), (2016, "+5%")):
        assert abs(bp - BP) == BP // 20
        await drive_frames(sim, [0x5A, 0x90], bp, gap_bits=1)
        got = await rx_drain(sim)
        assert got == [0x5A, 0x90], (
            f"a peer {label} of 31250 baud ({bp} cycles/bit) with one idle "
            f"bit after each stop produced {[hex(b) for b in got]}, "
            f"want [0x5a, 0x90]")
        dut._log.info("RX at %s (%d cycles/bit), one idle bit: %s", label, bp,
                      [hex(b) for b in got])


@cocotb.test()
async def test_rx_contiguous_rate_window(dut):
    """What contiguous characters actually do as a function of peer rate.

    MIDI sends one character after another with exactly one stop bit and no
    idle fill, so this is the case that decides what may be claimed. Measured
    on the shipped program (docs/MIDI.md has the table):

      * +-1% (1901/1939 cycles/bit), the tolerance MIDI 1.0 allows a
        *transmitter*, decodes exactly;
      * +5% (2016) decodes exactly, because the stop check at 9.5 nominal
        bit periods is still inside a slow peer's stop bit;
      * -4.8% (1828) still decodes exactly — that is the measured fast
        boundary: the receiver must be back at WAIT_S before the peer's next
        start edge arrives, and at 1828 it is;
      * -5.0% (1824) does not, and not partially either: 0 of the six
        characters survive and exactly two garbage bytes come out (0xF6 in
        the settling window, then a straggler 0xFE). The stop check lands in
        the next character's start bit, so the characters are mis-framed.

    The -5% assertion is a count *and* an identity, not "not the bytes that
    were sent": a receiver that decoded five of six characters and emitted
    one garbage byte would satisfy a bare inequality while contradicting the
    documented 0/6 row. This file must not claim a tolerance the lane does
    not have, and a future program change that does fix -5% has to come here
    and update docs/MIDI.md with it.
    """
    dut._log.info("MIDI RX: contiguous characters vs peer bit period")
    sim = await start_rx(dut)

    # Rates at which contiguous characters must arrive unchanged.
    for bp, label in ((1901, "+1% (MIDI TX tolerance)"),
                      (BP, "nominal"),
                      (1939, "-1% (MIDI TX tolerance)"),
                      (2016, "-5% (slow peer)"),
                      (1828, "+4.8% (measured fast boundary)")):
        got = await drain_after_idle(sim)
        assert got == [], f"the receiver had {[hex(b) for b in got]} already"
        await drive_frames(sim, RATE_BYTES, bp, gap_bits=0)
        got = await rx_drain(sim)
        assert got == RATE_BYTES, (
            f"contiguous characters at {bp} cycles/bit ({label}) produced "
            f"{[hex(b) for b in got]}, want {[hex(b) for b in RATE_BYTES]}")
        dut._log.info("contiguous %d cycles/bit (%s): %s", bp, label,
                      [hex(b) for b in got])

    # ... and the rate the documentation says it does not cover. The measured
    # outcome is asserted to the byte, not merely as "not the sent bytes":
    # 0/6 characters survive and the burst leaves exactly two garbage bytes,
    # 0xF6 within the 4-idle-bit settling window and a 0xFE straggler after
    # it. Measured on Icarus and Verilator, both agree; docs/MIDI.md's -5%
    # row states the 0/6 count, and the second byte 0xFE is measured here.
    got = await drain_after_idle(sim)
    assert got == [], f"the receiver had {[hex(b) for b in got]} already"
    await drive_frames(sim, RATE_BYTES, 1824, gap_bits=0)
    got = await drain_after_idle(sim, 6 * BP)
    dut._log.info("contiguous -5.0%% (1824 cycles/bit): sent %s, received %s",
                  [hex(b) for b in RATE_BYTES], [hex(b) for b in got])
    assert got == [0xF6, 0xFE], (
        f"contiguous characters at -5.0% (1824 cycles/bit) produced "
        f"{len(got)} byte(s) {[hex(b) for b in got]}; none of the six sent "
        f"characters ({[hex(b) for b in RATE_BYTES]}) may survive, and the "
        f"measured outcome is two garbage bytes [0xf6, 0xfe] in that order. "
        f"Any other result means the receiver's -5% behaviour changed: "
        f"re-measure it, raise the asserted boundary if characters now "
        f"decode, and update docs/MIDI.md (contiguous characters work from "
        f"1828 cycles/bit up) in the same change")

    # The failure is a miss, not a wedge: after the burst settles the
    # receiver takes the next nominal-rate character. The two garbage bytes
    # above are drained before that frame is sent, so the recovery check
    # below cannot be satisfied by a straggler from the burst.
    await drive_frames(sim, [0x3C], BP, gap_bits=0)
    got = await rx_drain(sim)
    assert got == [0x3C], (
        f"after a contiguous -5% burst the receiver returned "
        f"{[hex(b) for b in got]} for one nominal 0x3C frame")


@cocotb.test()
async def test_rx_wrong_baud_is_not_autodetected(dut):
    """A 28800-baud peer (2083 cycles/bit) has no autobaud and no guarantee.

    The outcome at 8.3% slow is content-dependent, and this test asserts the
    measured table instead of one byte: an all-ones character survives (every
    slot it samples is high anyway), a status byte comes back as a *different*
    byte (garbage, not a decoded 0x90), and the rest refuse with no byte.
    "No byte" is the receiver's framing rejection; a byte arriving is not
    evidence of autobaud — it is the receiver sampling on the wrong slots.
    """
    dut._log.info("MIDI RX: a 28800-baud stream is not 31250, byte by byte")
    sim = await start_rx(dut)

    wrong_bp = round(BP * 31250 / 28800)          # 2083 cycles/bit
    assert wrong_bp == 2083

    # Measured with this program at BIT_PERIOD=1920 (Icarus and Verilator
    # agree): each byte is sent on its own, with idle either side.
    MEASURED = {
        0x5A: [],           # framing rejection, no byte
        0x90: [0x30],       # a byte arrives, and it is not 0x90
        0xFF: [0xFF],       # every sampled slot is high, so it "survives"
        0x00: [],
        0x55: [],
        0x3C: [],
    }
    for byte, want in MEASURED.items():
        got = await drain_after_idle(sim)
        assert got == [], f"the receiver had {[hex(b) for b in got]} already"
        await drive_frames(sim, [byte], wrong_bp, gap_bits=1)
        got = await drain_after_idle(sim, 2 * BP)
        assert got == want, (
            f"a 28800-baud {byte:#04x} produced {[hex(b) for b in got]}, "
            f"measured {[hex(b) for b in want]} -- the wrong-baud outcome is "
            f"content-dependent, so the table above is the claim")
        dut._log.info("28800-baud %02x -> %s", byte, [hex(b) for b in got])

    # The receiver is not wedged: the next 31250-baud frame arrives.
    await drive_frames(sim, [0x55], BP, gap_bits=0)
    n = await rx_count(sim)
    assert n == 1, f"the receiver did not recover from a wrong baud (count {n})"
    assert await rx_pop(sim) == 0x55, "the byte after a wrong-baud frame is wrong"
    dut._log.info("wrong-baud table asserted; 31250-baud 0x55 received")
