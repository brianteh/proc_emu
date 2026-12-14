# SPDX-License-Identifier: Apache-2.0
"""
test_can.py — CAN 2.0A standard data frames on one open-drain wire, against an
independent CAN BFM.

The line is a single wire by construction, not by an emulation shortcut: a CAN
controller drives TXD and listens on RXD, and a transceiver turns that pair
into the differential bus. This chip has one bidirectional pad per engine pin,
so a node pulls it dominant (0) and reads it back. `programs/can_tx.asm` and
`programs/can_rx.asm` both map DATA and DIN to the same vpin and declare it
open-drain (`.pin_class`), which is what makes the chip top (src/pe_top.v
617-637) read the *wired-AND* of every driver instead of the pad's own output;
a fixed grid of `uio_in` is the pull-up network.

Everything a frame is, is computed here. Nothing asks the firmware, the
DUT's registers, `tools/golden.py` or the RTL what a frame should look like:

  * the CRC-15 is `crc15_step`, the CAN polynomial x^15+x^14+x^10+x^8+x^7+
    x^4+x^3+1 wired as a 15-bit MSB-first LFSR (0x4599 is that polynomial
    without its top term). Three independent things have to agree before any
    frame is judged: CRC-15/CAN's *published* check value over b"123456789",
    which is 0x059E in Greg Cook's CRC catalogue and is asserted first; a
    plain polynomial long division (`poly_remainder`, Python integers, not a
    shift register at all); and this file's expected CRC for the frame the
    DUT is asked to send, 0x52F3;
  * stuffing/unstuffing is `stuff`/`unstuff`, the plain rule "after five
    identical bits insert the complement, delete it again on the way back",
    applied to SOF through the CRC sequence only — so the transmitter's
    stuffer and the receiver's destuffer are each held against a model, and
    the model is held against both directions;
  * the frame layout (SOF, 11-bit identifier MSB first, RTR, IDE, r0, DLC,
    data, CRC, CRC delimiter, ACK slot, ACK delimiter, EOF, intermission) is
    assembled by `can_frame` from those two rules alone;
  * decoding is run-length based on the pad trace, never a fixed sampling
    grid: the transmitter's bit grid slips a few cycles at every instruction
    boundary, and the bench measures that instead of hiding it. Every run must
    be a whole number of BIT_PERIODs and the frame must end where the bit
    count says it does.

What is asserted, and why each one can fail:

  (a) the CRC-15 model reproduces the published check value, agrees with long
      division, and reproduces the frame's CRC;
  (b) the transmitter's frame decodes to the identifier, DLC and payload the
      host queued, and its 15 CRC bits equal the CRC this file computed from
      the same 83 SOF..data bits — one frame computed twice, once in Python
      from the field values and once out of the pad trace;
  (c) the residual LFSR state over the whole trace is the constant
      `can_rx.asm` programs into CRC_RESID, and 0x0000 over SOF..CRC alone, so
      the CRC field is the polynomial's remainder and not one lucky vector;
  (d) every wire bit is one BIT_PERIOD wide, no run in SOF..CRC is longer than
      five bits, and each of the two stuff bits sits immediately after a run
      of exactly five — a missing stuff bit cannot hide behind a decode-only
      check;
  (e) the ACK slot is read as *dominant*: the same frame with the bench
      pulling the slot down and not pulling it differs in the host IRQ and in
      nothing else, so a transmitter that ignored the slot would fail;
  (f) the receiver accepts a well-formed frame, drives the ACK slot dominant
      in the right bit, and hands up the eight payload bytes in order;
  (g) a frame with a corrupted CRC is rejected — no ACK, host IRQ, and the
      eight bytes the deliver-then-judge order had already pushed are the
      decoded payload — and the receiver recovers: the next good frame is
      ACKed, delivered byte for byte and IRQ-free. That frame's payload is a
      *different* vector, so a refused frame that left its eight bytes in the
      FIFO is visible (the host would read the refused payload and the good
      frame's pushes would have been dropped by the 8-deep top);
  (h) a frame whose *stuff bit* is corrupted is rejected too, the same way
      (no ACK, host IRQ, and the eight pushed bytes are the payload the
      wire carried — the corruption is in the data field, so the flag can
      only be acted on after all eight `PUSH_RX`es). The destuffed stream is
      bit for bit the original, so the CRC cannot see it: only the
      destuffer can, and the program acts on the hardware STUFF_ERR flag. An
      implementation that checked the CRC alone would ACK this frame;
  (i) two of these nodes on one wire, wired together by the bench, complete a
      frame: the ACK the transmitter reads is the *receiver program's* own
      drive (one dominant window on the line, ever, inside the ACK slot and
      overlapping the half-bit window can_tx reads), and the payload the
      receiver delivers is the one the transmitter was given. This is the only
      case where the sample grid of one program meets the bit grid of another,
      which is why `can_rx` enables the hardware DPLL: `SHIFT_IN` samples on
      its own grid, and the transmitter's grid gains a dispatch gap at every
      instruction boundary in the frame, so a free-running receiver reads one
      bit twice about four bits into the header. The grid is asserted from the
      pad trace alone — every one of the 101 samples lands inside its own wire
      bit's slot and reads that bit, recovered from the transitions
      (`rx_grid_from_wire`) — so it is pinned under both simulators, not only
      on the one that still has hierarchical names;
  (j) every header refusal in `can_rx` has a vector of its own — RTR
      recessive (remote), IDE recessive (29-bit), a recessive reserved r0,
      DLC 4 (below eight), DLC 9/10/12 (above eight), a dominant CRC
      delimiter, a recessive SOF (reachable only through a dominant spike
      that wakes the receiver but is gone before its first sample, so
      `isr[18]` reads recessive while the rest of the header is legal), and
      the two post-payload refusals, a corrupted CRC and a corrupted stuff
      bit. Each asserts no ACK drive, `STATUS[0]`, the exact number of bytes
      the FIFO was allowed to take, and — where anything was delivered — that
      those bytes are the payload and that draining them empties the FIFO
      (`refuse`, the one place this is written down): a deleted `BR_BIT`
      does not quietly decode the same frame, it accepts the frame, ACKs it
      and pushes eight bytes. The two that need their own stimulus (a
      recessive SOF and DLC above eight) are the only refusals not stated
      through `refuse`;
  (k) the transmitter drains the owed stuff bit at the end of the CRC
      shift: a frame whose five-run ends on the CRC's last bit (`1C 00 ..
      00`) puts a stuff bit at the last wire bit before the CRC delimiter,
      and a transmitter that dropped it would be one wire bit short with the
      CRC's last bit where the stuff bit belongs.

Every wait here is bounded and asserts on the bound: a bench that never drives
the ACK slot makes the transmitter fail its IRQ assertion, not hang, and a
receiver that never answers fails on the cycle budget with the trace attached.

Not implemented by the programs, and not claimed here: DLC other than 8 on
either side (the receiver refuses it; it cannot take the length from the
wire), identifier filtering, arbitration, 29-bit identifiers, remote frames,
error frames, error counters, retransmission (docs/CAN.md).
"""

import os

import cocotb

from harness_top import bring_up, load_engine, load_program
from linecode import serial_crc_residue

# ---------------------------------------------------------------- the model
# CRC-15/CAN: x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1, MSB first, init 0.
CRC15_POLY = 0x4599           # the polynomial without its x^15 term
CRC15_FULL = (1 << 15) | CRC15_POLY
CRC15_CHECK = 0x059E          # published check value over b"123456789"

SOF, RTR, IDE, R0 = 0, 0, 0, 0        # all dominant: data frame, 11-bit id


def crc15_step(crc, bit):
    """One bit into the 15-bit LFSR, written from the polynomial."""
    fb = ((crc >> 14) & 1) ^ (bit & 1)
    return ((crc << 1) & 0x7FFF) ^ (CRC15_POLY if fb else 0)


def crc15(bits, crc=0):
    for b in bits:
        crc = crc15_step(crc, b)
    return crc


def poly_remainder(bits):
    """The same number by long division over GF(2) on Python integers.

    Deliberately not a shift register: this is "divide the message polynomial
    times x^15 by the generator and keep the remainder", which is the
    definition the LFSR above is an optimisation of. If the two disagree, the
    model is wrong, not the DUT."""
    m = 0
    for b in bits:
        m = (m << 1) | b
    a = m << 15
    while a.bit_length() - 1 >= 15:
        a ^= CRC15_FULL << (a.bit_length() - 1 - 15)
    return a


def bits_of(value, width):
    return [(value >> k) & 1 for k in range(width - 1, -1, -1)]


def header_bits(ident, dlc, SOF=SOF, RTR=RTR, IDE=IDE, R0=R0):
    """SOF + identifier (MSB first) + RTR + IDE + r0 + DLC = 19 bits.

    The flags are parameters, not constants, because the refusals are as
    much a part of this lane as the happy path: `can_rx.asm` has one
    `BR_BIT` per header field and each of them needs a vector that sets
    exactly that field and nothing else (see the rejection tests).

    `dlc` is allowed up to 15 here, not to 8: CAN 2.0 defines no payload
    length above eight, so DLC 9..15 is an illegal frame this bench builds
    on purpose to prove the receiver refuses it instead of shifting a
    payload it cannot know the length of."""
    assert 0 <= ident <= 0x7FF and 0 <= dlc <= 15
    return [SOF] + bits_of(ident, 11) + [RTR, IDE, R0] + bits_of(dlc, 4)


def data_bits(payload):
    out = []
    for byte in payload:
        out += bits_of(byte, 8)
    return out


def stuff(bits):
    """CAN bit stuffing over SOF..CRC: after five identical bits insert the
    complement. The trailing run counts too — a five-run ending on the last
    CRC bit still gets its stuff bit, which is exactly why a receiver can find
    the delimiter's slot without knowing the payload. Returns (wire, stuff
    positions)."""
    out, run, prev, pos = [], 0, None, []
    for b in bits:
        out.append(b)
        run = run + 1 if b == prev else 1
        prev = b
        if run == 5:
            out.append(1 - b)
            pos.append(len(out) - 1)
            prev = 1 - b
            run = 1
    return out, pos


