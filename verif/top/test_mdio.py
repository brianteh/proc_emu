# SPDX-License-Identifier: Apache-2.0
"""
test_mdio.py — an independent IEEE 802.3 clause 22 PHY BFM against
programs/mdio_master.asm.

The program is never consulted for the frame it is supposed to emit: this
file builds the frame itself (2 start bits, 2-bit opcode, 5-bit PHY address,
5-bit register address, 2-bit turnaround, 16 data bits, MSB first) and hands
the program only the two FIFO bytes that carry that header. The header is
judged on the wire; the read half is judged at the host.

Wire model (`MdioPhy`). MDC is push-pull and master-only: its level is read
out of `uio_out` when the chip top drives it (`uio_oe`), and the project's
released-high convention is used when it does not. MDIO is open-drain, i.e. a
wired-AND: the bus is high unless the master pulls it down (`uio_oe`, which
pe_top asserts only when an open-drain pin is actually pulled low) or the PHY
pulls it down. `uio_in` is what the chip sees when it releases MDIO, so the
BFM feeds the pull-up / its own pull-down there and the chip's own pull-down
is folded in by pe_top (raw = 0 for a pin it drives low). The class bit is
what makes that release real: PIN_CLASS is host configuration -- the program
can only declare it (`.pin_class 0x40`, which lands in cfg.json) and
`harness_top.load_engine` now applies it as a read-modify-write -- so this test
still writes it explicitly, the way a host must, and checks both the readback
and the declaration.

PHY timing. The PHY samples MDIO on the MDC rising edge and changes its own
output one clock after an MDC rising edge (t_dv), so the value it presents at
rising edge r was launched one cycle after rising edge r-1. That is the
tighter of the two directions of the clause 22 data rule and it leaves the
master a full bit period minus one cycle to sample.

What is asserted:

  (a) the header, bit by bit on the wire: the 32 preamble cycles, the two
      start bits, the opcode, the 5-bit PHY address, the 5-bit register
      address and TA0 (edges 0..46 of a frame) are compared with
      `frame_header()`/`full_frame()` at every MDC rising edge. The header is
      swept over PHY and register addresses whose bit patterns are not
      palindromes, so a swapped or dropped address bit cannot pass. The read
      half -- TA1 and the 16 data bits -- is the PHY BFM's own output, so the
      wire there is `phy` by construction and says nothing about the DUT;
      that half is judged at the host instead, by (c).
  (b) the master's pull-down is off for every cycle of the turnaround and the
      16 data bits (`uio_oe` bit for MDIO), i.e. only the PHY drives there:
      a master still driving its last header bit is caught even when the wire
      level happens to look right (data 0x0000).
  (c) the 16 data bits land at the host: the RX FIFO holds exactly the two
      bytes of the value, big-endian, and nothing else.
  (d) MSB-first order, proven with values whose bit order is not the same
      read either way (0x1234, 0xA55A, 0xC3A5, 0x0000, 0xFFFF). 0x8001 is
      included but is bit-order palindromic (1 followed by 14 zeros and a 1
      reads the same LSB-first), so it is an endpoint check, not the ordering
      proof.
  (e) negative: a PHY that never drives the bus. TA1 then floats high, the
      master must not report data -- it pushes nothing, raises the host IRQ
      and halts -- while the frame it drove is still correct. "Halted" is
      read out of STATUS[4] (`run0`), not inferred from the absence of MDC
      edges: a program parked on an empty FIFO is silent too.
  (g) the PIN_CLASS requirement, measured from the failing side: with vpin 6
      left push-pull the master's "release" is a real high drive, it stays
      asserted through the turnaround, and the read data is lost.
  (f) MDC timing measured on the wire in bench clock cycles: bit period,
      high/low phases, and the hand-over periods. The MHz / ns / µs figures
      for the 60 MHz chip clock are *computed* from those cycle counts, not
      measured -- the arithmetic assertion below exists to keep the zero
      margin visible, not to observe silicon.
"""

import cocotb

from harness_top import (bring_up, eng_base, load_engine, load_program,
                         rx_count_from, spi_xfer, start_engine)

# The program is the source of truth for its own clock, pins and class.
WORDS, CFG = load_program("mdio_master")
BP = CFG["bit_period"]          # 24 cycles: 2.5 MHz MDC at the 60 MHz clock
HALF = BP // 2                  # 12 cycles: 200 ns high and low at 60 MHz
MDIO_VP = CFG["map"]["DATA"]    # 6 = uio[1]: MDIO (DATA out, DIN in)
MDC_VP = CFG["map"]["CLK"]      # 5 = uio[0]: MDC (CLK out)
PREAMBLE = 32                   # clause 22 preamble: 32 MDC cycles, MDIO high
HEADER = 14                     # start(2) + opcode(2) + phy(5) + reg(5)
TAIL = 18                       # turnaround(2) + 16 data bits
FRAME_EDGES = PREAMBLE + HEADER + TAIL      # 64 MDC rising edges per frame
ENG_CLK_HZ = 60e6               # the chip's target clock (AGENTS.md §3.5)

