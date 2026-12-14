# SPDX-License-Identifier: Apache-2.0
"""
test_spi_modes.py — SPI clock modes 0, 1, 2 and 3 from the bus spec.

CODEC_CFG[10] is CPOL: the level SCLK rests at, and therefore which of the
two edges of a bit cell is the leading one. CODEC_CFG[11] is CPHA: which of
those two edges carries the sample. Mode 0 is the frozen behaviour of
programs/spi_master.asm; modes 1..3 are programs/spi_master_mode{1,2,3}.asm.

The peers below are an independent, bit-level model of the SPI bus. They
know the four-mode table and nothing else about this design: no BIT_PERIOD,
no shift count, no engine, no register. Every pin event is recorded and the
assertions are made on the record, so a wrong edge assignment cannot make a
check pass by agreeing with the RTL.

All three wires are pulled up (PULL_UP below): this bus releases HIGH, which
is the project convention (`EMU_EXT_IN` defaults to 0x1f in test_emu.py,
"released-high" in docs/EXTERNAL_CROSSCHECK.md). An undriven SCLK therefore
reads 1, not "unknown" - and that is what turns the pre-CS clock level into
something a program cannot hide from: with no pull-up an undriven pin was
None and the peer's edge detector could never see an issue-tick edge.

Per mode the suite asserts, on the wire:
  * SCLK is at CPOL on the cycle CS asserts, i.e. the clock is already at its
    idle level when the window opens, and rests at CPOL while CS is high;
  * exactly 16 SCLK edges per CS window (8 bits x 2 edge classes): no extra
    issue-tick edge, no missing one;
  * the first edge inside a CS window is the leading one, and the two edge
    classes then alternate one half bit apart;
  * data changes on the change edge (within one cycle of it, so it cannot
    drift into the stable half) and is stable half a bit before every sample
    edge (the data-valid window);
  * the sample sits on the sampling edge class, exactly one BIT_PERIOD after
    the previous sample;
  * an 8-bit full-duplex round trip in both directions, MSB first.

WHAT THIS SUITE DOES NOT CLAIM (see docs/ISA.md, auto-clock):
  * **not** "two bytes in one CS window". Every DUT path here is one byte
    per window: consecutive SHIFT ops sit 5-6 cycles apart
    (S_FETCH -> S_FETCH2 -> S_EXEC) and the auto-clock path disables packet
    chaining, so the half-bit grid does not survive an instruction boundary.
    The two-byte framing survives only in test_peer_pair_model_self_test,
    which never touches the RTL;
  * every program parks SCLK at its CPOL idle level before CS falls, so a
    window never opens with a clock transition already inside it. That is
    the rule, not a preference: the issue tick of SHIFT_IO drives SCLK to
    CPOL, so on a pulled-up bus an unparked CPOL=0 program would emit a
    falling edge after CS was already low. `check_window(parked=True)`
    asserts `sck_at_assert == cpol` and the exact edge count; a program that
    dropped the park would fail both.
"""

import cocotb

from harness_top import bring_up, load_engine, spi_xfer, start_engine

# mode: (CPOL, CPHA), the bus spec's own table
MODES = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1)}

BP = 16                      # scaled bit period; all claims are in half bits
HALF = BP // 2
ENG0_BASE = 0x10

# One pull-up policy for the three SPI wires, in one place (the engine bench
# verif/engine/test_codec_cpol.py carries the same values). This project's
# convention is that a released line reads HIGH: verif/top/test_emu.py
# defaults EMU_EXT_IN to 0x1f and docs/EXTERNAL_CROSSCHECK.md calls the idle
# bus "released-high". So "not driven" is not None here: an undriven
# SCLK/MOSI/CS reads 1, which is what a pulled-up bus actually does and what
# makes "SCLK is at CPOL before CS falls" a wire fact instead of a bench
# assumption.
RELEASED = 1
PULL_UP = {"DATA": RELEASED, "CLK": RELEASED, "AUX": RELEASED}


