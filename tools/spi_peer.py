# SPDX-License-Identifier: Apache-2.0
"""
spi_peer.py - the SPI bus peer and the window checkers shared by the
verification suites.

Deliberately cocotb-free, simulator-free and IO-free, like tools/linecode.py:
both `verif/*/Makefile` put `tools/` on PYTHONPATH. Nothing here may depend on
the RTL, on `golden.py` or on a simulation process - these models exist to
trust NEITHER implementation.

Four things to keep in mind before "tidying" anything here:

1. `edge_classes` is the bus spec's (CPOL, CPHA) table and nothing else. It
   used to exist in FOUR copies across three suites; the engine copy even
   still claimed "mode-0" while both benches drove it in modes 0 and 1. There
   is one copy now, so the phasing cannot drift between benches again.

2. `EdgeRecorder` is the ONE SCLK edge recorder: it detects the clock's
   edges, keeps the bit clock, decodes MOSI and records every pin event the
   window checkers read. Three peers used to carry a copy of that body
   (`RegisterSlave` here, `SpiSlavePeer` in verif/top/test_spi_modes.py and
   `ModePeer` in verif/engine/test_codec_cpol.py); the doubled-transition
   bug that miscounted `uio_out` edges happened in exactly this code, so it
   exists once now. `RegisterSlave` and `SpiSlavePeer` subclass it and
   supply only their MISO bit source, and `ModePeer` in
   verif/engine/test_codec_cpol.py subclasses it too: it keeps its flat
   `edges`/`sck_at_assert`/`window_edges` view as a property over the
   per-window dicts and fills it through the `_on_sample`/`_on_close` hooks,
   so no peer carries a copy of the tick body any more.

3. `RegisterSlave` is the command/register-READ peer: it presents a status
   byte from the CS edge, takes the first clocked-in byte as a command and
   then appends the three bytes of the register that command selects. It is
   ONE class for both benches that use it - the same stimulus, written from
   the bus spec alone, so a wrong edge assignment cannot pass by agreeing
   with the RTL. `SpiSlavePeer` answers from a PRELOADED byte stream: a
   different model, same recorder.

4. There are TWO window checkers, and they answer different questions:
   `check_window` measures a MULTI-byte window against a known byte-boundary
   gap (HALF = chained, HALF+3 = the documented refetch pause) and follows the
   sample spacing through that stretch. `check_window_uniform` denies any
   stretch at all and asserts the window's park state - including the
   deliberately un-parked signature. Do not "fix" one into the other: neither
   can express what the other asserts (the repo keeps its NRZI decoders
   distinct for the same reason).
"""

# mode: (CPOL, CPHA), the bus spec's own table
MODES = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1)}

# The status byte RegisterSlave presents from the CS edge; it is the
# constructor default both benches rely on (neither passes `status`).
DEFAULT_STATUS = 0x5A

# The bench bit period every window checked here is recorded at, in clock
# cycles, and half a bit. Both suites run BIT_PERIOD=16, so the window
# checkers keep these; a bench at another BIT_PERIOD would have to measure
# its own record rather than read these.
BP = 16
HALF = BP // 2

# This project's released-HIGH bus: an undriven line reads 1 (verif/top/
# test_emu.py defaults EMU_EXT_IN to 0x1f, docs/EXTERNAL_CROSSCHECK.md calls
# the idle bus "released-high"). Without it an undriven SCLK would read 0 and
# the un-parked window below would look parked.
RELEASED = 1


def edge_classes(mode):
    """(post-level of the sampling edge, post-level of the data-change edge).

    SCLK rests at CPOL, so the leading edge takes it to 1-CPOL; CPHA=0 samples
    on the leading edge and changes data on the trailing one, CPHA=1 swaps the
    two actions. The bit grid itself is identical, in all four modes: this
    helper knows the bus spec's CPOL/CPHA and nothing about BIT_PERIOD, the
    engine, the shift count or packet chaining.
    """
    cpol, cpha = MODES[mode]
    leading = 1 - cpol
    return (leading, cpol) if cpha == 0 else (cpol, leading)