OD_MASK = 1 << MDIO_VP          # PIN_CLASS: vpin 6 open-drain
MDIO_BIT = 1 << (MDIO_VP - 5)   # uio_oe / uio_out bit for the MDIO vpin
MDC_BIT = 1 << (MDC_VP - 5)     # uio_oe / uio_out bit for the MDC vpin
RX_STATUS = eng_base(0) + 0xC    # engine 0 RX FIFO status
RX_DATA = 0x1A                  # engine 0 RX FIFO data
HOST_STATUS = 0x01              # global STATUS: [0] irq
# The auto-clock runs one shift per instruction and the low phase of the MDC
# bit cell absorbs the dispatch gap at every hand-over, so the frame's period
# list has exactly one stretched entry per adjacent pair of shifts. Counting
# them out of the assembled image keeps the expected number honest.
N_SHIFTS = sum(1 for w in WORDS if (w >> 28) in (0x3, 0x4, 0x5, 0x6))


# ------------------------------------------------------- the frame, by hand
def frame_header(phy, reg, op=0b01):
    """Clause 22 header bits, MSB first: {1,1}, opcode, PHY, register.

    Nothing here is read from the assembled program: a bit-order or
    bit-position bug in the program has to show up as a wire mismatch.
    """
    assert 0 <= phy < 32 and 0 <= reg < 32 and 0 <= op < 4
    bits = [1, 1]
    bits += [(op >> 1) & 1, op & 1]
    bits += [(phy >> k) & 1 for k in range(4, -1, -1)]
    bits += [(reg >> k) & 1 for k in range(4, -1, -1)]
    assert len(bits) == HEADER
    return bits


def full_frame(phy, reg, data, op=0b01, ta1=0):
    """The whole 32-bit frame the master must put on the wire.

    TA0 is a Z slot: on a released open-drain line it reads as the pull-up,
    so its wire level is 1. TA1 is the PHY's handshake for a read (0), and
    the 16 data bits follow MSB first.
    """
    bits = frame_header(phy, reg, op)
    bits += [1, ta1 & 1]
    bits += [(data >> k) & 1 for k in range(15, -1, -1)]
    assert len(bits) == HEADER + TAIL
    return bits


def header_bytes(phy, reg, op=0b01):
    """How those 14 bits reach the program: two FIFO bytes, the first holding
    frame bits 1..8, the second holding bits 9..14 in its top six bits (the
    program shifts six bits out of the top of the OSR). Derived from
    frame_header(), so the bench has one copy of the format, not two."""
    bits = frame_header(phy, reg, op)
    hi = 0
    for b in bits[:8]:
        hi = (hi << 1) | b
    lo = 0
    for b in bits[8:]:
        lo = (lo << 1) | b
    return hi, lo << 2