def edge_classes(mode):
    """(level right after the sampling edge, level right after the edge
    that carries the data change) of a bit cell.

    SCLK rests at CPOL, so the leading edge takes it to 1-CPOL. CPHA=0
    samples on the leading edge and changes data on the trailing one;
    CPHA=1 swaps the two actions. The bit grid itself is identical.
    """
    cpol, cpha = MODES[mode]
    leading = 1 - cpol
    return (leading, cpol) if cpha == 0 else (cpol, leading)


class SpiSlavePeer:
    """A bit-level SPI slave. The DUT is the master: it owns CS, SCLK and
    MOSI, and this peer answers on MISO. `tick` is called once per DUT clock
    with the levels seen at the end of that cycle (None = pin not driven; the
    pull-up policy above means a wire mapped under it is never None) and
    returns the MISO level to present."""

    def __init__(self, mode, tx_bytes):
        self.cpol, self.cpha = MODES[mode]
        self.sample_post, self.change_post = edge_classes(mode)
        self.tx = list(tx_bytes)
        # MISO is a bit stream, not a byte stream: inside one CS window the
        # bits of consecutive bytes follow each other with no gap. Only the
        # model self-test exercises more than one byte per window; a DUT
        # window is one byte (see the module docstring).
        self.stream = [(b >> i) & 1 for b in self.tx for i in range(7, -1, -1)]
        self.pos = 0
        self.rx = []
        self.miso = 1
        self.frames = []
        self.cur = None
        self.prev_sck = None
        self.cs_was = 1
        self.sh = 0
        self.rx_bit = 0
        self.mosi_prev = None
        self.mosi_change = 0
        self.idle_sck = []
        self.pending = False

    def _next_miso(self):
        if self.pos < len(self.stream):
            self.miso = self.stream[self.pos]
            self.pos += 1

    def _begin(self, cycle, sck):
        # sck_at_assert: the SCLK level on the cycle CS first read low. With
        # the pull-up policy that level is always known, so "the clock is at
        # its idle level when the window opens" is checkable per window.
        self.cur = {"start": cycle, "edges": [], "samples": [],
                    "sck_at_assert": sck, "mosi_changes": []}
        self.frames.append(self.cur)
        self.sh = 0
        self.rx_bit = 0
        self.mosi_prev = None
        self.mosi_change = cycle
        # a CPHA=1 slave launches bit k on the leading edge of cell k; a
        # CPHA=0 slave launches bit k+1 on the change edge that follows the
        # sample of bit k, so the level it presents is always the one its
        # stream owes next. pos is NOT reset per frame: consecutive CS
        # windows continue the byte sequence.
        self.pending = False
        if self.cpha == 0 and self.pos == 0:
            self.miso = 1
            self._next_miso()

    def tick(self, cycle, mosi, sck, cs):
        if cs == 1:
            if self.cs_was == 0:
                self.cur = None
                self.cs_was = 1
            # every SCLK level while CS is high, but only once a frame has
            # been seen: what happens before the FIRST frame is the
            # program's pre-CS parking step (or its absence), which is
            # asserted per window via sck_at_assert instead. Between frames
            # the idle level is a property of the mode, so the CS-high gap
            # must be CPOL and nothing else.
            if sck is not None and self.frames:
                self.idle_sck.append(sck)
            self.prev_sck = sck
            return self.miso
        if self.cs_was == 1:
            self.cs_was = 0
            self._begin(cycle, sck)
        f = self.cur
        # a data change is legal only ON the change edge; since both are
        # visible in the same cycle, the edge is recorded first and the
        # change is attributed to it
        changed = (mosi is not None and self.mosi_prev is not None
                   and mosi != self.mosi_prev)
        if changed:
            self.mosi_change = cycle
        if sck is not None and self.prev_sck is not None \
                and sck != self.prev_sck:
            f["edges"].append((cycle, sck))
            if sck == self.sample_post:
                self.sh = ((self.sh << 1) |
                           (mosi if mosi is not None else 0)) & 0xFF
                f["samples"].append((cycle, len(f["edges"]) - 1, mosi,
                                     self.mosi_change))
                self.pending = True
                self.rx_bit += 1
                if self.rx_bit == 8:
                    self.rx.append(self.sh)
                    self.sh = 0
                    self.rx_bit = 0
            elif self.cpha == 1 or self.pending:
                self.pending = False
                if self.pos < len(self.stream):
                    self._next_miso()
        if changed:
            f["mosi_changes"].append((cycle, len(f["edges"])))
        if mosi is not None:
            self.mosi_prev = mosi
        if sck is not None:
            self.prev_sck = sck
        return self.miso


