# SPDX-License-Identifier: Apache-2.0
"""
test_jtag.py — an independent JTAG *host* BFM against programs/jtag_tap.asm.

Nothing below reads the TAP's state out of the DUT. The bench drives TCK,
TMS and TDI the way a JTAG probe does (TMS/TDI change on the falling edge,
TDO is sampled in the high phase) and judges the wire: the TDO pad's level
plus `uio_oe`, which is the chip top's only tri-state control (src/pe_top.v
:617-637 — a uio vpin with oe=0 is a floating pad, so the level the bench
reads is the level the bench pulls the line to).

The program is the source of truth for its own pins and TCK grid: they are
read out of build/jtag_tap.cfg.json, and the two properties the bench relies
on are asserted here rather than assumed — TCK/TMS/TDI must be ui_in-only
vpins (0..4, which the engine cannot drive) and TDO must be a uio vpin
(5..12), because uo_out[2..7] has no output-enable and could not be released.

IDCODE is not a program literal: the ISA has no "load a 32-bit constant"
primitive (SHIFT_IMM is 8 bits and drives the pin), so jtag_tap.asm shifts
the four bytes the host wrote into the engine's TX FIFO before releasing the
TAP. The constant is fixed here and in docs/JTAG.md; the assertion still
bites because a wrong DR selection, bit order, or shift count produces a
different value. A 32-bit Shift-DR pass pops the four bytes it shifts out
plus one look-ahead byte at the byte boundary (the pop must be armed before
the next fall, and the TMS sample that says "leaving" only arrives at the
rise after it — see docs/JTAG.md). On an empty FIFO that look-ahead pop just
shifts zeros (POP_TX IMM=1 does not stall), which is why this bench pushes
one copy of the four bytes per IDCODE pass and nothing more: the chip top's
TX FIFO is 8 deep (src/pe_top.v:62) and a push into a full one is dropped.
That budget is measured, not assumed: the per-engine TX status at BASE+0xB
(`{26'd0, tx_count0, tx_full0}`, src/pe_top.v:398) is read back over the host
SPI *after the pushes and after one 32-bit pass*, so "8 deep, the 9th push is
dropped" and "one look-ahead byte" are observations — the first fails if a
push is lost, the second if the look-ahead pop disappears (a count of 1
instead of 0 would be the leftover byte).

The IR is shifted the way a probe shifts it: the LAST bit leaves Shift-IR on
the same rising edge that carries TMS=1 (three clocks with TMS=0, then one
clock with TMS=1 carrying the last TDI bit), never as four TMS=0 clocks plus
a separate exit clock. That ordering is the point: a TAP that evaluates its
TMS exit branch before the sample it belongs to skips the last shifted bit,
and a bench that exits on an extra clock cannot see it. It hid exactly that
in this program's SIR_H — IR=0x1 decoded as BYPASS, so IDCODE was
unreachable on a real probe while the suite was green. `load_ir` now exits on
the last bit, which is what makes a regression of that ordering fail
`test_idcode_constant_after_ir_update`.

What is asserted, and the mutation each check kills:

  (a) reset — 5 TCK with TMS=1 returns to Test-Logic-Reset, from all 15
      other states. "In TLR" is proved by a TMS=1 clock still staying in TLR
      (from Run-Test/Idle that clock would enter Select-DR) followed by
      Select-IR and the Capture-IR pattern. Kills: TLR's self-loop branch
      (NOP_DLY TLR, AUX_IN_1 -> RTI), and any state whose TMS=1 successor is
      wrong (wall 2 of every state body).
  (b) state coverage — Select-IR/Capture-IR/Shift-IR/Exit1-IR/Update-IR and
      the whole DR chain are entered by the documented TMS paths and proved
      by their observable effect (Capture-IR emits 0b0001, Capture-DR emits
      the selected DR's bit 0, Pause/Exit2 stop and restart shifting — in the
      IR chain too, Pause-IR -> Exit2-IR -> Shift-IR -> Update-IR).
      Kills: any wrong transition in the graph, Exit1's TMS=0 successor going
      to Update instead of Pause, Pause's TMS=0 successor leaving Pause, the
      Exit2-IR TMS=0 branch landing on Update or on nothing, and a missing
      4-word Exit1->Update pass-through (the TAP would park in Exit1).
  (c) BYPASS — IR=0xF, Update-IR, then Shift-DR returns the captured 0
      followed by the TDI pattern exactly one clock late (a 1-bit register).
      Kills: SHBY0/SHBY1 swapped in the TDI branch (0-delay passthrough),
      the capture-bit drive dropped (first bit reads as the pull-up),
      SHIFT_OUT of a multi-bit register instead of the 1-bit control-flow
      register (delay of 8 instead of 1).
  (d) IDCODE — IR=0x1, Update-IR, 32 Shift-DR clocks return IDCODE_CONST
      LSB-first. Kills: the IR dispatch (a stale or default IR decodes to
      BYPASS and returns TDI=1s), osr[0]->osr[7] (wrong bit order), the
      8-bit LOAD_CNT reload (byte boundaries), Update-IR not latching (the
      0x67/0x66/0x65/0x24 BR_BIT decode).
  (e) TDO is high-Z outside a shift state — the pad is released (oe=0) in
      Run-Test/Idle, Pause and Update, and with the bench pulling the line
      LOW a released pad reads 0. Kills: SET_PINS 0x00 missing in
      Exit1-DR/Exit1-IR (the pad stays driven for ever), TDO driven in
      Capture/TLR. Note the level is not an independent probe: `JtagHost.tdo`
      returns the bench's pull level whenever `uio_oe` is 0, so only
      `driven()` discriminates and exactly one level check is kept, with
      pull=0, as the wire-level restatement of it.
  (f) the IR decode is an exact match on 0b0001, as jtag_tap.asm documents:
      only IR=0x1 selects IDCODE, and *every* other four-bit code — SAMPLE/
      PRELOAD 0x2, the 1149.1-undefined 0x3/0x5/0x7, and the BYPASS code
      0xF — selects BYPASS, including the captured 0 on the first Shift-DR
      clock. That is the standard's "unimplemented instructions behave as
      BYPASS" rule, and it is what test_ir_decode_table pins: an alias
      decode (IR0=1 -> IDCODE, which would answer 0x3/0x5/0x7 with IDCODE)
      and a fall-through that skips the capture bit both fail it.
  (g) what is NOT claimed: entering Shift-DR or Shift-IR from Exit2 goes back
      through the dispatch (DISP / SIR_E), so a resumed shift restarts at the
      captured bit (BYPASS re-drives 0, IDCODE pops the next FIFO byte) where
      1149.1 says the register continues from where it left off. That is a
      documented deviation (docs/JTAG.md, "not implemented"), and the tests
      assert it *as* a deviation so that a future resume fix has to change
      this file instead of silently keeping a wrong expectation.
"""