# ---------------------------------------------------------------- the BFM
class MdioPhy:
    """A clause 22 PHY on two wires. It knows nothing about the engine."""

    def __init__(self, sim):
        self.sim = sim
        self.data = 0           # register contents to shift out
        self.driving = True     # False: the PHY never drives (nobody answers)
        self.mdio = None        # None = tri-state, 0 = pull low, 1 = release
        self.applied = None     # the drive the chip saw during this cycle
        self.mdc = 1            # last observed MDC level
        self.edges = []         # one record per MDC rising edge
        self.cycles = []        # one record per clock: (mdc, wire, m_low, m_hi)
        self.fights = 0         # cycles the master drove high into a low PHY
        self.n = 0              # MDC rising edges since the first frame
        # TopSim.step takes ONE ext_uio for the whole call, so a peer that
        # has to change an input mid-transfer cannot use it directly. Keep
        # the harness step and wrap it: every sim.step - including the ones
        # inside harness_top.spi_xfer - then carries the PHY's per-cycle
        # drive and records that cycle.
        self._raw_step = sim.step
        sim.step = self.step

    # ------------------------------------------------------------- wires
    def ext_uio(self):
        """uio_in: the bus as the chip sees it. The chip's own pull-down is
        applied inside pe_top, so it must not appear here; a pin the PHY does
        not pull down is released-high (the project's pull-up convention)."""
        mdio = 0 if self.applied == 0 else 1
        return ((mdio << (MDIO_VP - 5)) | (1 << (MDC_VP - 5)) |
                (0xFF & ~(MDIO_BIT | MDC_BIT)))

    def observe(self, phy_level):
        d = self.sim
        oe = d.uio_oe
        out = d.uio_out
        # MDC is push-pull: driven level when the chip drives it, released
        # high when it does not.
        mdc = ((out & MDC_BIT) >> (MDC_VP - 5)) if (oe & MDC_BIT) else 1
        # Assumption: on an open-drain pin, uio_oe asserted means "pull the
        # line low". It is valid only because pe_top's pin resolution
        # (src/pe_top.v:617-626) sets uio_oe with uio_out = 0 on a classed pin
        # solely for a low drive, and leaves uio_oe at 0 for a release. With
        # PIN_CLASS missing (test_mdio_without_pin_class) oe=1 comes with
        # out=1, a push-pull HIGH: that is a fight, not a pull-down, and is
        # kept separate here so the failure is reported as what it is.
        m_oe = bool(oe & MDIO_BIT)
        master_high = m_oe and bool(out & MDIO_BIT)
        master_low = m_oe and not master_high
        wire = 0 if (master_low or phy_level == 0) else 1
        if master_high and phy_level == 0:
            # contention: the master drives high while the PHY pulls low.
            # Any pull-down wins the wire level in this model; the point of
            # the count is that the fight happened at all.
            self.fights += 1
        self.cycles.append((mdc, wire, master_low, master_high))
        if mdc and not self.mdc:
            self.on_rising(wire, master_low, master_high, len(self.cycles) - 1)
        self.mdc = mdc

    async def step(self, ext_in=0, ext_uio=0, loopback=False):
        """One bench clock with the PHY's drive injected: the harness's own
        `TopSim.step`, byte for byte, plus the per-cycle `uio_in` it cannot
        take and the cycle record this BFM keeps.

        `ext_uio` is accepted (and ignored) because `spi_xfer` and
        `load_engine` pass one: this PHY is the only external source on the
        MDIO/MDC wires and its own `ext_uio()` is the drive the chip must
        see, so there is nothing for a caller's constant to add. Before any
        frame the PHY is released, which is exactly the constant those
        callers pass.
        """
        phy_now = self.applied          # the level the PHY drove this cycle
        await self._raw_step(ext_in=ext_in, ext_uio=self.ext_uio(),
                             loopback=loopback)
        self.observe(phy_now)
        self.applied = self.mdio

    async def tick(self, n=1):
        for _ in range(n):
            await self.step()

    async def host(self, cmd, data=None, read=False):
        """One 5-byte host SPI transaction ({R/W,A[6:0]} + four big-endian
        bytes), stepped through `step()` so the two wires are observed on
        every cycle -- including the cycles spent inside a host transfer
        while the engine runs.

        The phase sequence itself is harness_top.spi_xfer's, not a copy: four
        cycles per half phase around each SCLK edge, the MISO bit sampled on
        the second cycle of the high phase. The only thing this BFM needs
        that spi_xfer did not have is a per-cycle `ext_uio` (the PHY changes
        the level it drives, mid-frame), and that is what the `step` wrapper
        supplies; spi_xfer's four `await sim.step(...)` phases are unchanged.

        A frame starts the instant the first header byte reaches the engine's
        TX FIFO, so the second byte is pushed while the preamble is already
        clocking out: a transaction that advanced without looking would
        lose those MDC rising edges and every bit position after them,
        which is why `step()` records every cycle rather than only at
        transaction boundaries.
        """
        return await spi_xfer(self.sim, cmd, data, read)

    # ------------------------------------------------------- bit schedule
    def slot(self):
        """Where in the frame this rising edge falls (the program emits a
        fixed 64-edge frame, so the position is the edge count)."""
        return self.n % FRAME_EDGES

    def next_drive(self, p):
        """What the PHY must present at the *next* rising edge, having just
        seen edge p: nothing during the preamble and the header (the master
        owns the line), then the second turnaround bit and the data."""
        q = p + 1                       # the slot of the next rising edge
        j = q - PREAMBLE - HEADER       # 0 = TA0, 1 = TA1, 2..17 = D15..D0
        if j <= 0 or j > 17 or not self.driving:
            return None                 # TA0 (and after the last data bit) is
                                        # the PHY's own tri-state
        if j == 1:
            return 0                    # TA1: the PHY pulls the bus down
        return (self.data >> (17 - j)) & 1

    def on_rising(self, wire, master_low, master_high, idx):
        p = self.slot()
        self.edges.append({"p": p, "cycle": self.sim.cycle, "idx": idx,
                           "wire": wire, "master_low": master_low,
                           "master_high": master_high,
                           "phy": self.applied})
        self.n += 1
        self.mdio = self.next_drive(p)

    # ------------------------------------------------------------ helpers
    def engine_state(self):
        """Only ever used in a failure message: the bench judges the wires,
        but a stall needs the engine's own word for why."""
        try:
            e = self.sim.dut.dut.u_top.u_e0
            return (f"state={int(e.state.value)} pc={int(e.pc.value)} "
                    f"bit_cnt={int(e.bit_cnt.value)} "
                    f"bit_dly={int(e.bit_dly.value)} "
                    f"running={int(e.running.value)}")
        except AttributeError:
            return "(engine internals not visible)"

    async def run_to_edges(self, total, budget=None):
        """Step the bench until `total` MDC rising edges have been seen.

        Bounded on purpose: a missing edge must fail in a few thousand cycles,
        not spin until the CI job is killed. A busy loop that never terminates
        reports 'no result', and a test that can hang is not a test.
        """
        budget = 3 * FRAME_EDGES * BP if budget is None else budget
        for _ in range(budget):
            if len(self.edges) >= total:
                return
            await self.tick()
        raise AssertionError(
            f"only {len(self.edges)}/{total} MDC rising edges in {budget} "
            f"cycles: the master stopped clocking ({self.engine_state()}, "
            f"uio_oe={self.sim.uio_oe:#04x} uio_out={self.sim.uio_out:#04x})\n"
            f"  wire: {''.join(str(e['wire']) for e in self.edges)}\n"
            f"  mstr: {''.join('1' if e['master_low'] else '.' for e in self.edges)}")

    async def send_frame(self, phy, reg, data, drive=True, op=0b01):
        """Queue the header for one clause 22 frame and let it run. Returns
        the wire bits of the frame (preamble included)."""
        self.data = data
        self.driving = drive
        self.mdio = None                    # tri-stated until the PHY's turn
        hi, lo = header_bytes(phy, reg, op)
        before = len(self.edges)            # the frame starts during this push
        await self.host(0x19, hi)           # engine 0 TX FIFO
        await self.host(0x19, lo)
        await self.run_to_edges(before + FRAME_EDGES)
        await self.tick(12)                 # let PUSH_RX land
        assert len(self.edges) == before + FRAME_EDGES, (
            f"{len(self.edges) - before} MDC rising edges for one frame, want "
            f"{FRAME_EDGES} (32 preamble + 14 header + 2 turnaround + 16 "
            f"data): an extra edge would shift every bit after it")
        return [e["wire"] for e in self.edges[before:before + FRAME_EDGES]]

    async def rx_bytes(self):
        n = rx_count_from(await self.host(RX_STATUS, read=True))
        return [(await self.host(RX_DATA, read=True)) & 0xFF for _ in range(n)]

    async def irq(self):
        return (await self.host(HOST_STATUS, read=True)) & 1