def unstuff(wire, n, strict=True):
    """The inverse: after five identical decoded bits the next wire bit is a
    stuff bit and is dropped (it must be the complement)."""
    out, run, prev, i = [], 0, None, 0
    while len(out) < n and i < len(wire):
        b = wire[i]
        i += 1
        if run == 5:
            if strict and b == prev:
                raise ValueError("stuff error: the bit after five identical "
                                 "bits is not the complement")
            prev, run = b, 1
            continue
        out.append(b)
        run = run + 1 if b == prev else 1
        prev = b
    return out, i


def can_frame(ident, dlc, payload, ack=1, bad_crc_bit=None, bad_stuff=None,
              SOF=SOF, RTR=RTR, IDE=IDE, R0=R0, bad_delim=False):
    """One whole wire-level frame, tail included.

    `ack` is the level *the transmitter* leaves in the ACK slot (recessive; a
    receiver pulls it dominant). `bad_crc_bit` flips that bit of the CRC
    sequence *before* stuffing, so the frame stays legal and stuffable with a
    wrong CRC. `bad_stuff` overwrites one stuff bit with the value of the run
    it terminates, so the destuffed stream is unchanged and only a destuffer
    can object. `SOF`/`RTR`/`IDE`/`R0`/`dlc` build the legal-but-unwanted
    frames (an SOF that is recessive, a remote frame, 29-bit, a reserved bit
    that is not dominant, an illegal length) and `bad_delim` makes the CRC
    delimiter dominant instead of recessive. Each of those is one `BR_BIT`
    in `can_rx.asm`, so each needs its own vector or the check is unprovable."""
    assert len(payload) == dlc
    msg = header_bits(ident, dlc, SOF=SOF, RTR=RTR, IDE=IDE, R0=R0) + \
        data_bits(payload)
    crc = crc15(msg)
    if bad_crc_bit is not None:
        crc ^= 1 << bad_crc_bit
    logical = msg + bits_of(crc, 15)
    wire, spos = stuff(logical)
    if bad_stuff is not None:
        i = spos[bad_stuff]
        wire[i] = wire[i - 1]         # collapse the stuff bit into its run
    # delim, ACK, delim, EOF, IFS. `bad_delim` drops the first of the 13
    # tail bits: the CRC delimiter is recessive in every legal frame.
    tail = ([0 if bad_delim else 1, ack, 1] + [1] * 7 + [1] * 3)
    return {"logical": logical, "crc": crc15(msg), "wire": wire + tail,
            "stuff": spos, "ack_index": len(wire) + 1}


def parse_frame(logical, dlc):
    """SOF..CRC -> (identifier, rtr, ide, r0, dlc, payload, crc)."""
    assert len(logical) == 19 + 8 * dlc + 15, len(logical)
    hdr = logical[:19]
    ident = 0
    for b in hdr[1:12]:
        ident = (ident << 1) | b
    dl = 0
    for b in hdr[15:19]:
        dl = (dl << 1) | b
    data = []
    for k in range(dlc):
        byte = 0
        for b in logical[19 + 8 * k:27 + 8 * k]:
            byte = (byte << 1) | b
        data.append(byte)
    crc = 0
    for b in logical[-15:]:
        crc = (crc << 1) | b
    return ident, hdr[12], hdr[13], hdr[14], dl, data, crc


def worse_than_five(wire, end):
    """Positions (inside the stuffed region) where stuffing is violated: a
    sixth identical bit, or a "stuff" bit that is not the complement."""
    bad = []
    for i in range(5, min(end, len(wire))):
        if len(set(wire[i - 5:i])) == 1 and wire[i] != 1 - wire[i - 5]:
            bad.append(i)
    return bad


def runs_of(levels):
    """(level, start, length) runs of a per-cycle pad trace."""
    out = []
    for t, lvl in enumerate(levels):
        if out and out[-1][0] == lvl:
            out[-1][2] += 1
        else:
            out.append([lvl, t, 1])
    return out


def low_segments(flags):
    """[(start, end_inclusive)] windows where a per-cycle flag list is true."""
    out = []
    for i, v in enumerate(flags):
        if v:
            if out and out[-1][1] == i - 1:
                out[-1][1] = i
            else:
                out.append([i, i])
    return out


def decode_wire(levels, bp, start, nbits):
    """Decode the wire into bits by measuring runs, one BIT_PERIOD per bit.

    A transmitter's grid slips by a few cycles at every instruction boundary,
    so a fixed sampling grid would be the wrong oracle; a CAN receiver
    measures instead. Returns (bits, run errors in cycles)."""
    bits, errs = [], []
    for lvl, _t, n in runs_of(levels[start:]):
        k = max(1, int(round(n / bp)))
        bits += [lvl] * k
        errs.append(n - k * bp)
    return bits[:nbits], errs


def last_edge_in(edges, lo, hi):
    """The last transition strictly after `lo` and at or before `hi`."""
    out = None
    for t in edges:
        if t <= lo:
            continue
        if t > hi:
            break
        out = t
    return out


def rx_grid_from_wire(levels, sof, bp, nbits, issue=9, sync=2):
    """The receiver's sample instants, recovered from the pad trace alone.

    This answers the same question as `RXTracer` — where the receive sample
    grid actually lands on the wire, bit by bit — but from the trace that the
    chip puts on its own pin, so it needs neither CAN_DEBUG nor a hierarchical
    name and runs on both simulators either way. The grid claim in
    docs/CAN.md must not be a property of a debug build.

    The law is the DPLL (src/pe_engine.v:1263-1264 and 1381-1383): while a
    receive shift runs, every observed edge reloads `bit_dly` to half a bit
    period, so the **next** sample lands half a bit after the last edge and
    every following one a whole bit period after that. The receiver observes
    exactly the transitions in `levels` (`pe_sync` is a fixed-latency
    synchronizer, so it moves every edge equally and not one against another),
    so the transition list is all the law needs. A run of identical bits
    carries the count forward: no edge, no re-anchor, sample one BIT_PERIOD
    later, which is the CAN stuffing guarantee doing its job.

    Two numbers are bench constants, not properties under test:

      * `issue` — `SHIFT_IN` takes its **first** sample at the issue, not at a
        bit's centre, and the dispatch from the waking SOF edge to that issue
        is 9 cycles here (measured, the same number
        `test_rx_rejects_a_recessive_sof` builds its stimulus around);
      * `sync` — `pe_sync` shows the pad level two cycles after the edge that
        captured it, and `rise`/`fall` strobe in that same cycle
        (src/pe_sync.v: `sync` is `q1`, `rise = q1 & ~q2`), so the re-anchor
        lands at `edge + 2` and a sample in cycle t reads the level the wire
        held at t - 2. Both constants are cross-checked against the engine's
        own `bit_dly` ticks when CAN_DEBUG makes them visible.

    Returns the sample instants as trace indices, one per wire bit `0..nbits-1`.
    """
    half = (bp + 1) >> 1
    edges = [t for t in range(max(1, sof), len(levels))
             if levels[t] != levels[t - 1]]
    t = sof + issue                  # the issue sample: no edge needed
    out = [t]
    for _ in range(nbits - 1):
        nxt = t + bp
        for _ in range(4):
            e = last_edge_in(edges, t, nxt)
            cand = nxt if e is None else e + sync + half
            if cand == nxt:
                break
            nxt = cand
        t = nxt
        out.append(t)
    return out


# ------------------------------------------------------------- program facts
TX_WORDS, TX_CFG = load_program("can_tx")
RX_WORDS, RX_CFG = load_program("can_rx")
BP = TX_CFG["bit_period"]                       # 1200 cycles: 50 kbit/s @60MHz
CAN_VP = TX_CFG["map"]["DATA"]                  # 5 = uio[0]
assert RX_CFG["bit_period"] == BP
assert RX_CFG["map"]["DATA"] == CAN_VP == RX_CFG["map"]["DIN"]
assert TX_CFG["map"]["DIN"] == CAN_VP
PIN_CLASS = TX_CFG["pin_class"] | RX_CFG["pin_class"]
assert PIN_CLASS & (1 << CAN_VP), "the CAN line must be declared open-drain"
# MSB first + CAN 5x (de)stuffing on both sides; the receiver additionally
# enables the hardware DPLL ([5]) so its sample grid re-anchors to the
# transmitter's edges instead of free-running against them (test_two_nodes_*).
CODEC_TX, CODEC_RX = 0x18, 0x18 | 0x20
assert TX_CFG["codec"] == CODEC_TX and RX_CFG["codec"] == CODEC_RX, \
    f"tx codec {TX_CFG['codec']:#06x}, rx codec {RX_CFG['codec']:#06x}"
assert TX_CFG["codec"] & 0x1C == RX_CFG["codec"] & 0x1C == 0x18, \
    "MSB-first ([4]) + CAN 5x stuffing ([3:2]) on both sides"
assert TX_CFG["crc_poly"] == RX_CFG["crc_poly"] == CRC15_POLY

BP_FAST = 480          # same framing, 2.5x less simulation: 125 kbit/s @60MHz
ID = 0x123             # 11-bit identifier used throughout
DLC = 8
PAYLOAD = [0xDE, 0xAD, 0xBE, 0xEF, 0x01, 0x23, 0x45, 0x67]
# The frame these fields must produce, pinned here so the test is an oracle
# rather than a mirror: 98 logical bits, 2 stuff bits, 100 wire bits, the ACK
# slot at wire bit 101. crc15()/poly_remainder() are asserted against it.
CRC_GOLDEN = 0x52F3
TX_FRAME_BITS = 98
TX_WIRE_BITS = 113

FIFO_DEPTH = 8         # src/pe_top.v:62, the chip top's per-engine TX FIFO
GLOBAL_STATUS, GLOBAL_IRQ_CLEAR, GLOBAL_PIN_CLASS = 0x01, 0x02, 0x0C
ENG_TX, ENG_RX, ENG_TX_STATUS, ENG_RX_STATUS = 0x9, 0xA, 0xB, 0xC
ENG_ENG_CTRL = 0x7