import cocotb

from harness_top import bring_up, eng_base, load_engine, load_program, \
    spi_xfer, start_engine

import os

WORDS, CFG = load_program("jtag_tap")

VP_TCK = CFG["map"]["CIN"]
VP_TMS = CFG["map"]["AIN"]
VP_TDI = CFG["map"]["DIN"]
VP_TDO = CFG["map"]["DATA"]

ENG = 0
BASE = eng_base(ENG)
ENG_CTRL = BASE + 0x7
TX_DATA = BASE + 0x9
TX_STATUS = BASE + 0xB       # {26'd0, tx_count0, tx_full0} — src/pe_top.v:398
TX_FULL_BIT = 0x1            # bit 0 of that concatenation is tx_full0
TX_COUNT_SHIFT = 1           # ... and tx_count0 is its bits [5:1] (5 bits)

# The IDCODE this design presents (docs/JTAG.md): version 0x1, part 0x0A5C,
# manufacturer 0x0AB, LSB=1. Written into the engine's TX FIFO LSB-first.
IDCODE_CONST = 0x10A5C157
IDCODE_BYTES = [(IDCODE_CONST >> (8 * i)) & 0xFF for i in range(4)]

# TCK grid. The shift loops need ~20 engine clocks per half period
# (fall detect + SHIFT_OUT's 8 + DEC_JNZ + fetch), so 40 leaves margin;
# 640 ns is 1.56 MHz at the 100 MHz bench clock.
TCK_HALF = 40
SAMPLE_AT = 12          # TDO is sampled this long after the rising edge

IR_BYPASS = 0xF         # all ones, the standard's BYPASS code (IR is 4 bits)
IR_IDCODE = 0x1         # the only instruction that is not BYPASS
IR_SAMPLE = 0x2         # SAMPLE/PRELOAD, unimplemented: must behave as BYPASS
# Every other 4-bit code — 0x0 (EXTEST), 0x3/0x5/0x7 (undefined in 1149.1),
# 0x4..0xE — is unimplemented and must behave as BYPASS too.
IR_BYPASS_CODES = [c for c in range(0x10) if c != IR_IDCODE]