async def bring_up_phy(dut, pin_class=True):
    """Bring the chip up, put a clause 22 PHY on the two wires, load and
    start. `pin_class=False` skips the PIN_CLASS write, which is the
    documented failure mode: on a push-pull MDIO "drive high" is a real high.
    """
    sim = await bring_up(dut)
    phy = MdioPhy(sim)
    # pe_top only decodes vpins 5..12 as bidirectional uio pins (0..4 are
    # ui_in-only and cannot be pulled down, 13..18 are outputs with no input
    # path), so both MDIO and MDC have to live there.
    assert 5 <= MDIO_VP < 13 and 5 <= MDC_VP < 13 and MDIO_VP != MDC_VP, (
        f"mdio_master.asm maps MDIO/MDC to vpins {MDIO_VP}/{MDC_VP}; the chip "
        f"top only uses 5..12 for a pin that is both driven and read")
    await load_engine(sim, 0, "mdio_master", ext_uio=phy.ext_uio(),
                      apply_pin_class=pin_class)
    # The open-drain class is what makes "drive high" a release; without it
    # the master would drive the release itself and the PHY's low would be
    # contention. The loader applies the class the program declares, and this
    # bench reads 0x0C back rather than trusting it.
    assert CFG.get("pin_class", 0) & OD_MASK, (
        f"mdio_master.asm declares pin_class {CFG.get('pin_class', 0):#x}; "
        f"it must mark vpin {MDIO_VP} (MDIO) open-drain")
    assert not (CFG.get("pin_class", 0) & (1 << MDC_VP)), (
        f"mdio_master.asm marks vpin {MDC_VP} (MDC) open-drain; the clock is "
        f"push-pull and master-only")
    if pin_class:
        await spi_xfer(sim, 0x0C, OD_MASK, ext_uio=phy.ext_uio())
    pc = await spi_xfer(sim, 0x0C, read=True, ext_uio=phy.ext_uio())
    if pin_class:
        assert (pc & OD_MASK) == OD_MASK, (
            f"PIN_CLASS reads {pc:#08x}: MDIO (vpin {MDIO_VP}) is not "
            f"open-drain, so the turnaround would be the master driving high "
            f"into the PHY")
    else:
        assert not (pc & OD_MASK), (
            f"PIN_CLASS reads {pc:#08x} with the write skipped: vpin "
            f"{MDIO_VP} was already open-drain from somewhere else, so this "
            f"run does not exercise the push-pull failure mode")
    assert not (pc & (1 << MDC_VP)), (
        f"PIN_CLASS reads {pc:#08x}: MDC (vpin {MDC_VP}) must stay push-pull")
    await start_engine(sim, 0, ext_uio=phy.ext_uio())
    return sim, phy


# ------------------------------------------------------------ wire checks
def check_frame(edges, phy_addr, reg, data, drive=True, ta1=0):
    """(a) the header on the wire, (b) the master's release, (d) MSB order.

    `edges` is a slice of the BFM's per-edge records for one frame; `wire` is
    the bus level at each MDC rising edge, which is the only instant the
    clause 22 data rule constrains. From TA1 on the level on the wire is the
    BFM's own `next_drive` output -- `phy` below is a self-check of the model
    against `full_frame()`, not evidence about the DUT; the read half is
    judged at the host.
    """
    assert len(edges) == FRAME_EDGES, (
        f"the frame is {len(edges)} MDC rising edges, want {FRAME_EDGES} "
        f"(32 preamble + 14 header + 2 turnaround + 16 data)")
    want = [1] * PREAMBLE + full_frame(phy_addr, reg, data, ta1=ta1)
    got = [e["wire"] for e in edges]
    bad = [(i, g, w) for i, (g, w) in enumerate(zip(got, want)) if g != w]
    assert not bad, (
        f"{len(bad)} MDC rising edges disagree with the clause 22 frame "
        f"(phy={phy_addr:#04x} reg={reg:#04x} data={data:#06x}): "
        f"first at edge {bad[0][0]} (wire {bad[0][1]}, want {bad[0][2]})\n"
        f"  got: {''.join(map(str, got))}\n"
        f"  want:{''.join(map(str, want))}\n"
        f"  mstr:{''.join('1' if e['master_low'] else '.' for e in edges)}")
    # (b) the master owns the bus only while it repeats the header; from TA0
    # on, every cycle must be the PHY's (or the pull-up's).
    for i, e in enumerate(edges):
        if i < PREAMBLE + HEADER:
            continue
        assert not e["master_low"], (
            f"the master pulls MDIO low at MDC rising edge {i} "
            f"(frame bit {i - PREAMBLE + 1}): it must have released the bus "
            f"at TA0 and never drive again in a read frame")
    # ... and outside the header every sampled 0 must really be the PHY's.
    # This one is a self-check of the BFM, not of the DUT: `phy` is what the
    # model decided to drive, so it can only fail if the model and
    # full_frame() disagree. It stays because a model that silently stops
    # matching its own frame spec would make every wire assertion above
    # meaningless.
    if drive:
        for i in range(PREAMBLE + HEADER + 1, FRAME_EDGES):
            assert edges[i]["phy"] == want[i], (
                f"edge {i}: the PHY was driving {edges[i]['phy']} while the "
                f"frame bit is {want[i]}")
    return want