class SpiMasterPeer:
    """A bit-level SPI master: it owns CS, SCLK and MOSI from the mode table
    alone. Used where the DUT is the slave, and in the pair self-check."""

    def __init__(self, mode, tx_bytes, bp=BP, cs_low=True):
        self.cpol, self.cpha = MODES[mode]
        self.sample_post, self.change_post = edge_classes(mode)
        self.bits = []
        for byte in tx_bytes:
            self.bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
        self.bp = bp
        self.half = bp // 2
        self.cs = 0 if cs_low else 1
        self.rx = []
        self.sh = 0
        self.samples = 0
        self.sample_log = []
        self.edges = []
        self.prev_sck = None

    def level(self, c):
        """(cs, sck, mosi) for cycle c of the transfer."""
        cell, phase = divmod(c, self.bp)
        if cell >= len(self.bits):
            # transfer over: park SCLK at its idle level, hold the last bit
            return self.cs, self.cpol, self.bits[-1]
        sck = (1 - self.cpol) if phase >= self.half else self.cpol
        if self.cpha == 0:
            i = cell                              # launched at cell start
        elif phase >= self.half:
            i = cell                              # launched on the leading edge
        else:
            i = max(cell - 1, 0)
        return self.cs, sck, self.bits[i]

    def is_sample(self, c):
        cell, phase = divmod(c, self.bp)
        if self.cpha == 0:
            return phase == self.half and cell < len(self.bits)
        return phase == 0 and 1 <= cell <= len(self.bits)

    def tick(self, c, miso):
        cs, sck, mosi = self.level(c)
        if self.prev_sck is not None and sck != self.prev_sck:
            self.edges.append((c, sck))
        self.prev_sck = sck
        if self.is_sample(c):
            self.sh = ((self.sh << 1) | (1 if miso else 0)) & 0xFF
            self.sample_log.append((c, miso))
            self.samples += 1
            if self.samples % 8 == 0:
                self.rx.append(self.sh)
                self.sh = 0
        return mosi


def read_wire(sim, cfg):
    """The three SPI wires as the chip drives them. None means "not driven";
    the engine's DATA/CLK/AUX vpins are uio pins, so uio_oe says whether the
    level is real. CS reads as released when AUX is not driven low."""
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
            out[slot] = PULL_UP[key]      # released: the pull-up decides
    out["cs"] = 0 if out["aux"] == 0 else 1
    return out