# State paths from Test-Logic-Reset, as TMS values per rising edge.
PATH = {
    "TLR": [],
    "RTI": [0],
    "SelDR": [0, 1],
    "CapDR": [0, 1, 0],
    "ShDR": [0, 1, 0, 0],
    "Ex1DR": [0, 1, 0, 0, 1],
    "PaDR": [0, 1, 0, 0, 1, 0],
    "Ex2DR": [0, 1, 0, 0, 1, 0, 1],
    "UpdDR": [0, 1, 0, 0, 1, 1],
    "SelIR": [0, 1, 1],
    "CapIR": [0, 1, 1, 0],
    "ShIR": [0, 1, 1, 0, 0],
    "Ex1IR": [0, 1, 1, 0, 0, 1],
    "PaIR": [0, 1, 1, 0, 0, 1, 0],
    "Ex2IR": [0, 1, 1, 0, 0, 1, 0, 1],
    "UpdIR": [0, 1, 1, 0, 0, 1, 1],
}


def _check_pin_map():
    assert all(0 <= vp <= 4 for vp in (VP_TCK, VP_TMS, VP_TDI)), (
        f"TCK/TMS/TDI must be ui_in vpins 0..4 (engine cannot drive them): "
        f"{VP_TCK}/{VP_TMS}/{VP_TDI}")
    assert 5 <= VP_TDO <= 12, (
        f"TDO must be a uio vpin (5..12) so the top can drop its oe: "
        f"{VP_TDO}")
    assert len({VP_TCK, VP_TMS, VP_TDI, VP_TDO}) == 4, "pins must be distinct"


async def tx_status(sim, ext_in=0, ext_uio=0):
    """The engine's own TX FIFO state, read back over the host SPI: (count,
    full).

    BASE+0xB is `{26'd0, tx_count0, tx_full0}` (src/pe_top.v:398): tx_full0
    is bit 0 and the 5-bit tx_count0 sits at bits [5:1]. That is the chip-top
    8-deep FIFO the IDCODE bytes are pushed into, so the depth the bench
    relies on is *measured* instead of assumed.  The caller hands over the
    host's current TCK/TMS/TDI levels so the read cannot clock the TAP: the
    engine only moves on a CLK_RISE/CLK_FALL edge (docs/ISA.md).
    """
    st = await spi_xfer(sim, TX_STATUS, read=True, ext_in=ext_in,
                        ext_uio=ext_uio)
    return (st >> TX_COUNT_SHIFT) & 0x1F, bool(st & TX_FULL_BIT)