def check_no_master_drive_during_tail(cycles, edges, log=None):
    """(b), cycle form: the MDIO pull-down is off on every clock from the TA0
    rising edge to the end of the frame, and it went off well before TA0 was
    sampled. The edge form above can be satisfied by a master that releases
    just in time for an edge; this one cannot -- data 0x0000 hides a late
    release behind a wire level that looks right either way.

    The release-margin assertion at the bottom (`TA0 - last >= HALF`) is what
    makes docs/MDIO.md's "MDIO is released 16 cycles before the TA0 rising
    edge" a measured claim instead of a log line: `drove` is built from
    `range(start, ta0['idx'])`, so a bare `last < ta0['idx']` could never
    fail. A master that holds MDIO low into the cycle before TA0 fails here.
    """
    ta0 = edges[PREAMBLE + HEADER]           # the TA0 rising edge
    start, end = edges[0]["idx"], min(edges[-1]["idx"] + HALF, len(cycles))
    assert 0 <= start < ta0["idx"] < end <= len(cycles), (
        f"tail window {start}..{end} (TA0 at {ta0['idx']}) is outside the "
        f"{len(cycles)} captured cycles")
    assert end - ta0["idx"] >= (TAIL - 1) * BP, (
        f"only {end - ta0['idx']} cycles captured for the {TAIL}-bit tail")
    # the master must be released from the TA0 rising edge on
    bad = [i for i in range(ta0["idx"], end) if cycles[i][2]]
    assert bad == [], (
        f"the master drove MDIO low on {len(bad)} cycles of the turnaround/"
        f"data window (first at capture {bad[0]}, TA0 is {ta0['idx']}): the "
        f"bus is Z at TA0 and the PHY's from TA1 on")
    # ... and it let go at least half a bit period before TA0 (a release in
    # the TA0 bit cell, or the cycle before it, would leave the master's last
    # header bit on a line both sides are supposed to have handed over).
    drove = [i for i in range(start, ta0["idx"]) if cycles[i][2]]
    assert drove, (
        f"the master never pulled MDIO down in the {ta0['idx'] - start} "
        f"cycles before TA0: the header was not driven at all")
    last = drove[-1]
    assert ta0["idx"] - last >= HALF, (
        f"the master was still pulling MDIO down {ta0['idx'] - last} cycles "
        f"before the TA0 rising edge (last pull-down at capture {last}, TA0 "
        f"at {ta0['idx']}): the release is late, want >= {HALF} cycles of "
        f"settled high before the turnaround bit cell opens")
    if log is not None:
        last_hdr = edges[PREAMBLE + HEADER - 1]
        held = last - last_hdr["idx"]
        log(f"MDIO released {ta0['idx'] - last} cycles before the TA0 rising "
            f"edge ({ta0['idx'] - last} = "
            f"{(ta0['idx'] - last) / ENG_CLK_HZ * 1e9:.0f} ns at 60 MHz); "
            f"the last header bit was {'a driven 0' if last > last_hdr['idx'] else 'a release'} "
            f"({held} cycles past its rising edge)")