def check_window(f, mode, nbytes, where="", parked=True):
    """Assert the mode's contract on one recorded CS-low window.

    `parked` says the program drives SCLK to CPOL before CS falls, i.e. the
    window opens with the clock already at its idle level. Every program in
    the tree does; the flag survives so that an unparked variant can be
    pinned deliberately rather than silently skipped.
    """
    cpol, cpha = MODES[mode]
    sample_post, change_post = edge_classes(mode)
    edges = f["edges"]
    samples = f["samples"]
    # offset of the first real bit edge in the record: an unparked program's
    # issue tick adds one trailing-class edge before the frame
    off = 0 if parked else 1

    if parked:
        assert f["sck_at_assert"] == cpol, (
            f"{where}mode {mode}: SCLK read {f['sck_at_assert']} on the cycle "
            f"CS asserted, expected CPOL={cpol} - the clock must be parked at "
            f"its idle level BEFORE CS falls, otherwise the shift's issue tick "
            f"is a spurious edge inside the window")
    else:
        assert f["sck_at_assert"] == RELEASED, (
            f"{where}mode {mode}: unparked program: SCLK read "
            f"{f['sck_at_assert']} at CS assert, expected the released level "
            f"{RELEASED}; if the program now parks, pass parked=True")
        assert edges and edges[0][1] == cpol, (
            f"{where}mode {mode}: the first edge of an unparked window must be "
            f"the issue-tick drive to CPOL={cpol}, got "
            f"{edges[0][1] if edges else None}")

    assert len(edges) == 16 * nbytes + off, (
        f"{where}mode {mode}: {len(edges)} SCLK edges in one CS window, "
        f"expected {16 * nbytes + off} (8 bits x 2 edge classes"
        f"{'' if parked else ', +1 issue-tick edge'})")
    for i, (cyc, post) in enumerate(edges):
        if i < off:
            continue
        want = (1 - cpol) if (i - off) % 2 == 0 else cpol
        assert post == want, (
            f"{where}mode {mode}: edge {i} at cycle {cyc} landed at level "
            f"{post}, expected {want} ({'leading' if (i - off) % 2 == 0 else 'trailing'}"
            f" edge of a cell)")
    gaps = {edges[i + 1][0] - edges[i][0] for i in range(len(edges) - 1)}
    assert gaps == {HALF}, (
        f"{where}mode {mode}: SCLK edge gaps {sorted(gaps)}, expected "
        f"{HALF} - the half-bit grid must not stretch inside a CS window")

    assert len(samples) == 8 * nbytes, (
        f"{where}mode {mode}: {len(samples)} bits sampled on the "
        f"{sample_post}-level edge, expected {8 * nbytes}")
    for k, (cyc, idx, mosi, chg) in enumerate(samples):
        assert edges[idx][1] == sample_post, (
            f"{where}mode {mode}: bit {k} taken on the wrong edge class")
        assert (idx - off) % 2 == (0 if cpha == 0 else 1), (
            f"{where}mode {mode}: bit {k} taken on edge {idx}, which is the "
            f"change edge for CPHA={cpha}")
        assert mosi is not None, (
            f"{where}mode {mode}: bit {k} sampled while MOSI was not driven")
        assert cyc - chg >= HALF - 1, (
            f"{where}mode {mode}: bit {k} sampled {cyc - chg} cycles after "
            f"the last MOSI change; the data-valid window is a half bit")
    sgaps = {samples[k + 1][0] - samples[k][0] for k in range(len(samples) - 1)}
    assert sgaps == {BP}, (
        f"{where}mode {mode}: sample spacing {sorted(sgaps)}, expected "
        f"{BP} (exactly one sample per bit cell)")

    for cyc, seen in f["mosi_changes"]:
        if seen - off <= 0:
            continue      # bit 0 of the first byte: launched before any edge
        edge_cyc, edge_post = edges[seen - 1]
        assert edge_post == change_post, (
            f"{where}mode {mode}: MOSI changed at cycle {cyc}, on the "
            f"{edge_post}-level edge; CPHA={cpha} changes data on "
            f"the {change_post}-level edge")
        # ... and on THAT edge's own cycle. `seen` counts the edges recorded
        # up to and including this cycle, so a change that happens in a cycle
        # of its own is attributed to an older edge and would otherwise pass:
        # the peer would tolerate a launch up to a half bit late. One cycle of
        # slack, and the drive registers on the tick's cycle here, so 0 is the
        # expected value.
        assert 0 <= cyc - edge_cyc <= 1, (
            f"{where}mode {mode}: MOSI changed {cyc - edge_cyc} cycles after "
            f"the {change_post}-level edge at cycle {edge_cyc}; a data change "
            f"belongs to an edge, not to the middle of a bit cell")


async def run_slave_peer(sim, cfg, bfm, cycles):
    """Tick the slave peer once per DUT clock while the engine drives."""
    din = cfg["map"]["DIN"]
    for _ in range(cycles):
        w = read_wire(sim, cfg)
        miso = bfm.tick(sim.cycle, w["mosi"], w["sck"], w["cs"])
        await sim.step(ext_in=(0 if miso is None else miso << din))


async def drain_host_rx(sim, n):
    """Pop n bytes out of the host RX FIFO (fed by the bridge)."""
    got = []
    for _ in range(8):
        st = await spi_xfer(sim, 0x06, read=True)
        while (st & 0x1F) and len(got) < n:
            got.append((await spi_xfer(sim, 0x04, read=True)) & 0xFF)
            st = await spi_xfer(sim, 0x06, read=True)
        if len(got) >= n:
            break
        for _ in range(4 * BP):
            await sim.step()
    return got