class JtagHost:
    """A JTAG probe. Knows nothing about the microcode.

    `pull` is the level the *bench* holds the TDO line at while the TAP has
    released it — it is the whole high-Z assertion: with pull=0 a released
    pad reads 0 and a pad driving high reads 1 (oe=1).
    """

    def __init__(self, sim):
        self.sim = sim
        self.tck = 0
        self.tms = 1
        self.tdi = 0
        self.pull = 1
        self.log = []       # (tms, tdi, tdo_level, tdo_driven)

    # ------------------------------------------------------------- wires
    def ext_in(self):
        return (((self.tck & 1) << VP_TCK) | ((self.tms & 1) << VP_TMS) |
                ((self.tdi & 1) << VP_TDI))

    def ext_uio(self):
        return (self.pull & 1) << (VP_TDO - 5)

    def driven(self):
        return bool(self.sim.uio_oe & (1 << (VP_TDO - 5)))

    def tdo(self):
        if self.driven():
            return (self.sim.uio_out >> (VP_TDO - 5)) & 1
        return self.pull & 1

    async def _hold(self, cycles):
        for _ in range(cycles):
            await self.sim.step(ext_in=self.ext_in(), ext_uio=self.ext_uio())
            if os.environ.get("JTAG_DEBUG") == "2":
                e = self.sim.dut.dut.u_top.u_e0
                print(f"  c tck={self.tck} tms={self.tms} tdi={self.tdi} "
                      f"pc={int(e.pc.value):3d} st={int(e.state.value)} "
                      f"dn={int(e.din_lvl.value)} cn={int(e.cin_lvl.value)} "
                      f"an={int(e.ain_lvl.value)} "
                      f"oe={int(self.driven())} lvl={int(self.tdo())}",
                      flush=True)

    # ------------------------------------------------------------- clocks
    async def clock(self, tms, tdi=0):
        self.tck = 0            # TMS/TDI change on the falling edge
        self.tms = tms
        self.tdi = tdi
        await self._hold(TCK_HALF)
        self.tck = 1
        await self._hold(SAMPLE_AT)
        lvl, drv = self.tdo(), self.driven()
        await self._hold(TCK_HALF - SAMPLE_AT)
        self.log.append((tms, tdi, lvl, drv))
        if os.environ.get("JTAG_DEBUG"):
            e = self.sim.dut.dut.u_top.u_e0
            print(f"[jtag] n={len(self.log):3d} tms={tms} tdi={tdi} "
                  f"tdo={lvl} drv={int(drv)} pc={int(e.pc.value):3d} "
                  f"st={int(e.state.value)} isr={int(e.isr.value):08x} "
                  f"osr={int(e.osr.value):08x} ck={int(e.drv_clk_oe.value)}",
                  flush=True)
        return lvl

    async def shift(self, bits):
        return [await self.clock(0, b) for b in bits]

    async def reset(self):
        """5 TCK with TMS=1: Test-Logic-Reset from anywhere (the standard's
        own guarantee, and a requirement of this design)."""
        for _ in range(5):
            await self.clock(1)
        return self.log[-1]

    async def goto(self, name):
        assert name in PATH, name
        for tms in PATH[name]:
            await self.clock(tms)

    async def in_tlr(self, tag=""):
        """Prove the TAP is in Test-Logic-Reset, observably.

        TLR with TMS=1 stays in TLR; from any other state that clock leads
        somewhere else (Run-Test/Idle -> Select-DR). The follow-up path
        only reaches Shift-IR from TLR+0 -> RTI, and Capture-IR then emits
        its 0b0001 pattern with TDO driven, which is checked.
        """
        await self.clock(1)
        await self.clock(0)
        await self.clock(1)
        await self.clock(1)
        await self.clock(0)
        await self.clock(0)                     # -> Shift-IR
        got = await self.shift([0, 0, 0, 0])
        assert got == [1, 0, 0, 0], (
            f"[{tag}] not in Test-Logic-Reset: Capture-IR pattern {got} != "
            f"[1,0,0,0] (TMS=1 should have kept TLR, and 0,1,1,0,0 from TLR "
            f"reaches Shift-IR)")
        assert all(rec[3] for rec in self.log[-4:]), (
            f"[{tag}] TDO must be driven in Shift-IR, log {self.log[-4:]}")
        assert not self.log[-5][3], (
            f"[{tag}] TDO must be released in Capture-IR: {self.log[-5]}")

    async def load_ir(self, code):
        """Shift a 4-bit instruction in LSB-first and Update-IR.

        The exit is the standard's, not a convenience: the LAST bit leaves
        Shift-IR on the same rising edge that carries TMS=1 (three clocks
        with TMS=0, then one clock with TMS=1 carrying IR3), exactly as a
        probe shifts a four-bit instruction.  A TAP that evaluates its TMS
        exit branch before the sample it belongs to loses that last bit —
        IR=0x1 then decodes as BYPASS — and a bench that shifts all four bits
        with TMS=0 and adds a separate exit clock can never see it.
        """
        bits = [(code >> i) & 1 for i in range(4)]
        await self.goto("ShIR")
        cap = await self.shift(bits[:3])
        assert cap == [1, 0, 0], (
            f"Capture-IR must emit 0b0001 LSB-first (1, then zeros), got "
            f"{cap} for IR={code:#x}")
        await self.clock(1, bits[3])            # last bit + TMS=1, one clock
        # The exit clock is deliberately not judged on its TDO *level*: it is
        # the clock that moves the TAP into Exit1-IR, so this design releases
        # the pad a few cycles after that rise — inside the bench's sample
        # window but before the falling edge a real probe would sample at. The
        # release itself is checked once the TAP has settled.
        await self.clock(1)                     # Update-IR (from Exit1-IR)
        await self.clock(0)                     # Run-Test/Idle
        assert not self.driven(), (
            "TDO must be released once Update-IR has been left")

    async def enter_shift_dr(self):
        """From Run-Test/Idle: Select-DR, Capture-DR, Shift-DR."""
        await self.clock(1)
        await self.clock(0)
        await self.clock(0)

    async def leave_shift_dr(self):
        await self.clock(1)                     # Exit1-DR
        await self.clock(1)                     # Update-DR
        await self.clock(0)                     # Run-Test/Idle