class EdgeRecorder:
    """One SCLK edge recorder: edge detection, bit clock, MOSI decode and
    the per-window wire record. A peer supplies only the MISO bit source.

    The body is the bus's, not a design's: it sees CS/SCLK/MOSI as levels on
    each DUT clock (None = not driven, which a pull-up policy may make
    impossible in practice). Every pin event is recorded and the assertions
    are made on the record, so a wrong edge assignment cannot make a check
    pass by agreeing with the RTL.

    Subclasses implement:
      `_next_miso()`    - set `self.miso` to the bit the slave presents next
                          and advance whatever stream position they keep;
      `_on_begin(cycle)` - optional per-window state (called once per CS
                          window, after the record is opened and the bit
                          counters cleared; the CPHA=0 launch at CS assert
                          belongs here);
      `_on_sample(cycle, since_change)` - optional hook after every sample,
                          once the bit is shifted and the sample recorded;
                          `since_change` is the cycles since the last MOSI
                          change (what the data-valid window is measured
                          against);
      `_on_close(cycle)` - optional hook when CS rises and the window closes,
                          with `self.cur` still pointing at its record.

    All three hooks are no-ops here, so a subclass that supplies none of
    them behaves exactly as the bare recorder.

    The dict per CS-low window is the wire record the checkers consume:
    `{"start", "edges": [(cycle, post)], "samples": [(cycle, edge_index,
    mosi, cycles_since_mosi_change)], "sck_at_assert", "mosi_changes":
    [(cycle, edge_count)]}`.

    The recorder owns `prev_cs` (the level CS read on the previous tick,
    1 = high) because the frame close is an edge, not a level.
    """

    def __init__(self, mode):
        self.mode = mode
        self.cpol, self.cpha = MODES[mode]
        self.sample_post, self.change_post = edge_classes(mode)
        self.miso = 1
        self.rx = []              # bytes decoded from MOSI, in frame order
        self.sh = 0               # the byte being shifted in
        self.nbits = 0            # bits sampled in the current CS window
        self.prev_sck = None
        self.prev_cs = 1
        self.mosi_prev = None
        self.mosi_change = 0
        self.frames = []          # one dict per CS-low window
        self.cur = None
        self.idle_sck = []        # SCLK levels seen while CS is high
        self.pending = False      # a sample still owes its successor a bit

    def _next_miso(self):
        raise NotImplementedError

    def _on_begin(self, cycle):
        pass

    def _on_sample(self, cycle, since_change):
        pass

    def _on_close(self, cycle):
        pass

    def _begin(self, cycle, sck):
        # sck_at_assert: the SCLK level on the cycle CS first read low, so
        # "the clock is parked at its idle level before CS falls" is a wire
        # fact per window and not a bench assumption.
        self.cur = {"start": cycle, "edges": [], "samples": [],
                    "sck_at_assert": sck, "mosi_changes": []}
        self.frames.append(self.cur)
        self.sh = 0
        self.nbits = 0
        self.mosi_prev = None
        self.mosi_change = cycle
        self.pending = False
        self._on_begin(cycle)

    def tick(self, cycle, mosi, sck, cs):
        if cs:
            if self.prev_cs == 0:
                self._on_close(cycle)
                self.cur = None
                self.prev_cs = 1
            # every SCLK level while CS is high, but only once a frame has
            # been seen: what happens before the FIRST frame is the program's
            # pre-CS parking step (or its absence), asserted per window via
            # sck_at_assert instead. Between frames the idle level is a
            # property of the mode, so the CS-high gap must be CPOL and
            # nothing else.
            if sck is not None and self.frames:
                self.idle_sck.append(sck)
            self.prev_sck = sck
            return self.miso
        if self.prev_cs == 1:
            self.prev_cs = 0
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
                self._on_sample(cycle, cycle - self.mosi_change)
                self.pending = True
                self.nbits += 1
                if self.nbits % 8 == 0:
                    self.rx.append(self.sh)
                    self.sh = 0
            elif self.cpha == 1 or self.pending:
                self.pending = False
                self._next_miso()
        if changed:
            f["mosi_changes"].append((cycle, len(f["edges"])))
        if mosi is not None:
            self.mosi_prev = mosi
        if sck is not None:
            self.prev_sck = sck
        return self.miso