async def duplex(dut, mode, program, master_bytes, slave_bytes, parked=True):
    """Engine as master, this file's slave peer answering: full duplex,
    two CS-framed bytes, both directions checked. The byte patterns are
    not bit palindromes, so an LSB-first shift would decode different
    values and the order is part of what is asserted.

    One byte per CS window, which is what the auto-clock path can do (see
    the module docstring); the program deasserts CS between bytes."""
    sim = await bring_up(dut)
    _, cfg = await load_engine(sim, 0, program, bp=BP)
    # engine 0 RX FIFO -> host RX, so the MISO half is observable
    await spi_xfer(sim, 0x08, 0x80 | 3)
    await spi_xfer(sim, 0x07, 0x01)
    for b in master_bytes:
        await spi_xfer(sim, ENG0_BASE + 0x9, b)
    await start_engine(sim, 0)

    bfm = SpiSlavePeer(mode, slave_bytes)
    await run_slave_peer(sim, cfg, bfm, 2 * 13 * BP + 6 * BP)

    dut._log.info(f"mode {mode}: peer received "
                  f"{[hex(b) for b in bfm.rx]}, frames {len(bfm.frames)}")
    assert bfm.rx == master_bytes, (
        f"mode {mode}: the peer decoded {[hex(b) for b in bfm.rx]} on MOSI, "
        f"expected {[hex(b) for b in master_bytes]} (MSB first)")
    assert len(bfm.frames) == len(master_bytes), (
        f"mode {mode}: {len(bfm.frames)} CS windows, expected "
        f"{len(master_bytes)}")
    for n, f in enumerate(bfm.frames):
        # An unparked program only exposes it in the FIRST window: once a
        # shift has driven SCLK it leaves the drive on at CPOL, so later
        # windows open already parked through the CS-high gap.
        check_window(f, mode, 1, where=f"frame {n} ",
                     parked=parked or n > 0)
    cpol = MODES[mode][0]
    assert set(bfm.idle_sck) == {cpol}, (
        f"mode {mode}: SCLK rests at {sorted(set(bfm.idle_sck))} in the "
        f"CS-high gaps, expected CPOL={cpol}")

    got = await drain_host_rx(sim, len(slave_bytes))
    assert got == slave_bytes, (
        f"mode {mode}: the engine received {[hex(b) for b in got]} on MISO, "
        f"expected {[hex(b) for b in slave_bytes]}")
    assert int(dut.dut.u_top.st_cf0.value) == 0
    assert int(dut.dut.u_top.st_ro0.value) == 0


@cocotb.test()
async def test_mode0_duplex(dut):
    """SPI mode 0 (CPOL=0, CPHA=0) on the shipped program: the frozen
    reference, checked by the same peers as the new modes.

    spi_master.asm parks SCLK at CPOL before CS like the other modes, so
    this frame is held to the same edge grid: the window opens at the idle
    level and carries exactly 16 edges per byte.
    """
    await duplex(dut, 0, "spi_master", [0x96, 0x1D], [0x2C, 0xD3],
                 parked=True)


@cocotb.test()
async def test_mode1_duplex(dut):
    """SPI mode 1 (CPOL=0, CPHA=1): data changes on the leading edge."""
    await duplex(dut, 1, "spi_master_mode1", [0x96, 0x1D], [0x2C, 0xD3])


@cocotb.test()
async def test_mode2_duplex(dut):
    """SPI mode 2 (CPOL=1, CPHA=0): SCLK rests high, sample on the falling
    (leading) edge."""
    await duplex(dut, 2, "spi_master_mode2", [0x96, 0x1D], [0x2C, 0xD3])


@cocotb.test()
async def test_mode3_duplex(dut):
    """SPI mode 3 (CPOL=1, CPHA=1): SCLK rests high, data on the falling
    edge, sample on the rising one."""
    await duplex(dut, 3, "spi_master_mode3", [0x96, 0x1D], [0x2C, 0xD3])