async def bring_up_tap(dut, idcode=1):
    """`idcode` = how many 32-bit Shift-DR passes through the IDCODE register
    this test will perform. Each pass pops one copy of the four bytes plus a
    look-ahead byte at the byte boundary, and the chip-top engine TX FIFO is
    8 deep (src/pe_top.v:62) — a push into a full FIFO is dropped silently,
    which is checked here by reading tx_count0/tx_full0 back instead of
    trusting the depth: at most two copies fit, and any test that wants more
    must push another copy between passes."""
    _check_pin_map()
    sim = await bring_up(dut)
    await load_engine(sim, ENG, "jtag_tap")
    # Clear the engine FIFOs (ENG_CTRL[2], without [0]) and hand the TAP its
    # 32-bit IDCODE, LSB byte first — the ISA has no 32-bit OSR load.
    await spi_xfer(sim, ENG_CTRL, 0x0004)
    for _ in range(idcode):
        for b in IDCODE_BYTES:
            await spi_xfer(sim, TX_DATA, b)
    # What the FIFO really holds, after the pushes: a dropped push fails here.
    count, full = await tx_status(sim)
    assert count == 4 * idcode, (
        f"the bench pushed {4 * idcode} IDCODE bytes, the engine TX FIFO "
        f"counts {count} (src/pe_top.v:398): a push into a full FIFO is "
        f"dropped, so depth is 8 at most (src/pe_top.v:62)")
    assert full == (idcode == 2), (
        f"an 8-deep FIFO is full exactly at 8 bytes: tx_full0={int(full)} "
        f"for {count} bytes")
    await start_engine(sim, ENG)
    host = JtagHost(sim)
    await host.reset()
    return sim, host


# ---------------------------------------------------------------------------
# (a) reset, from every state the TAP can be in
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_reset_five_clocks_from_every_state(dut):
    _, h = await bring_up_tap(dut)
    for name in [n for n in PATH if n != "TLR"]:
        await h.reset()
        await h.goto(name)
        if name in ("ShDR", "ShIR"):
            # mid-shift, with TDO actively driven and the register part-shifted
            await h.clock(0, 1)
            await h.clock(0, 0)
        rec = await h.reset()                   # 5 x TMS=1 from `name`
        assert not rec[3], (
            f"TDO must be released once the TAP is out of a shift state "
            f"(came from {name}): {rec}")
        # ... and TLR holds with more TMS=1 clocks (TLR self-loops; every
        # other state would have moved on)
        for _ in range(3):
            await h.clock(1)
        assert not h.log[-1][3], (
            f"TDO must stay released inside Test-Logic-Reset: {h.log[-1]}")
        await h.in_tlr(name)


# ---------------------------------------------------------------------------
# (b,d) the IR chain selects IDCODE, and the DR shifts the constant out
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_idcode_constant_after_ir_update(dut):
    sim, h = await bring_up_tap(dut)
    await h.reset()
    await h.load_ir(IR_IDCODE)
    await h.enter_shift_dr()
    # TDO is still released during the first Shift-DR clock: this TAP changes
    # TDO on the falling edge, so the first bit appears at the fall after the
    # Shift-DR edge, not before it.
    assert not h.driven(), (
        "TDO must still be released on the Shift-DR entry clock")
    # TDI=1 throughout: a BYPASS selection would return ones, not IDCODE.
    bits = [await h.clock(0, 1) for _ in range(32)]
    val = sum(b << i for i, b in enumerate(bits))
    assert val == IDCODE_CONST, (
        f"IDCODE DR returned {val:#010x}, expected {IDCODE_CONST:#010x} "
        f"(LSB-first bits {bits})")
    assert all(rec[3] for rec in h.log[-32:]), (
        "TDO must be driven for all 32 IDCODE clocks")
    # The DR's own budget, measured: a 32-bit pass pops the four bytes it
    # shifts out plus ONE look-ahead byte at the byte boundary, so the FIFO it
    # was handed is empty afterwards. Without the look-ahead pop the count
    # would be 1 (the byte that was never armed); with the FTDI-style
    # "shift on every clock" reload it would be misaligned, not 0.
    count, full = await tx_status(sim, h.ext_in(), h.ext_uio())
    assert (count, full) == (0, False), (
        f"a 32-bit IDCODE pass consumes its four bytes plus one look-ahead "
        f"byte at the byte boundary (docs/JTAG.md), so tx_count0 must be 0 "
        f"after it: count={count} full={int(full)}")
    await h.clock(1)                            # Exit1-DR
    assert not h.log[-1][3], "TDO must be released in Exit1-DR"
    await h.clock(1)                            # Update-DR
    await h.clock(0)                            # Run-Test/Idle
    assert not h.driven()