def eng_base(eng):
    return 0x10 + 0x10 * eng


# ----------------------------------------------------------------- the bench
class Wire:
    """One open-drain CAN line: dominant (0) wins over recessive (1).

    Nodes are the bench (`self.level`, the only thing the bench can pull down)
    and 0..2 engine vpins, whose pull-down is read out of the pads exactly as
    the chip top resolves it (uio: driven low; uo_out: level 0). `uio_in`
    carries the wired-AND level to every node's vpin, so each engine reads the
    bus including its own drive (it reads 0 when it is the one pulling)."""

    def __init__(self, sim, vpins=(), level=1):
        self.sim = sim
        self.vpins = tuple(vpins)
        self.level = level
        self.log = []            # the line: bench drive AND engine drives
        self.dlog = []           # the engines' half of it, bench factored out
        self.low = {vp: [] for vp in self.vpins}        # node pulled low?

    # pads ---------------------------------------------------------------
    def pin_low(self, vp):
        if 5 <= vp <= 12:
            i = vp - 5
            return bool((self.sim.uio_oe >> i) & 1) and \
                not bool((self.sim.uio_out >> i) & 1)
        return ((self.sim.uo >> (vp - 11)) & 1) == 0

    def low_any(self):
        return any(self.pin_low(vp) for vp in self.vpins)

    # cycles -------------------------------------------------------------
    def uio_in(self):
        lvl = 0 if (self.level == 0 or self.low_any()) else 1
        m = 0
        for vp in self.vpins:
            m |= lvl << (vp - 5)
        return m

    async def step(self, n=1, tick=None):
        for _ in range(n):
            await self.sim.step(ext_uio=self.uio_in())
            lvl, eng = self.level, 1
            for vp in self.vpins:
                low = self.pin_low(vp)
                self.low[vp].append(low)
                if low:
                    lvl = eng = 0
            self.log.append(lvl)
            self.dlog.append(eng)
            if tick is not None:
                tick(self)

    # host SPI, through the wire so the trace stays continuous -----------
    async def host_xfer(self, cmd, data=0, read=False, tick=None):
        """One 5-byte host transaction (harness_top.spi_xfer, but stepped
        through this wire so a frame that starts *inside* the transfer — the
        first byte of the FIFO is shifted out ~10 cycles after it lands — is
        still in the per-cycle trace, and so `uio_in` keeps following the
        line)."""
        h = self.sim.host
        h.cs, h.sclk, h.mosi = 1, 0, 0
        await self.step(4, tick)
        h.cs = 0
        await self.step(4, tick)
        payload = [((cmd & 0x7F) | (0x80 if read else 0)) & 0xFF]
        if read:
            payload += [0, 0, 0, 0]
        else:
            payload += [(data >> 24) & 0xFF, (data >> 16) & 0xFF,
                        (data >> 8) & 0xFF, data & 0xFF]
        miso = 0
        for bi, b in enumerate(payload):
            for i in range(7, -1, -1):
                h.mosi = (b >> i) & 1
                h.sclk = 0
                await self.step(4, tick)
                h.sclk = 1
                bit = 0
                for k in range(4):
                    await self.step(1, tick)
                    if k == 1:
                        bit = self.sim.uo & 1
                if bi >= 1:
                    miso = ((miso << 1) | bit) & 0xFFFFFFFF
        h.cs, h.sclk, h.mosi = 1, 0, 0
        await self.step(4, tick)
        return miso if read else None


class RXTracer:
    """CAN_DEBUG instrumentation: where the receiver's sample grid actually
    lands on the wire, straight out of `bit_dly`.

    This is the *cross-check* for `rx_grid_from_wire`, not the grid assertion
    the module relies on: it needs hierarchical names and the CAN_DEBUG
    switch, so it is the optional, instrumentation-only path. The claim itself
    is asserted from the pad trace on both simulators.

    A CAN receiver that samples on a free-running grid rather than re-anchoring
    to the transmitter's edges drifts: `SHIFT_IN` takes its first sample at the
    issue cycle and every later one exactly BIT_PERIOD after it, while the
    transmitter's bit grid gains a dispatch gap at every instruction boundary
    in the frame (the header is three `SHIFT_OUT`s). Once the accumulated gap
    passes half a bit the sample for bit k lands in bit k-1, and the field the
    receiver assembles is wrong while the wire is perfect. This records one row
    per cycle so `report` can print exactly that: sample time, the wire bit it
    fell in, and what it read.
    """
    def __init__(self, e, wire):
        self.e, self.wire = e, wire
        self.rows = []
        # built only when CAN_DEBUG is set AND the hierarchy survived: it is
        # the optional cross-check, never the assertion (see
        # rx_grid_from_wire, which needs nothing but the pad trace)

    def __call__(self, wire):
        e = self.e
        self.rows.append(
            (len(wire.log) - 1, wire.log[-1], int(e.bit_dly.value),
             int(e.bit_cnt.value), int(e.isr.value), int(e.pc.value),
             int(e.state.value)))

    def samples(self):
        """One row per sample: (cycle, level, bit_dly, bit_cnt, isr, pc, state).

        `bit_dly` reloads after a sample, so a jump up is a sample tick; that
        covers both the issue sample (SHIFT_IN takes its first bit at issue)
        and the per-BIT_PERIOD ones."""
        out, prev = [], None
        for row in self.rows:
            if prev is not None and row[2] > prev and prev <= 1:
                out.append(row)
            prev = row[2]
        return out

    def report(self, dut, sof, model_bits, bp):
        """Print the sample grid against the wire it was supposed to read.

        For sample i the table shows when it landed (cycles after the SOF,
        in bit periods), the wire level at that cycle, and the bit the
        transmitter was actually driving then: the model's wire bit i.
        A mismatch here means the sample grid crossed a bit boundary, which
        against a peer program's own grid is a timing defect, not noise."""
        dut._log.info("rx sample grid (sof=%d, bp=%d, %d samples):", sof, bp,
                      len(self.samples()))
        bad = 0
        for i, row in enumerate(self.samples()):
            cyc, _lvl, dly, cnt, isr, pc, st = row
            off = (cyc - sof) / bp
            lvl = self.wire.log[cyc - 2] if cyc >= 2 else 1
            want = model_bits[i] if i < len(model_bits) else None
            flag = "" if want is None or lvl == want else "  <-- WRONG BIT"
            if flag:
                bad += 1
            dut._log.info("  sample %2d cyc=%6d (=%5.2f bits) line=%d "
                          "model[%d]=%s isr=%08X cnt=%d pc=%d%s",
                          i, cyc, off, lvl, i, want, isr, cnt, pc, flag)
        dut._log.info("rx sample grid: %d of %d samples read a bit other than "
                      "the one the transmitter was on", bad,
                      len(self.samples()))
        assert bad == 0, (
            f"{bad} of {len(self.samples())} receiver samples read a bit other "
            f"than the one the transmitter was on: the receiver's sample grid "
            f"crossed a bit boundary (each row is printed above), so the "
            f"field it assembled is not what was on the wire")


def engine_handle(dut, eng):
    """The engine instance CAN_DEBUG reads, or None if it is not reachable.

    The instrumentation needs hierarchical names (`dut.dut.u_top.u_e1`), and
    whether a build keeps them is the simulator's business (Verilator happened
    to keep them in the run that calibrated `rx_grid_from_wire`, and a
    flattened build would not), so it must be optional: `docs/VERIFICATION.md`
    gates the same module on both simulators and a debug aid may never be the
    reason one of them cannot run. Same guard as test_mdio.py:287-291."""
    try:
        return dut.dut.u_top.u_e0 if eng == 0 else dut.dut.u_top.u_e1
    except AttributeError:
        return None