class RegisterSlave(EdgeRecorder):
    """A bit-level SPI register slave, in every mode, written from the
    bus spec alone: MISO out, CS/SCLK/MOSI in (the clocking is
    `EdgeRecorder`'s).

    MISO carries a *register read*: the byte from the CS edge is the status
    byte (with CPHA=0 the slave must have bit 7 valid at CS assert, before
    the command exists), the first byte clocked in is the command, and the
    three bytes that follow are the register it selects. Nothing is
    preloaded - the register half of the stream is appended when the command
    byte completes.

    The phasing is `edge_classes`, not a fixed mode: both benches that use
    this class drive it in mode 0 AND mode 1, which the engine copy's
    docstring called "mode-0" while doing exactly that.
    """

    def __init__(self, mode, regs, status=DEFAULT_STATUS):
        super().__init__(mode)
        self.regs = dict(regs)
        self.bits = [(status >> i) & 1 for i in range(7, -1, -1)]
        self.cmd = None
        self.pos = 0
        self.miso = self.bits[0]

    # -- MISO: present the next bit of the stream (holds the last one)
    def _next_miso(self):
        if self.rx and self.cmd is None:
            # the command byte completed: the stream continues with the three
            # bytes of the register it selected
            self.cmd = self.rx[0]
            self.bits += [(b >> i) & 1 for b in self.regs.get(self.cmd,
                                                             [0, 0, 0])
                          for i in range(7, -1, -1)]
        if self.pos < len(self.bits):
            self.miso = self.bits[self.pos]
            self.pos += 1

    def _on_begin(self, cycle):
        if self.cpha == 0 and self.pos == 0:
            # CPHA=0 presents bit 7 of the status byte when CS falls
            self._next_miso()