# ---------------------------------------------------------------------------
# (c) BYPASS: the 1-bit register delays TDI by exactly one clock
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_bypass_delays_tdi_by_one_clock(dut):
    _, h = await bring_up_tap(dut, idcode=0)
    await h.reset()
    await h.load_ir(IR_BYPASS)
    await h.enter_shift_dr()
    pattern = [1, 1, 0, 1, 0, 0, 1, 0, 1, 1]
    got = []
    for b in pattern:
        got.append(await h.clock(0, b))
    # the captured 0 first, then the pattern one clock late
    assert got[0] == 0, (
        f"BYPASS must present the captured 0 on the first Shift-DR clock, "
        f"got {got}")
    assert got[1:] == pattern[:-1], (
        f"BYPASS is a 1-bit register: TDO(k) == TDI(k-1). pattern={pattern} "
        f"got={got}")
    assert all(rec[3] for rec in h.log[-len(pattern):]), (
        "TDO must be driven during every Shift-DR clock")
    await h.leave_shift_dr()
    # still BYPASS after leaving the shift: a second pass repeats it
    await h.enter_shift_dr()
    got2 = [await h.clock(0, b) for b in (0, 1, 0)]
    assert got2 == [0, 0, 1], (
        f"a second Shift-DR pass must still be BYPASS (IR held): {got2}")
    await h.leave_shift_dr()


# ---------------------------------------------------------------------------
# (e) TDO is high-Z (released, not driving high) outside the shift states
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_tdo_released_outside_shift(dut):
    _, h = await bring_up_tap(dut, idcode=0)
    await h.reset()
    # In TLR: released.
    assert not h.log[-1][3], "TDO must be released in Test-Logic-Reset"
    await h.load_ir(IR_BYPASS)
    # In Run-Test/Idle: released, and with the bench pulling the line low the
    # pad must read 0 — a pad that "released" by driving high would read 1.
    h.pull = 0
    await h.clock(0)
    assert not h.log[-1][3], "the pad must not drive in Run-Test/Idle"
    # JtagHost.tdo() *is* `uio_out` when oe=1 and the bench's pull when oe=0,
    # so a level check only restates the oe check; keep this one, with pull=0,
    # as the wire-level consequence. Its pull=1 twin could never fail on its
    # own and was dropped: only driven() discriminates.
    assert h.log[-1][2] == 0, (
        "with the bench pulling TDO low a released pad must read 0 "
        "(driving would be oe=1)")
    h.pull = 1
    await h.clock(0)
    # Shift a 0 bit so the pad is left driving low, then leave the shift.
    await h.enter_shift_dr()
    await h.clock(0, 0)
    await h.clock(0, 0)
    assert h.log[-1][3] and h.log[-1][2] == 0, (
        f"during Shift-DR a 0 bit must be actively driven low: {h.log[-1]}")
    await h.clock(1)                            # Exit1-DR releases the pad
    assert not h.log[-1][3], "Exit1-DR must release TDO"
    assert h.log[-1][2] == 1, "the released pad must float to the pull-up"
    await h.clock(1)                            # Update-DR
    assert not h.log[-1][3]
    h.pull = 0
    await h.clock(0)                            # Run-Test/Idle
    assert not h.log[-1][3] and h.log[-1][2] == 0, (
        "after Update-DR the pad must be genuinely floating")
    # Pause holds the DR and must not drive TDO either.
    h.pull = 1
    await h.enter_shift_dr()
    await h.clock(0, 1)
    await h.clock(1)                            # Exit1-DR
    await h.clock(0)                            # Pause-DR
    for _ in range(3):
        await h.clock(0)
        assert not h.log[-1][3], (
            f"Pause-DR must not drive TDO: {h.log[-1]}")