class AckPeer:
    """A CAN receiver's one active moment: pull the ACK slot dominant.

    The slot is one bit after the CRC delimiter, i.e. wire bit `ack_index`
    counted from the SOF, and the bench pulls the middle half of it — wide
    enough for a transmitter that samples at the slot's centre, narrow enough
    that a transmitter sampling anywhere else is caught. It watches the trace
    for the SOF itself, so it works no matter which coroutine advances time."""

    def __init__(self, bp, ack_index, ack=True):
        self.bp, self.ack_index, self.enabled = bp, ack_index, ack
        self.sof = None

    def __call__(self, wire):
        L = wire.log
        if self.sof is None:
            if len(L) >= 2 and L[-1] == 0 and L[-2] == 1:
                self.sof = len(L) - 1
            wire.level = 1
            return
        off = len(L) - self.sof
        a = self.ack_index * self.bp
        wire.level = 0 if (self.enabled and a + self.bp // 4 <= off
                           < a + 3 * self.bp // 4) else 1


async def watch(wire, bp, frame, peer, max_bits=200):
    """Run until the frame's wire time is over (bounded), then assert we saw
    it start at all."""
    n = len(frame["wire"])
    limit = (max_bits + 8) * bp
    while len(wire.log) < limit:
        await wire.step(1, tick=peer)
        if peer.sof is not None and len(wire.log) - peer.sof > (n + 2) * bp:
            break
    assert peer.sof is not None, (
        "no frame appeared on the wire within "
        f"{limit} cycles: the transmitter never drove dominant")
    return peer.sof


async def feed(wire, payload, bp, tick=None, start=None):
    """Queue a frame's bytes in engine 0's TX FIFO.

    The chip's TX FIFO is 8 deep (src/pe_top.v:62) and this frame is 11 bytes,
    so the first FIFO_DEPTH goes in with the engine still halted (`start`
    runs after them, which is what begins the frame), and the rest are pushed
    behind the running frame after polling +0xB for room: a push dropped by a
    full FIFO would leave the counted data loop waiting for a byte that is
    never coming, and the failure would read as a broken transmitter. The
    polling is bounded and asserts, so a FIFO that never drains fails here
    rather than hanging."""
    for byte in payload[:FIFO_DEPTH]:
        await wire.host_xfer(eng_base(0) + ENG_TX, byte, tick=tick)
    if start is not None:
        await start()
    for byte in payload[FIFO_DEPTH:]:
        tries = 0
        while True:
            st = await wire.host_xfer(eng_base(0) + ENG_TX_STATUS, read=True,
                                      tick=tick)
            if not (st & 1):
                break
            tries += 1
            assert tries * (bp // 4) < 40 * bp, \
                "the TX FIFO never drained: the transmitter is not running"
            await wire.step(bp // 4, tick)
        await wire.host_xfer(eng_base(0) + ENG_TX, byte, tick=tick)


def header_bytes():
    """The three header bytes can_tx.asm expects (its header comment): the
    engine has no ALU, so SOF+ID+RTR+IDE+r0+DLC arrives pre-split on its own
    8+8+3 boundary, {SOF,ID[10:4]}, {ID[3:0],RTR,IDE,r0,DLC[3]}, {DLC[2:0],-}.
    A byte leaves MSB first, so byte B's *low* bit is the last of its eight
    wire bits and therefore the DLC's top bit."""
    assert DLC == 8, "the programs bake DLC 8 in"
    return [ID >> 4, ((ID & 0xF) << 4) | (DLC >> 3), (DLC & 7) << 5]


async def rx_start(dut, bp, vpins=None, eng=0, stem="can_rx", maps=None):
    """Bring the chip up with can_rx loaded and running on `eng`."""
    sim = await bring_up(dut)
    vpins = (CAN_VP,) if vpins is None else vpins
    mask = 0
    for vp in vpins:
        mask |= 1 << (vp - 5)
    wire = Wire(sim, vpins)
    await wire.host_xfer(GLOBAL_PIN_CLASS, sum(1 << vp for vp in vpins))
    await load_engine(sim, eng, stem, bp=bp, ext_uio=mask, maps=maps)
    await wire.host_xfer(eng_base(eng) + ENG_ENG_CTRL, 0x1)
    await wire.step(8)
    return sim, wire, mask


async def transmit(wire, frame, bp, lead=4, tail=8):
    """Drive a whole frame from the bench, one bit period per bit, and return
    the *absolute* trace index of its SOF (the trace starts well before the
    frame: the host transactions that load and start the engine are in it)."""
    wire.level = 1
    await wire.step(lead * bp)
    t0 = len(wire.log)               # absolute trace index of the SOF
    for b in frame["wire"]:
        wire.level = b
        await wire.step(bp)
    wire.level = 1
    await wire.step(tail * bp)
    return t0


async def rx_count(wire, eng):
    """pe_top +0xC RX_STATUS is {head[7:0] at 15:8, 2'd0, count[5:1], full}:
    the count is shifted one place, it is not the host's byte layout."""
    st = await wire.host_xfer(eng_base(eng) + ENG_RX_STATUS, read=True)
    return (st >> 1) & 0x1F


async def refuse(dut, frame, what, delivered=0, expect=None):
    """Drive one malformed frame at a live receiver and assert the refusal.

    Five assertions, and each can fail on its own:

      * no ACK inside the slot — a frame the program cannot accept must not
        be acknowledged;
      * `STATUS[0]` — the refusal must be *reported* (a silent refusal is
        indistinguishable from a lost frame);
      * exactly `delivered` bytes in the RX FIFO: 0 for a refusal inside the
        header, i.e. before the first `PUSH_RX` was reached, 8 where the
        frame was judged only after its data had been shifted and pushed
        (the deliver-then-judge order docs/CAN.md states);
      * those bytes are `expect`. A refusal that happens after the payload
        was pushed hands the host the *decoded payload* — that is the
        deliver-then-judge contract: the bytes are the frame's data, the IRQ
        is what says the frame is not to be used. The count alone would let
        a program that pushed the payload out of order, or pushed a byte it
        never decoded, pass, so a refusal that delivers anything must name
        the bytes (`expect` is required whenever `delivered` is not 0);
      * draining those `delivered` bytes empties the FIFO. A refused frame
        that leaves bytes behind prefixes the *next* frame the host reads,
        and the count assertion alone is satisfied by a FIFO holding that
        residue; the recovery case in `test_rx_rejects_a_corrupted_crc`
        then reads the next good frame back byte for byte, which is the
        end-to-end form of the same claim.

    The exact count is what makes a mutation bite. A program with one header
    check removed does not "quietly decode the same frame": it accepts it,
    ACKs it, raises no IRQ and pushes eight bytes, so the assertions fail
    together.

    This is the single place a refusal is asserted: the refusals that
    *drive* their own stimulus (a recessive SOF, DLC above eight) cannot use
    it — see their tests — but every refusal that can be one frame through
    `transmit` goes through here, so a refusal case cannot assert less than
    the others."""
    if delivered:
        assert expect is not None and len(expect) == delivered, (
            f"{what}: refuse() delivers {delivered} bytes but was not told "
            f"which ones; the deliver-then-judge contract is asserted on the "
            f"bytes, not only on the count")
    else:
        assert not expect, \
            f"{what}: expect given for a refusal that delivers nothing"
    sim, wire, mask = await rx_start(dut, BP_FAST)
    t0 = await transmit(wire, frame, BP_FAST)
    a = t0 + frame["ack_index"] * BP_FAST
    assert not any(wire.low[CAN_VP][c] for c in
                   range(a + BP_FAST // 4, a + 3 * BP_FAST // 4)), \
        f"{what}: the receiver acknowledged a frame it must refuse"
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert st & 1, f"{what}: a refused frame must raise host_irq"
    n = await rx_count(wire, 0)
    assert n == delivered, (
        f"{what}: the RX FIFO holds {n} bytes, not the {delivered} this "
        f"refusal is allowed to deliver")
    got = [await wire.host_xfer(eng_base(0) + ENG_RX, read=True) & 0xFF
           for _ in range(delivered)]
    want = list(expect or ())
    assert got == want, (
        f"{what}: the {delivered} bytes this refusal delivered are "
        f"{got}, not {want}: a frame rejected after its payload was pushed "
        f"must still have pushed the payload the wire carried, in order")
    left = await rx_count(wire, 0)
    assert left == 0, (
        f"{what}: the RX FIFO still holds {left} bytes after the host drained "
        f"the {delivered} this refusal delivered: a refused frame that leaves "
        f"a residue prefixes the next frame the host reads")
    dut._log.info("%s: refused (no ACK, host IRQ, %d bytes delivered, FIFO "
                  "empty after draining)", what, n)
    return sim, wire


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_crc15_is_the_published_can_crc(dut):
    """The model's CRC is CRC-15/CAN, not a polynomial someone liked.

    0x059E over b"123456789" is the catalogue's published check value for this
    polynomial with init 0, no reflection and no final xor. The frame vector
    below then follows from the definition, and long division has to agree
    with the LFSR about every one of its bits. If any of this is wrong, every
    other test in this file is worthless, so this one runs first."""
    msg = [b for ch in b"123456789" for b in bits_of(ch, 8)]
    assert crc15(msg) == CRC15_CHECK, hex(crc15(msg))
    # the frame the DUT will be asked to transmit, computed here
    frame = can_frame(ID, DLC, PAYLOAD)
    assert frame["crc"] == CRC_GOLDEN, hex(frame["crc"])
    assert len(frame["logical"]) == TX_FRAME_BITS
    assert len(frame["wire"]) == TX_WIRE_BITS
    assert frame["ack_index"] == 101
    assert poly_remainder(frame["logical"][:19 + 8 * DLC]) == frame["crc"]
    # feeding the CRC field back in must leave the residue can_rx programs
    assert crc15(frame["logical"]) == 0
    assert serial_crc_residue(frame["logical"], poly=CRC15_POLY, width=15,
                              init=0) == 0
    assert serial_crc_residue(frame["logical"] + [1], poly=CRC15_POLY,
                              width=15, init=0) == RX_CFG["crc_resid"]
    # and a single flipped bit anywhere in the sequence must not survive it
    for i in range(len(frame["logical"])):
        bad = list(frame["logical"])
        bad[i] ^= 1
        assert crc15(bad + [1]) != RX_CFG["crc_resid"], i
    dut._log.info("CRC-15/CAN: published check 0x%04X over b'123456789'; "
                  "frame (id=0x%03X dlc=%d) 0x%04X; long division agrees; "
                  "residue SOF..CRC 0x0000, +delimiter 0x%04X",
                  CRC15_CHECK, ID, DLC, frame["crc"], RX_CFG["crc_resid"])


@cocotb.test()
async def test_tx_frame_matches_the_independent_bfm(dut):
    """The transmitter's frame, decoded off the pad by the BFM above."""
    dut._log.info("CAN TX: frame, stuffing, CRC and bit period on the wire")
    # CAN_BP overrides the shipped bit period for a fast iteration only; the
    # shipped number is what CI runs and what the log quotes.
    bp = int(os.environ.get("CAN_BP") or BP)
    sim = await bring_up(dut)
    mask = 1 << (CAN_VP - 5)
    wire = Wire(sim, (CAN_VP,))
    frame = can_frame(ID, DLC, PAYLOAD)
    peer = AckPeer(bp, frame["ack_index"])
    # No PIN_CLASS write here: this case keeps the programs' own default pin
    # map (vpin 5), so the open-drain class must come from `.pin_class 0x0020`
    # in can_tx.cfg.json through the loader's read-modify-write, and it is
    # read back below. Deleting the directive assembles to pin_class: 0 and
    # fails that assertion, so the declaration is verified here and nowhere
    # else (every other case remaps the pins and supplies its own mask).
    await load_engine(sim, 0, "can_tx", bp=bp, ext_uio=mask)
    pc = await wire.host_xfer(GLOBAL_PIN_CLASS, read=True)
    assert pc == TX_CFG["pin_class"] == 1 << CAN_VP, (
        f"PIN_CLASS reads {pc:#08x} after loading can_tx, whose cfg.json says "
        f"pin_class {TX_CFG['pin_class']:#07x}: the loader must apply the "
        f"program's .pin_class to 0x0C, and vpin {CAN_VP} is the line")
    # the program stalls at its first POP_TX, so the frame starts when the
    # first header byte is shifted out; feed and watch in one timeline
    await feed(wire, header_bytes() + PAYLOAD, bp, tick=peer,
               start=lambda: wire.host_xfer(eng_base(0) + ENG_ENG_CTRL, 0x1,
                                            tick=peer))
    sof = await watch(wire, bp, frame, peer)

    # decode the engines' own line, with the bench's ACK drive factored out:
    # the bench quantizes its slot to the model's bit grid, and a run split
    # there is an artefact of the bench, not a property of the transmitter.
    bits, errs = decode_wire(wire.dlog, bp, sof, len(frame["wire"]))
    if os.environ.get("CAN_DEBUG"):
        for i, (lvl, t, n) in enumerate(runs_of(wire.dlog[sof:])):
            dut._log.info("run %3d lvl=%d start=%6d len=%5d (%.3f bits)",
                          i, lvl, t, n, n / bp)
        dut._log.info("decoded: %s", "".join(str(b) for b in bits))
    # (d) every wire bit is one BIT_PERIOD wide. The tolerance is an eighth of
    # a bit: the engine's dispatch costs ~3 cycles per instruction, so the
    # *absolute* grid slips a few dozen cycles over a 113-bit frame while each
    # run still rounds to a whole number of bit periods (and `used` below
    # pins the total bit count exactly, which is what a stretched bit breaks).
    for i, e in enumerate(errs[:-1]):
        assert abs(e) <= max(8, bp // 8), (
            f"wire run {i} is {e} cycles off a whole number of {bp}-cycle "
            f"bit periods: the frame is not one bit period per bit")
    # (b) the fields the host asked for, MSB first
    assert bits[0] == 0, "SOF must be dominant"
    wire_end = len(frame["wire"]) - 13                 # through the CRC field
    logical, used = unstuff(bits, len(frame["logical"]))
    assert used == wire_end, f"the CRC field ends at wire bit {used}, the " \
                            f"model says {wire_end}: stuffing differs"
    ident, rtr, ide, r0, dlc, data, crc = parse_frame(logical, DLC)
    assert (ident, rtr, ide, r0, dlc) == (ID, 0, 0, 0, DLC), \
        f"{ident:#05x} {rtr}{ide}{r0} dlc={dlc}"
    assert data == PAYLOAD, [hex(b) for b in data]
    assert crc == CRC_GOLDEN, hex(crc)
    # (c) the residual state of the polynomial over the trace
    assert crc15(logical) == 0
    assert crc15(logical + [1]) == RX_CFG["crc_resid"]
    assert poly_remainder(logical[:19 + 8 * DLC]) == crc
    # (d) the stuff bits sit after exactly five identical bits, and nowhere
    # else: no sixth identical bit anywhere in SOF..CRC
    assert worse_than_five(bits, wire_end) == []
    assert len(frame["stuff"]) == 2, frame["stuff"]
    for i in frame["stuff"]:
        assert len(set(bits[i - 5:i])) == 1, f"wire bit {i} is not after a run"
        assert bits[i] == 1 - bits[i - 5], f"wire bit {i} is not the complement"
    # the tail: delimiter and intermission recessive, EOF seven bits
    a = frame["ack_index"]
    assert bits[a - 1] == 1, "the CRC delimiter must be recessive"
    assert bits[a + 1:a + 12] == [1] * 11, "ACK delim + EOF + IFS must be rec"
    # (e) the bench acknowledged, so no IRQ
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert not (st & 1), "an acknowledged frame must not raise host_irq"
    assert (st >> 4) & 1, "the transmitter must still be running"
    dut._log.info("TX frame: id=0x%03X dlc=%d data=%s crc=0x%04X "
                  "logical=%d wire=%d stuff=%d bit_period=%d cycles "
                  "(%.1f kbit/s at 60 MHz, %.1f at 100 MHz bench clock)",
                  ident, dlc, "".join(f"{b:02X}" for b in data), crc,
                  len(logical), used, len(frame["stuff"]), bp,
                  60000 / bp, 100000 / bp)


@cocotb.test()
async def test_tx_nack_raises_irq(dut):
    """Nobody pulls the ACK slot down: the transmitter must notice.

    Same frame, same wire; one difference in the bench (no ACK) and one in the
    DUT (host_irq). A transmitter that ignored the slot would make this test
    indistinguishable from the acknowledged one."""
    dut._log.info("CAN TX: a recessive ACK slot is a NACK")
    sim = await bring_up(dut)
    mask = 1 << (CAN_VP - 5)
    wire = Wire(sim, (CAN_VP,))
    frame = can_frame(ID, DLC, PAYLOAD)
    peer = AckPeer(BP_FAST, frame["ack_index"], ack=False)
    await wire.host_xfer(GLOBAL_PIN_CLASS, PIN_CLASS)
    await load_engine(sim, 0, "can_tx", bp=BP_FAST, ext_uio=mask)
    await feed(wire, header_bytes() + PAYLOAD, BP_FAST, tick=peer,
               start=lambda: wire.host_xfer(eng_base(0) + ENG_ENG_CTRL, 0x1,
                                            tick=peer))
    sof = await watch(wire, BP_FAST, frame, peer)
    # Four more bit periods past the frame's tail, so anything the transmitter
    # might do *after* the NAK (restart the frame instead of abandoning it) is
    # in the trace before the assertions below read it.
    await wire.step(4 * BP_FAST, tick=peer)
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert st & 1, "a recessive ACK slot must raise host_irq"
    # The frame is ABANDONED, not retried: the transmitter is still running
    # (a halted engine would read 0 here) and the line never goes dominant
    # again — the ACK slot, ACK delimiter, EOF and IFS are all recessive, so a
    # retransmission (whose first act is a dominant SOF) would show up as a
    # zero in this window.
    assert (st >> 4) & 1, "the transmitter must keep running after a NACK"
    a = sof + frame["ack_index"] * BP_FAST
    assert all(lvl == 1 for lvl in wire.log[a:]), (
        f"the line went dominant again after the NACK (ACK slot at cycle "
        f"{a}): the frame was retried, not abandoned")
    # the frame still ended properly: the line is back to recessive
    assert all(lvl == 1 for lvl in wire.log[-4 * BP_FAST:]), \
        "the frame's tail must end recessive"
    await wire.host_xfer(GLOBAL_IRQ_CLEAR, 0x7)
    assert not (await wire.host_xfer(GLOBAL_STATUS, read=True)) & 1, \
        "IRQ_CLEAR must drop it"


@cocotb.test()
async def test_tx_drains_the_trailing_stuff_bit(dut):
    """A frame whose last wire bit before the CRC delimiter is a stuff bit.

    `can_tx.asm` ends the CRC shift with `CRC_OP ., 1`, and the engine drains
    an owed stuff bit *before* the shift completes (src/pe_engine.v:1308-
    1312), so a five-run ending on the CRC's last bit still gets its stuff
    bit. No other vector here ends a five-run on that bit (payload
    `DE AD BE EF 01 23 45 67` leaves the CRC's last bit unstuffed), so the
    drain is otherwise unexercised: drop it and the frame is one wire bit
    short with the CRC's last bit sitting where the stuff bit belongs.

    Payload `1C 00 00 00 00 00 00 00`: the framing is unchanged (DLC 8, the
    same three header bytes), only the CRC differs, and its last five bits
    are identical. The last stuffed bit is therefore the wire bit at
    `len(frame["wire"]) - 14`: the 13-bit tail starts with the CRC
    delimiter at -13, so -14 is the last bit of the stuffed CRC field."""
    dut._log.info("CAN TX: a five-run ending on the last CRC bit -> stuff bit")
    bp = BP_FAST
    sim = await bring_up(dut)
    mask = 1 << (CAN_VP - 5)
    wire = Wire(sim, (CAN_VP,))
    payload = [0x1C] + [0] * 7
    frame = can_frame(ID, DLC, payload)
    last = len(frame["wire"]) - 14               # tail: delim@-13, 12 more
    assert frame["stuff"][-1] == last, (frame["stuff"], last)
    assert frame["wire"][last] == 1 - frame["wire"][last - 1]
    assert len(set(frame["wire"][last - 5:last])) == 1, \
        "the last stuff bit must follow a run of five identical bits"
    peer = AckPeer(bp, frame["ack_index"])
    # This case keeps the programs' default pin map, so the class comes from
    # can_tx.cfg.json through the loader (verified in
    # test_tx_frame_matches_the_independent_bfm).
    await load_engine(sim, 0, "can_tx", bp=bp, ext_uio=mask)
    await feed(wire, header_bytes() + payload, bp, tick=peer,
               start=lambda: wire.host_xfer(eng_base(0) + ENG_ENG_CTRL, 0x1,
                                            tick=peer))
    sof = await watch(wire, bp, frame, peer)
    bits, errs = decode_wire(wire.dlog, bp, sof, len(frame["wire"]))
    for i, e in enumerate(errs[:-1]):
        assert abs(e) <= max(8, bp // 8), \
            f"wire run {i} is {e} cycles off a whole bit period"
    wire_end = len(frame["wire"]) - 13         # the CRC delimiter's own bit
    logical, used = unstuff(bits, len(frame["logical"]), strict=False)
    # `used` stops at 110 = wire_end - 1, and that is the point: an unstuff
    # looking for 98 logical bits stops as soon as it has them and never
    # consumes the trailing stuff bit. So the drain is asserted on the wire
    # bits themselves, right below, rather than through `used`.
    assert logical == frame["logical"], (
        "the destuffed field differs from the model: identifier, DLC, "
        "payload or CRC is not what this bench assembled")
    assert bits[last] == 1 - bits[last - 1], (
        f"wire bit {last} is {bits[last]}, not the complement of the five "
        f"identical bits before it: that is the owed trailing stuff bit. "
        f"Drop the drain and bits {last - 5}..{last} are six identical 1s "
        f"with the CRC delimiter one wire bit early")
    assert len(set(bits[last - 5:last])) == 1, \
        f"bits {last - 5}..{last - 1} are not the five-run the stuff bit " \
        f"terminates"
    assert worse_than_five(bits, last + 2) == [], (
        "a sixth identical bit, or a stuff bit that is not the complement, "
        "anywhere in SOF..CRC-delimiter")
    assert bits[wire_end] == 1, "the CRC delimiter must be recessive"
    ident, _rtr, _ide, _r0, dlc, data, crc = parse_frame(logical, DLC)
    assert (ident, dlc, data) == (ID, DLC, payload)
    assert crc == frame["crc"] == 0x7B5F, hex(crc)
    assert worse_than_five(bits, wire_end) == []
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert not (st & 1), "the bench acknowledged this frame, so no host_irq"
    dut._log.info("trailing stuff bit at wire bit %d of %d (crc=0x%04X, "
                  "%d stuff bits)", last, len(frame["wire"]), crc,
                  len(frame["stuff"]))


@cocotb.test()
async def test_rx_accepts_and_acks(dut):
    """A well-formed frame: ACK driven, eight bytes delivered, no IRQ."""
    dut._log.info("CAN RX: accept a BFM frame, drive the ACK slot")
    sim, wire, mask = await rx_start(dut, BP_FAST)
    frame = can_frame(ID, DLC, PAYLOAD)
    assert all(lvl == 1 for lvl in wire.log)          # idle before the frame
    t0 = await transmit(wire, frame, BP_FAST)
    e = engine_handle(dut, 0) if os.environ.get("CAN_DEBUG") else None
    if e is not None:
        lows = [i for i, v in enumerate(wire.low[CAN_VP]) if v]
        seg = []
        for i in lows:
            if seg and seg[-1][1] == i - 1:
                seg[-1][1] = i
            else:
                seg.append([i, i])
        dut._log.info("t0=%d ack window=[%d,%d) DUT-low segments: %s",
                      t0, t0 + frame["ack_index"] * BP_FAST + BP_FAST // 4,
                      t0 + frame["ack_index"] * BP_FAST + 3 * BP_FAST // 4,
                      seg[-6:])
        dut._log.info("RX state: pc=%d st=%d isr=%08X crc=%04X rle=%d prev=%d "
                      "stuff=%d crcerr=%d ok_q=%d rx_cnt=%d",
                      int(e.pc.value), int(e.state.value), int(e.isr.value),
                      int(e.crc.value), int(e.rx_rle.value),
                      int(e.rx_prev_dec.value), int(e.sticky_stuff.value),
                      int(e.sticky_crcerr.value), int(e.crc_ok_q.value),
                      int(e.rx_count_q.value))
    # (f) the ACK slot: this node pulled it dominant, in the right bit
    a = t0 + frame["ack_index"] * BP_FAST
    lo, hi = a + BP_FAST // 4, a + 3 * BP_FAST // 4
    assert any(wire.low[CAN_VP][c] for c in range(lo, hi)), (
        f"the receiver did not pull the ACK slot dominant between cycles "
        f"{lo} and {hi}")
    # ... and nowhere after the ACK delimiter's *middle*. That window is what
    # this test can police, and it is what the waveform supports: `can_rx`
    # drives half a bit from the slot's centre, so docs/CAN.md records the
    # drive ending ~111 cycles *inside* the ACK delimiter at BP=480
    # (`[a+348, a+591]` against `[a, a+480)`), not before the slot's end (the
    # bench-BFM case here measures `[a+257, a+500]`, 20 cycles into the
    # delimiter). `hi <= a + BP_FAST` would therefore be false of the measured
    # design; the property that bites is that the drive is over by the
    # delimiter's middle — a receiver that held the slot for a whole bit
    # period, or one that spilled into EOF, is still pulling there and fails.
    mid = a + BP_FAST + BP_FAST // 2
    assert not any(wire.low[CAN_VP][c] for c in range(mid, a + 11 * BP_FAST)), (
        f"the ACK drive is still low at cycle {mid}, the middle of the ACK "
        f"delimiter (slot [{a}, {a + BP_FAST})): the documented drive is half "
        f"a bit from the slot's centre, and a whole-bit drive or a spill into "
        f"EOF is what would still be pulling here")
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert not (st & 1), "an accepted frame must not raise host_irq"
    assert await rx_count(wire, 0) == DLC
    got = [await wire.host_xfer(eng_base(0) + ENG_RX, read=True) & 0xFF
           for _ in range(DLC)]
    assert got == PAYLOAD, [hex(b) for b in got]
    dut._log.info("RX delivered %s", "".join(f"{b:02X}" for b in got))


@cocotb.test()
async def test_rx_rejects_a_corrupted_crc(dut):
    """One flipped CRC bit, stuffed normally: a legal frame with a bad CRC.

    Rejected — no ACK, host IRQ, and the eight bytes the deliver-then-judge
    order had already pushed are the *decoded payload*, not a frame the host
    could use — and the receiver resynchronises, so the next good frame is
    accepted and delivered. That rules out both "accepts anything" and
    "wedges after one bad frame".

    The recovery frame carries a *different* payload on purpose. With the
    same eight bytes as the refused frame, an undrained FIFO (8 stale bytes,
    the next frame's eight pushes dropped silently by the 8-deep top,
    src/pe_top.v:62) would read back as the recovered frame's payload and the
    assertion below could not tell "the good frame was delivered" from "the
    bad frame was never drained". Different bytes make a residue visible, so
    this case pins the whole contract of a post-payload refusal at once: 8
    bytes pushed, and they are the *refused* frame's own payload, the IRQ
    raised, and nothing left behind for the next frame."""
    dut._log.info("CAN RX: a corrupted CRC is rejected, not accepted")
    good_payload = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88]
    assert good_payload != PAYLOAD
    bad = can_frame(ID, DLC, PAYLOAD, bad_crc_bit=4)
    good = can_frame(ID, DLC, good_payload)
    sim, wire = await refuse(dut, bad, "a frame with a bad CRC",
                             delivered=DLC, expect=PAYLOAD)
    await wire.host_xfer(GLOBAL_IRQ_CLEAR, 0x7)
    t0 = await transmit(wire, good, BP_FAST, lead=12)
    a = t0 + good["ack_index"] * BP_FAST
    assert any(wire.low[CAN_VP][c] for c in
               range(a + BP_FAST // 4, a + 3 * BP_FAST // 4)), \
        "the receiver did not recover after a rejected frame"
    assert not (await wire.host_xfer(GLOBAL_STATUS, read=True)) & 1, \
        "the recovered frame was refused: host_irq is still up"
    assert await rx_count(wire, 0) == DLC, (
        "the recovered frame was acknowledged but not delivered: the RX "
        "FIFO does not hold its eight bytes")
    got = [await wire.host_xfer(eng_base(0) + ENG_RX, read=True) & 0xFF
           for _ in range(DLC)]
    assert got == good_payload, (
        f"the frame after a rejection delivered {[hex(b) for b in got]}, not "
        f"{[hex(b) for b in good_payload]}: a refused frame's pushed bytes "
        f"were left behind to prefix it, so what the host read is the "
        f"*refused* frame's payload and the recovered frame was dropped by "
        f"a full FIFO")


@cocotb.test()
async def test_rx_rejects_a_corrupted_stuff_bit(dut):
    """A corrupted *stuff* bit: the destuffed stream is unchanged.

    The CRC cannot see this — the frame decodes to the same identifier, DLC,
    payload and CRC as the good one. Only the destuffer can, and the program
    acts on the hardware's STUFF_ERR flag; an implementation that checked the
    CRC alone would ACK this frame.

    The corruption is the *first* stuff bit, wire bit 42, i.e. inside the
    data field (`stuff()` places it at 42 and 57 of SOF..CRC), so the flag is
    only acted on at `OKP` — after the 16-bit CRC/delimiter shift — by which
    point all eight payload bytes have been pushed (deliver-then-judge): the
    refusal delivers `PAYLOAD` and `refuse` asserts exactly that."""
    dut._log.info("CAN RX: a corrupted stuff bit is rejected")
    bad = can_frame(ID, DLC, PAYLOAD, bad_stuff=0)
    good = can_frame(ID, DLC, PAYLOAD)
    assert bad["wire"][:len(good["wire"])] != good["wire"]
    # the model still decodes the same frame out of the corrupted wire
    logical, used = unstuff(bad["wire"], len(good["logical"]), strict=False)
    assert (logical, used) == (good["logical"], good["ack_index"] - 1), \
        "the corrupted stuff bit must not change the destuffed stream"
    assert crc15(logical) == 0 and crc15(logical + [1]) == \
        RX_CFG["crc_resid"], "the CRC must be unable to see the corruption"
    # ... and the stuff bit it corrupts is a data one, so the refusal cannot
    # be acted on before the payload has been pushed: 8 delivered bytes, and
    # they are the payload. The genuine frame's two stuff bits are at wire
    # 42 and 57; both follow *data* bits (the data field is wire/logical 19
    # to 82, no bit is inserted before 42, so the indices coincide), so the
    # flag is set mid-data and only acted on at OKP — after the last PUSH_RX.
    # A test whose vector corrupted a *header* stuff bit would be asserting
    # 0 delivered bytes and would not be this contract.
    data_lo, data_hi = 19, 19 + 8 * DLC
    assert data_lo <= bad["stuff"][0] < data_hi, (
        f"the corrupted stuff bit is at wire {bad['stuff'][0]}, not inside "
        f"the data field [{data_lo}, {data_hi}): this vector would not prove "
        f"that a post-payload refusal delivers the payload")
    await refuse(dut, bad, "a frame with a corrupted stuff bit",
                 delivered=DLC, expect=PAYLOAD)


@cocotb.test()
async def test_rx_rejects_a_remote_frame(dut):
    """RTR recessive = a remote frame; this program takes data frames only.

    Everything else about the frame is legal and DLC is 8, so the *only* check
    that can refuse it is the RTR `BR_BIT` (`BR_BIT BAD, 0x66`): mute that
    instruction and this vector is ACKed, delivered and IRQ-free."""
    await refuse(dut, can_frame(ID, DLC, PAYLOAD, RTR=1),
                 "a remote frame (RTR recessive)")


@cocotb.test()
async def test_rx_rejects_an_extended_identifier(dut):
    """IDE recessive = a 29-bit identifier follows; this program reads 11.

    DLC is 8 and the payload is the usual one, so only the IDE `BR_BIT`
    (`BR_BIT BAD, 0x65`) can refuse this vector."""
    await refuse(dut, can_frame(ID, DLC, PAYLOAD, IDE=1),
                 "an extended-identifier frame (IDE recessive)")


@cocotb.test()
async def test_rx_rejects_a_recessive_r0(dut):
    """r0 is a reserved bit CAN 2.0 requires to be dominant; recessive is
    illegal, and the program refuses it (`BR_BIT BAD, 0x64`).

    DLC 8, RTR dominant, IDE dominant: nothing but the r0 check can refuse
    this frame."""
    await refuse(dut, can_frame(ID, DLC, PAYLOAD, R0=1),
                 "a recessive reserved bit (r0)")


@cocotb.test()
async def test_rx_rejects_dlc_below_eight(dut):
    """DLC 4: a legal CAN frame, and illegal *here*.

    The program bakes DLC 8 in (`LOAD_CNT 8` takes an immediate, docs/ISA.md),
    so a shorter frame would leave the data shift waiting for bits that are
    not data. DLC 4 has DLC[3]=0, so `BR_BIT BAD, 0x23` (the "at least
    eight" half of the length test) is the one that fires; DLC 9..15 are the
    other half, in `test_rx_rejects_dlc_above_eight`."""
    await refuse(dut, can_frame(ID, 4, PAYLOAD[:4]), "DLC=4")


@cocotb.test()
async def test_rx_rejects_dlc_above_eight(dut):
    """DLC 9, 10 and 12: DLC[3] is 1, so the "at least eight" check passes
    and one of DLC[2:0] has to catch it (`BR_BIT BAD, 0x62/0x61/0x60`).

    Three vectors against one receiver, each after a bounded idle gap (the
    programme's own 9-bit-period resync): an illegal length must be refused
    rather than shifted as a payload whose length the program cannot know,
    and one refusal must leave the receiver able to refuse the next."""
    sim, wire, mask = await rx_start(dut, BP_FAST)
    for dlc in (9, 10, 12):
        frame = can_frame(ID, dlc, [0xA5] * dlc)
        assert bits_of(dlc, 4)[0] == 1, dlc      # DLC[3] set: the half above
        t0 = await transmit(wire, frame, BP_FAST, lead=24)
        a = t0 + frame["ack_index"] * BP_FAST
        assert not any(wire.low[CAN_VP][c] for c in
                       range(a + BP_FAST // 4, a + 3 * BP_FAST // 4)), \
            f"DLC={dlc}: the receiver acknowledged an illegal length"
        assert (await wire.host_xfer(GLOBAL_STATUS, read=True)) & 1, \
            f"DLC={dlc}: a refused frame must raise host_irq"
        assert await rx_count(wire, 0) == 0, \
            f"DLC={dlc}: the receiver took data from a frame it refused"
        dut._log.info("DLC=%d: refused (no ACK, host IRQ, 0 bytes)", dlc)
        await wire.host_xfer(GLOBAL_IRQ_CLEAR, 0x7)


@cocotb.test()
async def test_rx_rejects_a_dominant_crc_delimiter(dut):
    """The CRC delimiter is recessive in every legal frame.

    By then the eight data bytes have already been pushed (deliver-then-judge,
    docs/CAN.md), so 8 delivered bytes are this refusal's honest expectation,
    not a licence; what must not happen is an ACK or a silent refusal.

    Note that a dominant delimiter cannot reach the expected residue either —
    the delimiter is the CRC shift's 16th bit and the residue is `0x4599`
    only for a recessive one — so the program has two independent reasons to
    refuse and `BR_BIT BAD, 0x20` is the one that fires first."""
    await refuse(dut, can_frame(ID, DLC, PAYLOAD, bad_delim=True),
                 "a dominant CRC delimiter", delivered=DLC, expect=PAYLOAD)


@cocotb.test()
async def test_rx_rejects_a_recessive_sof(dut):
    """A frame whose SOF is recessive: illegal CAN 2.0, and reachable here.

    No CAN receiver ever sees this on a bus — SOF is dominant by definition —
    but `WAIT_COND` wakes on the *falling edge* only, so a dominant spike
    that is gone by the time `SHIFT_IN` takes its first sample produces
    exactly this: `isr[18]` is recessive and the rest of the header is what
    the bench drives. Everything else about the frame is legal (identifier,
    RTR, IDE, r0, DLC 8, payload, and a CRC computed over the frame's own
    bits and stuffed the way CAN stuffs), so the SOF check
    (`BR_BIT BAD, 0x72`) is the only one that can refuse it: a program
    without it accepts, ACKs and delivers eight bytes.

    The stimulus is aligned to the receiver's *sample grid*, not to a frame:
    the spike's falling edge is the wake, `SHIFT_IN` takes its first sample
    9 cycles later (measured: `test_two_nodes...` prints `sof` and sample 0's
    cycle) and every later sample one `BIT_PERIOD` after it, with the DPLL
    re-anchoring on each observed edge. Driving each wire bit over
    `[sample_k - BP/2, sample_k + BP/2)` puts every sample in the middle of
    its bit, and after the first edge the grid follows the bench's own
    boundaries rather than the assumption above, so the alignment cannot
    drift. The spike is 6 cycles: long enough for the sync chain to strobe a
    falling edge, short enough that the first sample is already recessive."""
    sim, wire, mask = await rx_start(dut, BP_FAST)
    frame = can_frame(ID, DLC, PAYLOAD, SOF=1)
    assert frame["wire"][0] == 1 and frame["wire"][1] == 0
    await wire.step(60)                  # let the program reach WAIT_COND
    wire.level = 0
    await wire.step(6)                   # the spike: the waking edge
    t_fall = len(wire.log) - 6           # first cycle of the spike
    s0 = t_fall + 9                      # the first sample, measured
    wire.level = 1                       # release: wire bit 0 is the SOF = 1
    await wire.step(s0 + BP_FAST // 2 - len(wire.log))
    for b in frame["wire"][1:]:          # then one BIT_PERIOD per wire bit
        wire.level = b
        await wire.step(BP_FAST)
    wire.level = 1
    await wire.step(len(frame["wire"]) * BP_FAST)      # bounded settle
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert st & 1, "a recessive SOF must raise host_irq"
    assert not any(wire.low[CAN_VP]), (
        "the receiver drove the line for a frame whose SOF is recessive: it "
        "accepted the frame the SOF check exists to refuse")
    assert await rx_count(wire, 0) == 0, (
        "the receiver took payload bytes from a frame whose SOF is recessive")
    assert (st >> 4) & 1, (
        "a refusal is not a halt: the receiver (engine 0) keeps running")
    dut._log.info("recessive SOF: refused after the %d-bit header shift",
                  len(frame["logical"][:19]))


@cocotb.test()
async def test_two_nodes_exchange_a_frame(dut):
    """Transmitter and receiver on two pads, wired together by the bench.

    This is the single-wire claim stated end to end: no transceiver, one line,
    dominant wins. The ACK the transmitter reads is the receiver program's own
    drive, so both programs are exercised against each other rather than
    against the bench, and the payload the host gets back must be the one it
    queued."""
    dut._log.info("CAN: two nodes on one wire")
    # CAN_BP runs the pair at the shipped BIT_PERIOD instead of the fast one.
    # The default is the fast period because two engines at 480 cycles/bit is
    # already a million simulation cycles; both are exercised on demand.
    bp = int(os.environ.get("CAN_BP") or BP_FAST)
    sim = await bring_up(dut)
    tx_vp, rx_vp = 7, 8                                # uio[2], uio[3]
    mask = (1 << (tx_vp - 5)) | (1 << (rx_vp - 5))
    wire = Wire(sim, (tx_vp, rx_vp), level=1)          # the bench drives 0
    frame = can_frame(ID, DLC, PAYLOAD)
    await wire.host_xfer(GLOBAL_PIN_CLASS, (1 << tx_vp) | (1 << rx_vp))
    # `apply_pin_class=False`: this case remaps BOTH programs to vpins 7/8, so
    # the programs' own `.pin_class 0x0020` (vpin 5) names the wrong pin and
    # must not be OR-ed in. The class is the bench's here, and it is read back
    # below — a mask that is written and never read proves nothing.
    await load_engine(sim, 0, "can_tx", bp=bp, apply_pin_class=False,
                      maps={"DATA": tx_vp, "DIN": tx_vp}, ext_uio=mask)
    await load_engine(sim, 1, "can_rx", bp=bp, apply_pin_class=False,
                      maps={"DATA": rx_vp, "DIN": rx_vp}, ext_uio=mask)
    # Exactly the two remapped vpins, nothing else: the loader must not have
    # written 0x0C behind the bench's back, and the bench's own write must
    # have landed. (Vpin 5 would be wrong here — no engine drives it.)
    pc = await wire.host_xfer(GLOBAL_PIN_CLASS, read=True)
    assert pc == (1 << tx_vp) | (1 << rx_vp), (
        f"PIN_CLASS reads {pc:#09x}, not the bench's "
        f"{(1 << tx_vp) | (1 << rx_vp):#09x}: the open-drain class for vpins "
        f"{tx_vp}/{rx_vp} is not what this wire needs")
    peer = AckPeer(bp, frame["ack_index"], ack=False)
    # The tracer rides the same tick as the peer, so the receiver's own
    # `bit_dly` is recorded per cycle without perturbing the timeline. It is
    # built ONLY when CAN_DEBUG is set (it needs the hierarchical name), and
    # it is the *cross-check* for the grid assertion: that one is made from the
    # pad trace (rx_grid_from_wire) and needs neither the variable nor the
    # name, so the grid is asserted whether or not this exists.
    e1 = engine_handle(dut, 1) if os.environ.get("CAN_DEBUG") else None
    trace = RXTracer(e1, wire) if e1 is not None else None

    def tick(w):
        peer(w)
        if trace is not None:
            trace(w)

    await wire.host_xfer(eng_base(1) + ENG_ENG_CTRL, 0x1)   # receiver first
    await wire.step(8, tick=tick)
    # then the transmitter: its frame starts as soon as the first byte is
    # shifted out, which is inside feed()
    await feed(wire, header_bytes() + PAYLOAD, bp, tick=tick,
               start=lambda: wire.host_xfer(eng_base(0) + ENG_ENG_CTRL, 0x1,
                                            tick=tick))
    # the frame's wire time, plus a margin for the ACK slot and the tail
    n = len(frame["wire"]) + 6
    for _ in range(n * bp):
        await wire.step(1, tick=tick)
    assert peer.sof is not None, "the transmitter never started the frame"

    # (i) the receiver's sample grid, asserted from the PAD TRACE alone.
    #
    # docs/CAN.md states "0 of 101 samples read a bit other than the one the
    # transmitter was on" and calls it asserted. It was not, and not only
    # because of the hierarchy: `RXTracer` — and the `report` assertion that
    # carries that count — is built only when CAN_DEBUG is set, and nothing
    # in CI sets it, so neither simulator asserted the grid. (The
    # `dut.u_top.u_e1` access itself does survive this Verilator build, so the
    # missing variable, not the flattening, is what left it unpinned.) The
    # DPLL is the only reason these two programs work together, and it was
    # unpinned in CI.
    #
    # The law that produces the sample instants is entirely visible on the
    # wire, though: `pe_sync` moves every edge by the same two cycles and the
    # DPLL re-anchors to half a bit after the last one, so the instants follow
    # from the trace's transitions (rx_grid_from_wire). This asserts, on both
    # simulators, the grid property in observable form:
    #
    #     every one of the 101 samples lands inside its own wire bit's
    #     slot [slot_i, slot_i + BIT_PERIOD) of the frame's true slot times,
    #     and reads the level of the bit the transmitter was driving then.
    #
    # A sample that drifted into the neighbouring bit fails the level check
    # first; the slot check is what refuses a grid that merely walks towards
    # the boundary (the transmitter's dispatch gap accumulates ~0.2 bit over
    # this 113-bit frame), and with the DPLL off the receiver rejects the
    # frame outright, which the ACK and payload assertions below catch. The
    # first sample is at the shift's *issue*, not at a centre, so its offset is
    # a few cycles and not half a bit; every later one is centre + the
    # transmitter's accumulated gap.
    grid = rx_grid_from_wire(wire.log, peer.sof, bp, frame["ack_index"])
    bad = []
    for i, t in enumerate(grid):
        slot = peer.sof + i * bp
        off = t - slot
        want = frame["wire"][i]
        # pe_sync: a sample in cycle t reads the level the wire held at t-2.
        # A trace that ends before the sample is itself a sample outside its
        # own bit (None compares unequal to 0/1).
        lvl = wire.log[t - 2] if 1 <= t - 2 < len(wire.log) else None
        if not 0 <= off < bp or lvl != want:
            bad.append((i, off, lvl, want))
    offs = [t - (peer.sof + i * bp) for i, t in enumerate(grid)]
    assert not bad, (
        f"{len(bad)} of {len(grid)} receiver samples are outside their own "
        f"wire bit's slot or read a level other than it: {bad[:6]} "
        f"(sample, cycles into the slot, level read, level the transmitter "
        f"was driving). The grid recovered from the trace is offsets "
        f"{min(offs)}..{max(offs)} cycles against a {bp}-cycle bit: a sample "
        f"in the neighbouring bit means the receiver read a bit it was not "
        f"sent - the grid walked out of the bit")
    dut._log.info("rx sample grid from the pad trace: %d of %d samples inside "
                  "their own wire bit and reading it (offsets %d..%d cycles "
                  "into the slot, tightest margin %d cycles, bp=%d)",
                  len(grid) - len(bad), len(grid), min(offs), max(offs),
                  min(bp - o for o in offs), bp)
    if trace is not None:
        st = await wire.host_xfer(GLOBAL_STATUS, read=True, tick=tick)
        dut._log.info("sof=%d status=%08X pin_conflict=%d", peer.sof, st,
                      (await wire.host_xfer(0x0D, read=True, tick=tick)) & 1)
        for eng, name in ((0, "tx"), (1, "rx")):
            e = engine_handle(dut, eng)
            if e is None:
                dut._log.info("%s: engine internals not visible", name)
                continue
            dut._log.info("%s: pc=%d st=%d isr=%08X crc=%04X rle=%d prev=%d "
                          "stuff=%d crcerr=%d ok_q=%d rx_cnt=%d bitcnt=%d",
                          name, int(e.pc.value), int(e.state.value),
                          int(e.isr.value), int(e.crc.value),
                          int(e.rx_rle.value), int(e.rx_prev_dec.value),
                          int(e.sticky_stuff.value), int(e.sticky_crcerr.value),
                          int(e.crc_ok_q.value), int(e.rx_count_q.value),
                          int(e.bit_cnt.value))
        a = peer.sof + frame["ack_index"] * bp
        dut._log.info("ack slot [%d,%d); rx drive %s; tx read window "
                      "[%d,%d) (WAIT_COND, 1 half-bit watchdog)",
                      a, a + bp, low_segments(wire.low[rx_vp]),
                      a + bp // 2, a + bp)
        tb, _errs = decode_wire(wire.dlog, bp, peer.sof,
                                len(frame["wire"]))
        dut._log.info("tx wire bits: %s", "".join(str(b) for b in tb))
        dut._log.info("model   bits: %s", "".join(str(b) for b in
                      frame["wire"]))
        trace.report(dut, peer.sof, frame["wire"], bp)
        # Cross-check: the wire-derived grid above must be the grid the engine
        # actually used. `RXTracer.samples()` reports the cycle in which the
        # `bit_dly` reload first shows (one cycle after the sample), hence the
        # `+ 1`. What cannot match to the cycle is a new shift's first samples:
        # `SHIFT_IN` samples at the *issue*, which is a dispatch time after the
        # previous shift completed, and no wire trace can show that. Measured
        # worst case is 30 cycles (0.06 bit at BP=480), which resettles at the
        # next edge, so the bound below is a sanity bound on the derivation
        # (an off-by-a-bit law would be ~480) rather than the assertion itself.
        act = [row[0] for row in trace.samples()]
        dev = max((abs(g + 1 - h) for g, h in zip(grid, act)), default=0)
        deltas = [(i, g + 1 - h) for i, (g, h) in enumerate(zip(grid, act))
                  if g + 1 != h]
        dut._log.info("grid cross-check: %d wire-derived vs %d hardware "
                      "samples, %d disagree, worst %d cycles",
                      len(grid), len(act), len(deltas), dev)
        dut._log.info("grid cross-check deltas (sample, cycles): %s%s",
                      deltas[:8], "..." if len(deltas) > 8 else "")
        assert len(act) == len(grid), (len(act), len(grid))
        assert dev <= bp // 8, (
            f"the sample grid derived from the pad trace is {dev} cycles off "
            f"the engine's own bit_dly ticks, more than {bp // 8}: the "
            f"derivation is wrong")
    # (i) the ACK the transmitter read is can_rx's own drive, in the right
    # bit. One dominant window on the line, ever: the receiver drives the ACK
    # slot and nothing else, so it cannot be the transmitter's own output.
    a = peer.sof + frame["ack_index"] * bp          # ACK slot start
    seg = low_segments(wire.low[rx_vp])
    assert len(seg) == 1, (
        f"the receiver drove the line in {len(seg)} windows {seg}: the ACK "
        f"slot is its only active moment")
    lo, hi = seg[0]
    assert lo >= a, (
        f"the receiver drove at cycle {lo}, before the ACK slot starts at "
        f"{a}: the CRC delimiter must stay recessive")
    assert lo < a + bp, f"the ACK drive at {lo} is outside the slot"
    assert hi < a + bp + bp // 2, (
        f"the ACK drive ends at {hi}, past the middle of the ACK delimiter "
        f"({a + bp + bp // 2}, one bit period wide): the documented drive is "
        f"half a bit from the slot's centre and ends inside the delimiter's "
        f"first half, so a full-bit drive or a spill into EOF is what this "
        f"window refuses")
    # The measured drive, printed on every run (not only under CAN_DEBUG), so
    # the numbers docs/CAN.md's ACK table quotes are visible in both CI logs.
    dut._log.info("ack drive [%d,%d] = %d cycles (%.2f bit): starts %d cycles "
                  "(%.2f bits) into the slot, ends %d cycles (%.2f bits) into "
                  "the ACK delimiter [%d,%d)",
                  lo, hi, hi - lo + 1, (hi - lo + 1) / bp,
                  lo - a, (lo - a) / bp, hi - (a + bp), (hi - a - bp) / bp,
                  a + bp, a + 2 * bp)
    # ... and it overlaps the window can_tx reads (the slot's second half),
    # which is what makes this pair of programs, not just this pair of
    # submissions, agree about the ACK.
    assert max(lo, a + bp // 2) <= min(hi, a + bp), (
        f"the receiver's ACK window [{lo},{hi}] does not overlap the "
        f"transmitter's read window [{a + bp // 2},{a + bp}]: "
        f"one of the two programs has the slot in the wrong place")
    assert await rx_count(wire, 1) == DLC, "the receiver lost the frame"
    got = [await wire.host_xfer(eng_base(1) + ENG_RX, read=True) & 0xFF
           for _ in range(DLC)]
    assert got == PAYLOAD, [hex(b) for b in got]
    st = await wire.host_xfer(GLOBAL_STATUS, read=True)
    assert not (st & 1), "no node may report an error: the ACK was ours"
    assert (st >> 5) & 1, "the receiver must keep running"
    assert (st >> 4) & 1, "the transmitter must keep running"
    dut._log.info("two nodes exchanged %s",
                  "".join(f"{b:02X}" for b in got))