def check_window(f, mode, nbytes, boundary_gap, where="", park=True, changes=True):
    """Assert a multi-byte window's contract on the recorded CS-low window.

    `boundary_gap` is the SCLK gap the program is expected to leave at each
    byte boundary: HALF for a chained hand-over, HALF+3 for the documented
    `S_FETCH -> S_FETCH2 -> S_EXEC` refetch pause. Everything else about the
    window (edge count, edge classes, the half-bit grid inside a byte, the
    sample spacing and the data-change attribution) is the same either way,
    so one function checks both the chained frame and its negative case.

    `park` and `changes` carry the two assertions that not every caller
    makes: the park check at CS assert, and the MOSI-change attribution.
    verif/engine/test_spi_chain_cosim.py passes both off because it asserts
    the park itself in `chained_window` and never checked the un-chained
    window for it. That is the caller's existing assertion set kept as it
    was - not a weakening done here.
    """
    cpol, cpha = MODES[mode]
    sample_post, change_post = edge_classes(mode)
    edges = f["edges"]
    samples = f["samples"]

    if park:
        assert f["sck_at_assert"] == cpol, (
            f"{where}mode {mode}: SCLK read {f['sck_at_assert']} on the cycle CS "
            f"asserted, expected CPOL={cpol} - the clock must be parked at its "
            f"idle level BEFORE CS falls")
    assert len(edges) == 16 * nbytes, (
        f"{where}mode {mode}: {len(edges)} SCLK edges in one CS window, "
        f"expected {16 * nbytes} (8 bits x 2 edge classes per byte)")
    for i, (cyc, post) in enumerate(edges):
        want = (1 - cpol) if i % 2 == 0 else cpol
        assert post == want, (
            f"{where}mode {mode}: edge {i} at cycle {cyc} landed at level "
            f"{post}, expected {want} "
            f"({'leading' if i % 2 == 0 else 'trailing'} edge of a cell)")

    gaps = [edges[i + 1][0] - edges[i][0] for i in range(len(edges) - 1)]
    inside = [g for k, g in enumerate(gaps) if (k + 1) % 16 != 0]
    boundary = [g for k, g in enumerate(gaps) if (k + 1) % 16 == 0]
    assert len(boundary) == nbytes - 1, (
        f"{where}mode {mode}: {len(boundary)} byte boundaries, expected "
        f"{nbytes - 1}")
    assert set(inside) == {HALF}, (
        f"{where}mode {mode}: SCLK edge gaps inside a byte "
        f"{sorted(set(inside))}, expected {HALF} (one half bit)")
    assert set(boundary) == {boundary_gap}, (
        f"{where}mode {mode}: the {len(boundary)} byte-boundary SCLK gaps are "
        f"{sorted(set(boundary))}, expected {boundary_gap} "
        f"(HALF={HALF} chained; HALF+3 is the documented refetch pause)")

    assert len(samples) == 8 * nbytes, (
        f"{where}mode {mode}: {len(samples)} bits sampled on the "
        f"{sample_post}-level edge, expected {8 * nbytes}")
    sgaps = [samples[k + 1][0] - samples[k][0] for k in range(len(samples) - 1)]
    sin = {g for k, g in enumerate(sgaps) if (k + 1) % 8 != 0}
    sbd = {g for k, g in enumerate(sgaps) if (k + 1) % 8 == 0}
    assert sin == {BP}, (
        f"{where}mode {mode}: sample spacing inside a byte {sorted(sin)}, "
        f"expected {BP} (one sample per bit cell)")
    assert sbd == {BP + (boundary_gap - HALF)}, (
        f"{where}mode {mode}: sample spacing at the byte boundaries "
        f"{sorted(sbd)}, expected {BP + (boundary_gap - HALF)}")
    for k, (cyc, idx, mosi, chg) in enumerate(samples):
        assert edges[idx][1] == sample_post, (
            f"{where}mode {mode}: bit {k} taken on the wrong edge class")
        assert cyc - chg >= HALF - 1, (
            f"{where}mode {mode}: bit {k} sampled {cyc - chg} cycles after the "
            f"last MOSI change; the data-valid window is a half bit")
        if idx > 0:
            assert edges[idx - 1][1] == change_post, (
                f"{where}mode {mode}: bit {k} was sampled one edge after a "
                f"{edges[idx - 1][1]}-level edge; CPHA={cpha} changes data on "
                f"the {change_post}-level edge")

    if changes:
        for cyc, seen in f["mosi_changes"]:
            if seen - 1 <= 0:
                continue      # bit 0 of the first byte: launched before any edge
            edge_cyc, edge_post = edges[seen - 1]
            assert edge_post == change_post, (
                f"{where}mode {mode}: MOSI changed at cycle {cyc}, on the "
                f"{edge_post}-level edge; CPHA={cpha} changes data on the "
                f"{change_post}-level edge")
            assert 0 <= cyc - edge_cyc <= 1, (
                f"{where}mode {mode}: MOSI changed {cyc - edge_cyc} cycles after "
                f"the {change_post}-level edge at cycle {edge_cyc}")


def check_window_uniform(f, mode, nbytes, where="", parked=True):
    """Assert one recorded CS-low window in which the grid must not stretch.

    Every SCLK gap in the window is one half bit and every sample is one
    BIT_PERIOD after the previous one - byte boundaries included, which is
    what one CS-framed byte per window (and the two-byte peer-pair
    self-test) must show. A window is therefore checked as a whole, not
    byte by byte, and there is no per-boundary value to pass in: that is
    `check_window`, the multi-byte frame checker. The two are not the same
    check with different arguments (this one cannot express HALF+3,
    `check_window` cannot express "the program did not park"), so both
    exist.

    `parked` says the program drives SCLK to CPOL before CS falls, i.e. the
    window opens with the clock already at its idle level. Every caller
    passes parked=True today (the frozen mode-0 reference parks too); the
    flag survives so that the un-parked signature (released HIGH at CS
    assert, +1 issue-tick edge) can be pinned deliberately rather than
    silently skipped.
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