async def slave_receive(dut, mode, payload):
    """Engine as slave (programs/madeup_extclk_rx.asm, which samples on the
    rising edge and frames on nothing), this file's master peer clocking it
    with no CS at all: back-to-back bytes on one continuous clock.

    A slave names its sampling edge in the program, not in CODEC_CFG (the
    phasing bits are auto-clock only), and the edge-waiting program in the
    tree waits for CLK_RISE — the sampling edge of modes 0 and 3 only. Modes
    1 and 2 as a slave need a CLK_FALL program, which this change does not
    add, so those two cells are covered in the master role and by the mode
    table in the pair self-check below.
    """
    sim = await bring_up(dut)
    # DIN vpin 3 and CIN vpin 4 are ui_in pins: ext_in bits 3 and 4
    await load_engine(sim, 0, "madeup_extclk_rx", bp=BP)
    await spi_xfer(sim, 0x08, 0x80 | 3)
    await spi_xfer(sim, 0x07, 0x01)

    bfm = SpiMasterPeer(mode, payload, cs_low=False)
    # park SCLK at its idle level before the engine starts: with CPOL=1 the
    # pin is low at reset, so entering idle would itself be an edge
    idle = bfm.cpol << 4
    for _ in range(4 * BP):
        await sim.step(ext_in=idle)
    await start_engine(sim, 0, ext_in=idle)

    for c in range(len(payload) * 8 * BP + 2 * BP):
        _, sck, mosi = bfm.level(c)
        bfm.tick(c, None)
        await sim.step(ext_in=(mosi << 3) | (sck << 4))

    got = await drain_host_rx(sim, len(payload))
    assert got == payload, (
        f"mode {mode} slave: the engine received {[hex(b) for b in got]}, "
        f"expected {[hex(b) for b in payload]} ({len(payload)} bytes, one "
        f"continuous clock, no CS)")
    assert int(dut.dut.u_top.st_cf0.value) == 0


@cocotb.test()
async def test_mode0_slave_back_to_back(dut):
    """Mode 0 in the other role: the engine receives 3 bytes on a free
    running clock with no CS edge between them."""
    await slave_receive(dut, 0, [0x96, 0x2C, 0xD3])


@cocotb.test()
async def test_mode3_slave_back_to_back(dut):
    """Mode 3 in the other role: SCLK rests high, the peer launches data on
    the falling edge and the engine samples the rising one, 3 bytes running.
    """
    await slave_receive(dut, 3, [0x96, 0x2C, 0xD3])


@cocotb.test()
async def test_peer_pair_model_self_test(dut):
    """**A model self-test: the RTL is not involved.** A master peer and a
    slave peer written from the same mode table must agree, in all four
    modes, over two bytes inside ONE CS-low window - that is what "back to
    back without toggling CS" means for a bit-level spec model, and it keeps
    the mode table in this file honest about itself.

    It is NOT a claim about the DUT: every DUT path above is one byte per CS
    window, because consecutive SHIFT ops are 5-6 cycles apart and the
    auto-clock path disables chaining (docs/ISA.md, auto-clock). The `dut`
    argument is unused on purpose."""
    for mode in (0, 1, 2, 3):
        # the bytes are deliberately not bit palindromes: a peer that
        # shifted the wrong way would decode a different value
        to_slave = [0x96, 0x1D]
        to_master = [0x2C, 0xD3]
        master = SpiMasterPeer(mode, to_slave, cs_low=True)
        slave = SpiSlavePeer(mode, to_master)
        miso = 1
        for c in range(16 * BP + 2 * BP):
            cs, sck, mosi = master.level(c)
            miso = slave.tick(c, mosi, sck, cs)
            master.tick(c, miso)
        assert len(slave.frames) == 1, (
            f"mode {mode}: the pair produced {len(slave.frames)} CS windows, "
            f"expected 1")
        check_window(slave.frames[0], mode, 2, where=f"pair mode {mode} ")
        assert slave.rx == to_slave, (
            f"mode {mode}: slave peer decoded {[hex(b) for b in slave.rx]}")
        assert master.rx == to_master, (
            f"mode {mode}: master peer decoded {[hex(b) for b in master.rx]}")