# ---------------------------------------------------------------------------
# (b) Pause/Exit2, and the undefined-instruction -> BYPASS rule
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_pause_exit2_and_ir_decode(dut):
    _, h = await bring_up_tap(dut)
    await h.reset()
    # ---- IDCODE: Exit1 -> Pause (no shifting) -> Exit2 -> Update
    await h.load_ir(IR_IDCODE)
    await h.enter_shift_dr()
    first = [await h.clock(0, 0) for _ in range(6)]
    assert first == [(IDCODE_CONST >> i) & 1 for i in range(6)], (
        f"IDCODE bit order: {first}")
    await h.clock(1)                            # Exit1-DR
    await h.clock(0)                            # Pause-DR
    for _ in range(4):                          # TMS=0 self-loops in Pause
        await h.clock(0)
        assert not h.log[-1][3], "Pause-DR must release TDO (no shifting)"
    await h.clock(1)                            # Exit2-DR (TMS=1)
    assert not h.log[-1][3], "Exit2-DR must release TDO"
    await h.clock(1)                            # Update-DR
    await h.clock(0)                            # Run-Test/Idle
    # ---- BYPASS: Exit2 with TMS=0 returns to Shift-DR
    await h.load_ir(IR_BYPASS)
    await h.enter_shift_dr()
    await h.clock(0, 1)                         # the capture bit (0)
    await h.clock(1)                            # Exit1-DR
    await h.clock(0)                            # Pause-DR
    await h.clock(0)                            # still Pause-DR
    await h.clock(1)                            # Exit2-DR
    await h.clock(0)                            # Exit2 -> Shift-DR
    got = [await h.clock(0, b) for b in (1, 0, 1)]
    # A DEVIATION, asserted as one and not as expected behaviour: re-entering
    # Shift-DR goes back through DISP, which re-captures and re-presents the
    # BYPASS register's 0, where 1149.1 says the register resumes from where
    # it stopped (it held a 1 at this point). docs/JTAG.md lists it under
    # "not implemented"; a resume entry would make this row drive the
    # surviving bit instead, so the expectation has to change with the fix.
    assert got == [0, 1, 0], (
        f"re-entering Shift-DR must restart the BYPASS register at the "
        f"capture bit (documented deviation from 1149.1's resume): {got}")
    assert all(rec[3] for rec in h.log[-3:]), (
        "re-entered Shift-DR must drive TDO again")
    await h.leave_shift_dr()
    # ---- an unimplemented instruction must behave as BYPASS
    await h.load_ir(IR_SAMPLE)
    await h.enter_shift_dr()
    pat = [1, 0, 1, 1, 0]
    got = [await h.clock(0, b) for b in pat]
    assert got == [0] + pat[:-1], (
        f"IR={IR_SAMPLE:#x} (SAMPLE/PRELOAD, not implemented) must select "
        f"BYPASS, got {got} for pattern {pat}")
    assert all(rec[3] for rec in h.log[-len(pat):]), (
        "SAMPLE/PRELOAD routed to BYPASS must drive TDO from the first "
        "Shift-DR clock (the captured 0), not leave the pad floating")
    await h.leave_shift_dr()