def measure_mdc(edges, cycles):
    """(f) MDC timing as measured on the wire, in bench clock cycles."""
    periods = [b["cycle"] - a["cycle"] for a, b in zip(edges, edges[1:])]
    # inside one shift the auto-clock grid is uniform; the instruction
    # boundary between two shifts stretches the low phase, never the high one
    intra = periods[PREAMBLE:PREAMBLE + HEADER - 1]
    high, low, run, lvl = [], [], 0, cycles[0][0]
    for c in cycles:
        if c[0] == lvl:
            run += 1
            continue
        (high if lvl else low).append(run)
        lvl, run = c[0], 1
    return {"period": max(set(intra), key=intra.count), "periods": periods,
            "high": min(high), "low": min(low)}


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_mdio_read_frame_and_data(dut):
    """(a) the header on the wire, (b) the turnaround release, (c) the value
    reaching the host, (d) MSB-first order."""
    dut._log.info("MDIO: clause 22 read frame, turnaround, data to host")
    sim, phy = await bring_up_phy(dut)

    cases = [(0x15, 0x0B, 0x1234), (0x00, 0x1F, 0xA55A), (0x1F, 0x00, 0xC3A5)]
    for n, (phy_addr, reg, data) in enumerate(cases, 1):
        bits = await phy.send_frame(phy_addr, reg, data)
        edges = phy.edges[-FRAME_EDGES:]
        check_frame(edges, phy_addr, reg, data)
        check_no_master_drive_during_tail(phy.cycles, edges, dut._log.info)
        # the frame is 32 bits: the preamble is a wire level, not a frame bit,
        # so the frame bits themselves are the last 32 MDC rising edges
        assert bits[PREAMBLE:] == full_frame(phy_addr, reg, data), (
            f"frame mismatch for phy={phy_addr:#04x} reg={reg:#04x}: "
            f"{''.join(map(str, bits[PREAMBLE:]))} vs "
            f"{''.join(map(str, full_frame(phy_addr, reg, data)))}")
        got = await phy.rx_bytes()
        assert got == [(data >> 8) & 0xFF, data & 0xFF], (
            f"host holds {[hex(b) for b in got]} for phy={phy_addr:#04x} "
            f"reg={reg:#04x}, want the big-endian bytes of {data:#06x}")
        assert await phy.irq() == 0, (
            "the master raised the host IRQ on a frame the PHY answered")
        # no spare edges: the loop is parked on POP_TX, not clocking
        assert len(phy.edges) == n * FRAME_EDGES, (
            f"{len(phy.edges)} MDC rising edges after {n} frames, want "
            f"{n * FRAME_EDGES}: a frame carries exactly 32+14+2+16 edges "
            f"and nothing else")
        dut._log.info("phy=0x%02x reg=0x%02x data=0x%04x: frame ok, host read "
                      "0x%02x 0x%02x", phy_addr, reg, data, got[0], got[1])
    # "drive high" was a release on every cycle, never a push-pull high: with
    # PIN_CLASS written pe_top asserts uio_oe only for a low drive, so a
    # high-drive cycle means the class was lost.
    assert phy.fights == 0, (
        f"the master drove MDIO high push-pull on {phy.fights} cycles: vpin "
        f"{MDIO_VP} was not open-drain")
    # STATUS[4] is run0 and it is live: the loop is still running, parked on
    # POP_TX. That is what makes the no-PHY test's STATUS read meaningful.
    st = await phy.host(HOST_STATUS, read=True)
    assert (st >> 4) & 1 == 1, (
        f"STATUS reads {st:#010x} after three frames: run0 is clear, so the "
        f"loop halted instead of waiting for the next header -- and the "
        f"halted check in test_mdio_no_phy_answering would be reading a "
        f"constant")
    dut._log.info("3 frames, no push-pull high drive, run0=%d", (st >> 4) & 1)


@cocotb.test()
async def test_mdio_msb_first_and_endpoints(dut):
    """(d) MSB-first order with non-palindromic values, and the two endpoint
    values that exercise "drive high is a release" (0xffff) and "the PHY
    holds the bus low for 16 bits" (0x0000)."""
    dut._log.info("MDIO: bit order and endpoint values")
    sim, phy = await bring_up_phy(dut)

    # 0x8001 is bit-order palindromic (1000_0000_0000_0001 reversed is
    # itself), so it pins the two ends of the field but proves nothing about
    # the direction; 0x1234/0xA55A are the ordering proof.
    for data in (0x8001, 0x0000, 0xFFFF, 0xA55A):
        await phy.send_frame(0x0A, 0x11, data)
        edges = phy.edges[-FRAME_EDGES:]
        check_frame(edges, 0x0A, 0x11, data)
        check_no_master_drive_during_tail(phy.cycles, edges, dut._log.info)
        got = await phy.rx_bytes()
        assert got == [(data >> 8) & 0xFF, data & 0xFF], (
            f"host holds {[hex(b) for b in got]} for data {data:#06x}")
        if data == 0x0000:
            # the PHY holds MDIO low for all 16 data bits: the wire reads 0
            # everywhere and the only reason it is the PHY's 0 and not the
            # master's is the pull-down check inside check_frame
            assert all(e["wire"] == 0 for e in edges[-16:]), (
                "0x0000 did not put 16 low bits on the wire")
        if data == 0xFFFF:
            assert all(e["phy"] != 0 for e in edges[-16:]), (
                "the PHY drove 0 during a 0xffff read: high data must be a "
                "release, not a drive")
        dut._log.info("data=0x%04x: 16 bits, MSB first, host 0x%02x 0x%02x",
                      data, got[0], got[1])