# ---------------------------------------------------------------------------
# (b,g) the -IR chain's Pause/Exit2 path: Pause-IR -> Exit2-IR -> Shift-IR
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_pause_exit2_shift_ir(dut):
    """Pause-IR -> Exit2-IR -> Shift-IR -> Update-IR.

    No other case drives Exit2-IR's TMS=0 successor (SIR_E) or Pause-IR's
    self-loop, so a wrong transition there survives every other test. TDO
    must be driven again as soon as Shift-IR is re-entered, and Update-IR must
    still latch what the resumed shift left in the ISR — proved by a 32-bit
    IDCODE pass, which only decodes if isr[7:4] == 0b0001 after Update-IR.
    """
    sim, h = await bring_up_tap(dut, idcode=1)
    await h.reset()
    await h.goto("ShIR")
    # IR=0b0001 LSB-first, exiting Shift-IR on the last bit's own clock.
    first = await h.shift([1, 0, 0])
    assert first == [1, 0, 0], (
        f"Capture-IR must emit 0b0001 LSB-first, got {first}")
    await h.clock(1, 0)                     # IR3=0 and TMS=1 on the same clock
    await h.clock(0)                        # Exit1-IR (TMS=0) -> Pause-IR
    for _ in range(3):                      # Pause-IR: TMS=0 self-loops
        await h.clock(0)
        assert not h.log[-1][3], f"Pause-IR must not drive TDO: {h.log[-1]}"
    await h.clock(1)                        # Pause-IR -> Exit2-IR
    assert not h.log[-1][3], "Exit2-IR must not drive TDO"
    await h.clock(0)                        # Exit2-IR -> Shift-IR
    # Re-entry drives TDO again from the fall after that rise. This TAP goes
    # back through SIR_E and re-presents the Capture-IR bit instead of resuming
    # the IR — the same deviation the DR side has (docs/JTAG.md).
    lvl = await h.clock(0, 1)               # first re-entered clock, IR0=1
    assert h.log[-1][3] and lvl == 1, (
        f"re-entering Shift-IR must drive TDO again with the capture bit "
        f"(deviation: the IR re-captures instead of resuming): {h.log[-1]}")
    rest = await h.shift([0, 0])            # IR1, IR2
    assert rest == [0, 0], (
        f"the rest of the re-shifted IR must be the capture zeros: {rest}")
    await h.clock(1, 0)                     # IR3 + TMS=1 -> Exit1-IR
    await h.clock(1)                        # Exit1-IR -> Update-IR
    await h.clock(0)                        # Run-Test/Idle
    # Update-IR latched IR=0b0001: only that code reaches the IDCODE register,
    # so a BYPASS answer here means the latch (or the re-entered shift) lost
    # the instruction.
    await h.enter_shift_dr()
    bits = [await h.clock(0, 1) for _ in range(32)]
    val = sum(b << i for i, b in enumerate(bits))
    assert val == IDCODE_CONST, (
        f"Update-IR did not latch the instruction shifted on re-entry: a "
        f"32-bit pass returned {val:#010x}, not {IDCODE_CONST:#010x}")
    assert all(rec[3] for rec in h.log[-32:]), (
        "TDO must be driven for all 32 IDCODE clocks")
    count, full = await tx_status(sim, h.ext_in(), h.ext_uio())
    assert (count, full) == (0, False), (
        f"the IDCODE pass still pops four bytes plus one look-ahead: "
        f"count={count} full={int(full)}")


# ---------------------------------------------------------------------------
# (f) the IR decode table: IDCODE for IR=0b0001 only, BYPASS for all else
# ---------------------------------------------------------------------------
@cocotb.test()
async def test_ir_decode_table(dut):
    # One 32-bit IDCODE pass pops the four bytes it shifts out plus one
    # look-ahead byte at the byte boundary, which on an empty FIFO is a stream
    # of zeros and not a stall (POP_TX IMM=1) — so one copy of the four bytes
    # is enough.  The chip-top TX FIFO is 8 deep (src/pe_top.v:62) and a push
    # into a full one is dropped, so two copies fit and a third would be lost.
    # The BYPASS passes below do not touch the FIFO at all.
    _, h = await bring_up_tap(dut, idcode=1)
    await h.reset()

    async def dr_words(n=32):
        await h.enter_shift_dr()
        bits = [await h.clock(0, 1) for _ in range(n)]
        driven = [rec[3] for rec in h.log[-n:]]
        await h.leave_shift_dr()
        return sum(b << i for i, b in enumerate(bits)), bits, driven

    # IR=0b0001 (LSB-first 1,0,0,0) is the only code the microcode routes to
    # the IDCODE register.  This row pins the bit order too: an MSB-first
    # funnel would put this code's 1 in isr[7] and decode as BYPASS.
    await h.load_ir(IR_IDCODE)
    val, bits, driven = await dr_words()
    assert val == IDCODE_CONST, (
        f"IR={IR_IDCODE:#x}: the documented decode is 'IR[3:0]==0b0001 -> "
        f"IDCODE', got {val:#010x} (bits {bits[:8]}...)")
    assert all(driven), (
        f"TDO must be driven for all 32 IDCODE clocks: "
        f"{''.join(str(int(d)) for d in driven)}")
    # Every other four-bit instruction selects BYPASS — 1149.1 requires
    # exactly that for the codes this TAP does not implement (SAMPLE/PRELOAD
    # 0x2, the undefined 0x3/0x5/0x7, the reserved 0x4/0x6/0x8..0xE) and
    # 0xF is BYPASS by name.  A bit-test decode (IR0=1 -> IDCODE) would
    # answer 0x3/0x5/0x7 with IDCODE and fail here.
    for code in IR_BYPASS_CODES:
        await h.load_ir(code)
        val, bits, driven = await dr_words(4)
        assert bits == [0, 1, 1, 1], (
            f"IR={code:#x} must select BYPASS: the captured 0, then TDI=1 "
            f"delayed by one, got {bits}")
        assert all(driven), (
            f"IR={code:#x}: TDO must be driven from the first Shift-DR clock "
            f"(the captured 0), oe={[int(d) for d in driven]}")