@cocotb.test()
async def test_mdio_no_phy_answering(dut):
    """(e) negative: the PHY never drives. The frame is still emitted
    correctly, but the turnaround floats high, and the master must not report
    valid data -- no bytes queued, the host IRQ raised, engine halted.

    "Halted" is checked in STATUS[4] (`run0`), not inferred from the missing
    MDC edges: a program parked on an empty FIFO is silent as well.
    """
    dut._log.info("MDIO: no PHY driving the turnaround")
    sim, phy = await bring_up_phy(dut)

    data = 0x1234
    await phy.send_frame(0x15, 0x0B, data, drive=False)
    edges = phy.edges[-FRAME_EDGES:]
    # The master's own part of the frame must be unaffected by the missing
    # PHY: preamble, header and TA0 all look the same...
    want = [1] * PREAMBLE + full_frame(0x15, 0x0B, data, ta1=1)
    got = [e["wire"] for e in edges]
    assert got[:PREAMBLE + HEADER + 1] == want[:PREAMBLE + HEADER + 1], (
        f"the header changed when nobody answered the turnaround:\n"
        f"  got: {''.join(map(str, got[:PREAMBLE + HEADER + 1]))}\n"
        f"  want:{''.join(map(str, want[:PREAMBLE + HEADER + 1]))}")
    # ... and the turnaround and the data float high, i.e. all ones
    assert got[PREAMBLE + HEADER:] == [1] * TAIL, (
        f"an unanswered read did not float high: "
        f"{''.join(map(str, got[PREAMBLE + HEADER:]))}")
    assert all(not e["master_low"] for e in edges[PREAMBLE + HEADER:]), (
        "the master drove MDIO during an unanswered turnaround")
    # The master must not have reported that as data.
    assert await phy.rx_bytes() == [], (
        "the master queued bytes for a read nobody answered (TA1 was high)")
    assert await phy.irq() == 1, (
        "the master did not raise the host IRQ on an unanswered read: the "
        "host cannot tell a dead bus from a zero register")
    # ... and the program halted instead of looping: one more MDC rising edge
    # at most (the halt releases MDC, and a released clock reads high), none
    # after that.
    await phy.tick(4 * BP)
    assert len(phy.edges) <= FRAME_EDGES + 1, (
        f"{len(phy.edges)} MDC rising edges after an unanswered read: the "
        f"program is still clocking frames instead of halting")
    st = await phy.host(HOST_STATUS, read=True)
    assert (st >> 4) & 1 == 0, (
        f"STATUS reads {st:#010x}: run0 is still set. 'No more MDC edges' "
        f"alone does not prove the engine halted -- a program blocked on an "
        f"empty FIFO is just as quiet -- so the halt is read from STATUS[4] "
        f"(src/pe_top.v:366)")
    dut._log.info("no-PHY read: %d frame edges, RX empty, IRQ raised, halted "
                  "(%d edges, STATUS=%#010x)", len(edges), len(phy.edges), st)


@cocotb.test()
async def test_mdio_without_pin_class(dut):
    """(g) the PIN_CLASS requirement, measured from the failing side: with
    vpin 6 left push-pull (the host never writes 0x0C) the master's "drive
    high" is a real high, it stays asserted through the preamble and the
    turnaround instead of releasing, and the PHY's answer is lost.

    This is the failure docs/MDIO.md's "or the turnaround will be the master
    driving high into the PHY's low" describes; without this test that
    sentence would promise a symptom nothing exercises.
    """
    dut._log.info("MDIO: no PIN_CLASS (push-pull MDIO)")
    sim, phy = await bring_up_phy(dut, pin_class=False)

    # 0x0000 maximises the fight: the PHY pulls MDIO low for TA1 and every
    # one of the 16 data bits, while the master is still driving them high.
    data = 0x0000
    await phy.send_frame(0x15, 0x0B, data)
    edges = phy.edges[-FRAME_EDGES:]

    # The header is still the right header -- the master drives the same
    # levels it would on an open-drain pin, it just drives them.
    want = [1] * PREAMBLE + full_frame(0x15, 0x0B, data)
    got = [e["wire"] for e in edges]
    assert got[:PREAMBLE + HEADER + 1] == want[:PREAMBLE + HEADER + 1], (
        f"the header changed when PIN_CLASS was not written:\n"
        f"  got: {''.join(map(str, got[:PREAMBLE + HEADER + 1]))}\n"
        f"  want:{''.join(map(str, want[:PREAMBLE + HEADER + 1]))}")

    # ... but "MDIO high" was a push-pull high on every preamble and tail
    # clock: uio_oe asserted with a high level, where the open-drain run
    # leaves uio_oe at 0 (that is exactly what (b) forbids in the tail).
    pre_hi = sum(1 for e in edges[:PREAMBLE] if e["master_high"])
    assert pre_hi == PREAMBLE, (
        f"{pre_hi}/{PREAMBLE} preamble edges drove MDIO high push-pull; "
        f"with vpin {MDIO_VP} left push-pull the master holds its DATA slot "
        f"high, so every preamble bit should be a drive, not a release")
    tail_hi = sum(1 for e in edges[PREAMBLE + HEADER:] if e["master_high"])
    assert tail_hi == TAIL, (
        f"{tail_hi}/{TAIL} turnaround+data edges still drove MDIO high: "
        f"without PIN_CLASS there is no release, so the master drives into "
        f"the PHY for the whole read half")
    tail = edges[PREAMBLE + HEADER:]
    contends = [i for i, e in enumerate(tail)
                if e["master_high"] and e["phy"] == 0]
    assert len(contends) == TAIL - 1, (
        f"{len(contends)} of the {TAIL} turnaround+data edges were a real "
        f"contention (master push-pull high, PHY pulling low), want "
        f"{TAIL - 1} = TA1 plus the {TAIL - 2} zero bits of {data:#06x}: "
        f"the fight is the symptom, so it has to be observed at the edge, "
        f"not just counted over cycles")
    assert phy.fights > 0, (
        "no cycle of the read half drove MDIO high while the PHY pulled it "
        "low: the push-pull model did not take effect")

    # The read data is lost and the master reports "no PHY": with a
    # push-pull MDIO the chip sees its own driven level on DIN
    # (`raw[vp] = drv_lvl_sel`, src/pe_top.v:633), so TA1 reads the master's
    # 1 no matter what the PHY does.
    assert await phy.rx_bytes() == [], (
        "the master queued bytes with a push-pull MDIO line: the answer can "
        "only be lost, so an empty RX FIFO is what a reader should see")
    assert await phy.irq() == 1, (
        "the master did not raise the IRQ on the push-pull run: it must "
        "report the read as unanswered (TA1 read back as its own drive)")
    st = await phy.host(HOST_STATUS, read=True)
    assert (st >> 4) & 1 == 0, (
        f"STATUS reads {st:#010x}: run0 is still set, the engine did not halt")
    dut._log.info("no PIN_CLASS: header ok, %d preamble + %d tail push-pull "
                  "high drives, %d contested edges (%d contested cycles), "
                  "RX empty, IRQ raised", pre_hi, tail_hi, len(contends),
                  phy.fights)


@cocotb.test()
async def test_mdio_mdc_timing(dut):
    """(f) MDC measured on the wire: bit period, high/low phases, frequency.

    The bench clock is 10 ns (100 MHz), the chip's target clock 60 MHz; every
    number below is quoted in cycles and converted for both (AGENTS.md §3.5).
    """
    dut._log.info("MDIO: MDC timing")
    sim, phy = await bring_up_phy(dut)

    await phy.send_frame(0x01, 0x02, 0x0000)
    edges = phy.edges[-FRAME_EDGES:]
    m = measure_mdc(edges, phy.cycles)
    check_frame(edges, 0x01, 0x02, 0x0000)

    assert m["period"] == BP, (
        f"measured MDC bit period {m['period']} cycles, want BIT_PERIOD={BP} "
        f"(periods inside the frame: {m['periods']})")
    assert m["high"] >= HALF, (
        f"MDC high phase measured {m['high']} cycles, want >= {HALF}: "
        f"clause 22 needs 160 ns and {HALF} cycles is "
        f"{HALF / ENG_CLK_HZ * 1e9:.0f} ns at 60 MHz")
    assert m["low"] >= HALF, (
        f"MDC low phase measured {m['low']} cycles, want >= {HALF}")
    assert all(p >= BP for p in m["periods"]), (
        f"an MDC period is shorter than the bit period: {m['periods']}")
    stretched = [p for p in m["periods"] if p > BP]
    assert len(stretched) == N_SHIFTS - 1, (
        f"{len(stretched)} stretched MDC periods, want {N_SHIFTS - 1} (one "
        f"per hand-over between the {N_SHIFTS} shifts of the frame): "
        f"{m['periods']}")
    # Exactly which periods stretch and by how much, not just how many: 3
    # cycles over the bit period at the first instruction boundary and 6 at
    # the other two, because the dispatch gap lands in the low phase. A
    # 25/26/33 permutation is within any max() bound and is rejected here.
    assert sorted(stretched) == [27, 30, 30], (
        f"boundary MDC periods {sorted(stretched)} cycles, want "
        f"[27, 30, 30] = [{BP}+3, {BP}+6, {BP}+6]: the low phase is "
        f"lengthened by the dispatch gap of each hand-over and by nothing "
        f"else. Full period list: {m['periods']}")

    # Arithmetic, not measurement: f60 = ENG_CLK_HZ / BP is two local
    # constants, so this line observes nothing about silicon. It is here to
    # make the margin explicit, and there is none: 60 MHz / 24 = 2.5 MHz
    # EXACTLY, the clause 22 maximum. BP=25 would give 2.4 MHz.
    f60 = ENG_CLK_HZ / BP
    fbench = 1 / (BP * 10e-9)
    dut._log.info("MDC: period %d cycles measured on the wire = %d ns at the "
                  "100 MHz bench (%.2f MHz); at the 60 MHz chip clock that "
                  "is %d ns (%.2f MHz, computed from BIT_PERIOD, not "
                  "measured); high %d low %d cycles = %d ns each at 60 MHz; "
                  "boundary periods %s",
                  m["period"], m["period"] * 10, fbench / 1e6,
                  BP * 1e9 / ENG_CLK_HZ, f60 / 1e6, m["high"], m["low"],
                  m["high"] * 1e9 / ENG_CLK_HZ, stretched)
    assert f60 <= 2.5e6 + 1, (
        f"the arithmetic (60 MHz / BIT_PERIOD={BP}) gives {f60 / 1e6:.3f} MHz, "
        f"above the clause 22 maximum of 2.5 MHz: pick a larger BIT_PERIOD "
        f"(BP={BP + 1} is {ENG_CLK_HZ / (BP + 1) / 1e6:.2f} MHz)")
